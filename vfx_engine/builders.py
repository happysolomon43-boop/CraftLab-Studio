"""Turn ``vfx-graph/v1`` nodes into Blender objects.

Every builder reads one graph node, validates its parameters against a closed
list, and tags what it creates with the node id and layer slot so it can be
removed or bypassed again. Effects are described only by physical parameters;
nothing here knows what an effect is called.

Graph frame ``n`` is scene frame ``n + frame_offset``, as in
:func:`vfx_engine.caches.bake_and_pin`. Importing this module needs no Blender.
"""
from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

try:                                            # only the builders that move geometry need it
    from mathutils import Matrix, Quaternion, Vector
except ImportError:
    Matrix = Quaternion = Vector = None

from look_engine import color as C
from look_engine import materials as M
from studio_core.types import need
from vfx_engine import caches as K
from vfx_engine.recipe import STEPPED, PhaseEnvelope, turbulence_phases

COMMON = ('scale_m', 'speed_mps', 'freq_hz')
EDGE_MARGIN = 0.12
REFERENCE_POWER_W = 100.0
MAX_SEQUENCE_FRAMES = 900


# ---- what a builder returns ------------------------------------------------------
@dataclass(frozen=True)
class ObjectRef:
    """Objects one graph node produced, by name, so the reference survives undo and file reload."""

    node_id: str
    layer: int
    kind: str
    names: tuple
    extra: dict = field(default_factory=dict)

    @property
    def name(self) -> str:
        return self.names[0]

    def objects(self, bpy) -> list:
        found = [bpy.data.objects.get(n) for n in self.names]
        need(all(o is not None for o in found), f'{self.node_id}: a built object was removed')
        return found

    def object(self, bpy):
        return self.objects(bpy)[0]


# ---- parameters ------------------------------------------------------------------
def num(low, high):
    def check(value, label):
        need(isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
             and low <= value <= high, f'{label} is a number in [{low}, {high}]')
        return float(value)
    return check


def whole(low, high):
    def check(value, label):
        need(isinstance(value, (int, float)) and not isinstance(value, bool) and float(value).is_integer()
             and low <= value <= high, f'{label} is a whole number in [{low}, {high}]')
        return int(value)
    return check


def colour(value, label):
    """``#rrggbb``, a linear triple or a Kelvin number, as scene-linear RGB."""
    need(not isinstance(value, bool), f'{label} is a colour')
    return C.light_colour(value)


def colours(value, label):
    need(isinstance(value, list) and 2 <= len(value) <= 6, f'{label} lists two to six colours')
    return [colour(v, label) for v in value]


def triple(value, label):
    need(isinstance(value, (list, tuple)) and len(value) == 3, f'{label} is [x, y, z]')
    return tuple(num(-1e6, 1e6)(v, label) for v in value)


def choice(*options):
    def check(value, label):
        need(value in options, f'{label} is one of {", ".join(options)}')
        return value
    return check


def read_params(node, spec) -> dict:
    """``node['params']`` against ``{name: (default, check)}``. Unknown names are errors."""
    values = node['params']
    unknown = sorted(set(values) - set(spec) - set(COMMON))
    need(not unknown, f'{node["id"]}: unknown parameter {", ".join(unknown)} '
                      f'(a {node["type"]} layer reads {", ".join(sorted(spec))})')
    out = {name: float(values[name]) for name in COMMON}
    for name, (default, check) in spec.items():
        out[name] = check(values[name], f'{node["id"]}.{name}') if name in values else default
    return out


# ---- time ------------------------------------------------------------------------
def frame_levels(node, envelope: PhaseEnvelope | None, frame_offset: int = 0) -> list:
    """``[(scene_frame, level)]`` over the node window. Without an envelope the level is one."""
    return [(n + frame_offset, 1.0 if envelope is None else float(envelope.intensity(n)))
            for n in range(node['start_frame'], node['end_frame'])]


def window(node, frame_offset=0) -> tuple:
    return node['start_frame'] + frame_offset, node['end_frame'] + frame_offset


def key_values(target, path, pairs):
    """Set and key one property (or node socket value) per ``(frame, value)`` pair."""
    for frame, value in pairs:
        setattr(target, path, value)
        target.keyframe_insert(path, frame=frame)


def key_window(obj, first, stop, *, viewport=True):
    """Visible on scene frames ``[first, stop)`` only.

    Simulated objects keep their viewport flag: hiding it would stop them being
    evaluated on the frames their simulation needs.
    """
    paths = ('hide_render', 'hide_viewport') if viewport else ('hide_render',)
    for path in paths:
        key_values(obj, path, ((first - 1, True), (first, False), (stop, True)))


# ---- ownership -------------------------------------------------------------------
def tag(datablock, node, kind=None):
    datablock['vfx_node_id'] = node['id']
    datablock['vfx_layer_id'] = int(node['layer'])
    if kind:
        datablock['vfx_kind'] = kind
    return datablock


def claim(bpy, node):
    """A node is built once. Call :func:`remove_built` to rebuild it."""
    # A node that only restyled existing objects owns none, but leaves its saved slots on them.
    need(not any(o.get('vfx_node_id') == node['id'] or 'vfx_slots_' + node['id'] in o for o in bpy.data.objects),
         f'{node["id"]} is already built; remove_built() first')


def link(bpy, name, data, node, kind, *, collection=None):
    obj = bpy.data.objects.new(name, data)
    (collection or bpy.context.scene.collection).objects.link(obj)
    return tag(obj, node, kind)


def new_mesh(bpy, name, vertices, faces, node):
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata([tuple(map(float, v)) for v in vertices], [], [tuple(map(int, f)) for f in faces])
    mesh.update()
    return tag(mesh, node)


def icosphere(bpy, name, radius, node, subdivisions=2):
    import bmesh

    mesh = bpy.data.meshes.new(name)
    bm = bmesh.new()
    try:
        bmesh.ops.create_icosphere(bm, subdivisions=subdivisions, radius=radius)
        bm.to_mesh(mesh)
    finally:
        bm.free()
    return tag(mesh, node)


def shader(tree, kind, inputs=None, **settings):
    """Add a node; ``inputs`` maps socket names or indices to values or source sockets."""
    node = tree.nodes.new(kind)
    for name, value in settings.items():
        setattr(node, name, value)
    for key, value in (inputs or {}).items():
        socket = node.inputs[key]
        if hasattr(value, 'is_linked'):          # another node's output socket
            tree.links.new(value, socket)
        else:                                    # a constant, vector or datablock
            socket.default_value = value
    return node


def maths(tree, operation, a, b=None, c=None):
    values = {i: v for i, v in enumerate((a, b, c)) if v is not None}
    return shader(tree, 'ShaderNodeMath', values, operation=operation).outputs[0]


def vmaths(tree, operation, a, b=None, *, scale=None):
    values = {i: v for i, v in enumerate((a, b)) if v is not None}
    if scale is not None:
        values['Scale'] = scale
    node = shader(tree, 'ShaderNodeVectorMath', values, operation=operation)
    scalar = operation in ('LENGTH', 'DISTANCE', 'DOT_PRODUCT')
    return node.outputs['Value' if scalar else 'Vector']


def blank_material(bpy, name, node):
    material = bpy.data.materials.new(name)
    material.use_nodes = True
    material.node_tree.nodes.clear()
    return tag(material, node)


def remove_built(bpy, node_id: str) -> int:
    """Delete everything a node created and put back any material slot it overrode."""
    for obj in bpy.data.objects:
        saved = obj.get('vfx_slots_' + node_id)
        if saved is None:
            continue
        for index, was_link, material_name in json.loads(saved):
            slot = obj.material_slots[index]
            slot.material = None
            slot.link = was_link
            if was_link == 'OBJECT':
                slot.material = bpy.data.materials.get(material_name) if material_name else None
        del obj['vfx_slots_' + node_id]
    for obj in bpy.data.objects:
        added = obj.get('vfx_mods_' + node_id)
        if added is not None:
            for name in json.loads(added):
                modifier = obj.modifiers.get(name)
                if modifier is not None:
                    obj.modifiers.remove(modifier)
            del obj['vfx_mods_' + node_id]
        if obj.get('vfx_rigid_' + node_id) is not None:
            del obj['vfx_rigid_' + node_id]
            if obj.rigid_body is not None and not any(k.startswith('vfx_rigid_') for k in obj.keys()):
                with bpy.context.temp_override(object=obj, active_object=obj, selected_objects=[obj]):
                    bpy.ops.rigidbody.object_remove()
        hidden = obj.get('vfx_hidden_' + node_id)
        if hidden is not None:
            for path, value in json.loads(hidden).items():
                _drop_keys(obj, path)
                setattr(obj, path, value)
            del obj['vfx_hidden_' + node_id]
    doomed = [o for o in bpy.data.objects if o.get('vfx_node_id') == node_id]
    count = len(doomed)
    if doomed:
        bpy.data.batch_remove(doomed)
    for bank in ('meshes', 'volumes', 'lights', 'grease_pencils', 'curves', 'materials', 'node_groups',
                 'cache_files', 'collections'):
        owned = [d for d in getattr(bpy.data, bank, ()) if d.get('vfx_node_id') == node_id]
        if owned:
            bpy.data.batch_remove(owned)
    _drop_rigid_world(bpy)
    return count


def _drop_rigid_world(bpy):
    """Remove a rigid body world this module made, once nothing is left in it."""
    scene = bpy.context.scene
    world = scene.rigidbody_world
    if world is None or not scene.get('vfx_made_rigid_world'):
        return
    held = [c for c in (world.collection, world.constraints) if c is not None]
    if any(len(c.objects) for c in held):
        return
    with bpy.context.temp_override(scene=scene):
        bpy.ops.rigidbody.world_remove()
    for collection in held:
        if not collection.users or collection.name.startswith('vfx_'):
            bpy.data.collections.remove(collection)
    del scene['vfx_made_rigid_world']


def verified_cache(bpy, node, cache: K.CacheManifest, formats) -> K.CacheManifest:
    """Re-read and verify the cache from disk; it must be this node's, on this node's frames."""
    K.verify_cache(cache.path, blender_version=bpy.app.version_string)
    fresh = K.CacheManifest.load(cache.path)
    need(fresh.sha256 == cache.sha256, f'{node["id"]}: the manifest changed after it was loaded')
    need(fresh.node_id == node.get('cache_id', node['id']), f'cache {fresh.node_id} is not the cache of {node["id"]}')
    if fresh['frame_range'] != [node['start_frame'], node['end_frame']]:
        raise K.CacheVerificationError('CLOCK_MISMATCH', f'cache covers {fresh["frame_range"]}, node runs '
                                       f'[{node["start_frame"]}, {node["end_frame"]})')
    need(fresh.format in formats, f'{node["id"]}: needs a {" or ".join(formats)} cache, not {fresh.format}')
    return fresh


# ---- streamed mesh sequences -----------------------------------------------------
def _stored_path(bpy, path) -> str:
    """Relative to the ``.blend`` when there is one on the same drive."""
    if bpy.data.filepath:
        try:
            return bpy.path.relpath(str(path))
        except ValueError:
            pass
    return str(path)


def mesh_sequence(bpy, name, node, cache: K.CacheManifest, material, *, frame_offset=0, kind='cache',
                  read=('VERT', 'POLY')) -> list:
    """One object per cached frame, each streaming its ``.abc`` through a modifier.

    Geometry stays in the external files: the ``.blend`` holds a one-vertex
    placeholder, so topology may change freely between frames.
    """
    frames = list(cache.frame_numbers)
    need(len(frames) <= MAX_SEQUENCE_FRAMES, f'{node["id"]}: split caches longer than {MAX_SEQUENCE_FRAMES} frames')
    objects = []
    for number in frames:
        before = set(bpy.data.cache_files)
        need('FINISHED' in bpy.ops.cachefile.open(filepath=str(cache.frame_path(number))),
             f'Blender could not open frame {number}')
        opened = set(bpy.data.cache_files) - before
        need(len(opened) == 1, f'Frame {number}: the cache file did not load')
        cache_file = tag(opened.pop(), node)
        placeholder = new_mesh(bpy, f'{name}_{number:04d}', [(0, 0, 0)], [], node)
        obj = link(bpy, f'{name}_{number:04d}', placeholder, node, kind)
        for slot in material if isinstance(material, list) else [material] if material is not None else []:
            placeholder.materials.append(slot)
        modifier = obj.modifiers.new('vfx_cache', 'MESH_SEQUENCE_CACHE')
        modifier.cache_file = cache_file
        scene = bpy.context.scene
        scene.frame_set(scene.frame_current)        # the file is read when the modifier is evaluated
        paths = [p.path for p in cache_file.object_paths]
        need(len(paths) == 1, f'Frame {number}: expected one mesh in the file, found {len(paths)}')
        modifier.object_path = paths[0]
        modifier.read_data = set(read)
        cache_file.filepath = _stored_path(bpy, cache.frame_path(number))
        key_window(obj, number + frame_offset, number + frame_offset + 1)
        objects.append(obj)
    return objects


# ---- 1. volumetric ---------------------------------------------------------------
VOLUME_PARAMS = {
    'density': (4.0, num(0, 1000)), 'color': (C.hex_to_linear('#b8b8b8')[:3], colour),
    'anisotropy': (0.0, num(-0.95, 0.95)), 'breakup': (0.35, num(0, 1)),
    'emission_strength': (0.0, num(0, 10000)), 'emission_kelvin': (None, num(1000, 40000)),
    'emission_color': (None, colour), 'emission_from': ('flame', choice('flame', 'density', 'temperature')),
    'edge_margin': (EDGE_MARGIN, num(0.01, 0.5)),
}


def _grid_affine(vdb, path, names: set):
    """``(index origin, per-axis step)`` of an axis-aligned grid transform, or ``None`` if the file is empty.

    ``names`` collects the grids seen, so shading never reads one the cache lacks.
    """
    grids, _ = vdb.readAll(str(path))
    if not grids:
        return None
    names.update(g.name for g in grids)
    origin, steps = K._basis(grids[0])
    need(np.allclose(steps - np.diag(np.diagonal(steps)), 0, atol=1e-9) and np.all(np.diagonal(steps) > 0),
         'Volume grids must be axis aligned with positive voxel size')
    return origin, np.diagonal(steps).copy()


def _domain_placement(cache):
    """Where the grid's own space sits inside the baked domain.

    Returns ``(object_location, object_scale, centre, half, grid_names)``: the
    transform that carries grid space onto the domain box, that box in grid
    space, and the grids the cache holds.
    """
    bounds, resolution = cache.data.get('domain_bounds_m'), cache.data.get('resolution')
    need(bounds is not None and resolution is not None,
         'A volumetric cache records its domain bounds and resolution')
    vdb = K._openvdb()
    found, names = None, set()
    for number in cache.frame_numbers:
        affine = _grid_affine(vdb, cache.frame_path(number), names)
        if affine is None:
            continue
        if found is None:
            found = affine
        need(np.allclose(affine[0], found[0]) and np.allclose(affine[1], found[1]),
             f'Frame {number} uses a different grid transform from the rest of the cache')
    low, high = (np.array(row, float) for row in bounds)
    size = np.array(resolution, float)
    if found is None:
        origin, step = low + (high - low) / size / 2, (high - low) / size
    else:
        origin, step = found
    corner = origin - step / 2                  # OpenVDB centres voxel 0 on the origin
    scale = (high - low) / size / step
    location = low - scale * corner
    half = step * size / 2
    return location, scale, corner + half, half, names


def box_mask(tree, position, centre, half, margin):
    """``m(p) = prod_k smoothstep(0, margin, 1 - |p_k|)`` with ``p`` normalised to the box."""
    p = vmaths(tree, 'DIVIDE', vmaths(tree, 'SUBTRACT', position, tuple(float(v) for v in centre)),
               tuple(float(v) for v in half))
    axes = shader(tree, 'ShaderNodeSeparateXYZ', {0: vmaths(tree, 'ABSOLUTE', p)}).outputs
    mask = None
    for axis in range(3):
        distance = maths(tree, 'SUBTRACT', 1.0, axes[axis])
        ramp = shader(tree, 'ShaderNodeMapRange', {'Value': distance, 'From Min': 0.0, 'From Max': margin,
                                                   'To Min': 0.0, 'To Max': 1.0},
                      interpolation_type='SMOOTHSTEP', clamp=True).outputs['Result']
        mask = ramp if mask is None else maths(tree, 'MULTIPLY', mask, ramp)
    return mask


