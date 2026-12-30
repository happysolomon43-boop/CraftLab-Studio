"""Headless Blender Cycles / EEVEE Next shot render worker with atomic PNG/EXR writes and per-frame resume.

Invoked strictly via blender_runtime.run_managed():
    blender --background --factory-startup --disable-autoexec --python-exit-code 1 \
        --python blender/studio_scene_render_worker.py -- <job.json> <receipt.json>
"""

from __future__ import annotations

import hashlib
import os
import resource
import shutil
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from studio_core.io import EGLUnavailableError, read_json_strict, sha256_file, write_json_atomic
from look_engine.color import apply_color_management
from studio_core.types import need
from studio_core.shot_style import check_block, held_frame
from look_engine.shot_style import apply_to_scene

SCENE_RENDER_RECEIPT_SCHEMA = "scene-render-receipt/v1"
DIAG_CAMERA_PREFIX = "CAM_DIAG_"


def frame_seed(shot_seed: int, global_frame: int) -> int:
    """Deterministic per-frame seed matching sequence_runner: uint31 from SHA-256(shot_seed:global_frame)."""
    digest = hashlib.sha256(f"{int(shot_seed)}:{int(global_frame)}".encode("utf-8")).digest()
    return int.from_bytes(digest[:4], "big") & 0x7FFFFFFF


def _atomic_frame_path(out_dir: Path, pattern: str, frame: int) -> tuple[Path, Path]:
    final = out_dir / (pattern % frame)
    tmp = final.with_name(final.stem + ".tmp" + final.suffix)
    return tmp, final


def _fsync_and_replace(tmp_path: Path, final_path: Path) -> None:
    with open(tmp_path, "rb") as fh:
        os.fsync(fh.fileno())
    os.replace(tmp_path, final_path)


def query_engine_enums(bpy_mod: Any) -> list[str]:
    """Engine identifiers read directly from the running binary's RNA (never a hard-coded list)."""
    prop = bpy_mod.types.RenderSettings.bl_rna.properties["engine"]
    return [item.identifier for item in prop.enum_items]


def _set_eevee_engine(bpy_mod: Any, scene: Any) -> str:
    """Select the EEVEE enum this binary actually offers and return ``scene.render.engine`` read back."""
    available = query_engine_enums(bpy_mod)
    candidates = [e for e in available if e.startswith("BLENDER_EEVEE")]
    ver = tuple(getattr(bpy_mod.app, "version", (5, 0, 0)))
    pref = ("BLENDER_EEVEE", "BLENDER_EEVEE_NEXT") if ver >= (5, 0, 0) else ("BLENDER_EEVEE_NEXT", "BLENDER_EEVEE")
    ordered = [e for e in pref if e in candidates] + [e for e in candidates if e not in pref]
    last_exc: Exception | None = None
    for cand in ordered:
        try:
            scene.render.engine = cand
            return str(scene.render.engine)
        except (TypeError, ValueError) as exc:
            last_exc = exc
    raise RuntimeError(f"No compatible EEVEE render engine enum found (available={available}): {last_exc}")


def _apply_resource_settings(scene: Any, job: dict[str, Any], engine: str) -> None:
    """OOM-ladder rungs and chunk bit depth. Applied after the defaults so they win."""
    if job.get("color_depth"):
        scene.render.image_settings.color_mode = "RGB"
        scene.render.image_settings.color_depth = str(job["color_depth"])
    if "persistent_data" in job:
        scene.render.use_persistent_data = bool(job["persistent_data"])
    if engine != "CYCLES":
        return
    if job.get("tile_size"):
        scene.cycles.use_auto_tile = True
        scene.cycles.tile_size = int(job["tile_size"])
    if job.get("texture_limit"):
        scene.render.use_simplify = True
        scene.cycles.texture_limit_render = str(job["texture_limit"])


def _require_baked_sims(scene: Any) -> None:
    """A live solver depends on evaluation history, so a resumed chunk would not match its neighbours."""
    here = str(Path(__file__).resolve().parent)
    if here not in sys.path:
        sys.path.append(here)
    from studio_sim_bake_worker import find_sims

    live = [s["node"] for s in find_sims(scene) if not s["baked"]]
    need(not live, f"ERR_UNBAKED_SIM: live solvers at render time: {live}")


_ROLE_TOKENS: dict[str, tuple[str, ...]] = {
    "rim": ("rim", "backlight", "kicker"),
    "fill": ("fill", "bounce", "ambient"),
    "dust": ("dust", "haze", "fog"),
    "flash": ("flash", "muzzle", "spark", "burst"),
}


