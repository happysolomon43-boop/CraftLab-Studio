"""Prove the two solver layers on a real Blender application. Closes the last open P10 check.

    blender -b --factory-startup --python-exit-code 1 --python scripts/verify_mantaflow_bake.py

Builds a small gas domain and a small liquid domain, bakes each through the same
code as ``production_studio.py physics bake``, verifies the pinned caches, reuses
them, then plays them back with the shot builders. ``-- --dry-run`` stops before
the solver, which is all the ``bpy`` module can do.
"""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from physics_engine import vfx_bake  # noqa: E402
from vfx_engine import recipe  # noqa: E402

FPS, FIRST, STOP = 24, 1, 9
CASES = {'volumetric': ('GAS', 'SMOKE'), 'liquid': ('LIQUID', 'LIQUID')}


def entry(builder: str) -> dict:
    return {'brief': {'schema': recipe.BRIEF_SCHEMA, 'id': f'verify_{builder}', 'driver': 'solver acceptance bake',
                      'style_profile': 'cinematic_pbr', 'scale_m': 2.0, 'seed': 7,
                      'time_span': {'start_frame': FIRST, 'end_frame': STOP, 'fps_num': FPS, 'fps_den': 1},
                      'layers': {'1': {'builder': builder, 'scale_m': 2.0}}}}


def _cube(bpy, name, size, location):
    import bmesh

    mesh = bpy.data.meshes.new(name)
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=size)
    bm.to_mesh(mesh)
    bm.free()
    obj = bpy.data.objects.new(name, mesh)
    obj.location = location
    bpy.context.scene.collection.objects.link(obj)
    return obj


def build_set(bpy, builder: str) -> str:
    """An empty scene with one domain and one inflow; returns the domain's object name."""
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.render.fps, scene.render.fps_base = FPS, 1.0
    scene.frame_start, scene.frame_end = FIRST, STOP - 1
    domain_type, flow_type = CASES[builder]
    domain = _cube(bpy, 'domain', 2.0, (0, 0, 1))
    modifier = domain.modifiers.new('fluid', 'FLUID')
    modifier.fluid_type = 'DOMAIN'
    modifier.domain_settings.domain_type = domain_type
    modifier.domain_settings.resolution_max = 32
    source = _cube(bpy, 'inflow', 0.5, (0, 0, 0.6 if builder == 'volumetric' else 1.3))
    modifier = source.modifiers.new('fluid', 'FLUID')
    modifier.fluid_type = 'FLOW'
    modifier.flow_settings.flow_type = flow_type
    modifier.flow_settings.flow_behavior = 'INFLOW'
    return domain.name


def verify(bpy, builder: str, root: Path) -> dict:
    from vfx_engine.builders import build_graph, remove_graph
    from vfx_engine.caches import resolve_scene_effect

    what = entry(builder)
    node = f'layer_1_{builder}'
    domain = build_set(bpy, builder)
    blend = root / f'{builder}.blend'
    bpy.ops.wm.save_as_mainfile(filepath=str(blend))
    out = f'vfx_caches/{builder}'
    first = vfx_bake.bake_entry(bpy, what, FPS, root=root, out=out, domains={node: domain})
    bpy.ops.wm.open_mainfile(filepath=str(blend))
    again = vfx_bake.bake_entry(bpy, what, FPS, root=root, out=out, domains={node: domain})
    if [row['status'] for row in again['layers']] != ['reused']:
        raise RuntimeError(f'{builder}: an unchanged bake was not reused')
    bpy.ops.wm.read_factory_settings(use_empty=True)
    graph, caches, _ = resolve_scene_effect(root, recipe.scene_effect({**what, 'caches': first['caches']}), FPS,
                                            blender_version=bpy.app.version_string)
    built = build_graph(bpy, graph, caches)
    objects = sum(len(row['objects']) for row in built['nodes'])
    remove_graph(bpy, built)
    if not objects:
        raise RuntimeError(f'{builder}: playback built nothing')
    row = first['layers'][0]
    return {'frames': row['frames'], 'bytes': row['bytes'], 'objects': objects}


def main(argv) -> int:
    import bpy

    if '--dry-run' in argv:
        for builder in CASES:
            domain = build_set(bpy, builder)
            graph = recipe.compile_scene_effect(entry(builder), FPS)
            vfx_bake.check_request(graph, domains={f'layer_1_{builder}': domain}, blend=Path('set.blend'))
            print(f'{builder}: scene and request are ready')
        return 0
    if not bpy.app.binary_path:
        print('Mantaflow needs the Blender application, not the bpy module.', file=sys.stderr)
        return 2
    root = Path(tempfile.mkdtemp(prefix='mantaflow-verify-')).resolve()
    try:
        report = {builder: verify(bpy, builder, root) for builder in CASES}
    except BaseException:
        print(f'FAILED; working files kept in {root}', file=sys.stderr)
        raise
    shutil.rmtree(root, ignore_errors=True)
    print('MANTAFLOW_OK ' + json.dumps({'blender': bpy.app.version_string, **report}))
    return 0


if __name__ == '__main__':
    code = main(sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else sys.argv[1:])
    if code:
        raise SystemExit(code)