def _volume_material(bpy, node, p, centre, half, levels, frame_offset):
    material = blank_material(bpy, f'vfx_{node["id"]}_volume', node)
    tree = material.node_tree
    position = shader(tree, 'ShaderNodeTexCoord').outputs['Object']
    info = shader(tree, 'ShaderNodeVolumeInfo').outputs
    mask = box_mask(tree, position, centre, half, p['edge_margin'])
    level = shader(tree, 'ShaderNodeValue')
    level.name = 'vfx_level'
    key_values(level.outputs[0], 'default_value', levels)

    field_ = maths(tree, 'MULTIPLY', info['Density'], mask)
    if p['breakup'] > 0:
        # Detail a quarter of the effect's size, drifting upward at the effect's speed.
        seed = node['seed_derived']
        offset = tuple(float((seed >> shift) & 0xFF) * 0.37 for shift in (0, 8, 16))
        drift = shader(tree, 'ShaderNodeCombineXYZ')
        first, stop = window(node, frame_offset)
        rise = p['speed_mps'] * (stop - first) / p['_fps']
        key_values(drift.inputs['Z'], 'default_value', ((first, 0.0), (stop, -rise)))
        moved = vmaths(tree, 'ADD', vmaths(tree, 'ADD', position, drift.outputs[0]), offset)
        noise = shader(tree, 'ShaderNodeTexNoise', {'Vector': moved, 'Scale': 4.0 / p['scale_m'], 'Detail': 3.0})
        if p['freq_hz'] > 0:
            noise.noise_dimensions = '4D'
            seconds = (stop - first) / p['_fps']
            key_values(noise.inputs['W'], 'default_value', ((first, 0.0), (stop, p['freq_hz'] * seconds)))
        # Noise Factor averages 0.5, so twice it keeps the mean density unchanged.
        factor = maths(tree, 'ADD', 1.0 - p['breakup'],
                       maths(tree, 'MULTIPLY', noise.outputs[0], 2.0 * p['breakup']))
        field_ = maths(tree, 'MULTIPLY', field_, factor)
    density = maths(tree, 'MULTIPLY', maths(tree, 'MULTIPLY', field_, p['density']), level.outputs[0])

    volume = shader(tree, 'ShaderNodeVolumePrincipled', {
        'Color': (*p['color'], 1.0), 'Anisotropy': p['anisotropy'], 'Density': density,
        'Density Attribute': '', 'Temperature Attribute': '', 'Color Attribute': '', 'Blackbody Intensity': 0.0})
    if p['emission_strength'] > 0:
        source = {'flame': info['Flame'], 'density': field_, 'temperature': info['Temperature']}[p['emission_from']]
        drive = maths(tree, 'MULTIPLY', source, mask)
        strength = maths(tree, 'MULTIPLY', maths(tree, 'MULTIPLY', drive, p['emission_strength']), level.outputs[0])
        tree.links.new(strength, volume.inputs['Emission Strength'])
        if p['emission_kelvin'] is not None:
            black = shader(tree, 'ShaderNodeBlackbody', {'Temperature': p['emission_kelvin']})
            tree.links.new(black.outputs[0], volume.inputs['Emission Color'])
        else:
            tint = p['emission_color'] or (1.0, 1.0, 1.0)
            volume.inputs['Emission Color'].default_value = (*tint, 1.0)
    output = shader(tree, 'ShaderNodeOutputMaterial')
    tree.links.new(volume.outputs[0], output.inputs['Volume'])
    return material


def build_volumetric(bpy, node, cache: K.CacheManifest, *, envelope=None, frame_offset: int = 0) -> ObjectRef:
    """A ``.vdb`` sequence (a Mantaflow gas bake or any other) as a shaded volume in its domain box."""
    claim(bpy, node)
    p = read_params(node, VOLUME_PARAMS)
    need(not (p['emission_kelvin'] is not None and p['emission_color'] is not None),
         f'{node["id"]}: give emission_kelvin or emission_color, not both')
    cache = verified_cache(bpy, node, cache, ('vdb',))
    num_, den = cache['fps_rational']
    p['_fps'] = num_ / den
    location, scale, centre, half, grids = _domain_placement(cache)
    need(p['emission_strength'] == 0 or p['emission_from'] in grids or not grids,
         f'{node["id"]}: the cache has no {p["emission_from"]} grid; emission_from can be one of '
         f'{", ".join(sorted(grids & {"density", "flame", "temperature"}))}')

    first_number, stop_number = cache['frame_range']
    volume = tag(bpy.data.volumes.new(f'vfx_{node["id"]}'), node)
    volume.filepath = _stored_path(bpy, cache.frame_path(first_number))
    volume.is_sequence = True
    volume.sequence_mode = 'CLIP'
    volume.frame_start = first_number + frame_offset
    volume.frame_duration = stop_number - first_number
    volume.frame_offset = first_number - 1            # file number = scene frame - frame_start + 1 + offset
    obj = link(bpy, f'vfx_{node["id"]}', volume, node, 'volume')
    obj.location = tuple(float(v) for v in location)
    obj.scale = tuple(float(v) for v in scale)
    volume.materials.append(_volume_material(bpy, node, p, centre, half, frame_levels(node, envelope, frame_offset),
                                             frame_offset))
    key_window(obj, *window(node, frame_offset))
    return ObjectRef(node['id'], node['layer'], 'volume', (obj.name,),
                     {'domain_bounds_m': cache['domain_bounds_m'], 'cache_sha256': cache.sha256})


# ---- 2. liquid -------------------------------------------------------------------
LIQUID_PARAMS = {
    'color': (C.hex_to_linear('#d4ecf4')[:3], colour), 'ior': (1.333, num(1.0, 2.5)),
    'roughness': (0.03, num(0, 1)), 'absorption_per_m': (0.6, num(0, 1000)), 'foam': (0.0, num(0, 1)),
    'spray_per_m2': (0.0, num(0, 5000)), 'spray_height_m': (0.08, num(0, 100)),
    'droplet_radius_m': (0.006, num(0.0001, 1)),
}


def _liquid_material(bpy, node, p):
    name = f'vfx_{node["id"]}_liquid'
    material = M.build_principled(bpy, name, (1.0, 1.0, 1.0), roughness=p['roughness'], ior=p['ior'],
                                  transmission=1.0)
    tag(material, node)
    tree = material.node_tree
    surface = next(n for n in tree.nodes if n.type == 'BSDF_PRINCIPLED')
    output = next(n for n in tree.nodes if n.type == 'OUTPUT_MATERIAL')
    if p['absorption_per_m'] > 0:
        absorb = shader(tree, 'ShaderNodeVolumeAbsorption',
                        {'Color': (*p['color'], 1.0), 'Density': p['absorption_per_m']})
        tree.links.new(absorb.outputs[0], output.inputs['Volume'])
    else:
        surface.inputs['Base Color'].default_value = (*p['color'], 1.0)
    if p['foam'] > 0:
        # Foam gathers on upward faces in noisy patches; it scatters instead of refracting.
        geometry = shader(tree, 'ShaderNodeNewGeometry').outputs
        up = shader(tree, 'ShaderNodeSeparateXYZ', {0: geometry['Normal']}).outputs['Z']
        noise = shader(tree, 'ShaderNodeTexNoise', {'Vector': geometry['Position'], 'Scale': 12.0 / p['scale_m'],
                                                    'Detail': 4.0}).outputs[0]
        patch = shader(tree, 'ShaderNodeMapRange', {'Value': maths(tree, 'MULTIPLY', noise, up),
                                                    'From Min': 0.75 - 0.45 * p['foam'],
                                                    'From Max': 0.85 - 0.45 * p['foam']},
                       clamp=True).outputs['Result']
        for socket, wet, foamed in (('Roughness', p['roughness'], 0.75), ('Transmission Weight', 1.0, 0.05)):
            mixed = shader(tree, 'ShaderNodeMapRange', {'Value': patch, 'To Min': wet, 'To Max': foamed},
                           clamp=True).outputs['Result']
            tree.links.new(mixed, surface.inputs[socket])
    return material


def _spray_group(bpy, node, p, droplet_material):
    """Seeded droplets thrown off the surface, added to the mesh they come from."""
    tree = tag(bpy.data.node_groups.new(f'vfx_{node["id"]}_spray', 'GeometryNodeTree'), node)
    for name, direction, kind in (('Geometry', 'INPUT', 'NodeSocketGeometry'),
                                  ('Density', 'INPUT', 'NodeSocketFloat'),
                                  ('Geometry', 'OUTPUT', 'NodeSocketGeometry')):
        tree.interface.new_socket(name, in_out=direction, socket_type=kind)
    source = shader(tree, 'NodeGroupInput').outputs
    seed = node['seed_derived'] & 0x7FFFFFFF
    scatter = shader(tree, 'GeometryNodeDistributePointsOnFaces',
                     {'Mesh': source['Geometry'], 'Density': source['Density'], 'Seed': seed})
    height = shader(tree, 'FunctionNodeRandomValue', {'Seed': seed + 1 & 0x7FFFFFFF}, data_type='FLOAT')
    height.inputs['Min'].default_value = 0.0
    height.inputs['Max'].default_value = p['spray_height_m']
    lift = shader(tree, 'ShaderNodeVectorMath', {0: scatter.outputs['Normal'], 'Scale': height.outputs['Value']},
                  operation='SCALE').outputs[0]
    moved = shader(tree, 'GeometryNodeSetPosition', {'Geometry': scatter.outputs['Points'], 'Offset': lift})
    ball = shader(tree, 'GeometryNodeMeshIcoSphere', {'Radius': p['droplet_radius_m'], 'Subdivisions': 1})
    painted = shader(tree, 'GeometryNodeSetMaterial', {'Geometry': ball.outputs['Mesh']})
    painted.inputs['Material'].default_value = droplet_material
    drops = shader(tree, 'GeometryNodeInstanceOnPoints',
                   {'Points': moved.outputs[0], 'Instance': painted.outputs[0]})
    real = shader(tree, 'GeometryNodeRealizeInstances', {'Geometry': drops.outputs[0]})
    joined = shader(tree, 'GeometryNodeJoinGeometry')
    for piece in (source['Geometry'], real.outputs[0]):
        tree.links.new(piece, joined.inputs[0])
    result = shader(tree, 'NodeGroupOutput', {'Geometry': joined.outputs[0]})
    result.is_active_output = True
    return tree


def modifier_input(modifier, tree, name):
    """The settable property of a Geometry Nodes modifier input, found by its socket name."""
    item = next(i for i in tree.interface.items_tree
                if i.item_type == 'SOCKET' and i.in_out == 'INPUT' and i.name == name)
    return getattr(modifier.properties.inputs, item.identifier)


def build_liquid(bpy, node, cache: K.CacheManifest, *, envelope=None, frame_offset: int = 0) -> ObjectRef:
    """A free-surface liquid bake as a refracting, absorbing mesh with optional foam and spray."""
    claim(bpy, node)
    p = read_params(node, LIQUID_PARAMS)
    cache = verified_cache(bpy, node, cache, ('abc',))
    material = _liquid_material(bpy, node, p)
    objects = mesh_sequence(bpy, f'vfx_{node["id"]}', node, cache, material, frame_offset=frame_offset,
                            kind='liquid')
    if p['spray_per_m2'] > 0:
        droplet = tag(M.build_principled(bpy, f'vfx_{node["id"]}_droplet', (1.0, 1.0, 1.0), roughness=p['roughness'],
                                         ior=p['ior'], transmission=1.0), node)
        tree = _spray_group(bpy, node, p, droplet)
        for obj, (_, level) in zip(objects, frame_levels(node, envelope, frame_offset)):
            modifier = obj.modifiers.new('vfx_spray', 'NODES')
            modifier.node_group = tree
            modifier_input(modifier, tree, 'Density').value = p['spray_per_m2'] * level
    return ObjectRef(node['id'], node['layer'], 'liquid', tuple(o.name for o in objects),
                     {'cache_sha256': cache.sha256})


# ---- 6. interactive light --------------------------------------------------------
def envelope_track(envelope: PhaseEnvelope, first: int, stop: int, position, radius_m: float) -> K.ScalarTrack:
    """An energy curve for an effect with no baked field, shaped by its phases."""
    need(stop > first, 'A track covers at least one frame')
    where = [float(v) for v in triple(position, 'position')]
    return K.ScalarTrack(tuple({'frame': n, 'peak_radiance': float(envelope.intensity(n)), 'centroid_world_m': where,
                                'eff_radius_m': float(radius_m)} for n in range(first, stop)), 'envelope')


def light_power(light_role, track: K.ScalarTrack, frame: int, reference_power_w=REFERENCE_POWER_W) -> float:
    """Watts at ``frame``: ``reference * 2^EV`` at the track's peak, following it elsewhere."""
    return reference_power_w * 2.0 ** light_role['exposure_ev'] * track.gain(frame)


def build_interactive_lights(bpy, light_role: dict, energy_track: K.ScalarTrack, *, node=None, kind: str = 'POINT',
                             reference_power_w: float = REFERENCE_POWER_W, frame_offset: int = 0) -> ObjectRef:
    """A shadow-casting light that follows the effect's brightness, centre and size.

    Only the light's keys depend on the gain, so relighting never re-simulates.
    """
    node = node or {'id': 'layer_6_light', 'layer': 6, 'params': {}}
    claim(bpy, node)
    need(kind in ('POINT', 'AREA'), 'An effect light is POINT or AREA')
    need(set(light_role) == {'casts_shadows', 'peak_kelvin_or_rgb', 'spill_radius_m', 'exposure_ev'},
         'light_role differs from the graph form')
    reference = num(0.001, 1e6)(reference_power_w, 'reference_power_w')
    spec = light_role['peak_kelvin_or_rgb']
    tint = C.light_colour(spec['kelvin'] if 'kelvin' in spec else spec['rgb'])
    spill = float(light_role['spill_radius_m'])

    data = tag(bpy.data.lights.new(f'vfx_{node["id"]}', kind), node)
    data.color = tint
    data.use_shadow = bool(light_role['casts_shadows'])
    data.use_custom_distance = True
    data.cutoff_distance = spill
    obj = link(bpy, f'vfx_{node["id"]}', data, node, 'light')
    for sample in energy_track.samples:
        frame = sample['frame'] + frame_offset
        size = min(spill, max(0.01, float(sample['eff_radius_m'])))
        obj.location = tuple(sample['centroid_world_m'])
        obj.keyframe_insert('location', frame=frame)
        key_values(data, 'energy', ((frame, light_power(light_role, energy_track, sample['frame'], reference)),))
        if kind == 'AREA':
            data.shape = 'DISK'
            key_values(data, 'size', ((frame, 2 * size),))
        else:
            key_values(data, 'shadow_soft_size', ((frame, size),))
    key_window(obj, energy_track.samples[0]['frame'] + frame_offset,
               energy_track.samples[-1]['frame'] + frame_offset + 1)
    return ObjectRef(node['id'], node['layer'], 'light', (obj.name,),
                     {'casts_shadows': data.use_shadow, 'peak_power_w': reference * 2.0 ** light_role['exposure_ev'],
                      'radiance_source': energy_track.radiance_source})


def _drop_keys(obj, path):
    """Remove the animation this module keyed on ``obj.path``."""
    if obj.animation_data and obj.animation_data.action:
        for frame in _keyed_frames(obj, path):
            obj.keyframe_delete(path, frame=frame)


def _fcurves(obj):
    data = obj.animation_data
    if not data or not data.action:
        return []
    action = data.action
    if hasattr(action, 'layers'):          # 4.4+ slotted actions
        return [curve for layer in action.layers for strip in layer.strips
                for bag in strip.channelbags if bag.slot_handle == data.action_slot_handle
                for curve in bag.fcurves]
    return list(action.fcurves)


def _keyed_frames(obj, path):
    return sorted({point.co.x for curve in _fcurves(obj) if curve.data_path == path
                   for point in curve.keyframe_points})


def hide_source(bpy, obj, node, first, stop):
    """Hide an object the node did not create on ``[first, stop)``; :func:`remove_built` restores it."""
    paths = ('hide_render', 'hide_viewport')
    need(not any(_keyed_frames(obj, path) for path in paths),
         f'{node["id"]}: {obj.name} already animates its visibility')
    obj['vfx_hidden_' + node['id']] = json.dumps({path: bool(getattr(obj, path)) for path in paths})
    for path in paths:
        key_values(obj, path, ((first - 1, bool(getattr(obj, path))), (first, True), (stop, False)))