def _matches_role(block: Any, role: str) -> bool:
    """Prefer explicit ``studio_role`` custom property; fall back to case-insensitive name tokens."""
    custom = block.get("studio_role") if hasattr(block, "get") else None
    if isinstance(custom, str) and custom:
        return custom.strip().lower() == role
    name = str(getattr(block, "name", "")).lower()
    return any(tok in name for tok in _ROLE_TOKENS.get(role, (role,)))


def _ensure_bloom_node(scene: Any) -> Any | None:
    """Return the existing Glare/FOG_GLOW node (or create one named ``studio_bloom``)."""
    tree = getattr(scene, "node_tree", None)
    if tree is None:
        try:
            scene.use_nodes = True
            tree = getattr(scene, "node_tree", None)
        except Exception:
            return None
    if tree is None or not hasattr(tree, "nodes"):
        return None
    existing = next((n for n in tree.nodes if getattr(n, "type", "") == "GLARE"
                     or getattr(n, "name", "") == "studio_bloom"), None)
    if existing is not None:
        return existing
    if not hasattr(tree.nodes, "new"):
        return None
    glare = tree.nodes.new("CompositorNodeGlare")
    glare.name = "studio_bloom"
    if hasattr(glare, "glare_type"):
        glare.glare_type = "FOG_GLOW"
    if hasattr(glare, "threshold"):
        glare.threshold = 1.0
    if hasattr(glare, "mix"):
        glare.mix = -0.6
    rl = next((n for n in tree.nodes if getattr(n, "type", "") == "R_LAYERS"), None)
    comp = next((n for n in tree.nodes if getattr(n, "type", "") == "COMPOSITE"), None)
    if rl is not None and comp is not None and hasattr(tree, "links"):
        tree.links.new(rl.outputs[0], glare.inputs[0])
        tree.links.new(glare.outputs[0], comp.inputs[0])
    return glare


def _scale_linework_width(scene: Any, mult: float) -> int:
    count = 0
    for obj in getattr(scene, "objects", ()):
        for mod in getattr(obj, "modifiers", ()):
            mtype = getattr(mod, "type", "")
            mname = str(getattr(mod, "name", "")).lower()
            if mtype == "SOLIDIFY" and ("hull" in mname or obj.get("studio_role") == "hull"):
                mod.thickness = float(mod.thickness) * mult
                count += 1
            elif mtype == "LINEART" and hasattr(mod, "thickness"):
                mod.thickness = max(1, int(round(float(mod.thickness) * mult)))
                count += 1
    render = getattr(scene, "render", None)
    if render is not None and getattr(render, "use_freestyle", False) and hasattr(render, "line_thickness"):
        render.line_thickness = max(0.1, float(render.line_thickness) * mult)
        count += 1
    return count


def _scale_linework_crease(scene: Any, mult: float) -> int:
    import math as _math

    count = 0
    for obj in getattr(scene, "objects", ()):
        for mod in getattr(obj, "modifiers", ()):
            if getattr(mod, "type", "") == "LINEART" and hasattr(mod, "crease_threshold"):
                mod.crease_threshold = max(0.0, min(_math.pi, float(mod.crease_threshold) * mult))
                count += 1
    for vl in getattr(getattr(scene, "view_layers", ()), "__iter__", lambda: ())():
        fs = getattr(vl, "freestyle_settings", None)
        if fs is not None and hasattr(fs, "crease_angle"):
            fs.crease_angle = max(0.0, min(_math.pi, float(fs.crease_angle) * mult))
            count += 1
    return count


def _set_ramp_bands(ramp: Any, bands: int) -> None:
    """Re-space ColorRamp stops into ``bands`` discrete tonal steps while preserving endpoint colours."""
    elems = list(getattr(ramp, "elements", ()))
    if len(elems) < 2 or not hasattr(ramp.elements, "new"):
        return
    c0 = tuple(elems[0].color)
    c1 = tuple(elems[-1].color)
    while len(ramp.elements) > 2:
        ramp.elements.remove(ramp.elements[-1])
    ramp.elements[0].position = 0.0
    ramp.elements[0].color = c0
    ramp.elements[1].position = (bands - 1) / float(bands)
    ramp.elements[1].color = c1
    for idx in range(1, bands - 1):
        t = idx / float(bands - 1)
        el = ramp.elements.new(idx / float(bands))
        el.color = tuple(c0[c] + (c1[c] - c0[c]) * t for c in range(min(len(c0), len(c1))))


