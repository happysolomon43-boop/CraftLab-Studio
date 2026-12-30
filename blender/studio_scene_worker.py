"""Headless Blender Master-linked scene assembler and proxy/production_native tier swapper.

Invoked strictly via blender_runtime.run_managed():
    blender --background --factory-startup --disable-autoexec --python-exit-code 1 \
        --python blender/studio_scene_worker.py -- <job.json> <receipt.json>
"""

from __future__ import annotations

import math
import os
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from studio_core.io import read_json_strict, sha256_file, write_json_atomic
from studio_core.types import need, parse_fps

SCENE_BUILD_RECEIPT_SCHEMA = "scene-build-receipt/v1"


def rational_fps_to_blender(fps_str: str | int) -> tuple[int, float]:
    """Convert exact rational FPS (e.g. '24000/1001') into Blender (fps, fps_base)."""
    fps = parse_fps(fps_str)
    if fps.den == 1:
        return fps.num, 1.0
    int_fps = max(1, round(fps.to_float()))
    fps_base = int_fps * fps.den / fps.num
    return int_fps, fps_base


def compute_relative_blend_path(target_blend: Path | str, base_dir: Path | str) -> str:
    """Return POSIX Blender library path prefixed with '//' relative to base_dir."""
    rel = os.path.relpath(Path(target_blend).resolve(), Path(base_dir).resolve())
    return "//" + rel.replace("\\", "/")


def _matrix_snapshot(obj: Any) -> list[list[float]] | None:
    mat = getattr(obj, "matrix_world", None)
    if mat is None:
        return None
    return [[round(float(v), 6) for v in row] for row in mat]


def _action_fcurves(action: Any) -> list[Any]:
    fcurves = getattr(action, "fcurves", None)
    if fcurves is not None:
        return list(fcurves)
    out: list[Any] = []
    for layer in getattr(action, "layers", ()):
        for strip in getattr(layer, "strips", ()):
            for bag in getattr(strip, "channelbags", ()):
                out.extend(getattr(bag, "fcurves", ()))
    return out


def _collect_anim_snapshot(bpy_mod: Any) -> dict[str, Any]:
    unresolved: list[str] = []
    nla_strips: list[dict[str, Any]] = []
    datapaths: list[str] = []
    for action in getattr(bpy_mod.data, "actions", ()):
        for fcurve in _action_fcurves(action):
            dp = getattr(fcurve, "data_path", "")
            if dp:
                datapaths.append(f"{action.name}:{dp}")
    for obj in getattr(bpy_mod.data, "objects", ()):
        ad = getattr(obj, "animation_data", None)
        if not ad:
            continue
        for track in getattr(ad, "nla_tracks", ()):
            for strip in getattr(track, "strips", ()):
                nla_strips.append(
                    {
                        "object": obj.name,
                        "track": track.name,
                        "strip": strip.name,
                        "frame_start": float(getattr(strip, "frame_start", 0.0)),
                        "frame_end": float(getattr(strip, "frame_end", 0.0)),
                    }
                )
        action = getattr(ad, "action", None)
        if action:
            for fcurve in _action_fcurves(action):
                dp = getattr(fcurve, "data_path", "")
                if dp and hasattr(obj, "path_resolve"):
                    try:
                        obj.path_resolve(dp)
                    except ValueError:
                        unresolved.append(f"{obj.name}:{dp}")
    nla_strips.sort(key=lambda r: (r["object"], r["track"], r["strip"]))
    return {
        "nla_strips": nla_strips,
        "datapaths": sorted(datapaths),
        "unresolved_datapaths": sorted(unresolved),
    }


def _save_blend_atomic(bpy_mod: Any, out_blend: Path) -> str:
    out_blend.parent.mkdir(parents=True, exist_ok=True)
    tmp_blend = out_blend.with_name(out_blend.stem + ".tmp" + out_blend.suffix)
    try:
        if getattr(bpy_mod.data, "filepath", ""):
            bpy_mod.ops.file.make_paths_relative()
        bpy_mod.ops.wm.save_as_mainfile(filepath=str(tmp_blend), compress=False, relative_remap=True)
        os.replace(tmp_blend, out_blend)
    finally:
        if tmp_blend.exists():
            tmp_blend.unlink(missing_ok=True)
    return sha256_file(out_blend)


def _resolve_rel_path(raw_path: str | Path, rel_base: Path) -> Path:
    p = Path(raw_path)
    return p.resolve() if p.is_absolute() else (rel_base / p).resolve()


def _set_if_has(obj: Any, attr: str, value: Any) -> bool:
    if obj is not None and hasattr(obj, attr):
        setattr(obj, attr, value)
        return True
    return False


