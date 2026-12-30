"""Pack one Show Master inside Blender: strip scripts, pack data, save under its digest, measure height.

    blender --background --factory-startup --disable-autoexec --python-exit-code 1 \
        --python blender/studio_master_worker.py -- <job.json> <receipt.json>
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from studio_core.io import read_json_strict, sha256_file, write_json_atomic
from studio_core.types import need
from studio_pipeline import masters

JOB_SCHEMA = "show-master-job/v1"
RECEIPT_SCHEMA = "show-master-receipt/v1"


def measured_height_m(bpy_mod: Any) -> float | None:
    """World-space vertical extent of every renderable mesh, as posed in the saved file."""
    from mathutils import Vector

    depsgraph = bpy_mod.context.evaluated_depsgraph_get()
    heights: list[float] = []
    for obj in bpy_mod.context.scene.objects:
        if obj.type != "MESH" or obj.hide_render:
            continue
        evaluated = obj.evaluated_get(depsgraph)
        heights += [(evaluated.matrix_world @ Vector(corner)).z for corner in evaluated.bound_box]
    return round(max(heights) - min(heights), 4) if heights else None


def pack_with_bpy(bpy_mod: Any, job: dict[str, Any]) -> dict[str, Any]:
    source = Path(job["blend_path"]).resolve(strict=True)
    need(sha256_file(source) == job["blend_sha256"], f"Show master digest mismatch: {source.name}")
    bpy_mod.ops.wm.open_mainfile(filepath=str(source), load_ui=False, use_scripts=False)
    linked = sorted(lib.filepath for lib in bpy_mod.data.libraries)
    need(not linked, f"ERR_MASTER_DRIFT: a show master must be self-contained, it links {linked}")
    packed = masters.pack(bpy_mod, job["out_dir"])
    return {"schema": RECEIPT_SCHEMA, "source_sha256": job["blend_sha256"], **packed,
            "height_m": measured_height_m(bpy_mod)}


def main(argv: list[str] | None = None) -> int:
    raw = sys.argv if argv is None else argv
    if "--" not in raw:
        raise SystemExit("Usage: studio_master_worker.py -- <job.json> <receipt.json>")
    job_path, receipt_path = raw[raw.index("--") + 1: raw.index("--") + 3]
    job = read_json_strict(job_path)
    need(job.get("schema") == JOB_SCHEMA, f"Unsupported show master job schema: {job.get('schema')!r}")
    import bpy

    write_json_atomic(receipt_path, pack_with_bpy(bpy, job), sort_keys=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
