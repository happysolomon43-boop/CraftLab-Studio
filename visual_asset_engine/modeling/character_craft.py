"""Anatomical 3D faces and grooming in Blender: meshes, materials, rig and the live audits.

``face_geometry`` and ``groom_geometry`` do the shape work in NumPy; this module turns those records
into objects, rigs them and measures the result. ``bpy`` is imported inside the
functions, so specs and geometry stay usable without Blender.

Everything is built in head space: metres, facing ``-Y``, origin at the head's
centre, objects parented to one armature with identity transforms.

The rig performs speech and expression with ARKit-named shape keys, the jaw and
tongue with bones, and blinks with shape keys that close exactly over the
cornea. Declare ``BONE_CHANNELS`` when baking a performance for it.
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass, field

import numpy as np

from studio_core.actor_contract import check_face_record
from visual_asset_engine.modeling import face_geometry as F
from visual_asset_engine.modeling import groom_geometry as G

FACE_SCHEMA = 'face-rig-spec/v1'
BONE_CHANNELS = ('jaw', 'tongue')          # how this rig wants facial.bake() called
META = 'studio_face'                       # custom property holding the audit's vertex indices
GAZE_DISTANCE = 0.6
DEFAULT_SPEC = {'schema': FACE_SCHEMA, 'face_mode': 'anatomical_3d', 'proportions': {},
                'eye_radius_m': F.EYE_RADIUS, 'iris_color': '#4d7386', 'skin_tone': '#c48e74',
                'lip_color': '#a9565a'}


def _need(condition, message):
    if not condition:
        raise ValueError(message)


def _bpy():
    import bpy
    return bpy


def validate_face_spec(spec):
    """A complete ``face-rig-spec/v1``; missing fields take the defaults, unknown ones are refused."""
    _need(isinstance(spec, dict), 'A face spec is an object')
    check_face_record(spec)
    unknown = sorted(set(spec) - set(DEFAULT_SPEC))
    _need(not unknown, 'unknown face spec field(s): ' + ', '.join(unknown))
    out = {**DEFAULT_SPEC, **spec}
    _need(out['schema'] == FACE_SCHEMA, f'Expected schema {FACE_SCHEMA}')
    _need(out['face_mode'] in ('anatomical_3d', 'hybrid_2d_3d'), 'An anatomical face needs a 3D face_mode')
    radius = out['eye_radius_m']
    _need(type(radius) in (int, float) and F.EYE_RADIUS_RANGE[0] <= radius <= F.EYE_RADIUS_RANGE[1],
          'eye_radius_m is 0.008..0.0125')
    for key in ('iris_color', 'skin_tone', 'lip_color'):
        value = out[key]
        _need(isinstance(value, str) and len(value) == 7 and value[0] == '#'
              and all(c in '0123456789abcdefABCDEF' for c in value[1:]), f'{key} is #rrggbb')
    out['proportions'] = F.Proportions.from_dict(out['proportions']).to_dict()
    return out


# ---- the plan's two cutting steps, usable on any closed head ------------------------------
@dataclass
class SocketMeta:
    centres: dict
    rims: dict
    margins: dict
    rings: dict
    eye_radius: float


@dataclass
class OralMeta:
    mouth_rim: list
    lip_side: list
    front_of_teeth_y: float
    teeth_upper: object
    teeth_lower: object
    tongue: object


def _compact(name, vertices, faces, regions):
    used = sorted({i for face in faces for i in face})
    renumber = {old: new for new, old in enumerate(used)}
    mesh = F.Mesh(name, np.array([vertices[i] for i in used]),
                  [tuple(renumber[i] for i in face) for face in faces], list(regions))
    return mesh, renumber


def _proportions_of(value):
    return value if isinstance(value, F.Proportions) else F.Proportions.from_dict(value)


def carve_eye_sockets_and_lids(head_mesh, eye_centers, eye_radii, *, proportions=None):
    """Cut two recessed orbits with thick lids into a closed head. Returns ``(mesh, SocketMeta)``."""
    p = _proportions_of(proportions)
    surface = F.Surface.from_mesh(head_mesh.vertices, head_mesh.faces)
    vertices, faces = list(surface.vertices), list(surface.faces)
    regions = list(head_mesh.regions) or ['skin'] * len(faces)
    radii = eye_radii if isinstance(eye_radii, dict) else {side: eye_radii for side in F.SIDES}
    _need(set(eye_centers) == set(F.SIDES) == set(radii), 'eye_centers and eye_radii are keyed L and R')
    _need(len(set(radii.values())) == 1, 'Both eyes share one radius')
    centres = {side: np.asarray(eye_centers[side], float) for side in F.SIDES}
    orbits = {side: F._orbit(surface, p, vertices, faces, regions, side, centres[side], radii[side])
              for side in F.SIDES}
    mesh, renumber = _compact(head_mesh.name, vertices, faces, regions)
    index = lambda seq: [renumber[i] for i in seq if i in renumber]
    meta = SocketMeta(centres, {s: index(o['rim']) for s, o in orbits.items()},
                      {(s, lid): index(o['margins'][lid]) for s, o in orbits.items() for lid in ('upper', 'lower')},
                      {s: [index(ring) for ring in o['rings']] for s, o in orbits.items()}, radii['L'])
    return mesh, meta


def build_oral_cavity(head_mesh, mouth_bounds, *, proportions=None):
    """Cut the lips and weld a hollow mouth behind them. ``mouth_bounds`` is ``(centre_z, half_width)``."""
    base = _proportions_of(proportions).to_dict()
    p = F.Proportions.from_dict({**base, 'mouth_z': float(mouth_bounds[0]), 'mouth_half_width': float(mouth_bounds[1])})
    surface = F.Surface.from_mesh(head_mesh.vertices, head_mesh.faces)
    vertices, faces = list(surface.vertices), list(surface.faces)
    regions = list(head_mesh.regions) or ['skin'] * len(faces)
    mouth = F._mouth(surface, p, vertices, faces, regions)
    mesh, renumber = _compact(head_mesh.name, vertices, faces, regions)
    front = float(surface.front_y(0.0, p.mouth_z)) + 0.0085
    meta = OralMeta([renumber[i] for i in mouth['margin']], mouth['side'], front,
                    F._arch('TEETH_Upper', p, True, front), F._arch('TEETH_Lower', p, False, front),
                    F._tongue(p, front))
    return mesh, meta


# ---- materials ------------------------------------------------------------------------------
def _shader(material):
    return next(n for n in material.node_tree.nodes if n.type == 'BSDF_PRINCIPLED')


def _set_inputs(material, **values):
    shader = _shader(material)
    for name, value in values.items():
        shader.inputs[name.replace('_', ' ')].default_value = value
    return material


def _iris_material(bpy, name, colour):
    """Radial stroma fibres, a warm collarette round the pupil and a dark limbal ring."""
    from look_engine import color as C
    from look_engine import materials as M

    base = C.hex_to_linear(colour)
    made = M.build_principled(bpy, name, base, roughness=.32)
    tree = made.node_tree
    uv = M._node(tree, 'ShaderNodeUVMap', uv_map='UVMap').outputs['UV']
    parts = M._node(tree, 'ShaderNodeSeparateXYZ', {0: uv}).outputs
    around = M._maths(tree, 'MULTIPLY', parts[0], 2 * math.pi)
    circle = M._node(tree, 'ShaderNodeCombineXYZ', {
        'X': M._maths(tree, 'MULTIPLY', M._maths(tree, 'COSINE', around), 9.0),
        'Y': M._maths(tree, 'MULTIPLY', M._maths(tree, 'SINE', around), 9.0),
        'Z': M._maths(tree, 'MULTIPLY', parts[1], 1.2)}).outputs[0]
    fibres = M._node(tree, 'ShaderNodeTexNoise', {'Vector': circle, 'Scale': 1.6, 'Detail': 4.0}).outputs['Fac']
    fibres = M._node(tree, 'ShaderNodeMapRange', {'Value': fibres, 'From Min': .35, 'From Max': .65}).outputs[0]
    shade = lambda k: (*(min(1.0, c * k) for c in base), 1.0)
    colour_out = M._mix_colour(tree, fibres, shade(.55), shade(1.7))
    collar = M._node(tree, 'ShaderNodeMapRange', {'Value': parts[1], 'From Min': .12, 'From Max': .42,
                                                  'To Min': 1.0, 'To Max': 0.0}).outputs[0]
    colour_out = M._mix_colour(tree, collar, colour_out, (0.23, 0.13, 0.035, 1.0))
    limbus = M._node(tree, 'ShaderNodeMapRange', {'Value': parts[1], 'From Min': .72, 'From Max': 1.0}).outputs[0]
    colour_out = M._mix_colour(tree, limbus, colour_out, shade(.16))
    tree.links.new(colour_out, _shader(made).inputs['Base Color'])
    return made


def _sclera_material(bpy, name):
    from look_engine import materials as M

    made = M.build_principled(bpy, name, (0.72, 0.68, 0.65), roughness=.3, sss=.12)
    _set_inputs(made, Subsurface_Scale=.002)
    tree = made.node_tree
    uv = M._node(tree, 'ShaderNodeUVMap', uv_map='UVMap').outputs['UV']
    distance = M._node(tree, 'ShaderNodeSeparateXYZ', {0: uv}).outputs[1]      # 1 at the limbus, rising outward
    limbal = M._node(tree, 'ShaderNodeMapRange', {'Value': distance, 'From Min': 1.0, 'From Max': 1.3}).outputs[0]
    tree.links.new(M._mix_colour(tree, limbal, (0.22, 0.18, 0.17, 1.0), (0.72, 0.68, 0.65, 1.0)),
                   _shader(made).inputs['Base Color'])
    return made


def _wet_shell(bpy, name, ior, roughness, coat):
    from look_engine import materials as M

    made = M.build_principled(bpy, name, (1.0, 1.0, 1.0), roughness=roughness, ior=ior, coat=coat, transmission=1.0)
    _set_inputs(made, Coat_Roughness=roughness)
    return made


def face_materials(spec, prefix=''):
    """One material per surface kind, keyed by the region labels the geometry carries."""
    from look_engine import color as C
    from look_engine import materials as M

    bpy = _bpy()
    skin = M.build_skin_shader(bpy, prefix + 'M_skin', spec['skin_tone'])
    lip = M.build_skin_shader(bpy, prefix + 'M_lip', spec['lip_color'], pore_depth_m=.00006, oiliness=.3)
    for material in (skin, lip):
        _set_inputs(material, Subsurface_Scale=.001)      # thin lids over a dark socket turn grey with more
    mucosa = M.build_principled(bpy, prefix + 'M_mucosa', (0.30, 0.09, 0.08), roughness=.25, sss=.3)
    oral = M.build_principled(bpy, prefix + 'M_oral', (0.09, 0.012, 0.014), roughness=.45, sss=.2)
    enamel = M.build_principled(bpy, prefix + 'M_enamel', (0.66, 0.60, 0.48), roughness=.22, sss=.25, coat=.3)
    gum = M.build_principled(bpy, prefix + 'M_gum', (0.33, 0.085, 0.09), roughness=.3, sss=.3)
    tongue = M.build_principled(bpy, prefix + 'M_tongue', (0.36, 0.09, 0.095), roughness=.42, sss=.35)
    for material in (mucosa, oral, enamel, gum, tongue):
        _set_inputs(material, Subsurface_Scale=.003)
    pupil = M.build_principled(bpy, prefix + 'M_pupil', (0.001, 0.001, 0.001), roughness=.6)
    _set_inputs(pupil, Specular_IOR_Level=0.0)
    return {'skin': skin, 'orbit': skin, 'lid': skin, 'lip': lip, 'margin': mucosa, 'socket': mucosa,
            'lip_inner': oral, 'mouth': oral, 'tooth': enamel, 'gingiva': gum, 'tongue': tongue,
            'sclera': _sclera_material(bpy, prefix + 'M_sclera'),
            'iris': _iris_material(bpy, prefix + 'M_iris', spec['iris_color']), 'pupil': pupil,
            'cornea': _wet_shell(bpy, prefix + 'M_cornea', 1.376, .02, 1.0),
            'tear': _wet_shell(bpy, prefix + 'M_tear', 1.333, .01, 0.0)}


# ---- objects ----------------------------------------------------------------------------------
def make_object(mesh, collection, materials, *, name=None):
    """A Blender object with the record's geometry, materials, UVs, weights and shape keys."""
    bpy = _bpy()
    name = name or mesh.name
    data = bpy.data.meshes.new(name)
    data.from_pydata([tuple(v) for v in np.asarray(mesh.vertices).tolist()], [], [list(f) for f in mesh.faces])
    data.update()
    ob = bpy.data.objects.new(name, data)
    collection.objects.link(ob)
    slots, index = [], []
    for region in mesh.regions:
        material = materials[region]
        if material not in slots:
            slots.append(material)
        index.append(slots.index(material))
    for material in slots:
        data.materials.append(material)
    data.polygons.foreach_set('material_index', index)
    data.polygons.foreach_set('use_smooth', [True] * len(data.polygons))
    if mesh.uvs is not None:
        layer = data.uv_layers.new(name='UVMap')
        layer.data.foreach_set('uv', np.concatenate(F.loop_uvs(mesh)).astype(np.float32).ravel())
    for group, weights in mesh.groups.items():
        made = ob.vertex_groups.new(name=group)
        for vertex, weight in weights.items():
            made.add([vertex], weight, 'REPLACE')
    if mesh.shapes:
        ob.shape_key_add(name='Basis', from_mix=False)
        for shape in sorted(mesh.shapes):
            key = ob.shape_key_add(name=shape, from_mix=False)
            key.value = 0.0                                # Blender 5 adds keys fully on
            key.data.foreach_set('co', (np.asarray(mesh.vertices) + mesh.shapes[shape]).astype(np.float32).ravel())
    data.update()
    return ob