def _ensure_editable_override(id_block: Any, *, create_anim: bool = False) -> None:
    """Clear Blender 5.3.1 is_system_override=True and ensure animation_data exists before editing/keyframing."""
    if id_block is None:
        return
    ovr = getattr(id_block, "override_library", None)
    if ovr is not None and hasattr(ovr, "is_system_override"):
        ovr.is_system_override = False
    if create_anim and getattr(id_block, "animation_data", None) is None and hasattr(id_block, "animation_data_create"):
        id_block.animation_data_create()


def _ensure_editable_data(obj: Any, *, create_anim: bool = False) -> Any:
    """Ensure a linked datablock (e.g. LIGHT_*/CAMERA) has a local library override before keyframing."""
    data = getattr(obj, "data", None)
    if data is None:
        return None
    if (
        getattr(data, "library", None) is not None
        and getattr(data, "override_library", None) is None
        and hasattr(data, "override_create")
    ):
        data = data.override_create(remap_local_usages=True)
        if getattr(obj, "data", None) is not data and hasattr(obj, "data"):
            try:
                obj.data = data
            except (AttributeError, TypeError):
                pass
    _ensure_editable_override(data, create_anim=create_anim)
    return data


def _keyframe_attr(id_block: Any, data_path: str, frame: int) -> None:
    _ensure_editable_override(id_block, create_anim=True)
    if hasattr(id_block, "keyframe_insert"):
        id_block.keyframe_insert(data_path=data_path, frame=int(frame))


def _apply_object_transform_state(obj: Any, entry: dict[str, Any], frame: int | None = None) -> None:
    """Apply transform/visibility/energy fields from a track key or state delta onto a Blender object."""
    _ensure_editable_override(obj, create_anim=frame is not None)
    if "location" in entry and entry["location"] is not None:
        loc = entry["location"]
        if hasattr(obj, "location"):
            obj.location = tuple(float(v) for v in loc)
            if frame is not None:
                _keyframe_attr(obj, "location", frame)
    elif "pos_m" in entry and entry["pos_m"] is not None:
        if hasattr(obj, "location"):
            obj.location = tuple(float(v) for v in entry["pos_m"])
            if frame is not None:
                _keyframe_attr(obj, "location", frame)

    if "rotation_euler" in entry and entry["rotation_euler"] is not None:
        if hasattr(obj, "rotation_euler"):
            obj.rotation_euler = tuple(float(v) for v in entry["rotation_euler"])
            if frame is not None:
                _keyframe_attr(obj, "rotation_euler", frame)
    if "quat_wxyz" in entry and entry["quat_wxyz"] is not None:
        if hasattr(obj, "rotation_mode"):
            obj.rotation_mode = "QUATERNION"
        if hasattr(obj, "rotation_quaternion"):
            obj.rotation_quaternion = tuple(float(v) for v in entry["quat_wxyz"])
            if frame is not None:
                _keyframe_attr(obj, "rotation_quaternion", frame)
    if "scale" in entry and entry["scale"] is not None:
        if hasattr(obj, "scale"):
            obj.scale = tuple(float(v) for v in entry["scale"])
            if frame is not None:
                _keyframe_attr(obj, "scale", frame)
    if "angle_rad" in entry and entry["angle_rad"] is not None:
        if hasattr(obj, "rotation_euler"):
            axis = str(entry.get("axis", "z")).lower()
            idx = {"x": 0, "y": 1, "z": 2}.get(axis, 2)
            cur = list(getattr(obj, "rotation_euler", (0.0, 0.0, 0.0)))
            while len(cur) < 3:
                cur.append(0.0)
            cur[idx] = float(entry["angle_rad"])
            obj.rotation_euler = tuple(cur)
            if frame is not None:
                _keyframe_attr(obj, "rotation_euler", frame)

    for vis_attr in ("hide_render", "hide_viewport"):
        if vis_attr in entry and entry[vis_attr] is not None:
            _set_if_has(obj, vis_attr, bool(entry[vis_attr]))
            if frame is not None:
                _keyframe_attr(obj, vis_attr, frame)
    if "visible" in entry and entry["visible"] is not None:
        hidden = not bool(entry["visible"])
        _set_if_has(obj, "hide_render", hidden)
        _set_if_has(obj, "hide_viewport", hidden)

    needs_data = any(
        k in entry and entry[k] is not None
        for k in ("lens", "energy", "light_on")
    )
    data = _ensure_editable_data(obj, create_anim=frame is not None) if needs_data else getattr(obj, "data", None)
    if "lens" in entry and entry["lens"] is not None and data is not None:
        _set_if_has(data, "lens", float(entry["lens"]))
        if frame is not None:
            _keyframe_attr(data, "lens", frame)
    if "energy" in entry and entry["energy"] is not None and data is not None:
        _set_if_has(data, "energy", float(entry["energy"]))
        if frame is not None:
            _keyframe_attr(data, "energy", frame)
    if "light_on" in entry and entry["light_on"] is not None:
        _set_if_has(obj, "hide_render", not bool(entry["light_on"]))
        if data is not None and not bool(entry["light_on"]):
            _set_if_has(data, "energy", 0.0)
    if "state_tag" in entry and entry["state_tag"] is not None:
        try:
            obj["studio_state_tag"] = str(entry["state_tag"])
        except TypeError:
            pass
    if "damaged_frac" in entry and entry["damaged_frac"] is not None:
        try:
            obj["studio_damaged_frac"] = float(entry["damaged_frac"])
        except TypeError:
            pass


