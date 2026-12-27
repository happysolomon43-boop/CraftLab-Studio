"""Blender side of the rung commands: organise collections, sculpt, and produce gate evidence.

Every function takes `bpy` so importing this module never requires Blender.
"""
import hashlib
import json
import re
import shutil
from pathlib import Path

from visual_asset_engine.construction.contracts import require

from . import rung_checks, rungs

SHEET_VIEWS = ('front', 'right', 'back', 'three_quarter_left')
_RENDERABLE = ('MESH', 'CURVE', 'SURFACE', 'FONT', 'META')
_EXPRESSION = re.compile(r'expr_([a-z0-9_]{1,32})')
MAX_EXPRESSIONS = 6
# Share of an object's triangles that may newly self-intersect at an extreme pose (joint creases do a little).
SELF_INTERSECTION_SHARE = 0.01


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


def geometry_report(objects, roles, out_path, extra_errors=()):
    from visual_asset_engine.construction import check_geometry
    report = check_geometry.run(spec={'units': 'm', 'ground': False, 'geometry_roles': roles},
                                names=[o.name for o in objects], out_path=None, verbose=False)
    report['errors'].extend(extra_errors)
    report['summary']['errors'] = len(report['errors'])
    Path(out_path).write_text(json.dumps(report, indent=1), encoding='utf-8')
    return report


def uv_report(objects, roles, resolution):
    from visual_asset_engine import uv_bake
    rows, failures = {}, []
    for obj in objects:
        # Strand hair and volumes are not surfaces that get texture atlases.
        if obj.type != 'MESH' and roles.get(obj.name) in ('hair', 'volume'):
            continue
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
        trees, points, folds, counts = {}, {}, {}, {}
        for obj in meshes:
            evaluated = obj.evaluated_get(depsgraph)
            mesh = evaluated.to_mesh()
            try:
                mesh.calc_loop_triangles()
                co = [evaluated.matrix_world @ v.co for v in mesh.vertices]
                faces = [tuple(t.vertices) for t in mesh.loop_triangles]
                trees[obj.name] = BVHTree.FromPolygons(co, faces)
                corners = [set(f) for f in faces]
                # Neighbouring triangles always touch; only pairs without a shared vertex are folds.
                folds[obj.name] = {(i, j) for i, j in trees[obj.name].overlap(trees[obj.name])
                                   if i < j and not corners[i] & corners[j]}
                counts[obj.name] = len(faces)
                points[obj.name] = np.array([list(c) for c in co])
            finally:
                evaluated.to_mesh_clear()
        names = sorted(trees)
        hits = {(a, b) for i, a in enumerate(names) for b in names[i + 1:] if trees[a].overlap(trees[b])}
        return hits, points, folds, counts

    saved = {b.name: (b.rotation_mode, b.rotation_euler.copy()) for b in rig.pose.bones}
    saved_position, rig.data.pose_position = rig.data.pose_position, 'POSE'
    rows = []
    try:
        for bone in rig.pose.bones:
            bone.rotation_mode, bone.rotation_euler = 'XYZ', (0, 0, 0)
        rest_hits, rest, rest_folds, _ = sample()
        for pose in poses:
            unknown = sorted(set(pose['bones']) - set(rig.pose.bones.keys()))
            require(not unknown, f"Pose {pose['name']}: unknown bones {unknown}")
            for bone in rig.pose.bones:
                bone.rotation_euler = Euler([math.radians(a) for a in pose['bones'].get(bone.name, (0, 0, 0))])
            hits, points, folds, counts = sample()
            moved = max(float(np.abs(points[n] - rest[n]).max()) if points[n].shape == rest[n].shape else math.inf
                        for n in rest)
            new = sorted(hits - rest_hits)
            folded = {n: len({i for pair in folds[n] - rest_folds.get(n, set()) for i in pair}) / max(counts[n], 1)
                      for n in folds}
            folded = {n: share for n, share in folded.items() if share > 0}
            rows.append({'name': pose['name'], 'max_displacement_m': moved, 'new_intersections': new,
                         'self_intersection_share': folded,
                         'passed': moved > 1e-4 and not new
                         and all(share <= SELF_INTERSECTION_SHARE for share in folded.values())})
    finally:
        for bone in rig.pose.bones:
            mode, rotation = saved[bone.name]
            bone.rotation_euler, bone.rotation_mode = rotation, mode
        rig.data.pose_position = saved_position
        bpy.context.view_layer.update()
    return {'passed': all(r['passed'] for r in rows), 'poses': rows,
            'scope': f'new intersections between parts, and new self-intersection above '
                     f'{SELF_INTERSECTION_SHARE:.0%} of a mesh'}