def _adjust_terminator_softness(bpy_mod: Any, scene: Any, *, mult: float | None = None,
                                target: float | None = None) -> int:
    """Adjust cel ColorRamp interpolation/spread and light shadow softness."""
    count = 0
    for mat in getattr(getattr(bpy_mod, "data", None), "materials", ()):
        tree = getattr(mat, "node_tree", None)
        if tree is None:
            continue
        for node in getattr(tree, "nodes", ()):
            if getattr(node, "type", "") == "VALTORGB" and hasattr(node, "color_ramp"):
                ramp = node.color_ramp
                if target is not None:
                    ramp.interpolation = "CONSTANT" if target < 0.15 else ("LINEAR" if target < 0.6 else "EASE")
                    count += 1
                elif mult is not None:
                    if mult > 1.05 and ramp.interpolation == "CONSTANT":
                        ramp.interpolation = "LINEAR"
                    elif mult < 0.95 and ramp.interpolation in ("LINEAR", "EASE"):
                        ramp.interpolation = "CONSTANT"
                    count += 1
    for obj in getattr(scene, "objects", ()):
        data = getattr(obj, "data", None)
        if getattr(obj, "type", "") == "LIGHT" and data is not None and hasattr(data, "shadow_soft_size"):
            if target is not None:
                data.shadow_soft_size = max(0.001, float(target) * 0.5)
                count += 1
            elif mult is not None:
                data.shadow_soft_size = max(0.001, float(data.shadow_soft_size) * mult)
                count += 1
    return count


def _scale_camera_ease(camera: Any, mult: float) -> int:
    anim = getattr(camera, "animation_data", None)
    action = getattr(anim, "action", None) if anim is not None else None
    if action is None:
        return 0
    fcurves = list(getattr(action, "fcurves", ()))
    for layer in getattr(action, "layers", ()):
        for strip in getattr(layer, "strips", ()):
            slot = getattr(anim, "action_slot", None)
            bag = strip.channelbag(slot) if (slot is not None and hasattr(strip, "channelbag")) else None
            if bag is not None:
                fcurves.extend(getattr(bag, "fcurves", ()))
    count = 0
    for fc in fcurves:
        for kp in getattr(fc, "keyframe_points", ()):
            cx, cy = float(kp.co[0]), float(kp.co[1])
            hl, hr = kp.handle_left, kp.handle_right
            kp.handle_left = (cx + (float(hl[0]) - cx) * mult, cy + (float(hl[1]) - cy) * mult)
            kp.handle_right = (cx + (float(hr[0]) - cx) * mult, cy + (float(hr[1]) - cy) * mult)
            count += 1
    return count


def apply_finish_to_scene(bpy_mod: Any, scene: Any, finish: dict[str, Any] | None) -> dict[str, Any]:
    """Apply pinned ``studio-release/v1`` visual/camera/linework/vfx multipliers in-memory only."""
    if not finish:
        return {"applied": {}, "counts": {}}
    applied: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key, raw in sorted(finish.items()):
        mult = float(raw)
        if mult == 1.0:
            continue
        cnt = 0
        if key == "lighting.rim_gain":
            for obj in getattr(scene, "objects", ()):
                if getattr(obj, "type", "") == "LIGHT" and _matches_role(obj, "rim"):
                    obj.data.energy = max(0.0, float(obj.data.energy) * mult)
                    cnt += 1
        elif key == "lighting.fill_ratio_mult":
            for obj in getattr(scene, "objects", ()):
                if getattr(obj, "type", "") == "LIGHT" and _matches_role(obj, "fill"):
                    obj.data.energy = max(0.0, float(obj.data.energy) * mult)
                    cnt += 1
        elif key == "look_comp.bloom_thresh":
            node = _ensure_bloom_node(scene)
            if node is not None and hasattr(node, "threshold"):
                node.threshold = max(0.0, float(node.threshold) * mult)
                cnt = 1
        elif key == "look_comp.terminator_softness":
            cnt = _adjust_terminator_softness(bpy_mod, scene, mult=mult)
        elif key == "linework.width_mult":
            cnt = _scale_linework_width(scene, mult)
        elif key == "linework.crease_deg":
            cnt = _scale_linework_crease(scene, mult)
        elif key == "camera.headroom_bias":
            cam = getattr(scene, "camera", None)
            if cam is not None and getattr(cam, "data", None) is not None and hasattr(cam.data, "shift_y"):
                cam.data.shift_y = max(-0.5, min(0.5, float(cam.data.shift_y) + (mult - 1.0) * 0.15))
                cnt = 1
        elif key == "camera.ease_curve":
            cam = getattr(scene, "camera", None)
            if cam is not None:
                cnt = _scale_camera_ease(cam, mult)
        elif key == "vfx.dust_density_mult":
            for mat in getattr(getattr(bpy_mod, "data", None), "materials", ()):
                if not _matches_role(mat, "dust"):
                    continue
                tree = getattr(mat, "node_tree", None)
                if tree is None:
                    continue
                for node in getattr(tree, "nodes", ()):
                    if getattr(node, "type", "") in ("VOLUME_PRINCIPLED", "VOLUME_SCATTER"):
                        sock = node.inputs.get("Density")
                        if sock is not None:
                            sock.default_value = max(0.0, float(sock.default_value) * mult)
                            cnt += 1
        elif key == "vfx.flash_gain":
            for obj in getattr(scene, "objects", ()):
                if getattr(obj, "type", "") == "LIGHT" and _matches_role(obj, "flash"):
                    obj.data.energy = max(0.0, float(obj.data.energy) * mult)
                    cnt += 1
            for mat in getattr(getattr(bpy_mod, "data", None), "materials", ()):
                if not _matches_role(mat, "flash"):
                    continue
                tree = getattr(mat, "node_tree", None)
                if tree is None:
                    continue
                for node in getattr(tree, "nodes", ()):
                    if getattr(node, "type", "") in ("EMISSION", "BSDF_PRINCIPLED"):
                        name = "Strength" if node.type == "EMISSION" else "Emission Strength"
                        sock = node.inputs.get(name)
                        if sock is not None:
                            sock.default_value = max(0.0, float(sock.default_value) * mult)
                            cnt += 1
        else:
            continue
        applied[key] = mult
        counts[key] = cnt
    return {"applied": applied, "counts": counts}


