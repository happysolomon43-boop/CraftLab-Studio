"""Bake every live simulation of one built shot into its .blend, once, during ``build``.

Invoked through blender_runtime.run_managed():
    blender --background ... --python blender/studio_sim_bake_worker.py -- <job.json> <receipt.json>

Seeds are ``uint31(sha256(bundle | shot | node))`` so a rebuild gives the same simulation. Point caches are
stored inside the .blend. Fluid caches must live on disk, so they are written beside the .blend under a
relative path and travel with the build package; later sessions read identical data either way.
"""
from __future__ import annotations

import hashlib
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from studio_core.io import read_json_strict, sha256_file, write_json_atomic
from studio_core.types import need

JOB_SCHEMA = "studio-sim-bake-job/v1"
RECEIPT_SCHEMA = "studio-sim-bake-receipt/v1"


def sim_seed(bundle_ref: str, shot_id: str, node: str) -> int:
    digest = hashlib.sha256(f"{bundle_ref}|{shot_id}|{node}".encode("utf-8")).digest()
    return int.from_bytes(digest[:4], "big") & 0x7FFFFFFF


def find_sims(scene: Any) -> list[dict[str, Any]]:
    """Every solver that would otherwise evaluate live at render time, with its baked state."""
    found: list[dict[str, Any]] = []

    def add(kind: str, name: str, baked: bool, owner: Any = None, cache: Any = None) -> None:
        found.append({"kind": kind, "node": name, "baked": bool(baked), "owner": owner, "cache": cache})

    for obj in scene.objects:
        for mod in getattr(obj, "modifiers", ()):
            name = f"{obj.name}/{mod.name}"
            if mod.type in ("CLOTH", "SOFT_BODY"):
                add(mod.type.lower(), name, mod.point_cache.is_baked, obj, mod.point_cache)
            elif mod.type == "FLUID" and getattr(mod, "fluid_type", "") == "DOMAIN":
                add("fluid", name, mod.domain_settings.has_cache_baked_data, obj)
            elif mod.type == "DYNAMIC_PAINT" and getattr(mod, "canvas_settings", None):
                for surface in mod.canvas_settings.canvas_surfaces:
                    add("dynamic_paint", f"{name}/{surface.name}", surface.point_cache.is_baked, obj,
                        surface.point_cache)
            elif mod.type == "NODES" and getattr(mod, "node_group", None):
                if any(n.bl_idname == "GeometryNodeSimulationOutput" for n in mod.node_group.nodes):
                    add("geometry_nodes_sim", name, False, obj)      # no reliable baked flag: always refused
        for system in getattr(obj, "particle_systems", ()):
            if system.settings.type != "HAIR" or system.use_hair_dynamics:
                add("particles", f"{obj.name}/{system.name}", system.point_cache.is_baked, system,
                    system.point_cache)
    world = getattr(scene, "rigidbody_world", None)
    if world is not None and getattr(world, "enabled", True) and world.point_cache is not None:
        add("rigid_body", f"{scene.name}/rigidbody_world", world.point_cache.is_baked, None, world.point_cache)
    return found


def bake(bpy_mod: Any, job: dict[str, Any]) -> dict[str, Any]:
    blend = Path(job["blend_path"]).resolve(strict=True)
    need(sha256_file(blend) == job["blend_sha256"], f"Scene .blend digest mismatch: {blend}")
    bpy_mod.ops.wm.open_mainfile(filepath=str(blend), load_ui=False, use_scripts=False)
    scene = bpy_mod.context.scene
    sims = [s for s in find_sims(scene) if not s["baked"]]
    rows = []
    for sim in sims:
        seed = None
        if sim["kind"] == "particles":
            seed = sim_seed(job["bundle_ref"], job["shot"], sim["node"])
            sim["owner"].seed = seed
        cache = sim["cache"]
        if cache is not None:
            cache.use_disk_cache = False
            cache.frame_start, cache.frame_end = scene.frame_start - job["preroll"], scene.frame_end
        rows.append({"kind": sim["kind"], "node": sim["node"], "seed": seed})
    if sims:
        if any(s["cache"] is not None for s in sims):
            bpy_mod.ops.ptcache.bake_all(bake=True)
        for index, sim in enumerate(s for s in sims if s["kind"] == "fluid"):
            domain = sim["owner"].modifiers[sim["node"].split("/", 1)[1]].domain_settings
            domain.cache_directory = f"//{job['shot']}_fluid_{index}/"    # default is a temp dir: lost on resume
            domain.cache_frame_start, domain.cache_frame_end = scene.frame_start - job["preroll"], scene.frame_end
            domain.cache_type = "ALL"
            bpy_mod.context.view_layer.objects.active = sim["owner"]
            bpy_mod.ops.fluid.bake_all()
        left = [s["node"] for s in find_sims(scene) if not s["baked"]]
        need(not left, f"ERR_UNBAKED_SIM: still unbaked after bake: {left}")
        bpy_mod.ops.wm.save_as_mainfile(filepath=str(blend), check_existing=False, relative_remap=False)
    return {"schema": RECEIPT_SCHEMA, "baked": rows, "out_blend_sha256": sha256_file(blend)}


def main(argv: list[str] | None = None) -> int:
    raw = sys.argv if argv is None else argv
    job_path, receipt_path = raw[raw.index("--") + 1 : raw.index("--") + 3]
    job = read_json_strict(job_path)
    need(job.get("schema") == JOB_SCHEMA, f"Unsupported bake job schema: {job.get('schema')!r}")
    import bpy

    write_json_atomic(receipt_path, bake(bpy, job), sort_keys=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
