"""Headless Blender Master-linked scene assembler and proxy/production_native tier swapper.

Invoked strictly via blender_runtime.run_managed():
    blender --background --factory-startup --disable-autoexec --python-exit-code 1 \
        --python blender/studio_scene_worker.py -- <job.json> <receipt.json>
"""

from __future__ import annotations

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
    scene.view_settings.view_transform = revision["color"].get("view_transform", "AgX")
    scene.view_settings.look = revision["color"].get("look", "None")
    scene.view_settings.exposure = float(revision["color"].get("exposure", 0.0))

    rel_base = Path(job["rel_base_dir"]).resolve()
    linked_masters: list[str] = []
    warnings: list[str] = []
    override_rebind_errors: list[str] = []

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
        ovr = None
        if hasattr(coll, "override_hierarchy_create"):
            try:
                ovr = coll.override_hierarchy_create(scene, bpy_mod.context.view_layer, reference=inst)
            except TypeError:
                ovr = coll.override_hierarchy_create(scene, bpy_mod.context.view_layer)
        elif hasattr(inst, "override_hierarchy_create"):
            ovr = inst.override_hierarchy_create(scene, bpy_mod.context.view_layer)
        if ovr is not None and hasattr(bpy_mod.data.objects, "remove"):
            bpy_mod.data.objects.remove(inst, do_unlink=True)
        return compute_relative_blend_path(resolved, rel_base)

    for m in revision.get("masters", ()):
        src = Path(m["blend_path"])
        if not src.is_absolute():
            src = (rel_base / src).resolve()
        rel_path = _link_collection(src, m["collection"], expected_sha=m.get("sha256"))
        linked_masters.append(rel_path)

    world_spec = revision.get("world")
    if world_spec:
        wsrc = Path(world_spec["blend_path"])
        if not wsrc.is_absolute():
            wsrc = (rel_base / wsrc).resolve()
        _link_collection(wsrc, world_spec["collection"], expected_sha=world_spec.get("sha256"))

    # Bind production cameras
    for idx, cam_spec in enumerate(revision.get("cameras", ())):
        cid = cam_spec["id"]
        cam_obj = bpy_mod.data.objects.get(cid)
        if cam_obj is None:
            cam_data = bpy_mod.data.cameras.new(cid)
            cam_obj = bpy_mod.data.objects.new(cid, cam_data)
            scene.collection.objects.link(cam_obj)
        if cam_spec.get("active", idx == 0):
            scene.camera = cam_obj

    anim_snap = _collect_anim_snapshot(bpy_mod)
    out_blend = Path(job["out_blend_path"]).resolve()
    out_sha = _save_blend_atomic(bpy_mod, out_blend)

    return {
        "schema": SCENE_BUILD_RECEIPT_SCHEMA,
        "blender_version": bpy_mod.app.version_string,
        "out_blend_sha256": out_sha,
        "linked_masters": linked_masters,
        "unresolved_datapaths": anim_snap["unresolved_datapaths"],
        "override_rebind_errors": override_rebind_errors,
        "frame_range": [f0, f1],
        "camera_matrix": _matrix_snapshot(getattr(scene, "camera", None)),
        "nla_strips": anim_snap["nla_strips"],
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
    if world_spec:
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