def apply_channel_a_to_scene(bpy_mod: Any, scene: Any, pins: dict[str, Any] | None) -> dict[str, Any]:
    """Apply confirmed Channel A style pins (bands, line width, terminator softness, bloom) in-memory."""
    if not pins:
        return {"applied": {}, "counts": {}}
    applied: dict[str, Any] = {}
    counts: dict[str, int] = {}
    if "style.shade_bands" in pins:
        bands = max(2, min(8, int(pins["style.shade_bands"])))
        cnt = 0
        for mat in getattr(getattr(bpy_mod, "data", None), "materials", ()):
            tree = getattr(mat, "node_tree", None)
            if tree is None:
                continue
            for node in getattr(tree, "nodes", ()):
                if getattr(node, "type", "") == "VALTORGB" and hasattr(node, "color_ramp"):
                    _set_ramp_bands(node.color_ramp, bands)
                    cnt += 1
        applied["style.shade_bands"] = bands
        counts["style.shade_bands"] = cnt
    if "style.line_px_at_1080" in pins:
        width_px = max(0.0, min(8.0, float(pins["style.line_px_at_1080"])))
        res_y = float(getattr(getattr(scene, "render", None), "resolution_y", 1080) or 1080)
        scaled = width_px * (res_y / 1080.0)
        cnt = 0
        for obj in getattr(scene, "objects", ()):
            for mod in getattr(obj, "modifiers", ()):
                mtype = getattr(mod, "type", "")
                mname = str(getattr(mod, "name", "")).lower()
                if mtype == "SOLIDIFY" and ("hull" in mname or obj.get("studio_role") == "hull"):
                    mod.thickness = max(0.0, scaled * 0.002)
                    cnt += 1
                elif mtype == "LINEART" and hasattr(mod, "thickness"):
                    mod.thickness = max(1, int(round(scaled))) if scaled > 0 else 0
                    cnt += 1
        render = getattr(scene, "render", None)
        if render is not None and getattr(render, "use_freestyle", False) and hasattr(render, "line_thickness"):
            render.line_thickness = scaled
            cnt += 1
        applied["style.line_px_at_1080"] = width_px
        counts["style.line_px_at_1080"] = cnt
    if "style.terminator_softness" in pins:
        soft = max(0.0, min(1.0, float(pins["style.terminator_softness"])))
        applied["style.terminator_softness"] = soft
        counts["style.terminator_softness"] = _adjust_terminator_softness(bpy_mod, scene, target=soft)
    if "style.bloom" in pins:
        bloom = max(0.0, min(1.0, float(pins["style.bloom"])))
        node = _ensure_bloom_node(scene)
        cnt = 0
        if node is not None:
            if hasattr(node, "mix"):
                node.mix = round(-1.0 + bloom, 4)
            if hasattr(node, "threshold"):
                node.threshold = round(max(0.2, 2.0 - bloom * 1.4), 4)
            cnt = 1
        applied["style.bloom"] = bloom
        counts["style.bloom"] = cnt
    return {"applied": applied, "counts": counts}


# Data blocks whose animation can change pixels. Embedded node trees are visited with their owners.
_ANIMATABLE = ("objects", "meshes", "curves", "metaballs", "lattices", "armatures", "shape_keys", "cameras",
               "lights", "materials", "worlds", "textures", "node_groups", "scenes")