def bake_report(bpy, objects, roles, out, resolution, samples, sources):
    """Cycles PBR bakes per surface; `sources` maps a low mesh to the high sculpt it is baked from."""
    from visual_asset_engine import uv_bake
    names = {o.name for o in objects}
    unknown = sorted(set(sources) - names)
    require(not unknown, 'Bake targets are not geometry of this asset: ' + ', '.join(unknown))
    rows, failures = {}, []
    for index, obj in enumerate(objects):
        if obj.type != 'MESH':
            if roles.get(obj.name) not in ('hair', 'volume'):
                failures.append(f'{obj.name}: only meshes can be baked')
            continue
        high = None
        if obj.name in sources:
            high = bpy.data.objects.get(sources[obj.name])
            require(high is not None and high.type == 'MESH' and high.name not in names,
                    'A bake source is a separate high-resolution mesh, hidden from the asset')
            high.hide_viewport = high.hide_render = False
            if high.name not in bpy.context.view_layer.objects:
                bpy.context.scene.collection.objects.link(high)
            high.hide_set(False)
        layers = obj.data.uv_layers
        if layers.get(uv_bake._UV) is None and layers.active is not None:
            layers.active.name = uv_bake._UV          # in memory only; this .blend is never saved
        folder = out / 'bakes' / f"{index:02d}_{re.sub(r'[^A-Za-z0-9_-]', '_', obj.name)[:48]}"
        maps = uv_bake.MAPS[:4] + (('displacement',) if high else ())
        try:
            written = uv_bake.bake(obj, folder, maps=maps, resolution=resolution, high=high, samples=samples)
        except (ValueError, RuntimeError) as exc:
            failures.append(f'{obj.name}: {exc}')
            continue
        finally:
            if high is not None:
                high.hide_render = True
        rows[obj.name] = {'source': high.name if high else obj.name, 'files': {
            f'{folder.name}/{name}': hashlib.sha256((folder / name).read_bytes()).hexdigest()
            for files in written.values() for name in files}}
    return {'passed': not failures, 'failures': failures, 'resolution': resolution, 'objects': rows}


def expression_keys(objects):
    """`{name: [key blocks]}` for every `expr_<name>` shape key on the asset."""
    found = {}
    for obj in objects:
        keys = getattr(obj.data, 'shape_keys', None)
        for block in keys.key_blocks if keys else ():
            match = _EXPRESSION.fullmatch(block.name)
            if match:
                found.setdefault(match[1], []).append(block)
    return found


def expression_strip(bpy, objects, out, names, focus, resolution, samples):
    """One close-up per `expr_<name>` shape key, for the Identity Bible."""
    from visual_asset_engine.construction import render_views
    found = expression_keys(objects)
    saved = {block: block.value for blocks in found.values() for block in blocks}
    work = out / 'expressions'
    try:
        for name in sorted(found)[:MAX_EXPRESSIONS]:
            for block in saved:
                block.value = 0.0
            for block in found[name]:
                block.value = 1.0
            render_views.run(str(work), mode='shaded', res=resolution, names=names, views=['front'], focus=focus,
                             samples=samples)
            shutil.copyfile(work / 'shaded_front.png', out / f'expr_{name}.png')
    finally:
        for block, value in saved.items():
            block.value = value
        shutil.rmtree(work, ignore_errors=True)
    return sorted(found)[:MAX_EXPRESSIONS]


def evidence(bpy, job):
    """Write this rung's evidence into job['out'] from the opened .blend."""
    from visual_asset_engine.construction import render_views
    out, asset_id, rung = Path(job['out']), job['asset_id'], job['rung']
    needed = rungs.GATES[rung]
    bpy.ops.wm.open_mainfile(filepath=job['blend'], load_ui=False, use_scripts=False)
    objects, armatures = asset_objects(bpy, asset_id)
    names = [o.name for o in objects]
    # Identity is judged on the neutral face, whatever expression the file was saved in.
    for blocks in expression_keys(objects).values():
        for block in blocks:
            block.value = 0.0
    bpy.context.view_layer.update()
    roles = rung_checks.object_roles(objects, job['parts'])
    low, high = world_bounds(bpy, objects)
    geometry_report(objects, roles, out / 'geometry_report.json',
                    rung_checks.coverage_errors(rung, job['parts'], objects, high[2] - low[2], job['height_m']))

    def report(name, data):
        (out / f'{name}.json').write_text(json.dumps(data, indent=1), encoding='utf-8')

    if 'uv_audit' in needed:
        report('uv_audit', uv_report(objects, roles, job['audit_resolution']))
    if 'topology_audit' in needed:
        report('topology_audit', rung_checks.topology_report(objects, roles))
    if 'fit_report' in needed:
        report('fit_report', rung_checks.fit_report(bpy, objects, roles))
    if 'pose_clearance' in needed:
        (out / 'pose_clearance.json').write_text(
            json.dumps(pose_clearance(bpy, objects, armatures, job['poses']), indent=1), encoding='utf-8')
    views, resolution = list(SHEET_VIEWS), job['resolution']
    render_views.run(str(out), mode='clay', res=resolution, names=names, views=views)
    if 'bible_sheet' not in needed:
        return
    render_views.run(str(out), mode='shaded', res=resolution, names=names, views=views, samples=job['samples'])
    detail = [n for n in job['detail'] if n in names]
    require(len(detail) == len(job['detail']), 'Every --detail object must be visible geometry of this asset')
    # Without a named detail object, frame the top quarter (the head of an upright character).
    focus = detail or [[low[0], low[1], high[2] - (high[2] - low[2]) * 0.25], high]
    close = out / 'detail'
    render_views.run(str(close), mode='shaded', res=resolution, names=names, views=['front'], focus=focus,
                     samples=job['samples'])
    shutil.copyfile(close / 'shaded_front.png', out / 'face.png')
    shutil.rmtree(close)
    expression_strip(bpy, objects, out, names, focus, resolution, job['samples'])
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
    report('bible', {'asset_id': asset_id, 'rung': rung, 'tris': triangles, 'uv_fill': fill,
                     'height_m': high[2] - low[2], 'sha256': job['blend_sha256'], 'materials': swatches(objects)})
    report('bake_report', bake_report(bpy, objects, roles, out, job['bake_resolution'], job['samples'],
                                      job['bake_from']))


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