def _apply_color(scene: Any, color: dict[str, Any]) -> None:
    """The revision's display transform, set by its one owner. ``Standard`` must be asked for by name."""
    from look_engine.color import apply_color_management

    view = color.get("view_transform") or "AgX"
    apply_color_management(scene, view_transform=view, look=color.get("look") or "None",
                           exposure=float(color.get("exposure", 0.0)), allow_standard_2d=view == "Standard")


def _set_eevee(render: Any) -> None:
    """EEVEE is ``BLENDER_EEVEE`` in Blender 5 and ``BLENDER_EEVEE_NEXT`` in 4.2 to 4.5."""
    try:
        render.engine = "BLENDER_EEVEE"
    except TypeError:
        render.engine = "BLENDER_EEVEE_NEXT"


def _apply_render_profile(scene: Any, revision: dict[str, Any]) -> bool:
    """Apply EEVEE/Cycles render profile flags from render_settings and optional style_profile."""
    rs = revision.get("render_settings") or {}
    profile = rs.get("render_profile") or revision.get("render_profile") or {}
    eevee = getattr(scene, "eevee", None)
    render = getattr(scene, "render", None)

    applied = False
    if render is not None:
        if "use_motion_blur" in profile:
            applied |= _set_if_has(render, "use_motion_blur", bool(profile["use_motion_blur"]))
        if "motion_blur_shutter" in profile:
            applied |= _set_if_has(render, "motion_blur_shutter", float(profile["motion_blur_shutter"]))
        if rs.get("engine") in ("BLENDER_EEVEE_NEXT", "BLENDER_EEVEE") and hasattr(render, "engine"):
            _set_eevee(render)
            applied = True
        elif rs.get("engine") == "CYCLES" and hasattr(render, "engine"):
            render.engine = "CYCLES"
            applied = True

    if eevee is not None:
        if "samples" in rs and rs["samples"] is not None:
            applied |= _set_if_has(eevee, "taa_render_samples", int(rs["samples"]))
        if "use_raytracing" in profile:
            applied |= _set_if_has(eevee, "use_raytracing", bool(profile["use_raytracing"]))
        if "use_shadows" in profile:
            applied |= _set_if_has(eevee, "use_shadows", bool(profile["use_shadows"]))
        if "use_volumetric_shadows" in profile:
            applied |= _set_if_has(eevee, "use_volumetric_shadows", bool(profile["use_volumetric_shadows"]))

    cycles = getattr(scene, "cycles", None)
    if cycles is not None and rs.get("engine") == "CYCLES":
        if "samples" in rs and rs["samples"] is not None:
            applied |= _set_if_has(cycles, "samples", int(rs["samples"]))
        if "denoiser" in rs and rs["denoiser"] is not None:
            use_denoise = str(rs["denoiser"]).upper() != "NONE"
            applied |= _set_if_has(cycles, "use_denoising", use_denoise)
    return applied


def _ensure_world(bpy_mod: Any, scene: Any, revision: dict[str, Any]) -> bool:
    """Ensure scene.world exists with a basic Background node so renders never start pitch-black."""
    world = getattr(scene, "world", None)
    if world is None:
        worlds = getattr(bpy_mod.data, "worlds", None)
        if worlds is None or not hasattr(worlds, "new"):
            return False
        world = worlds.new(f"WORLD_{revision.get('shot_id', 'scene')}")
        scene.world = world

    world_cfg = (revision.get("world") or {}).get("lighting") or {}
    bg_color = world_cfg.get("background_color", (0.04, 0.05, 0.07, 1.0))
    bg_strength = float(world_cfg.get("strength", 1.0))
    if hasattr(world, "use_nodes"):
        world.use_nodes = True
    nt = getattr(world, "node_tree", None)
    nodes = getattr(nt, "nodes", None) if nt is not None else None
    bg = nodes.get("Background") if nodes is not None and hasattr(nodes, "get") else None
    if bg is not None and hasattr(bg, "inputs"):
        if "Color" in bg.inputs:
            bg.inputs["Color"].default_value = tuple(float(c) for c in bg_color)
        if "Strength" in bg.inputs:
            bg.inputs["Strength"].default_value = bg_strength
    return True