def _drive(owner, path, variables, expression=None, index=-1):
    """A math-only driver: the publication rules accept it and it never reads the clock."""
    curve = owner.driver_add(path, index) if index >= 0 else owner.driver_add(path)
    driver = curve.driver
    for name, kind, target in variables:
        variable = driver.variables.new()
        variable.name, variable.type = name, kind
        for attribute, value in target.items():
            setattr(variable.targets[0], attribute, value)
    if expression is None:
        driver.type = 'AVERAGE'
    else:
        driver.type, driver.expression = 'SCRIPTED', expression
    return curve


def _follow_shape(follower, leader, shape):
    """Make one object's shape key copy another's, so the face stays in one piece."""
    block = follower.data.shape_keys.key_blocks[shape]
    _drive(block, 'value', [('v', 'SINGLE_PROP', {'id_type': 'KEY', 'id': leader.data.shape_keys,
                                                  'data_path': f'key_blocks["{shape}"].value'})])


def _bones(head):
    """``name -> (parent, head, tail)``; every bone points forward so its X axis is the character's left."""
    ahead = lambda p, length: (p[0], p[1] - length, p[2])
    hinge = F.JAW_HINGE
    bones = {'DEF_head': (None, (0.0, 0.0, 0.0), ahead((0.0, 0.0, 0.0), 0.03)),
             'DEF_jaw': ('DEF_head', hinge, ahead(hinge, 0.045))}
    joints = head.landmarks['tongue_joints']
    parent = 'DEF_jaw'
    for number in range(3):
        name = f'DEF_tongue_0{number + 1}'
        bones[name] = (parent, joints[number], joints[number + 1])
        parent = name
    for side in F.SIDES:
        centre = tuple(float(v) for v in head.eye_centres[side])
        bones[f'DEF_eye.{side}'] = ('DEF_head', centre, ahead(centre, 0.018))
        for lid in ('upper', 'lower'):
            bones[f'DEF_eyelid_{lid}.{side}'] = ('DEF_head', centre, ahead(centre, 0.015))
    middle = (head.eye_centres['L'] + head.eye_centres['R']) / 2
    target = (float(middle[0]), float(middle[1]) - GAZE_DISTANCE, float(middle[2]))
    bones['CTRL_eye_target'] = ('DEF_head', target, ahead(target, 0.03))
    return bones