def add_modifier(obj, node, name, kind):
    """A modifier on an existing object, remembered so :func:`remove_built` takes it off again."""
    key = 'vfx_mods_' + node['id']
    modifier = obj.modifiers.new(name, kind)
    obj[key] = json.dumps(json.loads(obj.get(key, '[]')) + [modifier.name])
    return modifier


# ---- shared force fields ---------------------------------------------------------
def node_forces(node, forces) -> list:
    """The graph fields one node listens to: all of them unless ``params.forces`` names some."""
    forces = list(forces or ())
    wanted = node['params'].get('forces')
    if wanted is None:
        return forces
    wanted = [wanted] if isinstance(wanted, str) else wanted
    by_id = {f['id']: f for f in forces}
    missing = [w for w in wanted if w not in by_id]
    need(not missing, f'{node["id"]}: no force field named {", ".join(map(str, missing))}')
    return [by_id[w] for w in wanted]


def _field_sum(tree, forces, position, frame, fps):
    """Nodes for :func:`vfx_engine.recipe.field_acceleration` summed over ``forces``."""
    total = None
    for force in forces:
        strength, radius, axis = force['strength_mps2'], force['radius_m'], tuple(force['direction'])
        seconds = maths(tree, 'DIVIDE', maths(tree, 'SUBTRACT', frame, float(force['start_frame'])), float(fps))
        open_ = maths(tree, 'MULTIPLY', maths(tree, 'GREATER_THAN', frame, force['start_frame'] - 0.5),
                      maths(tree, 'LESS_THAN', frame, force['end_frame'] - 0.5))
        p = vmaths(tree, 'SUBTRACT', position, tuple(force['origin_m']))

        def fade(distance):
            if radius <= 0:
                return 1.0
            base = maths(tree, 'MAXIMUM', maths(tree, 'SUBTRACT', 1.0, maths(tree, 'DIVIDE', distance, radius)), 0.0)
            return maths(tree, 'POWER', base, force['falloff'])

        weight = maths(tree, 'MULTIPLY', open_, strength)
        shape = force['shape']
        if shape == 'uniform':
            weight = maths(tree, 'MULTIPLY', weight, fade(vmaths(tree, 'LENGTH', p)))
            vector = vmaths(tree, 'SCALE', axis, scale=weight)
        elif shape == 'radial':
            distance = vmaths(tree, 'LENGTH', p)
            weight = maths(tree, 'MULTIPLY', weight, fade(distance))
            if force['front_speed_mps'] > 0:
                front = maths(tree, 'MULTIPLY', seconds, force['front_speed_mps'])
                u = maths(tree, 'DIVIDE', maths(tree, 'SUBTRACT', distance, front), force['front_width_m'] / 2)
                shell = maths(tree, 'MAXIMUM', maths(tree, 'SUBTRACT', 1.0, maths(tree, 'MULTIPLY', u, u)), 0.0)
                weight = maths(tree, 'MULTIPLY', weight, maths(tree, 'MULTIPLY', shell, shell))
            vector = vmaths(tree, 'SCALE', vmaths(tree, 'NORMALIZE', p), scale=weight)
        elif shape == 'vortex':
            tangent = vmaths(tree, 'CROSS_PRODUCT', axis, p)
            weight = maths(tree, 'MULTIPLY', weight, fade(vmaths(tree, 'LENGTH', tangent)))
            vector = vmaths(tree, 'SCALE', vmaths(tree, 'NORMALIZE', tangent), scale=weight)
        else:                                   # turbulence: divergence-free ABC flow
            k = math.tau / force['scale_m']
            drift = maths(tree, 'MULTIPLY', seconds, math.tau * force['freq_hz'])
            a, b, c = (maths(tree, 'ADD', drift, phase) for phase in turbulence_phases(force['id']))
            scaled = shader(tree, 'ShaderNodeSeparateXYZ', {0: vmaths(tree, 'SCALE', p, scale=k)}).outputs
            x, y, z = scaled[0], scaled[1], scaled[2]

            def pair(u, phase_u, v, phase_v):
                return maths(tree, 'ADD', maths(tree, 'SINE', maths(tree, 'ADD', u, phase_u)),
                             maths(tree, 'COSINE', maths(tree, 'ADD', v, phase_v)))

            flow = shader(tree, 'ShaderNodeCombineXYZ', {0: pair(z, a, y, c), 1: pair(x, b, z, a),
                                                         2: pair(y, c, x, b)}).outputs[0]
            weight = maths(tree, 'MULTIPLY', maths(tree, 'MULTIPLY', weight, fade(vmaths(tree, 'LENGTH', p))), 0.5)
            vector = vmaths(tree, 'SCALE', flow, scale=weight)
        total = vector if total is None else vmaths(tree, 'ADD', total, vector)
    return total


def force_group(bpy, node, forces, fps):
    """A node group mapping ``(Position, Frame)`` to the summed acceleration of ``forces``."""
    tree = tag(bpy.data.node_groups.new(f'vfx_{node["id"]}_field', 'GeometryNodeTree'), node)
    for name, direction, kind in (('Position', 'INPUT', 'NodeSocketVector'), ('Frame', 'INPUT', 'NodeSocketFloat'),
                                  ('Acceleration', 'OUTPUT', 'NodeSocketVector')):
        tree.interface.new_socket(name, in_out=direction, socket_type=kind)
    source = shader(tree, 'NodeGroupInput').outputs
    total = _field_sum(tree, forces, source['Position'], source['Frame'], fps)
    result = shader(tree, 'NodeGroupOutput')
    if total is None:
        result.inputs['Acceleration'].default_value = (0.0, 0.0, 0.0)
    else:
        tree.links.new(total, result.inputs['Acceleration'])
    result.is_active_output = True
    return tree


def build_force_effectors(bpy, node, forces, *, frame_offset: int = 0) -> ObjectRef:
    """Blender effector objects so smoke, cloth, hair and rigid bodies feel the same fields.

    Solver effectors use Blender's own falloff model, so they follow each field's
    direction, strength, window and moving front but are not numerically identical
    to the analytic field that particles and deformers evaluate.
    """
    claim(bpy, node)
    need(forces, f'{node["id"]}: no force fields to build')
    kinds = {'uniform': 'WIND', 'radial': 'FORCE', 'vortex': 'VORTEX', 'turbulence': 'TURBULENCE'}
    names = []
    for force in forces:
        from mathutils import Vector

        before = set(bpy.data.objects)
        need('FINISHED' in bpy.ops.object.effector_add(type=kinds[force['shape']], location=force['origin_m']),
             f'Blender could not create a {kinds[force["shape"]]} effector')
        obj = (set(bpy.data.objects) - before).pop()
        obj.name = f'vfx_{node["id"]}_{force["id"]}'
        tag(obj, node, 'effector')
        obj.rotation_mode = 'QUATERNION'
        obj.rotation_quaternion = Vector((0, 0, 1)).rotation_difference(Vector(force['direction']))
        field_ = obj.field
        if force['radius_m'] > 0:
            field_.use_max_distance, field_.distance_max = True, force['radius_m']
            field_.falloff_power = force['falloff']
        if force['shape'] == 'turbulence':
            field_.size = force['scale_m'] / 2
            field_.seed = node['seed_derived'] % 100 + 1
        first, stop = force['start_frame'] + frame_offset, force['end_frame'] + frame_offset
        key_values(field_, 'strength', ((first - 1, 0.0), (first, force['strength_mps2']),
                                        (stop - 1, force['strength_mps2']), (stop, 0.0)))
        if force['front_speed_mps'] > 0:
            fps = bpy.context.scene.render.fps / bpy.context.scene.render.fps_base
            half = force['front_width_m'] / 2
            field_.use_min_distance = field_.use_max_distance = True
            for frame in range(first, stop):
                front = force['front_speed_mps'] * (frame - first) / fps
                key_values(field_, 'distance_min', ((frame, max(0.0, front - half)),))
                key_values(field_, 'distance_max', ((frame, front + half),))
        names.append(obj.name)
    return ObjectRef(node['id'], node['layer'], 'effector', tuple(names), {'fields': [f['id'] for f in forces]})


def bind_deformer(bpy, node, obj, forces, *, stiffness: float = 20.0, frame_offset: int = 0):
    """Bend a mesh (foliage, cloth strips) or curves (hair) along the shared fields.

    Displacement is ``acceleration / stiffness`` weighted by the square of the
    height above the object's base (meshes) or of the distance along each strand
    (curves), so roots stay put. The source geometry is never edited.
    """
    need(forces, f'{node["id"]}: no force fields to bind')
    stiffness = num(0.01, 1e6)(stiffness, 'stiffness')
    need(obj.type in ('MESH', 'CURVES'), f'{obj.name}: only meshes and hair curves can be deformed')
    scene = bpy.context.scene
    fps = scene.render.fps / scene.render.fps_base
    tree = tag(bpy.data.node_groups.new(f'vfx_{node["id"]}_bend_{obj.name}', 'GeometryNodeTree'), node)
    for name, direction in (('Geometry', 'INPUT'), ('Geometry', 'OUTPUT')):
        tree.interface.new_socket(name, in_out=direction, socket_type='NodeSocketGeometry')
    geometry = shader(tree, 'NodeGroupInput').outputs['Geometry']
    frame = maths(tree, 'SUBTRACT', shader(tree, 'GeometryNodeInputSceneTime').outputs['Frame'], float(frame_offset))
    group = shader(tree, 'GeometryNodeGroup')
    group.node_tree = force_group(bpy, node, forces, fps)
    # Fields live in world space; vertices live in object space.
    world = shader(tree, 'GeometryNodeSelfObject').outputs[0]
    info = shader(tree, 'GeometryNodeObjectInfo', {'Object': world}, transform_space='ORIGINAL').outputs
    local = shader(tree, 'GeometryNodeInputPosition').outputs[0]
    placed = shader(tree, 'FunctionNodeTransformPoint', {'Vector': local, 'Transform': info['Transform']}).outputs[0]
    tree.links.new(placed, group.inputs['Position'])
    tree.links.new(frame, group.inputs['Frame'])
    inverse = shader(tree, 'FunctionNodeInvertMatrix', {0: info['Transform']}).outputs[0]
    push = shader(tree, 'FunctionNodeTransformDirection',
                  {'Direction': group.outputs['Acceleration'], 'Transform': inverse}).outputs[0]
    if obj.type == 'CURVES':
        along = shader(tree, 'GeometryNodeSplineParameter').outputs['Factor']
    else:
        zs = [v.co.z for v in obj.data.vertices]
        low, span = min(zs), max(max(zs) - min(zs), 1e-6)
        z = shader(tree, 'ShaderNodeSeparateXYZ', {0: local}).outputs['Z']
        along = maths(tree, 'DIVIDE', maths(tree, 'SUBTRACT', z, float(low)), float(span))
    weight = maths(tree, 'DIVIDE', maths(tree, 'MULTIPLY', along, along), stiffness)
    moved = shader(tree, 'GeometryNodeSetPosition', {'Geometry': geometry,
                                                     'Offset': vmaths(tree, 'SCALE', push, scale=weight)})
    result = shader(tree, 'NodeGroupOutput', {'Geometry': moved.outputs[0]})
    result.is_active_output = True
    add_modifier(obj, node, f'vfx_bend_{node["id"]}', 'NODES').node_group = tree
    return tree


# ---- 3. geometry-node simulation -------------------------------------------------
GEONODES_PARAMS = {
    'mode': ('particles', choice('particles', 'ribbon')), 'emit_from': ('disk', choice('disk', 'surface')),
    'origin_m': ((0.0, 0.0, 0.0), triple), 'direction': ((0.0, 0.0, 1.0), triple),
    'spread_deg': (20.0, num(0, 180)), 'emit_radius_m': (0.05, num(0, 1000)),
    'rate_per_s': (200.0, num(0, 100000)), 'max_particles': (4000, whole(1, 100000)),
    'life_s': (1.2, num(0.02, 600)), 'life_jitter': (0.25, num(0, 0.95)),
    'gravity_mps2': (9.81, num(-100, 100)), 'drag_per_s': (0.4, num(0, 100)), 'inherit_velocity': (0.0, num(0, 1)),
    'restitution': (0.35, num(0, 1)), 'friction': (0.25, num(0, 1)),
    'size_m': (0.015, num(0.0001, 100)), 'stretch_s': (0.0, num(0, 1)),
    'trail_s': (0.6, num(0.02, 60)), 'taper': (1.0, num(0, 8)),
    'color': (C.hex_to_linear('#d8d2c8')[:3], colour), 'emission_strength': (0.0, num(0, 10000)),
    'forces': (None, lambda value, label: value),
}


def _socket_frame(bpy, node, anchors, origin):
    """``(object, created)`` the emitter follows: an object, its child or bone socket, or a fixed point."""
    emitter = (anchors or {}).get('emitter')
    if emitter is None:
        empty = link(bpy, f'vfx_{node["id"]}_origin', None, node, 'anchor')
        empty.location = origin
        return empty
    target = bpy.data.objects.get(emitter['object_id'])
    need(target is not None, f'{node["id"]}: emitter object {emitter["object_id"]!r} is not in the scene')
    socket = emitter.get('socket')
    if socket is None:
        return target
    child = next((c for c in target.children if c.name == socket), None)
    if child is not None:
        return child
    need(target.type == 'ARMATURE' and socket in target.data.bones,
         f'{node["id"]}: {target.name} has no child or bone socket {socket!r}')
    empty = link(bpy, f'vfx_{node["id"]}_socket', None, node, 'anchor')
    follow = empty.constraints.new('COPY_TRANSFORMS')
    follow.target, follow.subtarget = target, socket
    return empty


def _collider_objects(bpy, node, anchors):
    out = []
    for row in (anchors or {}).get('colliders', []):
        name = row['object_id'] if isinstance(row, dict) else row
        obj = bpy.data.objects.get(name)
        need(obj is not None, f'{node["id"]}: collider {name!r} is not in the scene')
        need(obj.type == 'MESH', f'{node["id"]}: collider {name!r} is not a mesh')
        out.append(obj)
    return out


def _glow_material(bpy, node, p, fade_attribute='vfx_fade'):
    """Principled surface whose emission and opacity follow the per-point fade."""
    material = M.build_principled(bpy, f'vfx_{node["id"]}_points', p['color'], roughness=0.6)
    tag(material, node)
    tree = material.node_tree
    surface = next(n for n in tree.nodes if n.type == 'BSDF_PRINCIPLED')
    fade = shader(tree, 'ShaderNodeAttribute', attribute_name=fade_attribute, attribute_type='GEOMETRY').outputs['Fac']
    if p['emission_strength'] > 0:
        surface.inputs['Emission Color'].default_value = (*p['color'], 1.0)
        tree.links.new(maths(tree, 'MULTIPLY', fade, p['emission_strength']), surface.inputs['Emission Strength'])
    tree.links.new(fade, surface.inputs['Alpha'])
    return material


class _Graph:
    """Short-hand for wiring one geometry node tree."""

    def __init__(self, tree):
        self.tree = tree

    def node(self, kind, inputs=None, **settings):
        return shader(self.tree, kind, inputs, **settings)

    def math(self, op, a, b=None, c=None):
        return maths(self.tree, op, a, b, c)

    def vmath(self, op, a, b=None, **kw):
        return vmaths(self.tree, op, a, b, **kw)

    def get(self, name, kind='FLOAT'):
        return self.node('GeometryNodeInputNamedAttribute', {'Name': name}, data_type=kind).outputs['Attribute']

    def store(self, geometry, name, value, kind='FLOAT', selection=None):
        inputs = {'Geometry': geometry, 'Name': name}
        if selection is not None:
            inputs['Selection'] = selection
        node = self.node('GeometryNodeStoreNamedAttribute', None, data_type=kind, domain='POINT')
        for key, val in {**inputs, 'Value': value}.items():
            socket = node.inputs[key]
            if isinstance(val, (bool, int, float, str, tuple, list)):
                socket.default_value = val
            else:
                self.tree.links.new(val, socket)
        return node.outputs['Geometry']

    def random(self, low, high, seed, ident=None, kind='FLOAT'):
        node = self.node('FunctionNodeRandomValue', None, data_type=kind)
        sockets = [s for s in node.inputs if s.enabled]
        values = {'Min': low, 'Max': high, 'Seed': seed, **({'ID': ident} if ident is not None else {})}
        for socket in sockets:
            if socket.name in values:
                value = values[socket.name]
                if isinstance(value, (int, float, tuple)):
                    socket.default_value = value
                else:
                    self.tree.links.new(value, socket)
        return next(s for s in node.outputs if s.enabled)

    def choose(self, kind, switch, false, true):
        node = self.node('GeometryNodeSwitch', None, input_type=kind)
        for socket, value in zip(node.inputs, (switch, false, true)):
            if isinstance(value, (bool, int, float, tuple)):
                socket.default_value = value
            else:
                self.tree.links.new(value, socket)
        return node.outputs[0]

    def join(self, *pieces):
        node = self.node('GeometryNodeJoinGeometry')
        for piece in pieces:
            self.tree.links.new(piece, node.inputs[0])
        return node.outputs[0]


