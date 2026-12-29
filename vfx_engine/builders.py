"""Turn ``vfx-graph/v1`` nodes into Blender objects.

Every builder reads one graph node, validates its parameters against a closed
list, and tags what it creates with the node id and layer slot so it can be
removed or bypassed again. Effects are described only by physical parameters;
nothing here knows what an effect is called.

Graph frame ``n`` is scene frame ``n + frame_offset``, as in
:func:`vfx_engine.caches.bake_and_pin`. Importing this module needs no Blender.
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass, field

import numpy as np

from look_engine import color as C
from look_engine import materials as M
from studio_core.types import need
from vfx_engine import caches as K
from vfx_engine.recipe import PhaseEnvelope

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
    need(not any(o.get('vfx_node_id') == node['id'] for o in bpy.data.objects),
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
        if isinstance(value, (bool, int, float, str, tuple, list)):
            socket.default_value = value
        else:
            tree.links.new(value, socket)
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
    doomed = [o for o in bpy.data.objects if o.get('vfx_node_id') == node_id]
    count = len(doomed)
    if doomed:
        bpy.data.batch_remove(doomed)
    for bank in ('meshes', 'volumes', 'lights', 'grease_pencils', 'curves', 'materials', 'node_groups',
                 'cache_files', 'collections'):
        owned = [d for d in getattr(bpy.data, bank, ()) if d.get('vfx_node_id') == node_id]
        if owned:
            bpy.data.batch_remove(owned)
    return count


def verified_cache(bpy, node, cache: K.CacheManifest, formats) -> K.CacheManifest:
    """Re-read and verify the cache from disk; it must be this node's, on this node's frames."""
    K.verify_cache(cache.path, blender_version=bpy.app.version_string)
    fresh = K.CacheManifest.load(cache.path)
    need(fresh.sha256 == cache.sha256, f'{node["id"]}: the manifest changed after it was loaded')
    need(fresh.node_id == node['id'], f'cache {fresh.node_id} is not the cache of {node["id"]}')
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


def mesh_sequence(bpy, name, node, cache: K.CacheManifest, material, *, frame_offset=0, kind='cache') -> list:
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
        if material is not None:
            placeholder.materials.append(material)
        modifier = obj.modifiers.new('vfx_cache', 'MESH_SEQUENCE_CACHE')
        modifier.cache_file = cache_file
        scene = bpy.context.scene
        scene.frame_set(scene.frame_current)        # the file is read when the modifier is evaluated
        paths = [p.path for p in cache_file.object_paths]
        need(len(paths) == 1, f'Frame {number}: expected one mesh in the file, found {len(paths)}')
        modifier.object_path = paths[0]
        modifier.read_data = {'VERT', 'POLY'}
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