def _armature(head, collection, name):
    bpy = _bpy()
    data = bpy.data.armatures.new(name)
    rig = bpy.data.objects.new(name, data)
    collection.objects.link(rig)
    view = bpy.context.view_layer
    view.objects.active = rig
    rig.select_set(True)
    bpy.ops.object.mode_set(mode='EDIT')
    for bone_name, (parent, start, end) in _bones(head).items():
        bone = data.edit_bones.new(bone_name)
        bone.head, bone.tail = start, end
        bone.align_roll((0.0, 0.0, -1.0))          # local Z down, so local X is the character's left
        if parent:
            bone.parent = data.edit_bones[parent]
    bpy.ops.object.mode_set(mode='OBJECT')
    data.bones['CTRL_eye_target'].use_deform = False
    return rig


def _rig_controls(rig):
    """Eyes track the target within their sockets; upper lids ride along with eye pitch."""
    from rigging_engine.facial import GAZE_PITCH_DEG, GAZE_YAW_DEG, LID_FOLLOW

    rig['gaze_follow'] = 1.0
    for side in F.SIDES:
        eye = rig.pose.bones[f'DEF_eye.{side}']
        track = eye.constraints.new('DAMPED_TRACK')
        track.target, track.subtarget, track.track_axis = rig, 'CTRL_eye_target', 'TRACK_Y'
        clamp = eye.constraints.new('LIMIT_ROTATION')
        clamp.owner_space = 'LOCAL'
        clamp.use_limit_x = clamp.use_limit_y = clamp.use_limit_z = True
        # positive X turns the gaze down
        clamp.min_x, clamp.max_x = math.radians(-GAZE_PITCH_DEG[1]), math.radians(-GAZE_PITCH_DEG[0])
        clamp.min_y = clamp.max_y = 0.0
        clamp.min_z, clamp.max_z = math.radians(-GAZE_YAW_DEG), math.radians(GAZE_YAW_DEG)
        for constraint in (track, clamp):
            _drive(constraint, 'influence', [('follow', 'SINGLE_PROP', {
                'id_type': 'OBJECT', 'id': rig, 'data_path': '["gaze_follow"]'})])
        lid = rig.pose.bones[f'DEF_eyelid_upper.{side}']
        pitch = [('p', 'TRANSFORMS', {'id': rig, 'bone_target': eye.name, 'transform_type': 'ROT_X',
                                      'transform_space': 'LOCAL_SPACE', 'rotation_mode': 'SWING_TWIST_Y'})]
        _drive(lid, 'rotation_quaternion', pitch, f'cos(p * {LID_FOLLOW / 2})', index=0)
        _drive(lid, 'rotation_quaternion', pitch, f'sin(p * {LID_FOLLOW / 2})', index=1)


def prepare_for_publication(face):
    """Drop the live gaze-target constraints, which native publication refuses.

    Performances do not use them: ``rigging_engine.facial.bake`` keys the eye
    bones directly. Call this once authoring is done; returns how many were removed.
    """
    removed = 0
    for bone in face.rig.pose.bones:
        for constraint in list(bone.constraints):
            constraint.driver_remove('influence')
            bone.constraints.remove(constraint)
            removed += 1
    if 'gaze_follow' in face.rig:
        del face.rig['gaze_follow']
    import re
    import bpy
    used = {o.get('studio_component_id') for o in bpy.data.objects if isinstance(o.get('studio_component_id'), str)}
    for ob in sorted(bpy.data.objects, key=lambda o: o.name):
        if isinstance(ob.get('studio_component_id'), str) and ob['studio_component_id']:
            continue
        base = re.sub(r'[^a-z0-9_]+', '_', ob.name.lower()).strip('_') or 'part'
        cid = base
        idx = 1
        while cid in used:
            idx += 1
            cid = f'{base}_{idx}'
        ob['studio_component_id'] = cid
        used.add(cid)
    return removed


@dataclass
class EyeAssembly:
    eye_id: str
    side: str
    radius_m: float
    globe: object
    cornea: object
    tear: object = None

    def objects(self):
        return [ob for ob in (self.globe, self.cornea, self.tear) if ob is not None]


def _eye_objects(eye_id, side, radius, meshes, materials, collection, prefix):
    globe = make_object(meshes['globe'], collection, materials, name=f'{prefix}{eye_id}_globe.{side}')
    cornea = make_object(meshes['cornea'], collection, materials, name=f'{prefix}{eye_id}_cornea.{side}')
    tear = None
    if 'tear' in meshes:
        tear = make_object(meshes['tear'], collection, materials, name=f'{prefix}{eye_id}_tear.{side}')
    for shell in (cornea, tear):
        if shell is not None:
            shell.visible_shadow = False          # or its caustics blacken the iris behind it
    return EyeAssembly(eye_id, side, radius, globe, cornea, tear)


def build_eye_assembly(eye_id, radius_m, iris_color, side, *, centre=(0.0, 0.0, 0.0), collection=None, prefix=''):
    """An opaque globe with a recessed iris under a separate refracting cornea.

    The tear meniscus belongs to the lower lid, so :func:`build_face` adds it.
    """
    bpy = _bpy()
    _need(side in F.SIDES, 'side is L or R')
    spec = validate_face_spec({'eye_radius_m': radius_m, 'iris_color': iris_color})
    globe, cornea = F._eye(side, np.asarray(centre, float), radius_m)
    materials = face_materials(spec, prefix=f'{prefix}{eye_id}.{side}.')
    return _eye_objects(eye_id, side, radius_m, {'globe': globe, 'cornea': cornea}, materials,
                        collection or bpy.context.scene.collection, prefix)