def _link_published_world(bpy_mod: Any, scene: Any, revision: dict[str, Any], rel_base: Path) -> dict[str, str]:
    """Link exactly the collections this tier selects and return the load receipt."""
    from world_engine.blender_backend import link_shot

    spec = revision["world"]
    master = _resolve_rel_path(spec["blend_path"], rel_base).resolve(strict=True)
    need(sha256_file(master) == spec["sha256"], f"Published world master changed: {spec['asset_id']}")
    link_shot(bpy_mod, master, spec["selections"][revision["tier"]], scene)
    return {"asset_id": spec["asset_id"], "revision": spec["revision"], "blend_sha256": spec["sha256"]}


def _unlink_published_world(bpy_mod: Any, scene: Any) -> None:
    """Drop the previous tier's selection so the next one can be linked in its place."""
    from world_engine.blender_backend import CLAY_MATERIAL, SHOT_COLLECTION

    shot = bpy_mod.data.collections.get(SHOT_COLLECTION)
    if shot is not None:
        for child in list(shot.children):
            shot.children.unlink(child)
        bpy_mod.data.collections.remove(shot)
    for view_layer in scene.view_layers:
        view_layer.material_override = None
    clay = bpy_mod.data.materials.get(CLAY_MATERIAL)
    if clay is not None:
        bpy_mod.data.materials.remove(clay)


def _place_world_camera(scene: Any, cam_obj: Any, view: dict[str, Any]) -> None:
    """Put a track-less shot camera where the world block's camera stands.

    The field of view is fitted so the rendered image never leaves the frustum
    that decided which zones are resident.
    """
    from world_engine.assembly_plan import aim_basis, matrix
    from world_engine.blender_backend import _matrix

    position = view["position_m"]
    cam_obj.matrix_world = _matrix(matrix(position, aim_basis(position, view["target_m"])).tolist())
    half_h = math.tan(math.radians(float(view["fov_h_deg"])) / 2)
    half_v = math.tan(math.radians(float(view["fov_v_deg"])) / 2)
    aspect = scene.render.resolution_x / scene.render.resolution_y
    data = cam_obj.data
    if half_h / half_v >= aspect:
        data.sensor_fit = "VERTICAL"
        data.angle_y = math.radians(float(view["fov_v_deg"]))
    else:
        data.sensor_fit = "HORIZONTAL"
        data.angle_x = math.radians(float(view["fov_h_deg"]))
    data.clip_start = float(view.get("near_m", 0.05))
    data.clip_end = float(view.get("far_m", 5000.0))


def _apply_camera_spec(bpy_mod: Any, cam_obj: Any, cam_spec: dict[str, Any], rel_base: Path) -> bool:
    """Apply static camera fields and optional track_ref keyframes; fail closed on missing track file."""
    _apply_object_transform_state(cam_obj, cam_spec)
    dof_spec = cam_spec.get("dof")
    cam_data = getattr(cam_obj, "data", None)
    if dof_spec and cam_data is not None and hasattr(cam_data, "dof"):
        _set_if_has(cam_data.dof, "use_dof", bool(dof_spec.get("enabled", True)))
        if "focus_distance" in dof_spec:
            _set_if_has(cam_data.dof, "focus_distance", float(dof_spec["focus_distance"]))
        if "aperture_fstop" in dof_spec:
            _set_if_has(cam_data.dof, "aperture_fstop", float(dof_spec["aperture_fstop"]))

    track_ref = cam_spec.get("track_ref")
    if not track_ref:
        return False
    track_path = _resolve_rel_path(track_ref, rel_base)
    need(track_path.is_file(), f"Declared camera track_ref missing: {track_path}")
    track_doc = read_json_strict(track_path)
    frames = track_doc.get("frames") if isinstance(track_doc, dict) else track_doc
    need(isinstance(frames, list), f"Camera track_ref must contain a frames list: {track_path}")
    for key in frames:
        need(isinstance(key, dict) and "frame" in key, f"Invalid camera key in {track_path}")
        _apply_object_transform_state(cam_obj, key, frame=int(key["frame"]))
    return True