_TIME_MODIFIERS = ("FLUID", "OCEAN", "DYNAMIC_PAINT", "MESH_SEQUENCE_CACHE", "PARTICLE_SYSTEM")
_TIME_NODES = ("SceneTime", "Simulation")


class _Unprovable(Exception):
    """Something can change the picture that the signature cannot measure."""


def unprovable_reason(bpy_mod: Any) -> str | None:
    """Why stillness cannot be proven for this scene (time-driven inputs with no readable value), or None."""
    if any(image.source in ("SEQUENCE", "MOVIE") for image in bpy_mod.data.images):
        return "movie or image-sequence texture"
    for tree in bpy_mod.data.node_groups:
        if any(token in node.bl_idname for node in tree.nodes for token in _TIME_NODES):
            return f"time-driven node in {tree.name}"
    scene = bpy_mod.context.scene
    editor = getattr(scene, "sequence_editor", None)
    if scene.render.use_sequencer and editor is not None and len(getattr(editor, "strips", ())):
        return "sequencer strips"
    for obj in scene.objects:
        if obj.type == "VOLUME" or len(getattr(obj, "particle_systems", ())):
            return f"volume or particles on {obj.name}"
        if any(m.type in _TIME_MODIFIERS for m in obj.modifiers):
            return f"time-driven modifier on {obj.name}"
    return None


def _plain(value: Any) -> Any:
    """A process-stable form of an RNA value; raises for anything that has none."""
    if isinstance(value, (bool, int, str)) or value is None:
        return value
    if isinstance(value, float):
        return round(value, 7)
    if isinstance(value, (set, frozenset)):
        return tuple(sorted(value))
    name = getattr(value, "name", None)
    if isinstance(name, str):
        return name
    try:
        return tuple(_plain(item) for item in value)
    except TypeError:
        raise _Unprovable(f"unreadable animated value {type(value).__name__}") from None


def _animated_paths(anim: Any) -> list[tuple[str, int]]:
    """Every (data_path, array_index) that an action, NLA strip or driver writes on one data block."""
    used = [(anim.action, anim.action_slot)] if anim.action is not None else []
    used += [(s.action, s.action_slot) for track in anim.nla_tracks for s in track.strips if s.action is not None]
    curves = list(anim.drivers)
    for action, slot in used:
        for layer in action.layers:
            for strip in layer.strips:
                bag = strip.channelbag(slot) if slot is not None else None
                curves += list(bag.fcurves) if bag is not None else []
    return sorted({(c.data_path, c.array_index) for c in curves})


def _animated_values(bpy_mod: Any, depsgraph: Any) -> list[tuple[str, str, str, Any]]:
    """The evaluated value of everything animated, so constant keys stay still and changing ones do not."""
    out = []
    for kind in _ANIMATABLE:
        for block in getattr(bpy_mod.data, kind, ()):
            for owner in (block, getattr(block, "node_tree", None)):
                anim = getattr(owner, "animation_data", None)
                if anim is None:
                    continue
                evaluated = owner.evaluated_get(depsgraph)
                for path, index in _animated_paths(anim):
                    try:
                        value = evaluated.path_resolve(path)
                    except ValueError:
                        raise _Unprovable(f"animated path {path!r} on {block.name} does not resolve") from None
                    out.append((kind, block.name, path, _plain(value)))
    return out


def frame_signature(bpy_mod: Any, scene: Any) -> str | None:
    """Digest of the evaluated picture inputs at the current frame; None when they cannot all be read."""
    from array import array

    digest = hashlib.sha256()

    def put(*values: Any) -> None:
        digest.update(repr(_plain(values)).encode("utf-8"))

    depsgraph = bpy_mod.context.evaluated_depsgraph_get()
    try:
        put(scene.camera.name, scene.camera.matrix_world)
        # hide_render and unrendered helpers (focus targets) are invisible to the viewport instance list
        for obj in scene.objects:
            put(obj.name, obj.hide_render, obj.matrix_world)
        for instance in depsgraph.object_instances:
            obj = instance.object
            put(obj.name, instance.matrix_world)
            if obj.type == "MESH":
                vertices = obj.data.vertices
                coords = array("f", [0.0]) * (3 * len(vertices))
                vertices.foreach_get("co", coords)
                digest.update(coords.tobytes())
        put(*_animated_values(bpy_mod, depsgraph))
    except _Unprovable:
        return None
    return digest.hexdigest()