def _cone_basis(direction):
    d = np.array(direction, float)
    need(np.linalg.norm(d) > 1e-9, 'direction cannot be zero')
    d /= np.linalg.norm(d)
    u = np.cross(d, (1.0, 0.0, 0.0) if abs(d[0]) < 0.9 else (0.0, 1.0, 0.0))
    u /= np.linalg.norm(u)
    return tuple(map(float, d)), tuple(map(float, u)), tuple(map(float, np.cross(d, u)))


def _particle_tree(bpy, node, p, emitter, colliders, forces, material, fps, frame_offset, surface):
    tree = tag(bpy.data.node_groups.new(f'vfx_{node["id"]}_sim', 'GeometryNodeTree'), node)
    for name, direction, kind in (('Geometry', 'INPUT', 'NodeSocketGeometry'), ('Level', 'INPUT', 'NodeSocketFloat'),
                                  ('Geometry', 'OUTPUT', 'NodeSocketGeometry')):
        tree.interface.new_socket(name, in_out=direction, socket_type=kind)
    g = _Graph(tree)
    group_in = g.node('NodeGroupInput').outputs
    ribbon = p['mode'] == 'ribbon'
    seed = node['seed_derived'] & 0x3FFFFFFF

    sim_in = g.node('GeometryNodeSimulationInput')
    sim_out = g.node('GeometryNodeSimulationOutput')
    need(sim_in.pair_with_output(sim_out), 'Blender could not pair the simulation zone')
    sim_out.state_items.new('FLOAT', 'Carry')           # fractional particles owed to later frames
    sim_out.state_items.new('VECTOR', 'Last')           # emitter position on the previous step
    sim_out.state_items.new('BOOLEAN', 'Started')
    state, delta = sim_in.outputs['Geometry'], sim_in.outputs['Delta Time']
    scene_frame = g.node('GeometryNodeInputSceneTime').outputs['Frame']
    frame = g.math('SUBTRACT', scene_frame, float(frame_offset))
    frame_int = g.node('FunctionNodeFloatToInt', {0: scene_frame}).outputs[0]

    info = g.node('GeometryNodeObjectInfo', {'Object': emitter}, transform_space='ORIGINAL').outputs
    here, turn = info['Location'], info['Rotation']
    if emitter.constraints or emitter.parent:
        # Object Info's decomposed sockets follow the evaluated world matrix.
        here = g.node('FunctionNodeSeparateTransform', {0: info['Transform']}).outputs['Translation']
        turn = g.node('FunctionNodeSeparateTransform', {0: info['Transform']}).outputs['Rotation']
    last = g.choose('VECTOR', sim_in.outputs['Started'], here, sim_in.outputs['Last'])
    emitter_velocity = g.vmath('SCALE', g.vmath('SUBTRACT', here, last), scale=g.math('DIVIDE', 1.0, delta))

    # ---- age and move the survivors
    age = g.math('ADD', g.get('vfx_age'), delta)
    old = g.store(state, 'vfx_age', age)
    expired = g.node('FunctionNodeCompare', None, data_type='FLOAT', operation='GREATER_EQUAL')
    tree.links.new(g.get('vfx_age'), expired.inputs[0])
    tree.links.new(g.get('vfx_life'), expired.inputs[1])
    old = g.node('GeometryNodeDeleteGeometry', {'Geometry': old, 'Selection': expired.outputs[0]}).outputs[0]

    position = g.node('GeometryNodeInputPosition').outputs[0]
    velocity = g.get('vfx_vel', 'FLOAT_VECTOR')
    acceleration = (0.0, 0.0, -p['gravity_mps2'])
    if forces:
        field_node = g.node('GeometryNodeGroup')
        field_node.node_tree = force_group(bpy, node, forces, fps)
        tree.links.new(position, field_node.inputs['Position'])
        tree.links.new(frame, field_node.inputs['Frame'])
        acceleration = g.vmath('ADD', field_node.outputs['Acceleration'], acceleration)
    # Semi-implicit Euler with exact exponential drag, stable at any frame rate.
    damp = g.math('POWER', math.e, g.math('MULTIPLY', delta, -p['drag_per_s']))
    pushed = g.vmath('ADD', velocity, g.vmath('SCALE', acceleration, scale=delta))
    new_velocity = g.vmath('SCALE', pushed, scale=damp)
    step = g.vmath('SCALE', new_velocity, scale=delta)
    target = g.vmath('ADD', position, step)
    radius = p['size_m'] if not ribbon else p['size_m'] * 0.5

    if colliders:
        geometry = [g.node('GeometryNodeObjectInfo', {'Object': c}, transform_space='RELATIVE').outputs['Geometry']
                    for c in colliders]
        solid = g.join(*geometry)
        length = g.vmath('LENGTH', step)
        ray = g.node('GeometryNodeRaycast', {'Target Geometry': solid, 'Source Position': position,
                                             'Ray Direction': g.vmath('NORMALIZE', step),
                                             'Ray Length': g.math('ADD', length, radius)}).outputs
        normal = ray['Hit Normal']
        # Face the normal against the motion, so either side of a thin wall stops the particle.
        against = g.math('GREATER_THAN', g.vmath('DOT_PRODUCT', new_velocity, normal), 0.0)
        normal = g.choose('VECTOR', against, normal, g.vmath('SCALE', normal, scale=-1.0))
        into = g.vmath('DOT_PRODUCT', new_velocity, normal)
        upright = g.vmath('SCALE', normal, scale=into)
        along = g.vmath('SUBTRACT', new_velocity, upright)
        bounced = g.vmath('SUBTRACT', g.vmath('SCALE', along, scale=1.0 - p['friction']),
                          g.vmath('SCALE', upright, scale=p['restitution']))
        rest = g.vmath('ADD', ray['Hit Position'], g.vmath('SCALE', normal, scale=radius))
        target = g.choose('VECTOR', ray['Is Hit'], target, rest)
        new_velocity = g.choose('VECTOR', ray['Is Hit'], new_velocity, bounced)
        # Keep resting particles their own radius off the surface.
        near = g.node('GeometryNodeProximity', {'Target': solid, 'Source Position': target},
                      target_element='FACES').outputs
        away = g.vmath('NORMALIZE', g.vmath('SUBTRACT', target, near['Position']))
        lifted = g.vmath('ADD', near['Position'], g.vmath('SCALE', away, scale=radius))
        close = g.math('MULTIPLY', g.math('LESS_THAN', near['Distance'], radius),
                       g.math('GREATER_THAN', near['Distance'], 1e-6))
        target = g.choose('VECTOR', close, target, lifted)

    # The new position and velocity both derive from the old velocity, so hold the position
    # in an attribute before the velocity attribute is overwritten.
    old = g.store(old, 'vfx_next', target, 'FLOAT_VECTOR')
    old = g.store(old, 'vfx_vel', new_velocity, 'FLOAT_VECTOR')
    old = g.node('GeometryNodeSetPosition', {'Geometry': old,
                                             'Position': g.get('vfx_next', 'FLOAT_VECTOR')}).outputs[0]

    # ---- emit
    level = group_in['Level']
    if ribbon:
        per_frame = 4.0
        count_float = g.math('MULTIPLY', per_frame, g.math('GREATER_THAN', level, 1e-4))
    else:
        count_float = g.math('ADD', sim_in.outputs['Carry'],
                             g.math('MULTIPLY', g.math('MULTIPLY', level, p['rate_per_s']), delta))
    count_floor = g.math('FLOOR', g.math('ADD', count_float, 1e-4))
    carry = g.math('MAXIMUM', g.math('SUBTRACT', count_float, count_floor), 0.0)
    count = g.node('FunctionNodeFloatToInt', {0: count_floor}, rounding_mode='ROUND').outputs[0]
    index = g.node('GeometryNodeInputIndex').outputs[0]
    frame_seed = g.node('FunctionNodeIntegerMath', {0: frame_int, 1: 1009}, operation='MULTIPLY').outputs[0]

    def salt(k):
        return g.node('FunctionNodeIntegerMath', {0: frame_seed, 1: (seed + k * 7919) & 0x3FFFFFFF},
                      operation='ADD').outputs[0]

    born = g.node('GeometryNodePoints', {'Count': count}).outputs[0]
    # Spread births over the step so fast emitters leave a continuous stream, not clumps.
    if ribbon:
        when = g.math('DIVIDE', g.math('ADD', index, 1.0), per_frame)
    else:
        when = g.random(0.0, 1.0, salt(1), index)
    origin = g.vmath('ADD', last, g.vmath('SCALE', g.vmath('SUBTRACT', here, last), scale=when))
    direction, side_u, side_v = _cone_basis(p['direction'])
    if ribbon:
        aimed, start = direction, origin
    else:
        cos_max = math.cos(math.radians(p['spread_deg']))
        cos_t = g.random(cos_max, 1.0, salt(2), index)
        sin_t = g.math('SQRT', g.math('MAXIMUM', g.math('SUBTRACT', 1.0, g.math('MULTIPLY', cos_t, cos_t)), 0.0))
        phi = g.random(0.0, math.tau, salt(3), index)
        aimed = g.vmath('ADD', g.vmath('SCALE', direction, scale=cos_t),
                        g.vmath('ADD', g.vmath('SCALE', side_u, scale=g.math('MULTIPLY', sin_t, g.math('COSINE', phi))),
                                g.vmath('SCALE', side_v, scale=g.math('MULTIPLY', sin_t, g.math('SINE', phi)))))
        disk_r = g.math('MULTIPLY', g.math('SQRT', g.random(0.0, 1.0, salt(4), index)), p['emit_radius_m'])
        disk_a = g.random(0.0, math.tau, salt(5), index)
        offset = g.vmath('ADD', g.vmath('SCALE', side_u, scale=g.math('MULTIPLY', disk_r, g.math('COSINE', disk_a))),
                         g.vmath('SCALE', side_v, scale=g.math('MULTIPLY', disk_r, g.math('SINE', disk_a))))
        start = g.vmath('ADD', origin, g.node('FunctionNodeRotateVector', {0: offset, 1: turn}).outputs[0])
    aimed = g.node('FunctionNodeRotateVector', {0: aimed, 1: turn}).outputs[0]
    if surface is not None:
        mesh = g.node('GeometryNodeObjectInfo', {'Object': surface}, transform_space='RELATIVE').outputs['Geometry']
        scatter = g.node('GeometryNodeDistributePointsOnFaces', {'Mesh': mesh, 'Density': 400.0, 'Seed': salt(6)})
        total = g.node('GeometryNodeAttributeDomainSize', {'Geometry': scatter.outputs['Points']},
                       component='POINTCLOUD').outputs['Point Count']
        pick = g.random(0, 1 << 30, salt(7), index, kind='INT')
        pick = g.node('FunctionNodeIntegerMath', {0: pick, 1: total}, operation='MODULO').outputs[0]
        start = g.node('GeometryNodeSampleIndex',
                       {'Geometry': scatter.outputs['Points'], 'Value': position, 'Index': pick},
                       data_type='FLOAT_VECTOR').outputs[0]
    speed = g.math('MULTIPLY', p['speed_mps'], g.random(0.85, 1.15, salt(8), index))
    launch = g.vmath('ADD', g.vmath('SCALE', aimed, scale=speed),
                     g.vmath('SCALE', emitter_velocity, scale=p['inherit_velocity']))
    life_s = p['trail_s'] if ribbon else p['life_s']
    jitter = 0.0 if ribbon else p['life_jitter']
    born = g.store(born, 'vfx_vel', launch, 'FLOAT_VECTOR')
    born = g.store(born, 'vfx_age', g.math('MULTIPLY', g.math('SUBTRACT', 1.0, when), delta))
    born = g.store(born, 'vfx_life', g.math('MULTIPLY', life_s,
                                            g.random(1.0 - jitter, 1.0 + jitter, salt(9), index)))
    born = g.node('GeometryNodeSetPosition', {'Geometry': born, 'Position': start}).outputs[0]
    merged = g.join(old, born)
    # Oldest points come first, so trimming the front keeps the newest within budget.
    size = g.node('GeometryNodeAttributeDomainSize', {'Geometry': merged}, component='POINTCLOUD').outputs[0]
    excess = g.node('FunctionNodeIntegerMath', {0: size, 1: p['max_particles']}, operation='SUBTRACT').outputs[0]
    over = g.node('FunctionNodeCompare', None, data_type='INT', operation='LESS_THAN')
    ints = [s for s in over.inputs if s.enabled]
    tree.links.new(index, ints[0])
    tree.links.new(excess, ints[1])
    merged = g.node('GeometryNodeDeleteGeometry', {'Geometry': merged, 'Selection': over.outputs[0]}).outputs[0]

    for source, name in ((merged, 'Geometry'), (carry, 'Carry'), (here, 'Last')):
        tree.links.new(source, sim_out.inputs[name])
    sim_out.inputs['Started'].default_value = True

    # ---- draw
    points = sim_out.outputs['Geometry']
    u = g.math('MINIMUM', g.math('DIVIDE', g.get('vfx_age'), g.math('MAXIMUM', g.get('vfx_life'), 1e-6)), 1.0)
    ease_in = g.node('ShaderNodeMapRange', {'Value': u, 'From Max': 0.08}, interpolation_type='SMOOTHSTEP',
                     clamp=True).outputs['Result']
    ease_out = g.node('ShaderNodeMapRange', {'Value': u, 'From Min': 0.55, 'To Min': 1.0, 'To Max': 0.0},
                      interpolation_type='SMOOTHSTEP', clamp=True).outputs['Result']
    fade = ease_out if ribbon else g.math('MULTIPLY', ease_in, ease_out)
    points = g.store(points, 'vfx_fade', fade)

    if ribbon:
        curve = g.node('GeometryNodePointsToCurves', {'Points': points}).outputs[0]
        arc = g.node('GeometryNodeSplineParameter').outputs['Length']
        curve = g.node('GeometryNodeStoreNamedAttribute', {'Geometry': curve, 'Name': 'vfx_uv', 'Value': arc},
                       data_type='FLOAT', domain='POINT').outputs[0]
        profile = g.node('GeometryNodeCurvePrimitiveCircle', {'Radius': p['size_m'], 'Resolution': 8}).outputs[0]
        remain = g.math('MAXIMUM', g.math('SUBTRACT', 1.0, g.math('DIVIDE', g.get('vfx_age'), p['trail_s'])), 0.02)
        shape = g.node('GeometryNodeCurveToMesh', {'Curve': curve, 'Profile Curve': profile,
                                                   'Scale': g.math('POWER', remain, p['taper']),
                                                   'Fill Caps': True}).outputs['Mesh']
    else:
        ball = g.node('GeometryNodeMeshIcoSphere', {'Radius': p['size_m'], 'Subdivisions': 1}).outputs['Mesh']
        heading = g.get('vfx_vel', 'FLOAT_VECTOR')
        facing = g.node('FunctionNodeAlignRotationToVector', {'Vector': heading}, axis='Z').outputs[0]
        length = g.math('ADD', 1.0, g.math('DIVIDE', g.math('MULTIPLY', g.vmath('LENGTH', heading), p['stretch_s']),
                                           p['size_m']))
        width = g.get('vfx_fade')
        scale = g.node('ShaderNodeCombineXYZ', {0: width, 1: width,
                                                2: g.math('MULTIPLY', width, length)}).outputs[0]
        instances = g.node('GeometryNodeInstanceOnPoints', {'Points': points, 'Instance': ball, 'Rotation': facing,
                                                            'Scale': scale}).outputs[0]
        shape = g.node('GeometryNodeRealizeInstances', {'Geometry': instances}).outputs[0]
    painted = g.node('GeometryNodeSetMaterial', {'Geometry': shape})
    painted.inputs['Material'].default_value = material
    g.node('NodeGroupOutput', {'Geometry': painted.outputs[0]}).is_active_output = True
    return tree