def _apply_master_override_deltas(bpy_mod: Any, master_spec: dict[str, Any]) -> list[str]:
    """Apply per-master override_deltas onto scene objects; fail closed on missing targets."""
    deltas = master_spec.get("override_deltas") or {}
    applied: list[str] = []
    for target_name, payload in deltas.items():
        obj = bpy_mod.data.objects.get(target_name)
        need(obj is not None, f"override_deltas target object missing for {master_spec.get('subject_id')}: {target_name!r}")
        need(isinstance(payload, dict), f"override_deltas[{target_name!r}] must be an object")
        _apply_object_transform_state(obj, payload)
        applied.append(target_name)
    return applied


def _apply_state_delta(bpy_mod: Any, delta: dict[str, Any], rel_base: Path) -> list[str]:
    """Carry every channel of a full ``state-delta/v1`` onto the shot's first frame, verified."""
    from physics_engine.state_delta import apply_incoming_deltas

    reshaped = {row["id"] for channel in ("sim_residues", "deformations") for row in delta.get(channel) or ()}
    tags = ("studio_residue_id", "studio_deform_id")

    def prepare(obj: Any) -> None:
        _ensure_editable_override(obj, create_anim=True)
        if obj.type == "LIGHT" or (obj.type == "MESH" and any(obj.get(tag) in reshaped for tag in tags)):
            _ensure_editable_data(obj, create_anim=True)

    scene = bpy_mod.context.scene
    apply_incoming_deltas(scene, None, delta, int(scene.frame_start), artifact_root=rel_base, prepare=prepare)
    keys = [row.get("entity_id", row.get("id")) for channel in
            ("transforms", "joints_and_doors", "prop_states", "lights", "decals", "sim_residues", "deformations")
            for row in delta.get(channel) or ()]
    return [str(key) for key in dict.fromkeys(keys + list(delta.get("spawned") or ())
                                              + list(delta.get("removed") or ()))]


def _apply_revision_tracks_and_overrides(
    bpy_mod: Any,
    revision: dict[str, Any],
    rel_base: Path,
) -> dict[str, Any]:
    """Apply top-level tracks_ref, overrides.actions, and overrides.state_deltas (fail closed if unapplied)."""
    applied_tracks = False
    tracks_ref = revision.get("tracks_ref")
    if tracks_ref:
        tracks_path = _resolve_rel_path(tracks_ref, rel_base)
        need(tracks_path.is_file(), f"Declared tracks_ref missing: {tracks_path}")
        tracks_doc = read_json_strict(tracks_path)
        need(isinstance(tracks_doc, dict), f"tracks_ref must be a JSON object: {tracks_path}")
        objects_map = tracks_doc.get("objects") or {}
        for obj_name, keys in objects_map.items():
            obj = bpy_mod.data.objects.get(obj_name)
            need(obj is not None, f"tracks_ref target object missing: {obj_name!r}")
            need(isinstance(keys, list), f"tracks_ref.objects[{obj_name!r}] must be a list of keyframes")
            for key in keys:
                need(isinstance(key, dict) and "frame" in key, f"Invalid track key for {obj_name!r}")
                _apply_object_transform_state(obj, key, frame=int(key["frame"]))
        applied_tracks = True

    overrides = revision.get("overrides") or {}
    applied_actions: list[str] = []
    for act_spec in overrides.get("actions") or ():
        need(isinstance(act_spec, dict), "overrides.actions entry must be an object")
        target_name = act_spec.get("object")
        action_name = act_spec.get("action")
        obj = bpy_mod.data.objects.get(target_name) if target_name else None
        need(obj is not None, f"overrides.actions target object missing: {target_name!r}")
        action = None
        for act in getattr(bpy_mod.data, "actions", ()):
            if getattr(act, "name", None) == action_name:
                action = act
                break
        need(action is not None, f"overrides.actions action datablock missing: {action_name!r}")
        _ensure_editable_override(obj, create_anim=True)
        need(getattr(obj, "animation_data", None) is not None, f"Cannot attach action to {target_name!r}")
        obj.animation_data.action = action
        applied_actions.append(f"{target_name}:{action_name}")

    applied_deltas: list[str] = []
    for delta in overrides.get("state_deltas") or ():
        need(isinstance(delta, dict), "overrides.state_deltas entry must be an object")
        if delta.get("schema") == "state-delta/v1":
            applied_deltas.extend(_apply_state_delta(bpy_mod, delta, rel_base))
            continue
        entries: list[dict[str, Any]] = []
        if "transforms" in delta or "joints_and_doors" in delta or "prop_states" in delta:
            for item in delta.get("transforms") or ():
                entries.append({**item, "target": item.get("entity_id")})
            for item in delta.get("joints_and_doors") or ():
                entries.append({**item, "target": item.get("id")})
            for item in delta.get("prop_states") or ():
                entries.append({**item, "target": item.get("id")})
        else:
            entries.append({**delta, "target": delta.get("target") or delta.get("entity_id") or delta.get("id")})
        for item in entries:
            target_name = item.get("target")
            need(bool(target_name), f"state_delta entry missing target/entity_id/id: {item!r}")
            obj = bpy_mod.data.objects.get(target_name)
            need(obj is not None, f"state_delta target object missing: {target_name!r}")
            _apply_object_transform_state(obj, item)
            applied_deltas.append(str(target_name))

    return {
        "tracks_ref": applied_tracks,
        "actions": applied_actions,
        "state_deltas": applied_deltas,
    }


