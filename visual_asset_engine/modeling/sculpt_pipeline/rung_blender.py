"""Blender side of the rung commands: organise collections, sculpt, and produce gate evidence.

Every function takes `bpy` so importing this module never requires Blender.
"""
import json
import shutil
from pathlib import Path

from visual_asset_engine.construction.contracts import require

from . import rungs

SHEET_VIEWS = ('front', 'right', 'back', 'three_quarter_left')
_RENDERABLE = ('MESH', 'CURVE', 'SURFACE', 'FONT', 'META')


def organize(bpy, asset_id):
    """File every loose scene object under `MASTER_<id>`; objects already there are left alone."""
    colls = rungs.ensure_collections(bpy, asset_id)
    filed = set(colls['MASTER'].all_objects)
    moved = 0
    for obj in list(bpy.context.scene.objects):
        if obj in filed:
            continue
        role = 'BODY' if obj.type in _RENDERABLE else 'RIG' if obj.type == 'ARMATURE' else 'REF'
        for old in list(obj.users_collection):
            old.objects.unlink(obj)
        colls[role].objects.link(obj)
        moved += 1
    # EXPORT is the flat, render-ready list: the same objects, linked a second time.
    for role in ('BODY', 'WARDROBE', 'HAIR'):
        for obj in colls[role].objects:
            if obj.type in _RENDERABLE and obj.name not in colls['EXPORT'].objects:
                colls['EXPORT'].objects.link(obj)
    return moved


def asset_objects(bpy, asset_id):
    name = rungs.master_name(asset_id)
    master = bpy.data.collections.get(name)
    require(master is not None, f'The .blend has no {name} collection; run asset-scaffold first')
    reference = bpy.data.collections.get(f'REF_{asset_id}')
    skipped = set(reference.all_objects) if reference else set()
    meshes = [o for o in master.all_objects
              if o.type in _RENDERABLE and o not in skipped and not o.hide_render and o.visible_get()]
    require(meshes, f'{name} holds no visible geometry')
    return sorted(meshes, key=lambda o: o.name), [o for o in master.all_objects if o.type == 'ARMATURE']


def world_bounds(bpy, objects):
    from mathutils import Vector
    depsgraph = bpy.context.evaluated_depsgraph_get()
    corners = [o.evaluated_get(depsgraph).matrix_world @ Vector(c) for o in objects for c in o.bound_box]
    return ([min(c[i] for c in corners) for i in range(3)], [max(c[i] for c in corners) for i in range(3)])


def geometry_report(objects, roles, out_path):
    from visual_asset_engine.construction import check_geometry
    return check_geometry.run(spec={'units': 'm', 'ground': False, 'geometry_roles': roles},
                              names=[o.name for o in objects], out_path=str(out_path), verbose=False)


def uv_report(objects, resolution):
    from visual_asset_engine import uv_bake
    rows, failures = {}, []
    for obj in objects:
        if obj.type != 'MESH' or obj.data.uv_layers.active is None:
            failures.append(f'{obj.name}: needs a mesh with a UV map')
            continue
        verdict = uv_bake.gate(uv_bake.audit_uv(*uv_bake.triangles(obj), resolution))
        rows[obj.name] = verdict
        failures += [f'{obj.name}: {text}' for text in verdict['failures']]
    return {'passed': not failures, 'failures': failures, 'objects': rows}


def _srgb(value):
    value = min(max(value, 0.0), 1.0)
    value = value * 12.92 if value <= 0.0031308 else 1.055 * value ** (1 / 2.4) - 0.055
    return int(round(value * 255))