def build_geonodes_fx(bpy, node, anchors=None, *, forces=None, envelope=None, frame_offset: int = 0,
                      cache: K.CacheManifest | None = None) -> ObjectRef:
    """Particles or a trailing ribbon, advected by the shared fields and deflected by colliders.

    Without ``cache`` this is a live simulation zone: play it forward from the
    node's first frame, then record it with ``bake_and_pin(..., source=[obj])``.
    With ``cache`` the pinned ``.abc`` frames are streamed instead, which is what
    final renders use.
    """
    claim(bpy, node)
    p = read_params(node, GEONODES_PARAMS)
    p['speed_mps'] = float(node['params']['speed_mps'])
    material = _glow_material(bpy, node, p)
    if cache is not None:
        cache = verified_cache(bpy, node, cache, ('abc',))
        objects = mesh_sequence(bpy, f'vfx_{node["id"]}', node, cache, material, frame_offset=frame_offset,
                                kind='geonodes')
        # Alembic frames carry geometry only; fade is already baked into each instance's size.
        for obj in objects:
            obj['vfx_fade'] = 1.0
        next(n for n in material.node_tree.nodes if n.type == 'ATTRIBUTE').attribute_type = 'OBJECT'
        return ObjectRef(node['id'], node['layer'], 'geonodes', tuple(o.name for o in objects),
                         {'cache_sha256': cache.sha256})

    scene = bpy.context.scene
    fps = scene.render.fps / scene.render.fps_base
    emitter = _socket_frame(bpy, node, anchors, p['origin_m'])
    surface = None
    if p['emit_from'] == 'surface':
        need(emitter.type == 'MESH', f'{node["id"]}: surface emission needs a mesh emitter')
        surface = emitter
    colliders = _collider_objects(bpy, node, anchors)
    fields_ = node_forces(node, forces)
    tree = _particle_tree(bpy, node, p, emitter, colliders, fields_, material, fps, frame_offset, surface)

    holder = tag(bpy.data.meshes.new(f'vfx_{node["id"]}'), node)
    obj = link(bpy, f'vfx_{node["id"]}', holder, node, 'geonodes')
    holder.materials.append(material)
    modifier = obj.modifiers.new('vfx_sim', 'NODES')
    modifier.node_group = tree
    first, stop = window(node, frame_offset)
    level = modifier_input(modifier, tree, 'Level')
    for frame, value in frame_levels(node, envelope, frame_offset):
        level.value = value
        level.keyframe_insert('value', frame=frame)
    # The zone starts and stops with the node, whatever range the scene plays.
    bake = modifier.bakes[0]
    bake.use_custom_simulation_frame_range = True
    bake.frame_start, bake.frame_end = first, stop - 1
    key_window(obj, first, stop, viewport=False)
    return ObjectRef(node['id'], node['layer'], 'geonodes', (obj.name,),
                     {'mode': p['mode'], 'fields': [f['id'] for f in fields_],
                      'colliders': [c.name for c in colliders], 'emitter': emitter.name})


# ---- 4. optical ------------------------------------------------------------------
DISPLACE_AOV = 'vfx_displace'
OPTICAL_PARAMS = {
    'mode': ('rim', choice('rim', 'shimmer', 'surface', 'dissolve')),
    'origin_m': ((0.0, 0.0, 0.0), triple), 'radius_m': (0.5, num(0.001, 1000)),
    'offset_m': (0.01, num(0, 10)), 'color': (C.hex_to_linear('#9fd8ff')[:3], colour),
    'strength': (2.0, num(0, 10000)), 'facing_power': (2.0, num(0.1, 16)), 'noise_scale_m': (0.25, num(0.001, 100)),
    'displace_px': (2.0, num(0, 64)), 'dispersion': (0.15, num(0, 1)),
    'tint_amount': (0.0, num(0, 1)), 'roughness_to': (None, num(0, 1)), 'coat_add': (0.0, num(0, 1)),
    'edge_m': (0.15, num(0.001, 100)), 'breakup': (0.5, num(0, 2)), 'persist': (True, lambda v, label: v is True),
    'cells_per_m': (12.0, num(0.1, 1000)),
}


def _progress_pairs(node, envelope, frame_offset, persist):
    """Keys that rise from zero to one: monotonic for residue, else following the envelope."""
    first, stop = window(node, frame_offset)
    levels = frame_levels(node, envelope, frame_offset)
    if envelope is None:
        span = max(stop - first - 1, 1)
        return [(frame, (frame - first) / span) for frame, _ in levels]
    reached, out = 0.0, [(first - 1, 0.0)]
    for frame, level in levels:
        reached = max(reached, level) if persist else level
        out.append((frame, reached))
    return out


def _resolve_targets(bpy, node, targets):
    out = []
    for target in targets:
        obj = bpy.data.objects.get(target) if isinstance(target, str) else target
        need(obj is not None, f'{node["id"]}: target {target!r} is not in the scene')
        out.append(obj)
    return out


def _override_slots(bpy, node, obj, make):
    """Swap each material slot for a variant, at object level so instances and masters are untouched."""
    need(obj.type in ('MESH', 'CURVES', 'CURVE', 'FONT', 'META'), f'{obj.name} takes no materials')
    need(len(obj.material_slots) > 0, f'{node["id"]}: {obj.name} needs a material slot for a surface response')
    key = 'vfx_slots_' + node['id']
    saved = []
    for index, slot in enumerate(obj.material_slots):
        source = slot.material
        saved.append([index, slot.link, source.name if source is not None and slot.link == 'OBJECT' else None])
        variant = make(source, f'vfx_{node["id"]}_{obj.name}_{index}')
        slot.link = 'OBJECT'
        slot.material = variant
    obj[key] = json.dumps(saved)
    return saved


def _shell_mesh(bpy, node, p, target, name):
    """A thin copy of the target pushed out along its normals, or a sphere at the origin."""
    if target is None:
        mesh = icosphere(bpy, name, p['radius_m'], node, subdivisions=4)
        obj = link(bpy, name, mesh, node, 'optical')
        obj.location = p['origin_m']
    else:
        need(target.type == 'MESH', f'{target.name}: a shell needs a mesh target')
        mesh = tag(bpy.data.meshes.new_from_object(
            target.evaluated_get(bpy.context.evaluated_depsgraph_get())), node)
        mesh.materials.clear()
        for vertex, normal in zip(mesh.vertices, [n.vector.copy() for n in mesh.vertex_normals]):
            vertex.co += normal * p['offset_m']
        obj = link(bpy, name, mesh, node, 'optical')
        obj.matrix_world = target.matrix_world.copy()
        follow = obj.constraints.new('COPY_TRANSFORMS')
        follow.target = target
    for polygon in mesh.polygons:
        polygon.use_smooth = True
    obj.visible_shadow = False
    return obj


def _view_facing(tree, power):
    weight = shader(tree, 'ShaderNodeLayerWeight', {'Blend': 0.5}).outputs['Facing']
    return maths(tree, 'POWER', weight, power)


def _rim_material(bpy, node, p, levels):
    material = blank_material(bpy, f'vfx_{node["id"]}_rim', node)
    tree = material.node_tree
    level = shader(tree, 'ShaderNodeValue')
    level.name = 'vfx_level'
    key_values(level.outputs[0], 'default_value', levels)
    coverage = maths(tree, 'MULTIPLY', _view_facing(tree, p['facing_power']), level.outputs[0])
    clear = shader(tree, 'ShaderNodeBsdfTransparent').outputs[0]
    glow = shader(tree, 'ShaderNodeEmission', {'Color': (*p['color'], 1.0), 'Strength': p['strength']}).outputs[0]
    mixed = shader(tree, 'ShaderNodeMixShader', {0: coverage, 1: clear, 2: glow}).outputs[0]
    shader(tree, 'ShaderNodeOutputMaterial', {'Surface': mixed})
    material.surface_render_method = 'BLENDED'
    return material


def _shimmer_material(bpy, node, p, levels, frame_offset, fps):
    """Invisible in the beauty pass; writes a screen displacement vector for the compositor."""
    material = blank_material(bpy, f'vfx_{node["id"]}_shimmer', node)
    tree = material.node_tree
    level = shader(tree, 'ShaderNodeValue')
    level.name = 'vfx_level'
    key_values(level.outputs[0], 'default_value', levels)
    geometry = shader(tree, 'ShaderNodeNewGeometry')
    position = geometry.outputs['Position']
    first, stop = window(node, frame_offset)
    drift = shader(tree, 'ShaderNodeCombineXYZ')
    key_values(drift.inputs['Z'], 'default_value',
               ((first, 0.0), (stop, -node['params']['speed_mps'] * (stop - first) / fps)))
    noise = shader(tree, 'ShaderNodeTexNoise', {'Vector': vmaths(tree, 'ADD', position, drift.outputs[0]),
                                                'Scale': 1.0 / p['noise_scale_m'], 'Detail': 2.0}).outputs['Color']
    vector = vmaths(tree, 'SUBTRACT', noise, (0.5, 0.5, 0.5))
    # Fade to nothing at the silhouette so the refraction has no visible outline.
    inward = maths(tree, 'SUBTRACT', 1.0, _view_facing(tree, 1.0))
    amount = maths(tree, 'MULTIPLY', maths(tree, 'MULTIPLY', inward, level.outputs[0]), 2.0 * p['displace_px'])
    # A ray crosses the shell twice and AOVs add up, so only the near face writes.
    amount = maths(tree, 'MULTIPLY', amount, maths(tree, 'SUBTRACT', 1.0, geometry.outputs['Backfacing']))
    aov = shader(tree, 'ShaderNodeOutputAOV', {'Color': vmaths(tree, 'SCALE', vector, scale=amount)})
    aov.aov_name = DISPLACE_AOV
    clear = shader(tree, 'ShaderNodeBsdfTransparent').outputs[0]
    shader(tree, 'ShaderNodeOutputMaterial', {'Surface': clear})
    material.surface_render_method = 'BLENDED'
    return material


def ensure_aov(view_layer, name, kind='COLOR'):
    found = view_layer.aovs.get(name)
    if found is None:
        found = view_layer.aovs.add()
        found.name, found.type = name, kind
    return found


def build_optical_fx(bpy, node, targets=None, *, envelope=None, frame_offset: int = 0) -> list:
    """View-dependent shells and reversible surface changes.

    ``rim`` and ``shimmer`` add a thin shell around each target (or a sphere at
    ``origin_m``). ``surface`` spreads wetness, scorch or wear over the targets
    and ``dissolve`` removes them cell by cell, both on copies of their materials.
    """
    claim(bpy, node)
    p = read_params(node, OPTICAL_PARAMS)
    p['speed_mps'] = float(node['params']['speed_mps'])
    mode = p['mode']
    targets = _resolve_targets(bpy, node, targets or [])
    first, stop = window(node, frame_offset)
    scene = bpy.context.scene
    fps = scene.render.fps / scene.render.fps_base
    refs = []

    if mode in ('surface', 'dissolve'):
        need(targets, f'{node["id"]}: {mode} needs at least one target')
        pairs = _progress_pairs(node, envelope, frame_offset, p['persist'])
        for obj in targets:
            def make(source, name):
                material, value = M.build_surface_delta(
                    bpy, source, name, origin_m=p['origin_m'], radius_m=p['radius_m'], edge_m=p['edge_m'],
                    breakup=p['breakup'], tint=p['color'], tint_amount=p['tint_amount'],
                    roughness_to=p['roughness_to'], coat_add=p['coat_add'],
                    alpha_cells=p['cells_per_m'] if mode == 'dissolve' else None)
                key_values(value.outputs[0], 'default_value', pairs)
                return tag(material, node)

            _override_slots(bpy, node, obj, make)
            refs.append(ObjectRef(node['id'], node['layer'], mode, (obj.name,), {'overrides': True}))
        return refs

    levels = frame_levels(node, envelope, frame_offset)
    if mode == 'rim':
        material = _rim_material(bpy, node, p, levels)
    else:
        material = _shimmer_material(bpy, node, p, levels, frame_offset, fps)
        ensure_aov(bpy.context.view_layer, DISPLACE_AOV)
    for index, target in enumerate(targets or [None]):
        obj = _shell_mesh(bpy, node, p, target, f'vfx_{node["id"]}_{index}')
        obj.data.materials.append(material)
        if mode == 'shimmer':
            obj['optical_displace_pass'] = True
        if target is None and p['speed_mps'] > 0:
            grown = 1.0 + p['speed_mps'] * (stop - first) / fps / p['radius_m']
            key_values(obj, 'scale', ((first, (1.0, 1.0, 1.0)), (stop, (grown,) * 3)))
        key_window(obj, first, stop)
        refs.append(ObjectRef(node['id'], node['layer'], mode, (obj.name,),
                              {'displace_aov': DISPLACE_AOV if mode == 'shimmer' else None}))
    return refs


# ---- 5. destruction --------------------------------------------------------------
DESTRUCTION_PARAMS = {
    'pieces': (24, whole(2, 400)), 'impact_m': (None, triple), 'impact_radius_m': (None, num(0.001, 1e4)),
    'impact_bias': (0.5, num(0, 1)), 'direction': (None, triple), 'aim': (0.5, num(0, 1)),
    'falloff': (1.0, num(0, 8)), 'spin_rps': (0.5, num(0, 50)), 'release_frame': (None, whole(0, 1_000_000)),
    'density_kg_m3': (2000.0, num(1, 30000)), 'strength_pa': (20000.0, num(0, 1e10)),
    'restitution': (0.15, num(0, 1)), 'friction': (0.6, num(0, 1)), 'gap_m': (0.001, num(0, 0.05)),
    'substeps': (10, whole(1, 100)), 'iterations': (30, whole(1, 1000)), 'emitters': (6, whole(0, 32)),
    'color': (C.hex_to_linear('#9a958e')[:3], colour),
    'interior_color': (C.hex_to_linear('#8a8580')[:3], colour), 'interior_roughness': (0.92, num(0, 1)),
    'interior_grain': (0.5, num(0, 1)),
}
MIN_SLIVER_FRACTION = 1e-6
RIGID_SCENE_FLAG = 'vfx_made_rigid_world'


def _closed(bm) -> bool:
    """Watertight and manifold: every edge joins exactly two faces."""
    return bool(bm.faces) and all(len(e.link_faces) == 2 for e in bm.edges)


def _world_bmesh(bpy, node, obj):
    """The evaluated target in world space, proven closed, keeping materials and UVs."""
    import bmesh

    need(obj.type == 'MESH', f'{node["id"]}: {obj.name} is not a mesh and cannot be fractured')
    evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    mesh = evaluated.to_mesh()
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
    finally:
        evaluated.to_mesh_clear()
    matrix = obj.matrix_world.copy()
    bm.transform(matrix)
    if matrix.determinant() < 0:            # a mirrored object would otherwise turn inside out
        bmesh.ops.reverse_faces(bm, faces=bm.faces)
    bm.normal_update()
    if not _closed(bm):
        bm.free()
        need(False, f'{node["id"]}: {obj.name} is not a closed manifold mesh, so it has no inside to fracture')
    if bm.calc_volume(signed=True) < 0:
        bmesh.ops.reverse_faces(bm, faces=bm.faces)
        bm.normal_update()
    return bm


def _inside_tree(tree, point) -> bool:
    """Ray parity, voted over three skew directions so a grazed edge cannot flip the answer."""
    from mathutils import Vector

    votes = 0
    for direction in ((0.5773, 0.5774, 0.5772), (-0.8018, 0.2672, 0.5345), (0.2673, -0.5345, -0.8018)):
        ray, origin, hits = Vector(direction), Vector(point), 0
        while hits < 1000:
            location, _, index, _ = tree.ray_cast(origin, ray)
            if index is None:
                break
            hits, origin = hits + 1, location + ray * 1e-6
        votes += hits & 1
    return votes >= 2


def _cell_seeds(node, bm, count, impact, radius, bias):
    """Seeded points inside the solid, a ``bias`` share of them crowded around the impact."""
    from mathutils.bvhtree import BVHTree

    rng = np.random.default_rng(node['seed_derived'])
    tree = BVHTree.FromBMesh(bm)
    points = np.array([v.co for v in bm.verts], float)
    low, high = points.min(0), points.max(0)
    span = high - low
    near = int(round(count * bias))
    seeds, attempts = [], 0
    min_gap = 0.25 * float(np.prod(np.maximum(span, 1e-6))) ** (1 / 3) / count ** (1 / 3)
    while len(seeds) < count:
        attempts += 1
        need(attempts <= 400 * count + 2000,
             f'{node["id"]}: could not place {count} cells inside the solid; ask for fewer pieces')
        if len(seeds) < near:
            candidate = rng.normal(impact, radius / 3)
            spacing = min_gap * 0.35
        else:
            candidate = low + rng.random(3) * span
            spacing = min_gap
        if attempts > 100 * count:          # thin shells reject spacing long before they reject points
            spacing = 0.0
        if not _inside_tree(tree, candidate):
            continue
        if seeds and np.min(np.linalg.norm(np.array(seeds) - candidate, axis=1)) <= max(spacing, 1e-5):
            continue
        seeds.append(candidate)
    return np.array(seeds)