@dataclass
class FaceAssembly:
    spec: dict
    head: object                     # face_geometry.Head
    rig: object
    skin: object
    eyes: dict                       # side -> EyeAssembly
    teeth_upper: object
    teeth_lower: object
    tongue: object
    collection: object = None
    lights: list = field(default_factory=list)

    def oral_objects(self):
        return [self.teeth_upper, self.teeth_lower, self.tongue]

    def eye_objects(self):
        return [ob for side in F.SIDES for ob in self.eyes[side].objects()]

    def meshes(self):
        return [self.skin, *self.oral_objects(), *self.eye_objects()]


def build_face(spec=None, *, head_mesh=None, collection=None, prefix=''):
    """Build, material and rig one anatomical head from a ``face-rig-spec/v1``.

    ``head_mesh`` is an optional sculpted closed head (a ``face_geometry.Mesh``)
    the eyes and mouth are cut into; otherwise the analytic head is used.
    """
    bpy = _bpy()
    spec = validate_face_spec(spec or {})
    surface = None
    if head_mesh is not None:
        surface = F.Surface.from_mesh(head_mesh.vertices, head_mesh.faces)
    head = F.build_head(spec['eye_radius_m'], proportions=spec['proportions'], surface=surface)
    if collection is None:
        collection = bpy.data.collections.new(prefix + 'Face')
        bpy.context.scene.collection.children.link(collection)
    materials = face_materials(spec, prefix)

    rig = _armature(head, collection, prefix + 'FaceRig')
    skin = make_object(head.skin, collection, materials, name=prefix + 'HEAD')
    for side in F.SIDES:
        tear = head.eyes[side]['tear']
        tear.regions = ['tear'] * len(tear.faces)
    eyes = {side: _eye_objects('EYE', side, head.eye_radius, head.eyes[side], materials, collection, prefix)
            for side in F.SIDES}
    teeth_upper = make_object(head.teeth_upper, collection, materials, name=prefix + 'TEETH_Upper')
    teeth_lower = make_object(head.teeth_lower, collection, materials, name=prefix + 'TEETH_Lower')
    tongue = make_object(head.tongue, collection, materials, name=prefix + 'TONGUE')
    face = FaceAssembly(spec, head, rig, skin, eyes, teeth_upper, teeth_lower, tongue, collection)

    for ob in face.meshes():
        ob.parent = rig
        ob.modifiers.new('Armature', 'ARMATURE').object = rig
    for side, name in F.SIDE_NAMES.items():
        for shape in (f'eyeBlink{name}', f'eyeWide{name}', f'eyeSquint{name}'):
            _follow_shape(eyes[side].tear, skin, shape)
    _follow_shape(tongue, skin, 'tongueOut')
    _rig_controls(rig)

    skin[META] = json.dumps({
        'eye_radius': head.eye_radius,
        'centres': {s: [float(v) for v in head.eye_centres[s]] for s in F.SIDES},
        'rims': head.rims,
        'rings': {s: sorted({i for ring in head.orbit_rings[s] for i in ring}) for s in F.SIDES},
        'margins': {f'{s}.{lid}': head.margins[s, lid] for s in F.SIDES for lid in ('upper', 'lower')},
        'shell': F.mouth_cap(head),
    })
    bpy.context.view_layer.update()
    return face


# ---- posing -----------------------------------------------------------------------------------
def _quat(axis_degrees):
    """Compose ``{axis: degrees}`` in the order ``facial.bake`` does."""
    from rigging_engine.facial import _axis_quat, _quat_multiply

    out = [1.0, 0.0, 0.0, 0.0]
    for axis in ('z', 'x', 'y'):
        if axis in axis_degrees:
            out = _quat_multiply(out, _axis_quat(axis, axis_degrees[axis]))
    return out


def set_pose(skin, rig, *, shapes=None, bones=None, gaze=None):
    """Put the face into one pose. Everything not named returns to rest.

    ``gaze`` is ``(yaw, pitch)`` degrees, positive to the character's left and
    up; given (or with eye bones in ``bones``) the eye target is released.
    """
    bpy = _bpy()
    shapes, bones = dict(shapes or {}), dict(bones or {})
    keys = skin.data.shape_keys.key_blocks
    missing = sorted(set(shapes) - set(keys.keys()))
    _need(not missing, 'The head lacks shape keys: ' + ', '.join(missing))
    for block in keys[1:]:
        block.value = float(shapes.get(block.name, 0.0))
    if gaze is not None:
        for side in F.SIDES:
            bones[f'DEF_eye.{side}'] = {'z': -gaze[0], 'x': -gaze[1]}
    rig['gaze_follow'] = 0.0 if any(name.startswith('DEF_eye.') for name in bones) else 1.0
    for pose in rig.pose.bones:
        pose.rotation_quaternion = _quat(bones.get(pose.name, {}))
    rig.update_tag()
    skin.data.shape_keys.update_tag()
    bpy.context.view_layer.update()


def control_pose(skin, controls):
    """``(shapes, bones)`` for ``{control: weight}`` on this rig, via the performance router."""
    from rigging_engine import facial

    available = [k.name for k in skin.data.shape_keys.key_blocks]
    routed = facial.route({name: [[0.0, weight]] for name, weight in controls.items()}, available, BONE_CHANNELS)
    shapes = {name: float(values[0]) for name, values in routed['shapes'].items()}
    bones = {bone: {axis: float(v[0]) for axis, v in axes.items()} for bone, axes in routed['bones'].items()}
    return shapes, bones


def evaluated_points(ob, rig=None):
    """Deformed vertex positions in the rig's space."""
    bpy = _bpy()
    depsgraph = bpy.context.evaluated_depsgraph_get()
    evaluated = ob.evaluated_get(depsgraph)
    mesh = evaluated.to_mesh()
    points = np.empty(len(mesh.vertices) * 3, np.float32)
    mesh.vertices.foreach_get('co', points)
    evaluated.to_mesh_clear()
    matrix = evaluated.matrix_world
    if rig is not None:
        matrix = rig.matrix_world.inverted() @ matrix
    matrix = np.array(matrix)
    return points.reshape(-1, 3).astype(float) @ matrix[:3, :3].T + matrix[:3, 3]


# ---- the anatomy audit ------------------------------------------------------------------------
@dataclass
class FaceAuditReport:
    checks: list = field(default_factory=list)          # {'pose', 'name', 'passed', 'value'}

    def add(self, pose, name, passed, value):
        self.checks.append({'pose': pose, 'name': name, 'passed': bool(passed), 'value': value})

    @property
    def passed(self):
        return bool(self.checks) and all(c['passed'] for c in self.checks)

    @property
    def failures(self):
        return [c for c in self.checks if not c['passed']]

    def to_dict(self):
        return {'schema': 'face-audit/v1', 'passed': self.passed, 'checks': self.checks}


GAZE_POSES = {'gaze_L_25': (25, 0), 'gaze_R_25': (-25, 0), 'gaze_up_15': (0, 15), 'gaze_down_15': (0, -15)}
OBLIQUE = (-55, -35, 35, 55)
ORAL_POSES = {'jaw_open_0.0': {}, 'jaw_open_0.5': {'AU27': 0.5}, 'jaw_open_1.0': {'AU27': 1.0}}
VISEME_POSES = ('a', 'o', 'm')
BLINK_GAP_M = 0.0005
PUPIL_OPEN = 0.75
PUPIL_RADIUS = 0.17           # of the eye radius