def swatches(objects):
    """Base colour of every material in use, as calibrated 8-bit sRGB (textures are averaged)."""
    out = {}
    for obj in objects:
        for slot in obj.material_slots:
            material = slot.material
            if material is None or material.name in out:
                continue
            color = list(material.diffuse_color[:3])
            nodes = material.node_tree.nodes if material.node_tree else ()
            shader = next((n for n in nodes if n.type == 'BSDF_PRINCIPLED'), None)
            if shader is not None:
                socket = shader.inputs['Base Color']
                color = list(socket.default_value[:3])
                source = socket.links[0].from_node if socket.is_linked else None
                if source is not None and source.type == 'TEX_IMAGE' and source.image:
                    import numpy as np
                    pixels = np.empty(len(source.image.pixels), np.float32)
                    source.image.pixels.foreach_get(pixels)
                    mean = pixels.reshape(-1, source.image.channels)[:, :3].mean(0)
                    # Byte images are already sRGB encoded; do not encode twice.
                    out[material.name] = {'name': material.name, 'srgb': [int(round(float(v) * 255)) for v in mean]} \
                        if not source.image.is_float else {'name': material.name, 'srgb': [_srgb(float(v)) for v in mean]}
                    continue
            out[material.name] = {'name': material.name, 'srgb': [_srgb(v) for v in color]}
    return [out[name] for name in sorted(out)][:24]


def pose_clearance(bpy, objects, armatures, poses):
    """Each pose must deform the meshes without making separate parts newly intersect."""
    import math
    import numpy as np
    from mathutils import Euler
    from mathutils.bvhtree import BVHTree
    require(len(armatures) == 1, 'S5 needs exactly one armature in the master collection')
    rig = armatures[0]
    meshes = [o for o in objects if o.type == 'MESH']

    def sample():
        bpy.context.view_layer.update()
        depsgraph = bpy.context.evaluated_depsgraph_get()
        trees, points = {}, {}
        for obj in meshes:
            evaluated = obj.evaluated_get(depsgraph)
            mesh = evaluated.to_mesh()
            try:
                mesh.calc_loop_triangles()
                co = [evaluated.matrix_world @ v.co for v in mesh.vertices]
                trees[obj.name] = BVHTree.FromPolygons(co, [tuple(t.vertices) for t in mesh.loop_triangles])
                points[obj.name] = np.array([list(c) for c in co])
            finally:
                evaluated.to_mesh_clear()
        names = sorted(trees)
        hits = {(a, b) for i, a in enumerate(names) for b in names[i + 1:] if trees[a].overlap(trees[b])}
        return hits, points

    saved = {b.name: (b.rotation_mode, b.rotation_euler.copy()) for b in rig.pose.bones}
    saved_position, rig.data.pose_position = rig.data.pose_position, 'POSE'
    rows = []
    try:
        for bone in rig.pose.bones:
            bone.rotation_mode, bone.rotation_euler = 'XYZ', (0, 0, 0)
        rest_hits, rest = sample()
        for pose in poses:
            unknown = sorted(set(pose['bones']) - set(rig.pose.bones.keys()))
            require(not unknown, f"Pose {pose['name']}: unknown bones {unknown}")
            for bone in rig.pose.bones:
                bone.rotation_euler = Euler([math.radians(a) for a in pose['bones'].get(bone.name, (0, 0, 0))])
            hits, points = sample()
            moved = max(float(np.abs(points[n] - rest[n]).max()) if points[n].shape == rest[n].shape else math.inf
                        for n in rest)
            new = sorted(hits - rest_hits)
            rows.append({'name': pose['name'], 'max_displacement_m': moved, 'new_intersections': new,
                         'passed': moved > 1e-4 and not new})
    finally:
        for bone in rig.pose.bones:
            mode, rotation = saved[bone.name]
            bone.rotation_euler, bone.rotation_mode = rotation, mode
        rig.data.pose_position = saved_position
        bpy.context.view_layer.update()
    return {'passed': all(r['passed'] for r in rows), 'poses': rows,
            'scope': 'new intersections between separate parts; self-intersection inside one mesh is not tested'}