def assemble_scene_with_bpy(bpy_mod: Any, job: dict[str, Any], revision: dict[str, Any]) -> dict[str, Any]:
    """Assemble Master-linked shot .blend with exact collection verification and relative // links."""
    from blender_runtime import require_version

    require_version(bpy_mod.app.version)
    t0 = time.monotonic()
    bpy_mod.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy_mod.context.scene

    fps_int, fps_base = rational_fps_to_blender(revision["fps"])
    scene.render.fps = fps_int
    scene.render.fps_base = fps_base
    f0, f1 = revision["frame_range"]
    scene.frame_start = f0
    scene.frame_end = f1 - 1  # half-open [start, end) -> Blender inclusive end

    fmt = revision["format"]
    scene.render.resolution_x = int(fmt["width"])
    scene.render.resolution_y = int(fmt["height"])
    scene.render.resolution_percentage = 100
    _apply_color(scene, revision["color"])

    render_profile_applied = _apply_render_profile(scene, revision)
    rel_base = Path(job["rel_base_dir"]).resolve()
    published = "selections" in (revision.get("world") or {})
    worlds_loaded: list[dict[str, str]] = []
    if published:
        scene.world = None                       # the published sky, not an empty-file default
        worlds_loaded.append(_link_published_world(bpy_mod, scene, revision, rel_base))
        world_set = scene.world is not None or _ensure_world(bpy_mod, scene, revision)
    else:
        world_set = _ensure_world(bpy_mod, scene, revision)

    linked_masters: list[str] = []
    warnings: list[str] = []
    override_rebind_errors: list[str] = []
    applied_master_deltas: list[str] = []

    def _link_collection(blend_path: Path, collection_name: str, *, expected_sha: str | None = None) -> str:
        resolved = blend_path.resolve(strict=True)
        if expected_sha:
            need(sha256_file(resolved) == expected_sha, f"Master blend SHA-256 mismatch: {resolved}")
        with bpy_mod.data.libraries.load(str(resolved), link=True, relative=True) as (data_from, data_to):
            need(
                collection_name in data_from.collections,
                f"Missing required collection {collection_name!r} in {resolved}",
            )
            data_to.collections = [collection_name]
        coll = (
            next(
                (
                    c
                    for c in getattr(bpy_mod.data, "collections", ())
                    if c.name == collection_name and getattr(c, "library", None) is not None
                ),
                None,
            )
            or bpy_mod.data.collections.get(collection_name)
        )
        need(coll is not None, f"Failed to link collection {collection_name!r} from {resolved}")
        inst = bpy_mod.data.objects.new(f"LINK_{collection_name}", None)
        inst.instance_type = "COLLECTION"
        inst.instance_collection = coll
        scene.collection.objects.link(inst)
        created_override = False
        if hasattr(coll, "override_hierarchy_create"):
            try:
                coll.override_hierarchy_create(scene, bpy_mod.context.view_layer, reference=inst)
            except TypeError:
                coll.override_hierarchy_create(scene, bpy_mod.context.view_layer)
            created_override = True
        elif hasattr(inst, "override_hierarchy_create"):
            inst.override_hierarchy_create(scene, bpy_mod.context.view_layer)
            created_override = True
        # Blender 5.3.1 override_hierarchy_create() may return None even on success;
        # always remove the temporary LINK_* instancer so masters are never duplicated at rest pose.
        if created_override and hasattr(bpy_mod.data.objects, "remove"):
            if inst.name in bpy_mod.data.objects:
                bpy_mod.data.objects.remove(inst, do_unlink=True)
            for obj in getattr(bpy_mod.data, "objects", ()):
                _ensure_editable_override(obj)
        return compute_relative_blend_path(resolved, rel_base)

    for m in revision.get("masters", ()):
        src = _resolve_rel_path(m["blend_path"], rel_base)
        rel_path = _link_collection(src, m["collection"], expected_sha=m.get("sha256"))
        linked_masters.append(rel_path)
        applied_master_deltas.extend(_apply_master_override_deltas(bpy_mod, m))

    world_spec = revision.get("world")
    if world_spec and not published:
        wsrc = _resolve_rel_path(world_spec["blend_path"], rel_base)
        _link_collection(wsrc, world_spec["collection"], expected_sha=world_spec.get("sha256"))

    # Bind production cameras and apply camera track_ref/DoF
    applied_camera_tracks: list[str] = []
    for idx, cam_spec in enumerate(revision.get("cameras", ())):
        cid = cam_spec["id"]
        cam_obj = bpy_mod.data.objects.get(cid)
        if cam_obj is None:
            cam_data = bpy_mod.data.cameras.new(cid)
            cam_obj = bpy_mod.data.objects.new(cid, cam_data)
            scene.collection.objects.link(cam_obj)
        if _apply_camera_spec(bpy_mod, cam_obj, cam_spec, rel_base):
            applied_camera_tracks.append(cid)
        elif published and "location" not in cam_spec:
            view = revision["world"].get("view")
            need(view is not None, f"Camera {cid} has no place in the published world: "
                                   "give shot.world.camera one camera, or the shot camera a track_ref")
            _place_world_camera(scene, cam_obj, view)
        if cam_spec.get("active", idx == 0):
            scene.camera = cam_obj

    applied_rev = _apply_revision_tracks_and_overrides(bpy_mod, revision, rel_base)

    layer = getattr(getattr(bpy_mod, "context", None), "view_layer", None)
    if layer is not None and hasattr(layer, "update"):
        layer.update()                       # matrix_world is stale until the dependency graph runs
    anim_snap = _collect_anim_snapshot(bpy_mod)
    out_blend = Path(job["out_blend_path"]).resolve()
    out_sha = _save_blend_atomic(bpy_mod, out_blend)

    return {
        "schema": SCENE_BUILD_RECEIPT_SCHEMA,
        "blender_version": bpy_mod.app.version_string,
        "out_blend_sha256": out_sha,
        "linked_masters": linked_masters,
        "worlds_loaded": worlds_loaded,
        "unresolved_datapaths": anim_snap["unresolved_datapaths"],
        "override_rebind_errors": override_rebind_errors,
        "frame_range": [f0, f1],
        "camera_matrix": _matrix_snapshot(getattr(scene, "camera", None)),
        "nla_strips": anim_snap["nla_strips"],
        "applied": {
            "render_profile": render_profile_applied,
            "world_set": world_set,
            "master_override_deltas": applied_master_deltas,
            "camera_tracks": applied_camera_tracks,
            "tracks_ref": applied_rev["tracks_ref"],
            "actions": applied_rev["actions"],
            "state_deltas": applied_rev["state_deltas"],
        },
        "warnings": warnings,
        "elapsed_s": round(time.monotonic() - t0, 4),
    }


