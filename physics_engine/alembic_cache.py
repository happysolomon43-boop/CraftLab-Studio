"""Binary caches: Alembic export of registered mesh sequences, SHA-256 receipts.

``export_alembic`` runs inside Blender. It bakes a registered
``simulation-cache/v1`` (topology may change per frame) into one ``.abc``, reads
it back and compares every vertex before issuing the receipt. ``.vdb`` volumes
baked elsewhere get the same receipt; nothing here writes volumes.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np

from reference_engine.common import digest

from . import mesh_cache
from .metric import clock, fps_value

SCHEMA = "binary-cache-receipt/v1"
MAGIC = {"abc": (b"Ogawa", b"\x89HDF"), "vdb": (b" BDV\x00\x00\x00\x00",)}
PARITY_M = 1e-4


def receipt(path) -> dict:
    """Content receipt for a finished ``.abc`` or ``.vdb`` file."""
    path = Path(path)
    kind = path.suffix.lower().lstrip(".")
    if kind not in MAGIC or path.is_symlink() or not path.is_file():
        raise ValueError("A binary cache is a regular .abc or .vdb file")
    size = path.stat().st_size
    if not 0 < size <= mesh_cache.MAX_BYTES:
        raise ValueError("Binary cache is empty or exceeds 512 MiB")
    with path.open("rb") as handle:
        head = handle.read(8)
    if not head.startswith(MAGIC[kind]):
        raise ValueError(f"File content is not {kind}")
    return {"schema": SCHEMA, "format": kind, "file": path.name, "bytes": size, "sha256": digest(path)}


def verify_receipt(directory, record) -> Path:
    path = Path(directory) / Path(str(record.get("file", ""))).name
    core = ("schema", "format", "file", "bytes", "sha256")
    if receipt(path) != {k: record.get(k) for k in core}:
        raise ValueError("Binary cache differs from its receipt")
    return path


def _set_rate(scene, fps) -> None:
    rate = clock(fps).rate
    scene.render.fps = rate.numerator
    scene.render.fps_base = rate.denominator


def _world(bpy, obj) -> np.ndarray:
    evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    mesh = evaluated.to_mesh()
    try:
        points = np.array([list(evaluated.matrix_world @ v.co) for v in mesh.vertices], float)
    finally:
        evaluated.to_mesh_clear()
    return points.reshape(-1, 3)


def export_alembic(bpy, name: str, output) -> dict:
    """Write registered sequence ``name`` to ``output`` (.abc) and prove the read-back.

    Uses a throwaway scene, so the open file is left as it was.
    """
    output = Path(output).resolve()
    if output.suffix.lower() != ".abc" or output.exists():
        raise ValueError("Choose an unused .abc output path")
    directory, manifest = mesh_cache.get(name)
    count = manifest["frame_count"]
    frames = [mesh_cache.frame_at(directory, manifest, i) for i in range(count)]
    if any(not f["triangles"] for f in frames):
        raise ValueError("Alembic export needs geometry on every frame; trim empty frames first")

    previous = bpy.context.window.scene if bpy.context.window else bpy.context.scene
    scene = bpy.data.scenes.new(f"{name}_alembic")
    _set_rate(scene, manifest["fps"])
    scene.frame_start, scene.frame_end = 1, count
    mesh = bpy.data.meshes.new(f"{name}_cache")
    obj = bpy.data.objects.new(f"{name}_cache", mesh)
    scene.collection.objects.link(obj)
    made = [obj]
    # The exporter writes one sample for a mesh it believes static. A zero-height
    # time modifier marks it animated without moving a vertex.
    obj.modifiers.new("studio_time_dependent", "WAVE").height = 0.0

    def update(changed, *_):
        if changed != scene:
            return
        data = frames[max(0, min(count - 1, changed.frame_current - 1))]
        obj.data.clear_geometry()
        obj.data.from_pydata(data["vertices"], [], data["triangles"])
        obj.data.update()

    bpy.app.handlers.frame_change_pre.append(update)
    try:
        bpy.context.window.scene = scene
        scene.frame_set(1)
        obj.select_set(True)
        bpy.context.view_layer.objects.active = obj
        result = bpy.ops.wm.alembic_export(filepath=str(output), start=1, end=count, selected=True,
                                           as_background_job=False, flatten=True, global_scale=1.0)
        if "FINISHED" not in result:
            raise RuntimeError("Blender did not finish the Alembic export")
        bpy.app.handlers.frame_change_pre.remove(update)

        before = set(bpy.data.objects)
        bpy.ops.wm.alembic_import(filepath=str(output), as_background_job=False,
                                  set_frame_range=False, scale=1.0)
        imported = [o for o in bpy.data.objects if o not in before]
        made += imported
        meshes = [o for o in imported if o.type == "MESH"]
        if len(meshes) != 1:
            raise ValueError("Alembic read-back did not produce exactly one mesh")
        worst = 0.0
        for index, data in enumerate(frames):
            scene.frame_set(index + 1)
            got = _world(bpy, meshes[0])
            want = np.asarray(data["vertices"], float)
            if got.shape != want.shape:
                raise ValueError(f"Alembic frame {index + 1} changed topology on read-back")
            worst = max(worst, float(np.max(np.linalg.norm(got - want, axis=1))))
        if worst > PARITY_M:
            raise ValueError(f"Alembic read-back differs by {worst:.6f} m")
    except BaseException:
        output.unlink(missing_ok=True)
        raise
    finally:
        if update in bpy.app.handlers.frame_change_pre:
            bpy.app.handlers.frame_change_pre.remove(update)
        bpy.context.window.scene = previous
        for item in made:
            bpy.data.objects.remove(item, do_unlink=True)
        bpy.data.scenes.remove(scene)

    return {**receipt(output), "source_cache": name, "source_manifest_sha256": digest(directory / "manifest.json"),
            "fps": fps_value(manifest["fps"]), "frame_count": count, "max_parity_error_m": worst}