def evidence(bpy, job):
    """Write this rung's evidence into job['out'] from the opened .blend."""
    from visual_asset_engine.construction import render_views
    out, asset_id, rung = Path(job['out']), job['asset_id'], job['rung']
    needed = rungs.GATES[rung]
    bpy.ops.wm.open_mainfile(filepath=job['blend'], load_ui=False, use_scripts=False)
    objects, armatures = asset_objects(bpy, asset_id)
    names = [o.name for o in objects]
    roles = {name: job['roles'][name] for name in names if name in job['roles']}
    geometry_report(objects, roles, out / 'geometry_report.json')
    if 'uv_audit' in needed:
        (out / 'uv_audit.json').write_text(json.dumps(uv_report(objects, job['audit_resolution']), indent=1),
                                           encoding='utf-8')
    if 'pose_clearance' in needed:
        (out / 'pose_clearance.json').write_text(
            json.dumps(pose_clearance(bpy, objects, armatures, job['poses']), indent=1), encoding='utf-8')
    views, resolution = list(SHEET_VIEWS), job['resolution']
    render_views.run(str(out), mode='clay', res=resolution, names=names, views=views)
    if 'bible_sheet' not in needed:
        return
    render_views.run(str(out), mode='shaded', res=resolution, names=names, views=views, samples=job['samples'])
    low, high = world_bounds(bpy, objects)
    detail = [n for n in job['detail'] if n in names]
    require(len(detail) == len(job['detail']), 'Every --detail object must be visible geometry of this asset')
    # Without a named detail object, frame the top quarter (the head of an upright character).
    focus = detail or [[low[0], low[1], high[2] - (high[2] - low[2]) * 0.25], high]
    close = out / 'detail'
    render_views.run(str(close), mode='shaded', res=resolution, names=names, views=['front'], focus=focus,
                     samples=job['samples'])
    shutil.copyfile(close / 'shaded_front.png', out / 'face.png')
    shutil.rmtree(close)
    triangles = 0
    depsgraph = bpy.context.evaluated_depsgraph_get()
    for obj in objects:
        evaluated = obj.evaluated_get(depsgraph)
        mesh = evaluated.to_mesh()
        mesh.calc_loop_triangles()
        triangles += len(mesh.loop_triangles)
        evaluated.to_mesh_clear()
    audit = json.loads((out / 'uv_audit.json').read_text(encoding='utf-8'))['objects']
    fill = sum(row['fill'] for row in audit.values()) / len(audit) if audit else 0.0
    (out / 'bible.json').write_text(json.dumps({
        'asset_id': asset_id, 'rung': rung, 'tris': triangles, 'uv_fill': fill,
        'height_m': high[2] - low[2], 'sha256': job['blend_sha256'], 'materials': swatches(objects),
    }, indent=1), encoding='utf-8')


def scaffold(bpy, job):
    bpy.ops.wm.open_mainfile(filepath=job['blend'], load_ui=False, use_scripts=False)
    moved = organize(bpy, job['asset_id'])
    bpy.ops.wm.save_as_mainfile(filepath=job['output'], copy=True, compress=False)
    return {'objects_filed': moved}


def sculpt(bpy, job):
    bpy.ops.wm.open_mainfile(filepath=job['blend'], load_ui=False, use_scripts=False)
    applied = []
    for stroke in job['strokes']:
        obj = bpy.data.objects.get(stroke['object'])
        require(obj is not None, 'No object named ' + stroke['object'])
        require(obj.data.users == 1, f'{obj.name} shares its mesh with other objects; make it single-user first')
        options = {k: stroke[k] for k in ('strength', 'delta', 'iterations') if k in stroke}
        moved = rungs.apply_brush(obj, stroke['kind'], stroke['center'], stroke['radius'], **options)
        require(moved, f"A {stroke['kind']} stroke on {obj.name} touched no vertex")
        applied.append({'object': obj.name, 'kind': stroke['kind'], 'vertices_moved': moved})
    bpy.ops.wm.save_as_mainfile(filepath=job['output'], copy=True, compress=False)
    return {'strokes': applied}