def _tree(points, faces):
    from mathutils.bvhtree import BVHTree

    return BVHTree.FromPolygons([tuple(p) for p in points.tolist()], [list(f) for f in faces])


def _faces_of(ob):
    return [list(p.vertices) for p in ob.data.polygons]


def _inside(tree, point):
    """Majority vote of ray parity along three skew directions."""
    from mathutils import Vector

    votes = 0
    for direction in ((0.577, 0.601, 0.553), (-0.712, 0.317, -0.626), (0.233, -0.914, 0.331)):
        ray = Vector(direction).normalized()
        origin, crossings = Vector(point), 0
        while True:
            hit = tree.ray_cast(origin, ray)[0]
            if hit is None or crossings > 40:
                break
            crossings += 1
            origin = hit + ray * 1e-6
        votes += crossings % 2
    return votes >= 2


def _pupil_samples(centre, radius, gaze):
    """Points on the pupil disc after the eye has turned by ``gaze``."""
    yaw, pitch = (math.radians(a) for a in gaze)
    forward = np.array([math.sin(yaw) * math.cos(pitch), -math.cos(yaw) * math.cos(pitch), math.sin(pitch)])
    across = np.cross(forward, (0.0, 0.0, 1.0))
    across /= np.linalg.norm(across)
    up = np.cross(across, forward)
    limbus = math.radians(28)
    middle = centre + forward * radius * (math.cos(limbus) - 0.12)
    out = [middle]
    for ring, count in ((0.45, 8), (0.85, 16)):
        for i in range(count):
            a = 2 * math.pi * i / count
            out.append(middle + radius * PUPIL_RADIUS * ring * (math.cos(a) * across + math.sin(a) * up))
    return out


def pupil_visibility(skin_tree, centre, radius, camera_yaw_deg, gaze=(0, 0)):
    """Share of the pupil a camera at ``camera_yaw_deg`` round the head sees past the lids and face."""
    from mathutils import Vector

    yaw = math.radians(camera_yaw_deg)
    towards = np.array([math.sin(yaw), -math.cos(yaw), 0.0])
    samples = _pupil_samples(np.asarray(centre), radius, gaze)
    clear = 0
    for point in samples:
        hit = skin_tree.ray_cast(Vector(point.tolist()), Vector(towards.tolist()), 1.0)[0]
        clear += hit is None
    return clear / len(samples)


def verify_face_anatomy(head_obj, eye_objs, oral_objs, rig_obj):
    """Measure the posed face: socket depth, open pupils, blink seal, cornea clearance, oral containment."""
    bpy = _bpy()
    _need(META in head_obj, 'This head carries no face record')
    meta = json.loads(head_obj[META])
    radius = meta['eye_radius']
    faces = _faces_of(head_obj)
    report = FaceAuditReport()
    globes = {side: next(ob for ob in eye_objs if ob.name.endswith(f'_globe.{side}')) for side in F.SIDES}

    def rest_centre(side):
        # measured from the eye as it sits now: symmetric across and up, and its back pole one radius behind
        points = evaluated_points(globes[side], rig_obj)
        middle = (points.min(axis=0) + points.max(axis=0)) / 2
        middle[1] = points[:, 1].max() - radius
        return middle

    set_pose(head_obj, rig_obj, gaze=(0, 0))
    centres = {side: rest_centre(side) for side in F.SIDES}
    points = evaluated_points(head_obj, rig_obj)
    for side in F.SIDES:
        rim = points[meta['rims'][side]].mean(axis=0)
        depth = float(centres[side][1] - rim[1])          # forward is -Y, so deeper is larger Y
        report.add('neutral', f'socket_recession.{side}', depth >= 0.4 * radius, round(depth / radius, 3))

    def pupils(pose, gaze, cameras):
        tree = _tree(evaluated_points(head_obj, rig_obj), faces)
        for side in F.SIDES:
            for camera in cameras:
                seen = pupil_visibility(tree, centres[side], radius, camera, gaze)
                report.add(pose, f'pupil_open.{side}@{camera:+d}', seen >= PUPIL_OPEN, round(seen, 3))

    pupils('neutral', (0, 0), (0, -35, 35))
    for pose, gaze in GAZE_POSES.items():
        set_pose(head_obj, rig_obj, gaze=gaze)
        pupils(pose, gaze, (0,))
    set_pose(head_obj, rig_obj, gaze=(0, 0))
    tree = _tree(evaluated_points(head_obj, rig_obj), faces)
    for camera in OBLIQUE:
        near = 'L' if camera > 0 else 'R'                  # at 55 degrees the nose may hide the far eye
        seen = pupil_visibility(tree, centres[near], radius, camera)
        report.add(f'oblique_{camera:+d}', f'pupil_open.{near}', seen >= (PUPIL_OPEN if abs(camera) <= 35 else 0.5),
                   round(seen, 3))

    for pose, weight in (('blink_half', 0.5), ('blink_full', 1.0)):
        set_pose(head_obj, rig_obj, shapes={'eyeBlinkLeft': weight, 'eyeBlinkRight': weight}, gaze=(0, 0))
        points = evaluated_points(head_obj, rig_obj)
        for side in F.SIDES:
            inside = int((np.linalg.norm(points[meta['rings'][side]] - centres[side], axis=1)
                          < radius * F.CORNEA_APEX - 1e-6).sum())
            report.add(pose, f'lids_clear_cornea.{side}', inside == 0, inside)
            if weight == 1.0:
                upper = points[meta['margins'][f'{side}.upper']]
                lower = points[meta['margins'][f'{side}.lower']]
                gap = float(np.linalg.norm(upper - lower, axis=1).max())
                report.add(pose, f'blink_gap_mm.{side}', gap <= BLINK_GAP_M, round(gap * 1000, 3))

    poses = dict(ORAL_POSES)
    from rigging_engine.facial import VISEMES
    poses.update({f'viseme_{v}': VISEMES[v] for v in VISEME_POSES})
    for pose, controls in poses.items():
        shapes, bones = control_pose(head_obj, controls) if controls else ({}, {})
        set_pose(head_obj, rig_obj, shapes=shapes, bones=bones)
        shell = _tree(evaluated_points(head_obj, rig_obj), meta['shell'])
        for ob in oral_objs:
            outside = sum(not _inside(shell, p) for p in evaluated_points(ob, rig_obj))
            label = ob.name.rsplit('.', 1)[0]
            report.add(pose, f'oral_contained.{label}', outside == 0, int(outside))

    set_pose(head_obj, rig_obj)
    bpy.context.view_layer.update()
    return report


def verify_facs_controls(face, *, threshold_m=0.0001):
    """Every FACS control must move real vertices on this face; returns ``{control: millimetres}``."""
    from rigging_engine.facial import FACS

    watched = [face.skin, *face.oral_objects()]
    set_pose(face.skin, face.rig)
    rest = [evaluated_points(ob, face.rig) for ob in watched]
    moved = {}
    for control in FACS:
        shapes, bones = control_pose(face.skin, {control: 1.0})
        set_pose(face.skin, face.rig, shapes=shapes, bones=bones)
        moved[control] = round(max(float(np.linalg.norm(evaluated_points(ob, face.rig) - before, axis=1).max())
                                   for ob, before in zip(watched, rest)) * 1000, 3)
    set_pose(face.skin, face.rig)
    dead = sorted(name for name, mm in moved.items() if mm < threshold_m * 1000)
    _need(not dead, 'Controls that move nothing: ' + ', '.join(dead))
    return moved


