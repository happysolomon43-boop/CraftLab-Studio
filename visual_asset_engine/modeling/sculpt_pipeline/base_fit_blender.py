"""Blender side of `base-fit`: read the base, apply the fit, save, and verify the saved file.

Every function takes `bpy` so importing this module never requires Blender.
"""
import numpy as np

from visual_asset_engine.construction.contracts import require

from . import base_fit


def _coords(collection):
    flat = np.empty(len(collection) * 3, np.float32)
    collection.foreach_get('co', flat)
    return flat.reshape(-1, 3).astype(float)


def _to_world(matrix, points):
    m = np.array(matrix, float)
    return points @ m[:3, :3].T + m[:3, 3]


def _to_local(matrix, points):
    m = np.array(matrix, float)
    return (points - m[:3, 3]) @ np.linalg.inv(m[:3, :3]).T


def _objects(bpy):
    """The twelve base meshes and the rig; anything else in the file is reported, not fitted."""
    meshes = {name: bpy.data.objects.get(name) for name in base_fit.PARTS}
    missing = sorted(n for n, o in meshes.items() if o is None or o.type != 'MESH')
    require(not missing, 'The base lacks meshes: ' + ', '.join(missing))
    rigs = [o for o in bpy.data.objects
            if o.type == 'ARMATURE' and set(base_fit.REQUIRED_JOINTS) <= {b.name for b in o.data.bones}]
    require(len(rigs) == 1, 'The base needs exactly one rig with the ARKit joints')
    return meshes, rigs[0]


def read_base(bpy):
    """World-space rest vertices, triangles and joint positions."""
    meshes, rig = _objects(bpy)
    parts, triangles = {}, {}
    for name, obj in meshes.items():
        obj.data.calc_loop_triangles()
        parts[name] = _to_world(obj.matrix_world, _coords(obj.data.vertices))
        triangles[name] = np.array([t.vertices[:] for t in obj.data.loop_triangles], int)
    bones = {b.name: (_to_world(rig.matrix_world, np.array([b.head_local]))[0],
                      _to_world(rig.matrix_world, np.array([b.tail_local]))[0]) for b in rig.data.bones}
    return parts, triangles, {n: h for n, (h, _) in bones.items()}, bones


def _fit_meshes(bpy, fit):
    meshes, _ = _objects(bpy)
    done = set()
    for name, obj in meshes.items():
        require(obj.data.name not in done, 'Base parts must not share mesh data')
        done.add(obj.data.name)
        keys = obj.data.shape_keys
        blocks = [obj.data.vertices] + ([k.data for k in keys.key_blocks] if keys else [])
        # Read everything first: writing the basis key also moves the mesh vertices.
        sources = [_coords(block) for block in blocks]
        for block, points in zip(blocks, sources):
            moved = _to_local(obj.matrix_world, fit.mesh(name, _to_world(obj.matrix_world, points)))
            block.foreach_set('co', moved.astype(np.float32).ravel())
        obj.data.update()


def _fit_rig(bpy, fit, bones):
    _, rig = _objects(bpy)
    fitted = base_fit.fit_bones(fit, bones)
    rig.hide_set(False)
    rig.hide_viewport = False
    bpy.context.view_layer.objects.active = rig
    bpy.ops.object.mode_set(mode='EDIT')
    try:
        inverse = rig.matrix_world.inverted()
        from mathutils import Vector
        for bone in rig.data.edit_bones:
            head, tail = fitted[bone.name]
            bone.head = inverse @ Vector(head.tolist())
            bone.tail = inverse @ Vector(tail.tolist())
    finally:
        bpy.ops.object.mode_set(mode='OBJECT')


def _fcurves(action):
    """Legacy actions expose `fcurves`; slotted (5.x) actions nest them in channelbags."""
    layers = getattr(action, 'layers', None)
    if layers:
        for layer in layers:
            for strip in layer.strips:
                for bag in strip.channelbags:
                    yield from bag.fcurves
    else:
        yield from getattr(action, 'fcurves', ())


def scale_translations(bpy, factor):
    """Rotations carry over unchanged; bone translations (squats, root travel) must scale."""
    count = 0
    for action in bpy.data.actions:
        for curve in _fcurves(action):
            if curve.data_path.startswith('pose.bones[') and curve.data_path.endswith('.location'):
                for point in curve.keyframe_points:
                    for handle in (point.co, point.handle_left, point.handle_right):
                        handle[1] *= factor
                curve.update()
                count += 1
    return count


def fit_file(bpy, job):
    bpy.ops.wm.open_mainfile(filepath=job['blend'], load_ui=False, use_scripts=False)
    parts, triangles, joints, bones = read_base(bpy)
    spec = job['spec']
    fit, solution = base_fit.solve(spec, parts, joints)
    _fit_meshes(bpy, fit)
    _fit_rig(bpy, fit, bones)
    # Pose translations follow the legs, which is what a squat or root move depends on.
    curves = scale_translations(bpy, float(fit.z(fit.m.hip)) / fit.m.hip * fit.scale)
    for name in base_fit.PARTS:
        bpy.data.objects[name]['studio_base_id'] = spec['base_id']
    bpy.ops.wm.save_as_mainfile(filepath=job['output'], copy=True, compress=False)
    # Judge what was actually written, not what was computed.
    bpy.ops.wm.open_mainfile(filepath=job['output'], load_ui=False, use_scripts=False)
    fitted = read_base(bpy)[0]
    extras = sorted(o.name for o in bpy.data.objects if o.type == 'MESH' and o.name not in base_fit.PARTS)
    return {**solution, 'translation_curves_scaled': curves, 'unfitted_meshes': extras,
            'verification': base_fit.verify(fit, parts, fitted, triangles, spec['height_m'])}