def swap_tier_with_bpy(bpy_mod: Any, job: dict[str, Any], revision: dict[str, Any]) -> dict[str, Any]:
    """Swap linked library paths to target tier and abort without overwriting on any mismatch."""
    from blender_runtime import require_version

    require_version(bpy_mod.app.version)
    t0 = time.monotonic()
    out_blend = Path(job["out_blend_path"]).resolve()
    need(out_blend.is_file(), f"Cannot swap tier; existing blend missing: {out_blend}")
    bpy_mod.ops.wm.open_mainfile(filepath=str(out_blend), load_ui=False, use_scripts=False)
    scene = bpy_mod.context.scene
    pre_frames = (int(scene.frame_start), int(scene.frame_end))
    pre_cam = getattr(scene, "camera", None)
    pre_cam_name = pre_cam.name if pre_cam else None
    pre_cam_mat = _matrix_snapshot(pre_cam)
    pre_anim = _collect_anim_snapshot(bpy_mod)

    rel_base = Path(job["rel_base_dir"]).resolve()
    targets_by_coll: dict[str, tuple[Path, str | None]] = {}
    for m in revision.get("masters", ()):
        p = Path(m["blend_path"])
        if not p.is_absolute():
            p = (rel_base / p).resolve()
        targets_by_coll[m["collection"]] = (p.resolve(strict=True), m.get("sha256"))
    world_spec = revision.get("world")
    published = "selections" in (world_spec or {})
    worlds_loaded: list[dict[str, str]] = []
    if published:
        _unlink_published_world(bpy_mod, scene)
        worlds_loaded.append(_link_published_world(bpy_mod, scene, revision, rel_base))
    elif world_spec:
        wp = Path(world_spec["blend_path"])
        if not wp.is_absolute():
            wp = (rel_base / wp).resolve()
        targets_by_coll[world_spec["collection"]] = (wp.resolve(strict=True), world_spec.get("sha256"))

    linked_masters: list[str] = []
    rebind_errors: list[str] = []
    for lib in list(getattr(bpy_mod.data, "libraries", ())):
        matched_coll = next(
            (c for c in getattr(bpy_mod.data, "collections", ()) if getattr(c, "library", None) is lib and c.name in targets_by_coll),
            None,
        )
        if matched_coll is None:
            continue
        coll_name = matched_coll.name
        target_file, expected_sha = targets_by_coll[coll_name]
        if expected_sha and sha256_file(target_file) != expected_sha:
            rebind_errors.append(f"Target tier blend SHA-256 mismatch for {coll_name}: {target_file}")
            continue
        lib.filepath = compute_relative_blend_path(target_file, rel_base)
        lib.reload()
        relinked = next(
            (c for c in getattr(bpy_mod.data, "collections", ()) if getattr(c, "library", None) is lib and c.name == coll_name),
            None,
        )
        lib_avail = getattr(lib, "_available", None)
        if relinked is None or getattr(relinked, "is_missing", False) or (lib_avail is not None and coll_name not in lib_avail):
            rebind_errors.append(f"Collection missing after reload: {coll_name}")
        else:
            linked_masters.append(lib.filepath)

    expected_masters = len(revision.get("masters", ()))
    if len(linked_masters) < expected_masters:
        rebind_errors.append(
            f"Tier swap relinked {len(linked_masters)} collection(s), expected at least {expected_masters} master(s)"
        )

    missing_objs = [o.name for o in getattr(bpy_mod.data, "objects", ()) if getattr(o, "is_missing", False)]
    if missing_objs:
        rebind_errors.append(f"Missing objects after tier swap: {missing_objs}")

    post_frames = (int(scene.frame_start), int(scene.frame_end))
    post_cam = getattr(scene, "camera", None)
    post_cam_name = post_cam.name if post_cam else None
    post_cam_mat = _matrix_snapshot(post_cam)
    post_anim = _collect_anim_snapshot(bpy_mod)

    orphans = [
        o.name for o in getattr(bpy_mod.data, "objects", ()) if getattr(o, "users", 1) == 0
    ]
    if pre_frames != post_frames:
        rebind_errors.append(f"Frame range changed across tier swap: {pre_frames} -> {post_frames}")
    if pre_cam_name != post_cam_name or pre_cam_mat != post_cam_mat:
        rebind_errors.append("Active camera binding or matrix changed across tier swap")
    if pre_anim["nla_strips"] != post_anim["nla_strips"]:
        rebind_errors.append("NLA strip endpoints changed across tier swap")
    if orphans:
        rebind_errors.append(f"Orphaned datablocks after tier swap: {orphans}")

    unresolved = post_anim["unresolved_datapaths"]
    if unresolved or rebind_errors:
        raise ValueError(
            f"Tier swap aborted without overwriting {out_blend}: "
            f"unresolved_datapaths={unresolved}, override_rebind_errors={rebind_errors}"
        )

    out_sha = _save_blend_atomic(bpy_mod, out_blend)
    return {
        "schema": SCENE_BUILD_RECEIPT_SCHEMA,
        "blender_version": bpy_mod.app.version_string,
        "out_blend_sha256": out_sha,
        "linked_masters": linked_masters,
        "worlds_loaded": worlds_loaded,
        "unresolved_datapaths": unresolved,
        "override_rebind_errors": rebind_errors,
        "frame_range": [post_frames[0], post_frames[1] + 1],
        "camera_matrix": post_cam_mat,
        "nla_strips": post_anim["nla_strips"],
        "warnings": [],
        "elapsed_s": round(time.monotonic() - t0, 4),
    }


def main(argv: list[str] | None = None) -> int:
    raw = sys.argv if argv is None else argv
    if "--" not in raw:
        raise SystemExit("Usage: studio_scene_worker.py -- <job.json> <receipt.json>")
    job_path, receipt_path = raw[raw.index("--") + 1 : raw.index("--") + 3]
    job = read_json_strict(job_path)
    need(job.get("schema") == "scene-build-job/v1", f"Unsupported build job schema: {job.get('schema')!r}")
    revision = read_json_strict(job["scene_revision_path"])
    import bpy

    if job.get("mode") == "swap_tier":
        receipt = swap_tier_with_bpy(bpy, job, revision)
    else:
        receipt = assemble_scene_with_bpy(bpy, job, revision)
    write_json_atomic(receipt_path, receipt, sort_keys=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