def _voronoi_cell(index, seeds, low, high, gap):
    """Cell ``index`` as a closed convex ``bmesh`` clipped to the box ``[low, high]``."""
    import bmesh
    from mathutils import Matrix, Vector

    bm = bmesh.new()
    size = high - low
    bmesh.ops.create_cube(bm, size=1.0, matrix=Matrix.LocRotScale(Vector((low + high) / 2), None, Vector(size)))
    seed = seeds[index]
    distances = np.linalg.norm(seeds - seed, axis=1)
    for other in np.argsort(distances, kind='stable'):
        if other == index:
            continue
        reach = max((np.linalg.norm(np.array(v.co) - seed) for v in bm.verts), default=0.0)
        if distances[other] / 2 - gap / 2 > reach:          # every later plane is farther still
            break
        normal = (seeds[other] - seed) / distances[other]
        anchor = (seeds[other] + seed) / 2 - normal * gap / 2
        if max(float(np.dot(np.array(v.co) - anchor, normal)) for v in bm.verts) <= 1e-7:
            continue
        bmesh.ops.bisect_plane(bm, geom=list(bm.verts) + list(bm.edges) + list(bm.faces), plane_co=Vector(anchor),
                               plane_no=Vector(normal), clear_outer=True, dist=1e-7)
        rim = [e for e in bm.edges if e.is_boundary]
        if rim:
            bmesh.ops.holes_fill(bm, edges=rim, sides=0)
        if not bm.faces:
            break
    if bm.faces:
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    return bm


def _islands(bm):
    """Vertex-index sets of each disconnected piece; a concave solid can yield several per cell."""
    bm.verts.ensure_lookup_table()
    bm.verts.index_update()
    seen, out = set(), []
    for vertex in bm.verts:
        if vertex.index in seen:
            continue
        stack, group = [vertex], set()
        seen.add(vertex.index)
        while stack:
            current = stack.pop()
            group.add(current.index)
            for edge in current.link_edges:
                other = edge.other_vert(current)
                if other.index not in seen:
                    seen.add(other.index)
                    stack.append(other)
        out.append(group)
    return out


def _volume_centroid(bm):
    total, moment = 0.0, np.zeros(3)
    origin = np.array(bm.verts[0].co, float)          # keeps the sum accurate far from the world origin
    for triangle in bm.calc_loop_triangles():
        a, b, c = (np.array(loop.vert.co, float) - origin for loop in triangle)
        volume = float(np.dot(a, np.cross(b, c))) / 6
        total += volume
        moment += volume * (a + b + c) / 4
    if abs(total) < 1e-15:
        return 0.0, np.mean([v.co for v in bm.verts], axis=0)
    return abs(total), origin + moment / total


def _interior_material(bpy, node, p, scale_m):
    material = M.build_principled(bpy, f'vfx_{node["id"]}_interior', p['interior_color'],
                                  roughness=p['interior_roughness'])
    tag(material, node)
    if p['interior_grain'] > 0:          # broken faces are rough; flat Voronoi planes are not
        tree = material.node_tree
        surface = next(n for n in tree.nodes if n.type == 'BSDF_PRINCIPLED')
        position = shader(tree, 'ShaderNodeTexCoord').outputs['Object']
        grain = shader(tree, 'ShaderNodeTexNoise', {'Vector': position, 'Scale': 14.0 / max(scale_m, 1e-3),
                                                    'Detail': 6.0, 'Roughness': 0.7}).outputs[0]
        bump = shader(tree, 'ShaderNodeBump', {'Height': grain, 'Strength': p['interior_grain'],
                                               'Distance': 0.04 * scale_m})
        tree.links.new(bump.outputs['Normal'], surface.inputs['Normal'])
    return material


def _boolean_cell(bpy, node, source, cell, interior):
    """``source`` intersected with one cell by the Exact solver; cut faces take the interior material."""
    import bmesh

    mesh = bpy.data.meshes.new('vfx_cell')
    cell.to_mesh(mesh)
    mesh.materials.append(interior)
    cutter = bpy.data.objects.new('vfx_cell', mesh)
    bpy.context.scene.collection.objects.link(cutter)
    modifier = source.modifiers.new('vfx_cut', 'BOOLEAN')
    try:
        modifier.operation, modifier.solver, modifier.material_mode = 'INTERSECT', 'EXACT', 'TRANSFER'
        modifier.object = cutter
        bpy.context.view_layer.update()
        result = bpy.data.meshes.new_from_object(source.evaluated_get(bpy.context.evaluated_depsgraph_get()),
                                                 preserve_all_data_layers=True,
                                                 depsgraph=bpy.context.evaluated_depsgraph_get())
    finally:
        source.modifiers.remove(modifier)
        bpy.data.objects.remove(cutter)
        bpy.data.meshes.remove(mesh)
    bm = bmesh.new()
    bm.from_mesh(result)
    materials = list(result.materials)
    bpy.data.meshes.remove(result)
    return bm, materials


def _fracture(bpy, node, p, target, offset):
    """Cut one target into cells. Returns ``(fragments, contacts, dropped)`` in world space.

    A fragment is ``{mesh, centroid, volume}``; ``contacts`` maps a fragment pair to
    the area and centre of the cut face they share, measured on the cut geometry.
    """
    import bmesh

    bm = _world_bmesh(bpy, node, target)
    points = np.array([v.co for v in bm.verts], float)
    low, high = points.min(0), points.max(0)
    extent = float(max(high - low))
    total_volume = bm.calc_volume(signed=False)
    need(total_volume > 1e-12, f'{node["id"]}: {target.name} has no volume')
    impact = np.array(p['impact_m'] if p['impact_m'] is not None else (low + high) / 2, float)
    radius = p['impact_radius_m'] or extent
    seeded = {**node, 'seed_derived': (node['seed_derived'] + offset * 2654435761) % 2 ** 32}
    seeds = _cell_seeds(seeded, bm, p['pieces'], impact, radius, p['impact_bias'])

    interior = bpy.data.materials.get(f'vfx_{node["id"]}_interior') or _interior_material(bpy, node, p, extent)
    mesh = bpy.data.meshes.new('vfx_source')
    bm.to_mesh(mesh)
    bm.free()
    slots = [slot.material for slot in target.material_slots]
    exterior = None
    if not slots or any(m is None for m in slots):
        exterior = tag(M.build_principled(bpy, f'vfx_{node["id"]}_exterior_{offset}', p['color'], roughness=0.7),
                       node)
    mesh.materials.clear()
    for material in slots or [None]:
        mesh.materials.append(material or exterior)
    source = bpy.data.objects.new('vfx_source', mesh)
    bpy.context.scene.collection.objects.link(source)

    pad = 0.05 * extent + 0.01
    fragments, faces_by_plane, dropped = [], {}, 0
    try:
        for index in range(len(seeds)):
            cell = _voronoi_cell(index, seeds, low - pad, high + pad, p['gap_m'])
            if not cell.faces:
                cell.free()
                continue
            piece, materials = _boolean_cell(bpy, node, source, cell, interior)
            cell.free()
            if not piece.faces:
                piece.free()
                continue
            inside_slot = materials.index(interior)
            for group in _islands(piece):
                part = piece.copy()
                part.verts.ensure_lookup_table()
                part.verts.index_update()
                bmesh.ops.delete(part, geom=[v for v in part.verts if v.index not in group], context='VERTS')
                part.normal_update()
                if not _closed(part):
                    part.free()
                    piece.free()
                    need(False, f'{node["id"]}: the Exact solver left an open fragment of {target.name}; '
                                'check the mesh for self-intersections or zero-area faces')
                volume, centroid = _volume_centroid(part)
                if volume < MIN_SLIVER_FRACTION * total_volume:
                    dropped += 1
                    part.free()
                    continue
                number = len(fragments)
                _record_cut_faces(part, inside_slot, index, seeds, p['gap_m'], extent, number, faces_by_plane)
                part.transform(Matrix.Translation(-Vector(centroid)))
                made = bpy.data.meshes.new(f'vfx_{node["id"]}_piece')
                part.to_mesh(made)
                part.free()
                for material in materials:
                    made.materials.append(material)
                fragments.append({'mesh': tag(made, node), 'centroid': centroid, 'volume': volume})
            piece.free()
    finally:
        bpy.data.objects.remove(source)
        bpy.data.meshes.remove(mesh)
    need(len(fragments) >= 2, f'{node["id"]}: {target.name} did not break into pieces')

    contacts = {}
    for (i, j), sides in faces_by_plane.items():
        for a, one in sides.get(i, {}).items():
            for b, two in sides.get(j, {}).items():
                slack = p['gap_m'] + 1e-4 * max(1.0, extent)
                if np.any(one['low'] > two['high'] + slack) or np.any(two['low'] > one['high'] + slack):
                    continue
                area = min(one['area'], two['area'])
                if area > 1e-9:
                    centre = (one['moment'] / one['area'] + two['moment'] / two['area']) / 2
                    previous = contacts.get((a, b))
                    if previous:
                        joined = previous['area'] + area
                        centre = (previous['centre'] * previous['area'] + centre * area) / joined
                        area = joined
                    contacts[(a, b)] = {'area': area, 'centre': centre}
    return fragments, contacts, dropped


def _record_cut_faces(part, inside_slot, cell, seeds, gap, extent, number, faces_by_plane):
    """File each interior face under the bisector plane that made it."""
    delta = seeds - seeds[cell]
    lengths = np.linalg.norm(delta, axis=1)
    lengths[cell] = 1.0
    normals = delta / lengths[:, None]
    anchors = (seeds + seeds[cell]) / 2 - normals * gap / 2
    tolerance = 2e-4 * max(1.0, extent)
    for face in part.faces:
        if face.material_index != inside_slot:
            continue
        centre, normal = np.array(face.calc_center_median(), float), np.array(face.normal, float)
        off_plane = np.abs(np.einsum('ij,ij->i', centre - anchors, normals))
        fits = np.where((normals @ normal > 0.999) & (off_plane < tolerance))[0]
        fits = fits[fits != cell]
        if not len(fits):
            continue
        other = int(fits[np.argmin(off_plane[fits])])
        key = (min(cell, other), max(cell, other))
        area = face.calc_area()
        points = np.array([v.co for v in face.verts], float)
        row = faces_by_plane.setdefault(key, {}).setdefault(cell, {}).setdefault(
            number, {'area': 0.0, 'moment': np.zeros(3), 'low': points.min(0), 'high': points.max(0)})
        row['area'] += area
        row['moment'] += centre * area
        row['low'], row['high'] = np.minimum(row['low'], points.min(0)), np.maximum(row['high'], points.max(0))


def rigid_world(bpy):
    """The scene's rigid body world with body and constraint collections, made if absent."""
    scene = bpy.context.scene
    if scene.rigidbody_world is None:
        need('FINISHED' in bpy.ops.rigidbody.world_add(), 'Blender could not create a rigid body world')
        scene[RIGID_SCENE_FLAG] = True
    world = scene.rigidbody_world
    if world.collection is None:
        world.collection = bpy.data.collections.new('vfx_rigid_bodies')
    if world.constraints is None:
        world.constraints = bpy.data.collections.new('vfx_rigid_constraints')
    return world


def _add_collider(bpy, node, world, obj, p):
    """Make ``obj`` a passive body if it is not one already; remembered for :func:`remove_built`."""
    mine = obj.rigid_body is None
    if not mine and not any(key.startswith('vfx_rigid_') for key in obj.keys()):
        return                                  # the scene's own rigid body keeps its settings
    if mine:
        world.collection.objects.link(obj)
        body = obj.rigid_body
        body.type, body.collision_shape = 'PASSIVE', 'MESH'
        body.restitution, body.friction = p['restitution'], p['friction']
        body.use_margin, body.collision_margin = True, 0.0005
    obj['vfx_rigid_' + node['id']] = True


def _linear_keys(obj, paths, frames):
    for curve in _fcurves(obj):
        if curve.data_path in paths:
            for point in curve.keyframe_points:
                if round(point.co.x) in frames:
                    point.interpolation = 'LINEAR'


def _launch(node, p, rng, centroid, impact, radius, speed):
    """Initial ``(velocity, angular velocity)`` of one fragment."""
    away = centroid - impact
    distance = float(np.linalg.norm(away))
    away = away / distance if distance > 1e-9 else np.array((0.0, 0.0, 1.0))
    if p['direction'] is not None:
        push = np.array(p['direction'], float)
        need(np.linalg.norm(push) > 1e-9, f'{node["id"]}: direction cannot be zero')
        away = away * (1 - p['aim']) + push / np.linalg.norm(push) * p['aim']
        length = np.linalg.norm(away)
        away = away / length if length > 1e-9 else push / np.linalg.norm(push)
    weight = max(0.0, 1.0 - distance / radius) ** p['falloff'] if p['falloff'] > 0 else float(distance < radius)
    velocity = away * speed * weight * float(rng.uniform(0.85, 1.15))
    axis = rng.normal(size=3)
    axis /= np.linalg.norm(axis)
    spin = axis * math.tau * p['spin_rps'] * weight * float(rng.uniform(0.3, 1.0))
    return velocity, spin


def trigger_frame(node, envelope, params, frame_offset=0) -> int:
    """The scene frame the solid lets go: ``release_frame``, else the end of anticipation."""
    first, stop = node['start_frame'], node['end_frame']
    wanted = params.get('release_frame')
    if wanted is None:
        wanted = envelope.bounds[0] if envelope is not None else first + 1
    need(stop - first >= 3, f'{node["id"]}: destruction needs at least three frames')
    if params.get('release_frame') is not None:
        need(first + 1 <= wanted <= stop - 2, f'{node["id"]}: release_frame is in [{first + 1}, {stop - 2}]')
    return int(min(max(wanted, first + 1), stop - 2)) + frame_offset