# ---- catchlight ---------------------------------------------------------------------------------
def add_catchlight(face, camera, *, power=0.35, size=0.05, up=0.35, side=-0.25, distance=0.7):
    """A small area light, placed by the camera and linked to the eyes only."""
    bpy = _bpy()
    from look_engine import lighting as L

    centre = face.rig.matrix_world @ _vector((face.head.eye_centres['L'] + face.head.eye_centres['R']) / 2)
    view = (camera.matrix_world.translation - centre).normalized()
    right = view.cross(_vector((0, 0, 1))).normalized() * -1
    position = centre + (view + right * side + _vector((0, 0, up))).normalized() * distance
    light = L.new_light(bpy.context.scene, f'{face.rig.name}_catchlight', 'AREA', position, power=power,
                        target=centre, size=size, collection=face.collection)
    linked = bpy.data.collections.new(light.name + '_receivers')
    for ob in face.eye_objects():
        linked.objects.link(ob)
    light.light_linking.receiver_collection = linked
    face.lights.append(light)
    return light


def _vector(value):
    from mathutils import Vector

    return Vector(tuple(float(v) for v in value))


def catchlight_visible(face, camera, light):
    """Which eyes mirror the light into the camera past the lids: ``{'L': bool, 'R': bool}``."""
    from mathutils import Vector

    to_rig = face.rig.matrix_world.inverted()
    eye, lamp = to_rig @ camera.matrix_world.translation, to_rig @ light.matrix_world.translation
    tree = _tree(evaluated_points(face.skin, face.rig), _faces_of(face.skin))
    radius = face.head.eye_radius
    out = {}
    for side in F.SIDES:
        centre = _vector(face.head.eye_centres[side])
        cornea = _tree(evaluated_points(face.eyes[side].cornea, face.rig), _faces_of(face.eyes[side].cornea))
        normal = ((eye - centre).normalized() + (lamp - centre).normalized()).normalized()
        hit = cornea.ray_cast(centre + normal * radius * 3, -normal, radius * 3)[0]
        if hit is None:
            out[side] = False
            continue
        out[side] = all(tree.ray_cast(hit + (end - hit).normalized() * 1e-5, (end - hit).normalized(),
                                      (end - hit).length)[0] is None for end in (Vector(eye), Vector(lamp)))
    return out


# ---- grooming ---------------------------------------------------------------------------------
GROOM_GRAPH = 'GN_StudioGroom'
ROOTS = 'studio_roots'                     # custom property: root vertex indices of a lock or card
BINDING_LIMIT_M = 0.002
BINDING_POSES = {'neutral': {}, 'yaw_+45': {'z': 45}, 'yaw_-45': {'z': -45}, 'pitch_+30': {'x': 30},
                 'pitch_-30': {'x': -30}}


def _link_like(ob):
    return ob.users_collection[0]


def build_scalp(face, region='scalp', *, prefix=''):
    """The patch of skin a groom grows from: it deforms exactly as the face does and is never rendered."""
    bpy = _bpy()
    used, triangles, uvs = G.patch(face.head, region)
    source = face.head.skin
    renumber = {old: new for new, old in enumerate(used)}
    mesh = F.Mesh(f'SCALP_{region}', source.vertices[used], triangles, ['skin'] * len(triangles), uvs=uvs)
    for group, weights in source.groups.items():
        mesh.groups[group] = {renumber[i]: w for i, w in weights.items() if i in renumber}
    mesh.shapes = {name: offsets[used] for name, offsets in source.shapes.items()
                   if np.abs(offsets[used]).max() > 2e-4}
    ob = make_object(mesh, face.collection, {'skin': face.skin.data.materials[0]},
                     name=f'{prefix}SCALP_{region}')
    ob.parent = face.rig
    ob.modifiers.new('Armature', 'ARMATURE').object = face.rig
    for shape in sorted(mesh.shapes):
        _follow_shape(ob, face.skin, shape)
    ob.add_rest_position_attribute = True
    ob.hide_render = True
    ob['studio_hidden_helper'] = True
    ob['studio_hair_region'] = region
    bpy.context.view_layer.update()
    return ob


def _patch_arrays(scalp):
    points = np.array([v.co for v in scalp.data.vertices], float)
    triangles = [tuple(p.vertices) for p in scalp.data.polygons]
    uvs = np.zeros((len(points), 2))
    layer = scalp.data.uv_layers['UVMap'].data
    for polygon in scalp.data.polygons:
        for loop in polygon.loop_indices:
            uvs[scalp.data.loops[loop].vertex_index] = layer[loop].uv
    return points, triangles, uvs


def _essentials(bpy, names):
    """Blender's bundled hair node groups, made replayable.

    Their viewport-density switch makes preview and render differ, which the
    publication rules refuse; it is pinned to the render value.
    """
    missing = [n for n in names if n not in bpy.data.node_groups]
    if missing:
        path = bpy.utils.system_resource('DATAFILES') + '/assets/nodes/procedural_hair_node_assets.blend'
        with bpy.data.libraries.load(path, link=False) as (source, target):
            unknown = sorted(set(missing) - set(source.node_groups))
            _need(not unknown, 'This Blender lacks hair node groups: ' + ', '.join(unknown))
            target.node_groups = list(missing)
    for tree in bpy.data.node_groups:
        for node in [n for n in tree.nodes if n.bl_idname == 'GeometryNodeIsViewport']:
            fixed = tree.nodes.new('FunctionNodeInputBool')
            fixed.boolean = False
            for link in list(node.outputs[0].links):
                tree.links.new(fixed.outputs[0], link.to_socket)
            tree.nodes.remove(node)
    return [bpy.data.node_groups[n] for n in names]