def static_spans(spans: list[tuple[int, int]], frames: tuple[int, int], signature: Any,
                 motion_blur: bool = False) -> list[tuple[int, int]]:
    """Runs inside the frozen spans, clipped to this job, whose measured signature does not change.

    With motion blur a frame also samples its neighbours, so each run loses its first and last frame.
    """
    out: list[tuple[int, int]] = []
    edge = 1 if motion_blur else 0

    def close(low: int, high: int) -> None:
        if (high - edge) - (low + edge) >= 2:
            out.append((low + edge, high - edge))

    for low, high in spans:
        low, high = max(low, frames[0]), min(high, frames[1])
        if high - low < 2:
            continue
        start, previous = low, signature(low)
        for frame in range(low + 1, high):
            current = signature(frame)
            if current is None or current != previous:
                close(start, frame)
                start, previous = frame, current
        close(start, high)
    return out


def _update_resume_file(resume_path: Path, frame: int, final_path: Path, frame_sha: str, size_bytes: int) -> None:
    doc = read_json_strict(resume_path) if resume_path.is_file() else {"schema": "bundle-resume/v1", "frames": {}}
    frames_map = dict(doc.get("frames") or {})
    frames_map[str(frame)] = {
        "state": "done",
        "file": final_path.name,
        "sha256": frame_sha,
        "bytes": size_bytes,
    }
    doc["frames"] = frames_map
    write_json_atomic(resume_path, doc, sort_keys=True)