def build_destruction_fx(bpy, node, targets, anchors=None, *, envelope=None, frame_offset: int = 0,
                         cache: K.CacheManifest | None = None) -> ObjectRef:
    """Fracture solids into Voronoi cells that hold together until struck.

    Each target stays visible until the release frame, then its cells replace it
    as convex rigid bodies joined by constraints that break when the impulse
    passes ``strength_pa * shared area * step``. ``speed_mps`` is the burst speed
    at the impact point. Without ``cache`` the bodies simulate live: play from the
    node's first frame, or record them with ``bake_and_pin(..., source=ref.objects(bpy))``.
    With ``cache`` the pinned frames are streamed instead.
    """
    claim(bpy, node)
    p = read_params(node, DESTRUCTION_PARAMS)
    p['speed_mps'] = float(node['params']['speed_mps'])
    targets = _resolve_targets(bpy, node, targets or [])
    need(targets, f'{node["id"]}: destruction needs at least one target')
    need(len(set(targets)) == len(targets), f'{node["id"]}: a target is listed twice')
    colliders = _collider_objects(bpy, node, anchors)
    need(not set(colliders) & set(targets), f'{node["id"]}: a target cannot also be a collider')
    for target in targets:
        world = bpy.context.scene.rigidbody_world
        need(world is None or world.collection is None or target.name not in world.collection.objects,
             f'{node["id"]}: {target.name} is already a rigid body; remove it from the simulation first')
    first, stop = window(node, frame_offset)
    release = trigger_frame(node, envelope, p, frame_offset)
    scene = bpy.context.scene
    fps = scene.render.fps / scene.render.fps_base

    if cache is not None:
        cache = verified_cache(bpy, node, cache, ('abc',))
        materials = _cached_materials(bpy, node, p, targets)
        objects = mesh_sequence(bpy, f'vfx_{node["id"]}', node, cache, materials, frame_offset=frame_offset,
                                kind='destruction', read=('VERT', 'POLY', 'UV'))
        for obj, number in zip(objects, cache.frame_numbers):
            if number + frame_offset < release:          # the intact target is still on screen
                _drop_keys(obj, 'hide_render')
                _drop_keys(obj, 'hide_viewport')
                obj.hide_render = obj.hide_viewport = True
        for target in targets:
            hide_source(bpy, target, node, release, stop)
        return ObjectRef(node['id'], node['layer'], 'destruction', tuple(o.name for o in objects),
                         {'cache_sha256': cache.sha256, 'trigger_frame': release})

    pieces = []
    for offset, target in enumerate(targets):
        fragments, contacts, dropped = _fracture(bpy, node, p, target, offset)
        pieces.append((target, fragments, contacts, dropped))

    world = rigid_world(bpy)
    world.substeps_per_frame, world.solver_iterations = p['substeps'], p['iterations']
    world.point_cache.frame_start, world.point_cache.frame_end = first, max(stop - 1, scene.frame_end)
    for collider in colliders:
        _add_collider(bpy, node, world, collider, p)

    rng = np.random.default_rng([node['seed_derived'], 1])
    step = 1.0 / (fps * p['substeps'])
    names, constraints, emitters, spots = [], 0, [], []
    facesets = _faceset_materials(bpy, node, p, targets)
    for number, (target, fragments, contacts, dropped) in enumerate(pieces):
        every = np.array([f['centroid'] for f in fragments])
        impact = np.array(p['impact_m'] if p['impact_m'] is not None else
                          np.average(every, axis=0, weights=[f['volume'] for f in fragments]), float)
        radius = p['impact_radius_m'] or float(np.max(np.linalg.norm(every - impact, axis=1))) * 1.5 + 1e-3
        objects = []
        for index, fragment in enumerate(fragments):
            name = f'vfx_{node["id"]}_{number}_{index:03d}'
            obj = link(bpy, name, fragment['mesh'], node, 'destruction')
            centre = fragment['centroid']
            velocity, spin = _launch(node, p, rng, centre, impact, radius, p['speed_mps'])
            obj['vfx_facesets'] = json.dumps(facesets)
            obj['vfx_substeps'] = p['substeps']
            world.collection.objects.link(obj)
            body = obj.rigid_body
            body.collision_shape = 'CONVEX_HULL'
            body.mass = max(0.001, p['density_kg_m3'] * fragment['volume'])
            body.restitution, body.friction = p['restitution'], p['friction']
            body.use_margin, body.collision_margin = True, p['gap_m'] / 2
            body.linear_damping, body.angular_damping = 0.04, 0.1
            body.use_deactivation = True
            body.deactivate_linear_velocity, body.deactivate_angular_velocity = 0.05, 0.1

            # Kinematic bodies pass their animated motion on when released, so two keys
            # before the release frame give each fragment its launch velocity.
            obj.rotation_mode = 'QUATERNION'
            turn = float(np.linalg.norm(spin)) / fps
            back = Quaternion(Vector(spin), -turn) if turn > 1e-9 else Quaternion()
            for frame, place, rotation in ((release - 1, centre - velocity / fps, back),
                                           (release, centre, Quaternion())):
                obj.location, obj.rotation_quaternion = tuple(map(float, place)), rotation
                obj.keyframe_insert('location', frame=frame)
                obj.keyframe_insert('rotation_quaternion', frame=frame)
            for frame, held in ((release, True), (release + 1, False)):
                body.kinematic = held
                obj.keyframe_insert('rigid_body.kinematic', frame=frame)
            _linear_keys(obj, ('location', 'rotation_quaternion'), (release - 1, release))
            key_values(obj, 'hide_render', ((release - 1, True), (release, False)))
            objects.append(obj)
            names.append(obj.name)
            spots.append(centre)

        for (a, b), contact in sorted(contacts.items()):
            joint = link(bpy, f'vfx_{node["id"]}_{number}_bond_{a:03d}_{b:03d}', None, node, 'constraint')
            joint.location = tuple(map(float, contact['centre']))
            joint.empty_display_size = 0.01
            world.constraints.objects.link(joint)
            bond = joint.rigid_body_constraint
            bond.type = 'FIXED'
            bond.object1, bond.object2 = objects[a], objects[b]
            bond.use_breaking = True
            bond.breaking_threshold = p['strength_pa'] * contact['area'] * step
            bond.disable_collisions = True
            bond.use_override_solver_iterations, bond.solver_iterations = True, p['iterations']
            constraints += 1

        # Dust and chips leave from the widest breaks nearest the blow.
        ranked = sorted(contacts.items(), key=lambda item: (
            -item[1]['area'] / (1 + float(np.linalg.norm(item[1]['centre'] - impact)) / radius * 4), item[0]))
        for (a, _), contact in ranked[:p['emitters'] - len(emitters)]:
            point = link(bpy, f'vfx_{node["id"]}_emit_{len(emitters):02d}', None, node, 'emitter')
            point.parent = objects[a]
            point.location = tuple(map(float, contact['centre'] - fragments[a]['centroid']))
            point.empty_display_size = 0.02
            point['vfx_area_m2'] = float(contact['area'])
            emitters.append(point.name)

    for target in targets:
        hide_source(bpy, target, node, release, max(stop, scene.frame_end + 1))
    return ObjectRef(node['id'], node['layer'], 'destruction', tuple(names), {
        'trigger_frame': release, 'substeps': p['substeps'], 'constraints': constraints, 'emitters': emitters,
        'colliders': [c.name for c in colliders], 'targets': [t.name for t in targets],
        'dropped_slivers': sum(row[3] for row in pieces),
        'volume_m3': float(sum(f['volume'] for row in pieces for f in row[1]))})


def _faceset_materials(bpy, node, p, targets) -> list:
    """Material names a destruction cache stores, in the order their face sets are numbered."""
    names = []
    for offset, target in enumerate(targets):
        slots = [slot.material for slot in target.material_slots] or [None]
        evaluated = target.evaluated_get(bpy.context.evaluated_depsgraph_get())
        mesh = evaluated.to_mesh()
        used = sorted({polygon.material_index for polygon in mesh.polygons})
        evaluated.to_mesh_clear()
        for index in used:
            material = slots[min(index, len(slots) - 1)]
            name = material.name if material else f'vfx_{node["id"]}_exterior_{offset}'
            if name not in names:
                names.append(name)
    return names + [f'vfx_{node["id"]}_interior']


def _cached_materials(bpy, node, p, targets) -> list:
    """The material slots a cached playback needs, in face-set order."""
    out = []
    for name in _faceset_materials(bpy, node, p, targets):
        material = bpy.data.materials.get(name)
        if material is None and name == f'vfx_{node["id"]}_interior':
            extent = max(max(t.dimensions) for t in targets)
            material = _interior_material(bpy, node, p, extent)
        elif material is None and name.startswith(f'vfx_{node["id"]}_exterior_'):
            material = tag(M.build_principled(bpy, name, p['color'], roughness=0.7), node)
        need(material is not None, f'{node["id"]}: material {name!r} is missing')
        out.append(material)
    return out


def rest_anchors(bpy, ref: ObjectRef, *, colliders=None, frame: int | None = None, material: str = 'residue',
                 limit: int = 32) -> dict:
    """Where the fragments ended up, as ``state-delta/v1`` transform and decal rows.

    Decals mark the largest contact footprints on each collider, so the next shot
    keeps scuffs where pieces landed even if it reframes away from the debris.
    """
    from mathutils.bvhtree import BVHTree

    scene = bpy.context.scene
    previous = scene.frame_current
    if frame is not None:
        for number in range(scene.rigidbody_world.point_cache.frame_start, frame + 1) \
                if scene.rigidbody_world else (frame,):
            scene.frame_set(number)
    try:
        depsgraph = bpy.context.evaluated_depsgraph_get()
        names = colliders if colliders is not None else ref.extra.get('colliders', [])
        surfaces = []
        for name in names:
            obj = bpy.data.objects.get(name)
            need(obj is not None, f'{ref.node_id}: collider {name!r} is not in the scene')
            vertices, triangles = K.world_mesh(bpy, obj)
            surfaces.append((obj, BVHTree.FromPolygons(vertices, triangles)))
        transforms, marks = [], []
        for obj in ref.objects(bpy):
            world = obj.evaluated_get(depsgraph).matrix_world
            location, rotation, _ = world.decompose()
            transforms.append({'entity_id': obj.name, 'kind': 'prop', 'pos_m': [round(float(v), 6) for v in location],
                               'quat_wxyz': [float(v) for v in rotation.normalized()]})
            points = [world @ v.co for v in obj.data.vertices]
            for surface, tree in surfaces:
                touching, normals = [], []
                for point in points:
                    near, normal, _, distance = tree.find_nearest(point, 0.01)
                    if near is not None:
                        touching.append(near)
                        normals.append(normal)
                if len(touching) < 3:
                    continue
                normal = sum(normals, Vector()).normalized()
                centre = sum(touching, Vector()) / len(touching)
                u = normal.orthogonal().normalized()
                v = normal.cross(u)
                size = [min(100.0, max(0.01, max((q - centre).dot(axis) for q in touching)
                                       - min((q - centre).dot(axis) for q in touching))) for axis in (u, v)]
                marks.append((size[0] * size[1], obj.name, {
                    'surface_id': str(surface.get('studio_surface_id', surface.name)),
                    'pos_m': [round(float(c), 6) for c in centre], 'normal': [float(c) for c in normal],
                    'size_m': [round(s, 6) for s in size], 'material': material}))
    finally:
        scene.frame_set(previous)
    marks.sort(key=lambda m: (-m[0], m[1]))
    decals = [{'id': f'{ref.node_id}_scuff_{i:02d}', **row} for i, (_, _, row) in enumerate(marks[:limit])]
    return {'transforms': transforms, 'decals': decals}


# ---- 6. non-photoreal ------------------------------------------------------------
def thresholds(value, label):
    need(isinstance(value, list) and 1 <= len(value) <= 5, f'{label} lists one to five values')
    out = [num(0, 1)(v, label) for v in value]
    need(all(b > a for a, b in zip(out, out[1:])), f'{label} must increase')
    return out


def boolean(value, label):
    need(type(value) is bool, f'{label} is true or false')
    return value


NPR_PARAMS = {
    'mode': ('bands', choice('bands', 'smear', 'burst')), 'hold_frames': (1, whole(1, 12)),
    'color': (C.hex_to_linear('#ffffff')[:3], colour), 'colors': (None, colours),
    'thresholds': (None, thresholds), 'light_gain': (1.0, num(0.01, 100)),
    'min_speed_mps': (0.5, num(0, 1e4)), 'length_s': (0.08, num(0.001, 2)), 'max_length_m': (None, num(0.001, 1e4)),
    'streaks': (0.35, num(0, 1)),
    'origin_m': ((0.0, 0.0, 0.0), triple), 'radius_m': (1.0, num(0.001, 1e4)), 'normal': ((0.0, -1.0, 0.0), triple),
    'strokes': (14, whole(3, 200)), 'width_m': (0.02, num(0.0001, 10)), 'boil': (True, boolean),
    'profile': ('streaks', choice('streaks', 'star')),
}
DEFAULT_TONES, DEFAULT_THRESHOLDS = (0.22, 0.55, 1.0), (0.12, 0.45)


def exposures(node, hold: int, frame_offset: int = 0) -> list:
    """``[(first_frame, stop_frame)]`` scene frames of each drawing held on ``hold``."""
    first, stop = window(node, frame_offset)
    return [(start, min(start + hold, stop)) for start in range(first, stop, hold)]


def _constant(datablock, path):
    for curve in _fcurves(datablock):
        if curve.data_path == path:
            for point in curve.keyframe_points:
                point.interpolation = 'CONSTANT'


def _flat_material(bpy, node, name, rgb):
    material = bpy.data.materials.new(name)
    material.use_nodes = True
    tree = material.node_tree
    tree.nodes.clear()
    emission = shader(tree, 'ShaderNodeEmission', {'Color': (*rgb, 1.0)})
    shader(tree, 'ShaderNodeOutputMaterial', {'Surface': emission.outputs[0]})
    return tag(material, node)


def _band_material(bpy, node, p, source, name):
    """A copy of ``source`` lit in hard steps: light -> Shader to RGB -> constant ramp."""
    if source is None:
        material = bpy.data.materials.new(name)
        material.use_nodes = True
    else:
        material = source.copy()
        material.name = name
    need(material.node_tree is not None, f'{name}: the source material has no node tree')
    tree = material.node_tree
    surface = next((n for n in tree.nodes if n.type == 'BSDF_PRINCIPLED'), None)
    base = (0.8, 0.8, 0.8, 1.0)
    if surface is not None:
        socket = surface.inputs['Base Color']
        base = socket.links[0].from_socket if socket.is_linked else tuple(socket.default_value)

    diffuse = shader(tree, 'ShaderNodeBsdfDiffuse', {'Color': (1.0, 1.0, 1.0, 1.0)})
    lit = shader(tree, 'ShaderNodeShaderToRGB', {0: diffuse.outputs[0]}).outputs[0]
    level = shader(tree, 'ShaderNodeRGBToBW', {0: lit}).outputs[0]
    level = maths(tree, 'MULTIPLY', level, p['light_gain'])
    colors = p['colors'] or [(t, t, t) for t in DEFAULT_TONES]
    stops = p['thresholds']
    if stops is None:
        stops = list(DEFAULT_THRESHOLDS) if len(colors) == 3 else [i / len(colors) for i in range(1, len(colors))]
    need(len(stops) == len(colors) - 1, f'{node["id"]}: give one threshold fewer than colours')
    ramp = shader(tree, 'ShaderNodeValToRGB', {'Fac': level})
    ramp.name = 'vfx_bands'
    ramp.color_ramp.interpolation = 'CONSTANT'
    elements = ramp.color_ramp.elements
    while len(elements) > 1:
        elements.remove(elements[-1])
    elements[0].position, elements[0].color = 0.0, (*colors[0], 1.0)
    for position, rgb in zip(stops, colors[1:]):
        elements.new(position).color = (*rgb, 1.0)
    result = ramp.outputs['Color']
    if p['colors'] is None:                      # tones shade whatever colour or texture the master has
        result = vmaths(tree, 'MULTIPLY', result, base if hasattr(base, 'is_linked') else base[:3])
    emission = shader(tree, 'ShaderNodeEmission', {'Color': result})
    output = next((n for n in tree.nodes if n.type == 'OUTPUT_MATERIAL' and n.is_active_output), None) \
        or shader(tree, 'ShaderNodeOutputMaterial')
    tree.links.new(emission.outputs[0], output.inputs['Surface'])
    return tag(material, node)


def _world_surface(bpy, obj):
    """``(vertices, normals, faces)`` of the evaluated mesh in world space."""
    evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    mesh = evaluated.to_mesh()
    try:
        count = len(mesh.vertices)
        points, normals = np.empty(count * 3), np.empty(count * 3)
        mesh.vertices.foreach_get('co', points)
        mesh.vertex_normals.foreach_get('vector', normals)
        faces = [tuple(f.vertices) for f in mesh.polygons]
    finally:
        evaluated.to_mesh_clear()
    matrix = np.array(evaluated.matrix_world)
    points = points.reshape(-1, 3) @ matrix[:3, :3].T + matrix[:3, 3]
    normals = normals.reshape(-1, 3) @ np.linalg.inv(matrix[:3, :3])
    normals /= np.maximum(np.linalg.norm(normals, axis=1), 1e-12)[:, None]
    return points, normals, faces