def _groom_graph(bpy, spec, name):
    """Interpolate, clump and frizz at rest, then deform onto the posed scalp.

    Frizz comes from each strand's index and length parameter, never from world
    position, so it does not crawl as the head turns.
    """
    from look_engine import materials as M

    interpolate, clump = _essentials(bpy, ('Interpolate Hair Curves', 'Clump Hair Curves'))
    tree = bpy.data.node_groups.new(name, 'GeometryNodeTree')
    tree.interface.new_socket('Geometry', in_out='INPUT', socket_type='NodeSocketGeometry')
    tree.interface.new_socket('Geometry', in_out='OUTPUT', socket_type='NodeSocketGeometry')
    node = tree.nodes.new

    def group(of, **values):
        made = node('GeometryNodeGroup')
        made.node_tree = of
        for key, value in values.items():
            made.inputs[key.replace('_', ' ')].default_value = value
        return made

    start, end = node('NodeGroupInput'), node('NodeGroupOutput')
    spread = group(interpolate, Density=float(spec['density_per_m2']), Seed=spec['seed'])
    spread.inputs['Viewport Amount'].default_value = 1.0
    gather = group(clump, Factor=float(spec['clump']), Shape=0.35, Tip_Spread=0.0006,
                   Guide_Distance=max(0.0015, spec['length_m'] * 0.09))
    gather.inputs['Existing Guide Map'].default_value = False

    parameter = node('GeometryNodeSplineParameter').outputs['Factor']
    index = node('GeometryNodeInputIndex').outputs[0]
    at = node('GeometryNodeFieldOnDomain')                       # the strand's index, read on its points
    at.domain, at.data_type = 'CURVE', 'INT'
    tree.links.new(index, at.inputs[0])
    seed_vector = node('ShaderNodeCombineXYZ')
    for socket, source, scale in ((0, at.outputs[0], 7.31), (1, parameter, 2.4)):
        product = node('ShaderNodeMath')
        product.operation = 'MULTIPLY'
        tree.links.new(source, product.inputs[0])
        product.inputs[1].default_value = scale
        tree.links.new(product.outputs[0], seed_vector.inputs[socket])
    noise = node('ShaderNodeTexNoise')
    noise.inputs['Scale'].default_value = 1.0
    tree.links.new(seed_vector.outputs[0], noise.inputs['Vector'])
    centred = node('ShaderNodeVectorMath')
    centred.operation = 'SUBTRACT'
    tree.links.new(noise.outputs['Color'], centred.inputs[0])
    centred.inputs[1].default_value = (0.5, 0.5, 0.5)
    ramp = node('ShaderNodeMath')
    ramp.operation = 'POWER'
    tree.links.new(parameter, ramp.inputs[0])
    ramp.inputs[1].default_value = 1.5
    amount = node('ShaderNodeMath')
    amount.operation = 'MULTIPLY'
    tree.links.new(ramp.outputs[0], amount.inputs[0])
    amount.inputs[1].default_value = spec['frizz_m'] * 2.0
    offset = node('ShaderNodeVectorMath')
    offset.operation = 'SCALE'
    tree.links.new(centred.outputs[0], offset.inputs[0])
    tree.links.new(amount.outputs[0], offset.inputs['Scale'])
    frizz = node('GeometryNodeSetPosition')
    tree.links.new(offset.outputs[0], frizz.inputs['Offset'])

    deform = node('GeometryNodeDeformCurvesOnSurface')
    radius = node('ShaderNodeMapRange')
    tree.links.new(parameter, radius.inputs['Value'])
    radius.inputs['To Min'].default_value = spec['root_radius_m']
    radius.inputs['To Max'].default_value = spec['tip_radius_m']
    taper = node('GeometryNodeSetCurveRadius')
    tree.links.new(radius.outputs[0], taper.inputs['Radius'])
    strand = node('GeometryNodeStoreNamedAttribute')
    strand.data_type, strand.domain = 'INT', 'CURVE'
    strand.inputs['Name'].default_value = 'strand_id'
    tree.links.new(index, strand.inputs['Value'])
    shade = node('GeometryNodeSetMaterial')
    shade.inputs['Material'].default_value = M.build_hair_shader(
        bpy, name + '_M_hair', spec['melanin'], spec['roughness'], redness=spec['redness'])

    chain = [start, spread, gather, frizz, deform, taper, strand, shade, end]
    for before, after in zip(chain, chain[1:]):
        tree.links.new(before.outputs[0], after.inputs[0])
    return tree


def build_curves_groom(scalp_obj, spec=None, seed=None, *, head=None, prefix=''):
    """Guide curves on ``scalp_obj`` plus the ``GN_StudioGroom`` graph that fills, styles and binds them."""
    bpy = _bpy()
    spec = G.validate_groom_spec({**(spec or {}), **({} if seed is None else {'seed': seed})})
    _need(spec['kind'] == 'curves', 'build_curves_groom builds kind curves')
    points, triangles, uvs = _patch_arrays(scalp_obj)
    rng = np.random.default_rng(spec['seed'])
    roots, owner, bary = G.sample_roots(points, triangles, spec['guide_count'], rng)
    corners = np.asarray(triangles)[owner]
    p = head.proportions if head is not None else F.DEFAULT
    if spec['region'] == 'scalp':
        normals = (G.vertex_normals(points, triangles)[corners] * bary[:, :, None]).sum(axis=1)
        strands = G.grow_hair(p, roots, normals, spec, rng)
    else:
        front = (F.Surface.from_mesh(head.skin.vertices, head.skin.faces).front_y if head is not None
                 else F.Surface.analytic(p).front_y)
        strands = G.grow_brows(p, roots, spec, front, rng)

    name = f'{prefix}{spec["groom_id"]}'
    data = bpy.data.hair_curves.new(name)
    data.add_curves([spec['segments']] * len(strands))
    data.attributes['position'].data.foreach_set('vector', strands.astype(np.float32).ravel())
    attached = data.attributes.new('surface_uv_coordinate', 'FLOAT2', 'CURVE')
    attached.data.foreach_set('vector', (uvs[corners] * bary[:, :, None]).sum(axis=1).astype(np.float32).ravel())
    data.surface, data.surface_uv_map = scalp_obj, 'UVMap'
    ob = bpy.data.objects.new(name, data)
    _link_like(scalp_obj).objects.link(ob)
    ob.parent = scalp_obj.parent
    modifier = ob.modifiers.new(GROOM_GRAPH, 'NODES')
    modifier.node_group = _groom_graph(bpy, spec, f'{GROOM_GRAPH}_{name}')
    ob['studio_groom'] = json.dumps(spec)
    bpy.context.view_layer.update()
    _need(len(evaluated_strands(ob)) > spec['guide_count'], 'The groom graph grew no hair')
    return ob


def evaluated_strands(ob, rig=None):
    """Root positions ``(N, 3)`` of the evaluated curves, in the rig's space."""
    bpy = _bpy()
    evaluated = ob.evaluated_get(bpy.context.evaluated_depsgraph_get())
    data = evaluated.data
    positions = np.empty(len(data.points) * 3, np.float32)
    data.attributes['position'].data.foreach_get('vector', positions)
    offsets = np.empty(len(data.curves), np.int32)
    data.curves.foreach_get('first_point_index', offsets)
    matrix = evaluated.matrix_world
    if rig is not None:
        matrix = rig.matrix_world.inverted() @ matrix
    matrix = np.array(matrix)
    return positions.reshape(-1, 3)[offsets].astype(float) @ matrix[:3, :3].T + matrix[:3, 3]


def _bind_to_scalp(bpy, ob, scalp_obj, attach):
    """``deform`` follows the skin through a Surface Deform binding; a bone name parents rigidly."""
    rig = scalp_obj.parent
    ob.parent = rig
    if attach != 'deform':
        _need(rig is not None and attach in rig.data.bones, f'No bone named {attach}')
        before = ob.matrix_world.copy()
        ob.parent_type, ob.parent_bone = 'BONE', attach
        bpy.context.view_layer.update()
        ob.matrix_world = before
        return
    modifier = ob.modifiers.new('SurfaceDeform', 'SURFACE_DEFORM')
    modifier.target, modifier.falloff = scalp_obj, 4.0
    bpy.context.view_layer.update()
    with bpy.context.temp_override(object=ob, active_object=ob):
        bpy.ops.object.surfacedeform_bind(modifier=modifier.name)
    _need(modifier.is_bound, f'{ob.name} could not bind to {scalp_obj.name}')


def _rows(specs, extra):
    _need(isinstance(specs, (list, tuple)) and specs, 'At least one spec is required')
    for row in specs:
        _need(isinstance(row, dict) and {'name', 'points'} <= set(row) and not set(row) - {'name', 'points', 'attach'} - extra,
              'A lock or card spec needs name and points, plus optional attach and ' + ', '.join(sorted(extra)))
        _need(np.asarray(row['points'], float).shape == (4, 3) and np.isfinite(np.asarray(row['points'], float)).all(),
              'points are four finite XYZ Bezier control points')
    return specs