def render_job_with_bpy(bpy_mod: Any, job: dict[str, Any]) -> dict[str, Any]:
    """Open pinned .blend, enforce engine/device/OCIO color, render frames atomically, emit receipt."""
    from blender_runtime import CYCLES_DEVICE_ORDER, require_version

    require_version(bpy_mod.app.version)
    t0 = time.monotonic()
    warnings: list[str] = []
    blend_path = Path(job["blend_path"]).resolve(strict=True)
    need(sha256_file(blend_path) == job["blend_sha256"], f"Scene .blend digest mismatch: {blend_path}")

    bpy_mod.ops.wm.open_mainfile(filepath=str(blend_path), load_ui=False, use_scripts=False)
    scene = bpy_mod.context.scene

    requested_engine = str(job.get("engine", "BLENDER_EEVEE_NEXT")).upper()
    if requested_engine in ("EEVEE", "EEVEE_NEXT", "BLENDER_EEVEE_NEXT"):
        actual_engine = _set_eevee_engine(bpy_mod, scene)  # read back from scene.render.engine
        actual_device = "GPU_EGL"
        # Verify EGL context explicitly; never silently fall back to Cycles.
        try:
            import gpu

            if hasattr(gpu, "init"):
                gpu.init()
            off = gpu.types.GPUOffScreen(16, 16)
            off.free()
        except Exception as exc:
            raise EGLUnavailableError(
                f"Headless EGL context unavailable for EEVEE Next: {exc}",
                details={"engine": actual_engine},
            ) from exc
    elif requested_engine == "CYCLES":
        scene.render.engine = "CYCLES"
        actual_engine = str(scene.render.engine)
        pref = list(job.get("device_preference") or CYCLES_DEVICE_ORDER)
        allow_cpu = bool(job.get("allow_cpu_fallback", False))
        selected = None
        prefs = bpy_mod.context.preferences.addons.get("cycles")
        if prefs:
            cp = prefs.preferences
            for kind in pref:
                if kind == "CPU":
                    continue
                try:
                    cp.compute_device_type = kind
                    if hasattr(cp, "refresh_devices"):
                        cp.refresh_devices()
                    cp.get_devices()
                    if any(d.type == kind for d in cp.devices):
                        for d in cp.devices:
                            d.use = d.type == kind
                        selected = kind
                        scene.cycles.device = "GPU"
                        break
                except Exception:
                    continue
        if selected is None:
            if "CPU" not in pref or (pref[0] != "CPU" and not allow_cpu):
                raise RuntimeError(f"No preferred Cycles GPU device available: {pref}")
            selected = "CPU"
            scene.cycles.device = "CPU"
        actual_device = selected
        if selected != "CPU" and hasattr(scene.render, "use_persistent_data"):
            scene.render.use_persistent_data = True
        scene.cycles.samples = int(job.get("samples", 32))
        denoiser = str(job.get("denoiser", "NONE")).upper()
        scene.cycles.use_denoising = denoiser != "NONE"
        if denoiser in ("OIDN", "OPTIX"):
            if denoiser == "OPTIX" and os.name == "posix" and not os.path.exists("/usr/share/nvidia/nvoptix.bin"):
                warnings.append(
                    "OPTIX denoiser unavailable (/usr/share/nvidia/nvoptix.bin missing); falling back to OPENIMAGEDENOISE."
                )
                denoiser = "OIDN"
            has_oidn = True
            if denoiser == "OIDN":
                try:
                    import _cycles

                    has_oidn = bool(getattr(_cycles, "with_openimagedenoise", True))
                except ImportError:
                    has_oidn = True
            if denoiser == "OIDN" and not has_oidn:
                scene.cycles.use_denoising = False
                warnings.append("OpenImageDenoise unavailable in this Blender build; denoising disabled.")
            else:
                try:
                    scene.cycles.denoiser = "OPENIMAGEDENOISE" if denoiser == "OIDN" else "OPTIX"
                    if denoiser == "OIDN" and hasattr(scene.cycles, "denoising_use_gpu"):
                        scene.cycles.denoising_use_gpu = selected != "CPU"
                except (TypeError, ValueError) as exc:
                    scene.cycles.use_denoising = False
                    warnings.append(f"Cycles denoiser {denoiser} unavailable; denoising disabled: {exc}")
    else:
        raise ValueError(f"Unsupported engine: {requested_engine!r}")

    if actual_engine.startswith("BLENDER_EEVEE") and hasattr(scene, "eevee"):
        scene.eevee.taa_render_samples = int(job.get("samples", 16))

    color = job.get("color") or {}
    view = str(color.get("view_transform") or "AgX")
    apply_color_management(
        scene,
        view_transform=view,
        look=str(color.get("look") or "None"),
        exposure=float(color.get("exposure", 0.0)),
        allow_standard_2d=view == "Standard",
    )

    fmt = job.get("format") or {}
    if "width" in fmt and "height" in fmt:
        scene.render.resolution_x = int(fmt["width"])
        scene.render.resolution_y = int(fmt["height"])
        scene.render.resolution_percentage = 100

    cam_id = job.get("camera_id")
    if cam_id:
        cam_obj = bpy_mod.data.objects.get(cam_id)
        need(cam_obj is not None, f"Requested camera not found in scene: {cam_id!r}")
        scene.camera = cam_obj
    active_cam = getattr(scene, "camera", None)
    if (
        active_cam is not None
        and active_cam.name.startswith(DIAG_CAMERA_PREFIX)
        and not job.get("allow_diagnostic_camera", False)
        and (job.get("tier") == "production_native" or job.get("master_export", False))
    ):
        raise ValueError(f"Diagnostic camera {active_cam.name!r} forbidden for master export")

    style = job.get("style")
    applied = apply_to_scene(bpy_mod, scene, check_block(style)) if style else None
    step = applied["exposure_step"] if applied else 1
    channel_a_applied = apply_channel_a_to_scene(bpy_mod, scene, job.get("channel_a"))
    finish_applied = apply_finish_to_scene(bpy_mod, scene, job.get("finish"))

    output_format = str(job.get("output_format") or "PNG").upper()
    aov_info = None
    if output_format == "OPEN_EXR_MULTILAYER":
        exr_depth = str(job.get("exr_depth") or "16")
        exr_codec = str(job.get("exr_codec") or "ZIP")
        if job.get("enable_aovs", True):
            from vfx_engine.compositor import enable_aov_passes

            aov_info = enable_aov_passes(scene, exr_profile={"color_depth": exr_depth, "codec": exr_codec})
        if hasattr(scene.render.image_settings, "media_type"):
            scene.render.image_settings.media_type = "MULTI_LAYER_IMAGE"
        scene.render.image_settings.file_format = "OPEN_EXR_MULTILAYER"
        scene.render.image_settings.color_depth = exr_depth
        scene.render.image_settings.exr_codec = exr_codec
        scene.render.use_file_extension = False
        default_pattern = "frame_%04d.exr"
    elif output_format == "PNG":
        if hasattr(scene.render.image_settings, "media_type"):
            scene.render.image_settings.media_type = "IMAGE"
        scene.render.image_settings.file_format = "PNG"
        default_pattern = "frame_%06d.png"
    else:
        raise ValueError(f"Unsupported output_format: {output_format!r}")
    _apply_resource_settings(scene, job, actual_engine)
    if job.get("require_baked_sims"):
        _require_baked_sims(scene)

    out_dir = Path(job["out_dir"]).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    pattern = str(job.get("file_pattern") or default_pattern)
    start, end = job["frames"]
    # Canonical episode frame f in [start, end) maps to scene frame b = f + K inside the .blend only;
    # output names, resume keys, and seeds always use the canonical frame f.
    frame_offset = int(job.get("frame_offset") or 0)
    need(frame_offset >= 0, "frame_offset must be >= 0")
    true_freeze = bool(job.get("true_freeze", False))
    shot_seed = job.get("shot_seed")
    # The hold's seed comes from the shot's first frame, not this job's, or each chunk would differ.
    freeze_seed_frame = int(job.get("freeze_seed_frame", start))
    preroll_frames = int(job.get("preroll_frames") or 0)
    resume_path = Path(job["resume_path"]).resolve() if job.get("resume_path") else None
    skip_frames = {int(f) for f in job.get("skip_frames", ())}

    # Optional preroll evaluation (discarded) to warm TAA/motion-blur/sim state for split shots
    if preroll_frames > 0:
        for pf in range(max(0, start - preroll_frames), start):
            scene.frame_set(frame_offset + held_frame(pf, style["hold_anchor"] if style else pf, step))

    def evaluate(frame: int) -> None:
        scene.frame_set(frame_offset + held_frame(frame, style["hold_anchor"] if style else frame, step))

    spans = [(int(a), int(b)) for a, b in job.get("freeze_spans") or ()]
    if true_freeze and not spans:
        spans = [(freeze_seed_frame, int(end))]
    once: list[tuple[int, int]] = []
    unproven = unprovable_reason(bpy_mod) if spans else None
    if spans and unproven is None:
        def signature(frame: int) -> str | None:
            evaluate(frame)
            return frame_signature(bpy_mod, scene)

        once = static_spans(spans, (int(start), int(end)), signature, bool(scene.render.use_motion_blur))
    masters_by_run: dict[tuple[int, int], Path] = {}
    duplicated = 0

    frames_written: list[str] = []
    sha256_manifest: dict[str, str] = {}
    for frame in range(start, end):
        tmp_path, final_path = _atomic_frame_path(out_dir, pattern, frame)
        run = next((s for s in once if s[0] <= frame < s[1]), None)
        if frame in skip_frames:
            if run is not None and final_path.is_file():  # a resumed hold keeps the bytes it already has
                masters_by_run.setdefault(run, final_path)
            continue
        span = next((s for s in spans if s[0] <= frame < s[1]), None)
        if span is not None and actual_engine == "CYCLES":
            scene.cycles.use_animated_seed = False
        if shot_seed is not None and actual_engine == "CYCLES":
            # true_freeze: one static seed for the whole hold so render noise cannot fake motion
            locked = freeze_seed_frame if true_freeze else (span[0] if span else frame)
            scene.cycles.seed = frame_seed(int(shot_seed), int(locked))
        try:
            if run in masters_by_run:  # proven static: the same lossless bytes, no second render
                shutil.copyfile(masters_by_run[run], tmp_path)
                duplicated += 1
            else:
                evaluate(frame)
                scene.render.filepath = str(tmp_path)
                bpy_mod.ops.render.render(write_still=True)
            need(tmp_path.is_file(), f"Render worker did not emit frame {frame}")
            _fsync_and_replace(tmp_path, final_path)
        finally:
            if tmp_path.exists():
                tmp_path.unlink(missing_ok=True)
        if run is not None:
            masters_by_run.setdefault(run, final_path)
        fsha = sha256_file(final_path)
        fbytes = final_path.stat().st_size
        if resume_path is not None:
            _update_resume_file(resume_path, int(frame), final_path, fsha, fbytes)
        frames_written.append(final_path.name)
        sha256_manifest[final_path.name] = fsha

    peak_rss = int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss) * 1024
    return {
        "schema": SCENE_RENDER_RECEIPT_SCHEMA,
        "actual_engine": actual_engine,
        "available_engines": query_engine_enums(bpy_mod),
        "frame_offset": frame_offset,
        "true_freeze": true_freeze,
        "static_frames_duplicated": duplicated,
        **({"static_unproven": unproven} if unproven else {}),
        "actual_device": actual_device,
        "view_transform": scene.view_settings.view_transform,
        "output_format": output_format,
        **({"aov_passes": aov_info} if aov_info is not None else {}),
        "style": applied,
        **({"channel_a": channel_a_applied} if channel_a_applied["applied"] else {}),
        **({"finish": finish_applied} if finish_applied["applied"] else {}),
        "frames_written": frames_written,
        "sha256_manifest": sha256_manifest,
        "peak_rss_bytes": peak_rss,
        "elapsed_s": round(time.monotonic() - t0, 4),
        "warnings": warnings,
    }


def main(argv: list[str] | None = None) -> int:
    raw = sys.argv if argv is None else argv
    if "--" not in raw:
        raise SystemExit("Usage: studio_scene_render_worker.py -- <job.json> <receipt.json>")
    job_path, receipt_path = raw[raw.index("--") + 1 : raw.index("--") + 3]
    job = read_json_strict(job_path)
    need(job.get("schema") == "scene-render-job/v1", f"Unsupported render job schema: {job.get('schema')!r}")
    import bpy

    receipt = render_job_with_bpy(bpy, job)
    write_json_atomic(receipt_path, receipt, sort_keys=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