def _build_smear(bpy, node, p, target, name, frame_offset, fps):
    """A trailing copy whose back side is drawn out along the motion, one shape per drawing."""
    need(target.type == 'MESH', f'{node["id"]}: {target.name} is not a mesh')
    scene = bpy.context.scene
    drawings, previous_frame = [], scene.frame_current
    rng = np.random.default_rng(node['seed_derived'])
    noise, faces = None, None
    try:
        for start, stop in exposures(node, p['hold_frames'], frame_offset):
            scene.frame_set(start - 1)
            before = _world_surface(bpy, target)[0]
            scene.frame_set(start)
            points, normals, found = _world_surface(bpy, target)
            need(len(points) == len(before) and (faces is None or len(found) == len(faces)),
                 f'{node["id"]}: {target.name} changes topology, so it cannot be smeared')
            if faces is None:
                faces = found
                noise = rng.random(len(points))
                size = float(np.linalg.norm(points.max(0) - points.min(0)))
            velocity = (points - before) * fps
            speed = np.linalg.norm(velocity, axis=1)
            heading = velocity / np.maximum(speed, 1e-9)[:, None]
            trailing = np.clip(-np.einsum('ij,ij->i', normals, heading), 0, 1)
            length = speed * p['length_s']
            if p['max_length_m'] is not None:
                length = np.minimum(length, p['max_length_m'])
            stretch = length * trailing * np.clip(1 + p['streaks'] * (noise * 2 - 1), 0, 2)
            # Sunk slightly inside the original so the unstretched front never fights it.
            shape = points - normals * size * 0.004 - heading * stretch[:, None]
            drawings.append((start, stop, shape, bool(speed.max() >= p['min_speed_mps'])))
    finally:
        scene.frame_set(previous_frame)

    mesh = new_mesh(bpy, name, drawings[0][2], faces, node)
    mesh.materials.append(_flat_material(bpy, node, name + '_ink', p['color']))
    obj = link(bpy, name, mesh, node, 'smear')
    obj.shape_key_add(name='base', from_mix=False)
    for start, stop, shape, _ in drawings:
        key = obj.shape_key_add(name=f'f{start}', from_mix=False)
        key.data.foreach_set('co', np.asarray(shape, np.float32).ravel())
        for frame, value in ((start - 1, 0.0), (start, 1.0), (stop, 0.0)):
            key.value = value
            key.keyframe_insert('value', frame=frame)
    for curve in _fcurves(mesh.shape_keys):
        for point in curve.keyframe_points:
            point.interpolation = 'CONSTANT'
    first, stop = window(node, frame_offset)
    changes = [(first - 1, True)] + [(start, not moving) for start, _, _, moving in drawings] + [(stop, True)]
    for path in ('hide_render', 'hide_viewport'):
        key_values(obj, path, changes)
    return obj, [start for start, _, _, moving in drawings if moving]


def _build_burst(bpy, node, p, name, envelope, frame_offset, fps):
    """Hand-drawn style speed strokes radiating from a point, redrawn on the style's cadence."""
    normal = np.array(p['normal'], float)
    need(np.linalg.norm(normal) > 1e-9, f'{node["id"]}: normal cannot be zero')
    normal /= np.linalg.norm(normal)
    helper = (0.0, 0.0, 1.0) if abs(normal[2]) < 0.9 else (1.0, 0.0, 0.0)
    across = np.cross(helper, normal)
    across /= np.linalg.norm(across)
    up = np.cross(normal, across)

    pencil = tag(bpy.data.grease_pencils.new(name), node)
    ink = bpy.data.materials.new(name + '_ink')
    bpy.data.materials.create_gpencil_data(ink)
    ink.grease_pencil.color = (*p['color'], 1.0)
    ink.grease_pencil.show_stroke, ink.grease_pencil.show_fill = True, False
    pencil.materials.append(tag(ink, node))
    layer = pencil.layers.new('burst')
    layer.use_lights = False

    first, stop = window(node, frame_offset)
    count, speed = p['strokes'], p['speed_mps']
    for index, (start, _) in enumerate(exposures(node, p['hold_frames'], frame_offset)):
        drawing = layer.frames.new(start).drawing
        level = 1.0 if envelope is None else float(envelope.intensity(start - frame_offset))
        if level <= 0.01:
            continue
        progress = (start - first + p['hold_frames']) / (stop - first + p['hold_frames'])
        reach = p['radius_m'] * (1 - (1 - progress) ** 3) + speed * (start - first) / fps
        rng = np.random.default_rng([node['seed_derived'], index if p['boil'] else 0])
        star = p['profile'] == 'star'
        jitter = 0.0 if star else rng.uniform(-0.3, 0.3, count)
        angles = math.tau * (np.arange(count) + jitter) / count
        lengths = np.ones(count) if star else rng.uniform(0.6, 1.0, count)
        drawing.add_strokes([3] * count)
        drawing.strokes                                       # refresh the slice after resizing
        for stroke, angle, length in zip(drawing.strokes, angles, lengths):
            direction = across * math.cos(angle) + up * math.sin(angle)
            outer = reach * (0.75 + 0.25 * length)
            inner = outer * min(0.92, 0.2 + 0.75 * progress)
            widths = (0.0, 1.0, 0.15)
            if star:                              # solid rays from the centre, sharp at the tips
                inner, outer, widths = 0.0, p['radius_m'] * min(1.0, level), (1.0, 0.3, 0.0)
            for point, distance, width in zip(stroke.points, (inner, inner + (outer - inner) * (0.3 if star else 0.5), outer), widths):
                point.position = tuple(float(v) for v in np.array(p['origin_m']) + direction * distance)
                point.radius = p['width_m'] * width * level
                point.opacity = min(1.0, level * 1.5)
            stroke.material_index = 0
    layer.frames.new(stop)                                    # an empty drawing ends the burst
    obj = link(bpy, name, pencil, node, 'burst')
    key_window(obj, first, stop)
    return obj


def build_npr_fx(bpy, node, targets=None, *, style_profile=None, envelope=None, frame_offset: int = 0) -> ObjectRef:
    """Cel bands, motion smears or drawn bursts, held on the style's exposure cadence.

    ``bands`` restyles copies of the targets' materials (EEVEE only: Cycles has no
    Shader to RGB). ``smear`` draws a stretched trail behind moving targets.
    ``burst`` draws Grease Pencil strokes around ``origin_m``:
    expanding ``streaks``, or a held ``star`` of rays from the centre.
    """
    claim(bpy, node)
    p = read_params(node, NPR_PARAMS)
    p['speed_mps'] = float(node['params']['speed_mps'])
    if style_profile is not None:
        cadence = (style_profile.get('animation_rules') or {}).get(
            'exposure_cadence', style_profile.get('framerate_cadence', 'on-1s'))
        need(STEPPED.get(cadence, 1) == p['hold_frames'],
             f'{node["id"]}: the style cadence {cadence!r} differs from the one the graph was compiled with')
    need(len(exposures(node, p['hold_frames'])) <= MAX_SEQUENCE_FRAMES, f'{node["id"]}: too many drawings')
    targets = _resolve_targets(bpy, node, targets or [])
    scene = bpy.context.scene
    fps = scene.render.fps / scene.render.fps_base
    extra = {'mode': p['mode'], 'hold_frames': p['hold_frames']}

    if p['mode'] == 'bands':
        need(targets, f'{node["id"]}: bands needs at least one target')
        need(scene.render.engine != 'CYCLES', f'{node["id"]}: cel bands need EEVEE; Cycles has no Shader to RGB')
        for obj in targets:
            _override_slots(bpy, node, obj, lambda source, name: _band_material(bpy, node, p, source, name))
        return ObjectRef(node['id'], node['layer'], 'bands', tuple(o.name for o in targets),
                         {**extra, 'overrides': True})

    if p['mode'] == 'smear':
        need(targets, f'{node["id"]}: smear needs at least one moving target')
        built = [_build_smear(bpy, node, p, obj, f'vfx_{node["id"]}_{i}', frame_offset, fps)
                 for i, obj in enumerate(targets)]
        return ObjectRef(node['id'], node['layer'], 'smear', tuple(o.name for o, _ in built),
                         {**extra, 'smeared_frames': sorted({f for _, frames in built for f in frames})})

    obj = _build_burst(bpy, node, p, f'vfx_{node["id"]}', envelope, frame_offset, fps)
    return ObjectRef(node['id'], node['layer'], 'burst', (obj.name,), extra)


# ---- whole graphs ----------------------------------------------------------------
LIGHT_PARAMS = {
    'light': ('point', choice('point', 'area')), 'reference_power_w': (REFERENCE_POWER_W, num(0.001, 1e6)),
    'origin_m': (None, triple),
}
STREAMED_ONLY = ('volumetric', 'liquid')      # solver output; there is nothing to simulate here
LIVE_SIMULATED = ('geonodes', 'destruction')  # can also play live while being authored or baked


def scope_of(graph) -> str:
    """Short stable prefix, so two effects with the same layer layout can share one scene."""
    return 'g' + hashlib.sha256(graph['brief_id'].encode()).hexdigest()[:8]


def scoped_node(graph, node) -> dict:
    return {**node, 'id': f'{scope_of(graph)}_{node["id"]}', 'cache_id': node['id']}


def compositor_nodes(graph) -> list:
    """Ids of the nodes that only show once :func:`vfx_engine.compositor.install_vfx_compositor` runs."""
    return [n['id'] for n in graph.nodes
            if n['type'] == 'compositor' or (n['type'] == 'optical' and n['params'].get('mode') == 'shimmer')]


def _light_track(bpy, graph, node, params, caches, frame_offset=0):
    """The first baked input's energy curve; without one, the phase envelope at ``origin_m`` or on the emitter."""
    frames = range(node['start_frame'], node['end_frame'])
    for source in node['inputs']:
        if source in caches:
            cache = caches[source]
            curve = K.extract_energy_curve(cache.base_dir, cache, bpy=bpy)
            if curve.peak > 0:
                return K.ScalarTrack(tuple(curve.at(n) for n in frames), curve.radiance_source)
    where = params['origin_m']
    if where is None:
        emitter = graph['anchors'].get('emitter')
        need(emitter is not None, f'{node["id"]}: give the light origin_m, an emitter anchor or a baked input')
        target = bpy.data.objects.get(emitter['object_id'])
        need(target is not None, f'{node["id"]}: emitter object {emitter["object_id"]!r} is not in the scene')
        return _following_track(bpy, graph.envelope, frames, target, params['scale_m'], frame_offset)
    return envelope_track(graph.envelope, frames.start, frames.stop, where, params['scale_m'])


def _following_track(bpy, envelope, frames, target, radius_m, frame_offset):
    """The phase envelope carried by a moving object, sampled on the scene's own frames."""
    scene = bpy.context.scene
    before, samples = scene.frame_current, []
    try:
        for n in frames:
            scene.frame_set(n + frame_offset)
            samples.append({'frame': n, 'peak_radiance': float(envelope.intensity(n)),
                            'centroid_world_m': list(target.matrix_world.translation),
                            'eff_radius_m': float(radius_m)})
    finally:
        scene.frame_set(before)
    return K.ScalarTrack(tuple(samples), 'envelope')


def _build_node(bpy, graph, node, caches, frame_offset, style_profile):
    kind, envelope = node['type'], graph.envelope
    anchors, cache = graph['anchors'], caches.get(node['cache_id'])
    targets = anchors.get('targets', [])
    common = {'envelope': envelope, 'frame_offset': frame_offset}
    if kind == 'volumetric':
        return [build_volumetric(bpy, node, cache, **common)]
    if kind == 'liquid':
        return [build_liquid(bpy, node, cache, **common)]
    if kind == 'geonodes':
        return [build_geonodes_fx(bpy, node, anchors, forces=graph.data.get('forces'), cache=cache, **common)]
    if kind == 'optical':
        return build_optical_fx(bpy, node, targets, **common)
    if kind == 'destruction':
        return [build_destruction_fx(bpy, node, targets, anchors, cache=cache, **common)]
    if kind == 'npr':
        return [build_npr_fx(bpy, node, targets, style_profile=style_profile, **common)]
    if kind == 'light':
        params = read_params(node, LIGHT_PARAMS)
        need(graph['light_role'] is not None, f'{node["id"]}: a light layer needs light_role')
        track = _light_track(bpy, graph, node, params, caches, frame_offset)
        return [build_interactive_lights(bpy, graph['light_role'], track, node=node, kind=params['light'].upper(),
                                         reference_power_w=params['reference_power_w'], frame_offset=frame_offset)]
    return []                                  # audio cues are mixed, compositor layers are installed once


def _force_node(graph, node):
    scope = scope_of(graph)
    return {'id': f'{scope}_forces', 'layer': node['layer'], 'seed_derived': node['seed_derived'], 'params': {}}


def build_graph(bpy, graph, caches=None, *, frame_offset: int = 0, style_profile=None, live: bool = False,
                composite: bool = True, look_profile=None, shot_id=None, exr_root=None) -> dict:
    """Every node of ``graph`` in dependency order, or nothing at all.

    ``caches`` maps node ids to :class:`~vfx_engine.caches.CacheManifest`. Volumes
    and liquids always need one. Particles and destruction need one too unless
    ``live`` is set, which is for authoring and baking: a live simulation depends
    on every earlier frame, so it cannot render a shot that starts mid-effect.
    ``composite=False`` is for a render path with its own compositor; a graph
    with compositing layers is then refused rather than silently flattened.
    """
    caches = dict(caches or {})
    simulated = {n['id']: n for n in graph.nodes if n['type'] in STREAMED_ONLY + LIVE_SIMULATED}
    stray = sorted(set(caches) - set(simulated))
    need(not stray, f'{graph["brief_id"]}: no simulated layer is called {", ".join(stray)}')
    for node_id, node in simulated.items():
        if node_id in caches:
            if caches[node_id]['graph_sha256'] != graph.sha256:
                raise K.CacheVerificationError('HASH_MISMATCH', f'{node_id}: the recipe changed since the bake')
        else:
            need(node['type'] in LIVE_SIMULATED and live,
                 f'{graph["brief_id"]}/{node_id}: a {node["type"]} layer needs a pinned cache')
    wants_compositor = compositor_nodes(graph)
    need(composite or not wants_compositor,
         f'{graph["brief_id"]}: this render path cannot apply compositing layers ({", ".join(wants_compositor)})')

    built, rows, installed = [], [], False
    try:
        for plain in graph.nodes:
            node = scoped_node(graph, plain)
            claim(bpy, node)
            built.append(node['id'])
            refs = _build_node(bpy, graph, node, caches, frame_offset, style_profile)
            cache = caches.get(plain['id'])
            rows.append({'id': plain['id'], 'scoped': node['id'], 'type': plain['type'], 'layer': plain['layer'],
                         'objects': [name for ref in refs for name in ref.names],
                         'cache_sha256': cache.sha256 if cache is not None else None})
        forces = graph.data.get('forces')
        solver = next((n for n in graph.nodes if n['type'] == 'destruction' and n['id'] not in caches), None)
        if forces and solver is not None:
            node = _force_node(graph, solver)
            built.append(node['id'])
            build_force_effectors(bpy, node, node_forces(solver, forces), frame_offset=frame_offset)
        if wants_compositor:
            from vfx_engine.compositor import install_vfx_compositor

            install_vfx_compositor(bpy, bpy.context.scene, graph, look_profile, shot_id=shot_id, exr_root=exr_root,
                                   envelope=graph.envelope, frame_offset=frame_offset)
            installed = True
    except BaseException:
        for node_id in reversed(built):
            remove_built(bpy, node_id)
        raise
    return {'brief_id': graph['brief_id'], 'graph_sha256': graph.sha256, 'scope': scope_of(graph),
            'frame_offset': frame_offset, 'nodes': rows, 'audio_cues': graph['audio_cues'],
            'built': built, 'compositor': installed}


def remove_graph(bpy, report: dict) -> int:
    """Undo one :func:`build_graph`, newest first so stacked material changes unwind correctly."""
    if report['compositor']:
        from vfx_engine.compositor import remove_vfx_compositor

        remove_vfx_compositor(bpy, bpy.context.scene)
    return sum(remove_built(bpy, node_id) for node_id in reversed(report['built']))


def bake_graph(bpy, graph, out_dir, *, collider_snapshot=None, frame_offset: int = 0, residue_material=None,
               only=None) -> dict:
    """Simulate and pin every particle and destruction layer, one at a time, into ``out_dir/<node id>``.

    Run this with the shot's set already loaded. Mantaflow volumes and liquids
    are baked from their authored domains with :func:`vfx_engine.caches.bake_and_pin`.
    ``only`` limits the bake to those node ids. Returns ``{node_id: CacheManifest}``.
    """
    names = [row['object_id'] for row in graph['anchors']['colliders']]
    snapshot = K.hash_colliders(bpy, names) if collider_snapshot is None else collider_snapshot
    K.check_collider_snapshot(graph, snapshot)
    baked = {}
    for plain in graph.nodes:
        if plain['type'] not in LIVE_SIMULATED or (only is not None and plain['id'] not in only):
            continue
        node = scoped_node(graph, plain)
        built = [node['id']]
        try:
            claim(bpy, node)
            ref = _build_node(bpy, graph, node, {}, frame_offset, None)[0]
            forces = graph.data.get('forces')
            if forces and plain['type'] == 'destruction':
                helper = _force_node(graph, plain)
                built.append(helper['id'])
                build_force_effectors(bpy, helper, node_forces(plain, forces), frame_offset=frame_offset)
            baked[plain['id']] = K.bake_and_pin(
                bpy, graph, Path(out_dir) / plain['id'], collider_snapshot=snapshot, node_id=plain['id'],
                source=ref.objects(bpy), frame_offset=frame_offset, residue_material=residue_material)
        finally:
            for node_id in reversed(built):
                remove_built(bpy, node_id)
    return baked
