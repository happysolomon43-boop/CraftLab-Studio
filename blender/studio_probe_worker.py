"""Headless Blender marker-probe worker: builds a frame-keyed marker scene and renders it through the REAL render worker.

Invoked strictly via ``blender_runtime.run_managed()``::

    blender --background --factory-startup --disable-autoexec --python blender/studio_probe_worker.py -- <job.json> <receipt.json>

The scene shows a flat emissive plane whose color is keyframed (constant interpolation) at Blender
frames ``b = f + K`` for the canonical marker frames ``f in {0, 1, F-1}`` (red, green, blue; gray
elsewhere). Rendering then goes through ``render_job_with_bpy`` so the probe exercises exactly the
``b = f + K`` mapping, dynamic RNA engine enum query, and atomic PNG path used by production. A
deliberate ``render_shift`` lets tests prove that a one-frame offset error is detected.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from studio_core.io import read_json_strict, write_json_atomic  # noqa: E402
from studio_core.types import need  # noqa: E402

PROBE_JOB_SCHEMA = "studio-probe-job/v1"
MARKER_COLORS = {0: (1.0, 0.0, 0.0, 1.0), 1: (0.0, 1.0, 0.0, 1.0)}  # F-1 -> blue
GRAY = (0.5, 0.5, 0.5, 1.0)
BLUE = (0.0, 0.0, 1.0, 1.0)


def marker_color(f: int, frames: int) -> tuple[float, float, float, float]:
    if f == frames - 1:
        return BLUE
    return MARKER_COLORS.get(f, GRAY)


def build_marker_blend(bpy: Any, blend_path: Path, frames: int, offset: int, size: tuple[int, int]) -> None:
    need(frames >= 3, "Marker probe requires F >= 3 so {0, 1, F-1} are distinct")
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.render.resolution_x, scene.render.resolution_y = int(size[0]), int(size[1])
    scene.render.resolution_percentage = 100
    scene.frame_start, scene.frame_end = offset, offset + frames - 1

    world = bpy.data.worlds.new("ProbeWorld")
    world.use_nodes = True
    bg = world.node_tree.nodes.get("Background")
    if bg is not None:
        bg.inputs[0].default_value = (0.0, 0.0, 0.0, 1.0)
    scene.world = world

    cam_data = bpy.data.cameras.new("ProbeCam")
    cam_data.type = "ORTHO"
    cam_data.ortho_scale = 4.0
    cam = bpy.data.objects.new("ProbeCam", cam_data)
    scene.collection.objects.link(cam)
    cam.location = (0.0, 0.0, 5.0)
    scene.camera = cam

    mesh = bpy.data.meshes.new("ProbePlane")
    s = 10.0
    mesh.from_pydata([(-s, -s, 0), (s, -s, 0), (s, s, 0), (-s, s, 0)], [], [(0, 1, 2, 3)])
    plane = bpy.data.objects.new("ProbePlane", mesh)
    scene.collection.objects.link(plane)

    mat = bpy.data.materials.new("ProbeMat")
    mat.use_nodes = True
    nt = mat.node_tree
    for n in list(nt.nodes):
        nt.nodes.remove(n)
    emit = nt.nodes.new("ShaderNodeEmission")
    emit.inputs["Strength"].default_value = 1.0
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    nt.links.new(emit.outputs["Emission"], out.inputs["Surface"])
    plane.data.materials.append(mat)

    bpy.context.preferences.edit.keyframe_new_interpolation_type = "CONSTANT"
    sock = emit.inputs["Color"]
    markers = sorted({0, 1, frames - 1})
    keys: dict[int, tuple[float, float, float, float]] = {0: GRAY}
    for f in markers:
        keys[offset + f] = marker_color(f, frames)
        keys.setdefault(offset + f + 1, GRAY)
    for b in markers:
        keys[offset + b] = marker_color(b, frames)
    for b, rgba in sorted(keys.items()):
        sock.default_value = rgba
        sock.keyframe_insert("default_value", frame=b)
    bpy.ops.wm.save_as_mainfile(filepath=str(blend_path))


def main(argv: list[str] | None = None) -> int:
    raw = sys.argv if argv is None else argv
    need("--" in raw, "Usage: studio_probe_worker.py -- <job.json> <receipt.json>")
    job_path, receipt_path = raw[raw.index("--") + 1 : raw.index("--") + 3]
    job = read_json_strict(job_path)
    need(job.get("schema") == PROBE_JOB_SCHEMA, f"Unsupported probe job schema: {job.get('schema')!r}")
    import bpy
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from studio_scene_render_worker import query_engine_enums, render_job_with_bpy
    from studio_core.io import sha256_file

    frames, offset = int(job["frames"]), int(job["frame_offset"])
    size = tuple(job.get("size") or (160, 90))
    out_dir = Path(job["out_dir"]).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    blend = out_dir / "probe_markers.blend"
    build_marker_blend(bpy, blend, frames, offset, (int(size[0]), int(size[1])))
    markers = sorted({0, 1, frames - 1})
    shift = int(job.get("render_shift") or 0)
    render_job = {
        "schema": "scene-render-job/v1",
        "blend_path": str(blend),
        "blend_sha256": sha256_file(blend),
        "engine": job.get("engine", "EEVEE"),
        "samples": 1,
        "format": {"width": int(size[0]), "height": int(size[1])},
        "color": {"view_transform": "AgX"},
        "out_dir": str(out_dir / "frames"),
        "frames": [0, frames],
        "skip_frames": [f for f in range(frames) if f not in markers],
        "frame_offset": offset + shift,
        "output_format": "PNG",
    }
    engines = query_engine_enums(bpy)  # before open_mainfile resets nothing relevant; RNA is binary-level
    receipt = render_job_with_bpy(bpy, render_job)
    write_json_atomic(
        receipt_path,
        {
            "schema": "studio-probe-receipt/v1",
            "engines": engines,
            "actual_engine": receipt["actual_engine"],
            "blender_version": list(bpy.app.version),
            "frame_offset": offset,
            "render_shift": shift,
            "marker_frames": markers,
            "frames_written": receipt["frames_written"],
            "sha256_manifest": receipt["sha256_manifest"],
        },
        sort_keys=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