def build_bezier_locks(scalp_obj, lock_specs, *, melanin=0.72, roughness=0.34, prefix=''):
    """Sculpted locks: ``{'name', 'points', 'width_m'?, 'thickness_m'?, 'attach'?}`` each."""
    bpy = _bpy()
    from look_engine import materials as M

    specs = _rows(lock_specs, {'width_m', 'thickness_m'})
    material = M.build_hair_shader(bpy, prefix + 'M_lock', melanin, roughness)
    made = []
    for row in specs:
        vertices, faces, roots = G.lock_mesh(row['points'], row.get('width_m', 0.012), row.get('thickness_m', 0.004))
        ob = make_object(F.Mesh(prefix + row['name'], vertices, faces, ['hair'] * len(faces)),
                         _link_like(scalp_obj), {'hair': material})
        ob[ROOTS] = roots
        _bind_to_scalp(bpy, ob, scalp_obj, row.get('attach', 'deform'))
        made.append(ob)
    bpy.context.view_layer.update()
    return made


def _card_material(bpy, name, melanin, roughness, seed):
    from look_engine import materials as M

    alpha = G.card_alpha(seed=seed)
    height, width = alpha.shape
    image = bpy.data.images.new(name + '_alpha', width, height, alpha=True, float_buffer=False)
    image.colorspace_settings.name = 'Non-Color'
    pixels = np.dstack([alpha, alpha, alpha, np.ones_like(alpha)]).astype(np.float32)
    image.pixels.foreach_set(pixels.ravel())                     # row 0 is the root, at v = 0
    image.pack()
    colour = M.melanin_colour(melanin, 0.3)
    made = M.build_principled(bpy, name, colour, roughness=roughness)
    tree = made.node_tree
    uv = M._node(tree, 'ShaderNodeUVMap', uv_map='UVMap').outputs['UV']
    mask = M._node(tree, 'ShaderNodeTexImage', {'Vector': uv}, image=image, extension='EXTEND').outputs['Color']
    tree.links.new(mask, _shader(made).inputs['Alpha'])
    _set_inputs(made, Anisotropic=0.7)
    return made


def _normal_proxy(bpy, scalp_obj, p, name):
    """A smooth shell just outside the hair, whose normals the cards borrow so they light as one volume."""
    vertices, faces = F._skull(p, 48, 32)
    centre = np.zeros(3)
    proxy = make_object(F.Mesh(name, centre + np.asarray(vertices) * 1.18, faces, ['skin'] * len(faces)),
                        _link_like(scalp_obj), {'skin': scalp_obj.data.materials[0]})
    proxy.parent = scalp_obj.parent
    proxy.hide_render = True
    proxy['studio_hidden_helper'] = True
    proxy.hide_set(True)
    return proxy


def build_hair_cards(scalp_obj, card_specs, *, melanin=0.72, roughness=0.4, proportions=None, seed=0, prefix=''):
    """Alpha-masked ribbons: ``{'name', 'points', 'width_m'?, 'attach'?}`` each."""
    bpy = _bpy()
    specs = _rows(card_specs, {'width_m'})
    material = _card_material(bpy, prefix + 'M_card', melanin, roughness, seed)
    proxy = _normal_proxy(bpy, scalp_obj, _proportions_of(proportions), prefix + 'HAIR_normal_proxy')
    made = []
    for row in specs:
        vertices, faces, uvs, roots = G.card_mesh(row['points'], row.get('width_m', 0.022))
        ob = make_object(F.Mesh(prefix + row['name'], vertices, faces, ['hair'] * len(faces), uvs=uvs),
                         _link_like(scalp_obj), {'hair': material})
        ob[ROOTS] = roots
        transfer = ob.modifiers.new('ProxyNormals', 'DATA_TRANSFER')
        transfer.object = proxy
        transfer.use_loop_data = True
        transfer.data_types_loops = {'CUSTOM_NORMAL'}
        transfer.loop_mapping = 'POLYINTERP_NEAREST'
        transfer.mix_factor = 0.85
        _bind_to_scalp(bpy, ob, scalp_obj, row.get('attach', 'deform'))
        made.append(ob)
    bpy.context.view_layer.update()
    return made


def _roots_of(ob, rig):
    if ob.type == 'CURVES':
        return evaluated_strands(ob, rig)
    _need(ROOTS in ob, f'{ob.name} records no hair roots')
    return evaluated_points(ob, rig)[list(ob[ROOTS])]


def _triangle_frames(points, triangles):
    a = points[triangles[:, 0]]
    u = points[triangles[:, 1]] - a
    v = points[triangles[:, 2]] - a
    normal = np.cross(u, v)
    normal /= np.maximum(np.linalg.norm(normal, axis=1), 1e-15)[:, None]
    return a, u, v, normal


def verify_groom_binding(scalp_obj, groom_obj, rig_obj, *, limit_m=BINDING_LIMIT_M):
    """Sweep the head and jaw and measure how far each hair root slides from the skin it grew on."""
    from mathutils import Vector

    face_skin = next(ob for ob in rig_obj.children if META in ob)
    triangles = np.array([tuple(p.vertices) for p in scalp_obj.data.polygons])
    set_pose(face_skin, rig_obj)
    rest = evaluated_points(scalp_obj, rig_obj)
    tree = _tree(rest, triangles.tolist())
    roots = _roots_of(groom_obj, rig_obj)
    owner = np.array([tree.find_nearest(Vector(r.tolist()))[2] for r in roots])
    a, u, v, normal = (arr[owner] for arr in _triangle_frames(rest, triangles))
    offset = roots - a
    basis = np.stack([u, v, normal], axis=2)
    local = np.linalg.solve(basis, offset[:, :, None])[:, :, 0]       # in each triangle's own frame

    report = FaceAuditReport()
    poses = {name: ({}, {'DEF_head': angles} if angles else {}) for name, angles in BINDING_POSES.items()}
    poses['jaw_open_1.0'] = control_pose(face_skin, {'AU27': 1.0})
    if scalp_obj.get('studio_hair_region', 'scalp') != 'scalp':       # brows also ride the expressions
        poses['brows_up'] = control_pose(face_skin, {'AU01': 1.0, 'AU02': 1.0})
        poses['brows_down'] = control_pose(face_skin, {'AU04': 1.0})
    travelled = 0.0
    for name, (shapes, bones) in poses.items():
        set_pose(face_skin, rig_obj, shapes=shapes, bones=bones)
        a, u, v, normal = (arr[owner] for arr in _triangle_frames(evaluated_points(scalp_obj, rig_obj), triangles))
        travelled = max(travelled, float(np.linalg.norm(a - _triangle_frames(rest, triangles)[0][owner], axis=1).max()))
        expected = a + u * local[:, :1] + v * local[:, 1:2] + normal * local[:, 2:]
        now = _roots_of(groom_obj, rig_obj)
        _need(len(now) == len(expected), 'The groom changes its strand count between poses')
        drift = float(np.linalg.norm(now - expected, axis=1).max())
        report.add(name, f'root_drift_mm.{groom_obj.name}', drift <= limit_m, round(drift * 1000, 3))
    set_pose(face_skin, rig_obj)
    # a sweep that never moved the scalp would pass any groom
    report.add('sweep', 'scalp_moved_mm', travelled > 0.005, round(travelled * 1000, 3))
    return report
