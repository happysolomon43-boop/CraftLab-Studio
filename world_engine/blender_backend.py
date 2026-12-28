"""Pure Blender world assembler for ``world-assembly-plan/v1`` (kept through P08).

    blender --background --factory-startup --python blender_backend.py -- BASE_DIR

``BASE_DIR`` holds ``plan.json`` and the resources it names. The script writes
``world_<id>.blend`` and ``report.json`` beside them. Every content decision is
already in the plan, so this module only carries it out and imports nothing from
the repository. The shader and sky setup is the thin P07 look bridge that
``look_engine`` replaces in P08.
"""
import hashlib
import json
import math
import sys
from pathlib import Path

WORLD_ROOT = 'WORLD_ROOT'
NAV_COLLECTION = 'NAV_COLLISION'
SHOT_COLLECTION = 'WORLD_SHOT'
CLAY_MATERIAL = 'StudioProxyClay'
UV_NAME = 'UVMap'
TINT = 'studio_tint'
DUST = (0.23, 0.19, 0.14, 1.0)
BASE_DIRT_TONE = (0.045, 0.031, 0.018, 1.0)
CLAY = (0.5, 0.5, 0.5, 1.0)


def _matrix(rows):
    try:
        from mathutils import Matrix
    except ImportError:          # only test doubles run without mathutils
        return [list(row) for row in rows]
    return Matrix(rows)


# ---- shader helpers ----------------------------------------------------------
def _node(tree, kind, **props):
    node = tree.nodes.new(kind)
    for key, value in props.items():
        setattr(node, key, value)
    return node


def _wire(tree, source, socket):
    """Feed a socket with either a constant or another node's output."""
    if isinstance(source, (int, float, tuple, list)):
        socket.default_value = source
    else:
        tree.links.new(source, socket)


def _mix(tree, a, b, factor, blend='MIX'):
    node = _node(tree, 'ShaderNodeMix', data_type='RGBA', blend_type=blend)
    _wire(tree, factor, node.inputs[0])
    _wire(tree, a, node.inputs[6])
    _wire(tree, b, node.inputs[7])
    return node.outputs[2]


def _math(tree, operation, a, b=None, clamp=False):
    node = _node(tree, 'ShaderNodeMath', operation=operation, use_clamp=clamp)
    _wire(tree, a, node.inputs[0])
    if b is not None:
        _wire(tree, b, node.inputs[1])
    return node.outputs[0]


def _map_range(tree, value, from_min, from_max, to_min=0.0, to_max=1.0):
    node = _node(tree, 'ShaderNodeMapRange', clamp=True)
    _wire(tree, value, node.inputs['Value'])
    for name, number in (('From Min', from_min), ('From Max', from_max), ('To Min', to_min), ('To Max', to_max)):
        node.inputs[name].default_value = number
    return node.outputs['Result']


def _image(bpy, base, name, cache, data=False):
    key = (name, data)
    if key not in cache:
        image = bpy.data.images.load(str(base / name), check_existing=True)
        if data:
            image.colorspace_settings.name = 'Non-Color'
        image.pack()             # the master must not depend on the staging folder
        cache[key] = image
    return cache[key]


def _texture(bpy, tree, base, name, cache, uv, data=False):
    node = _node(tree, 'ShaderNodeTexImage', image=_image(bpy, base, name, cache, data))
    tree.links.new(uv, node.inputs['Vector'])
    return node


def _weathering(tree, masks, color, roughness):
    """World-space grime: cavity darkening, settled dust, rising damp and puddles."""
    geometry = _node(tree, 'ShaderNodeNewGeometry')
    position = _node(tree, 'ShaderNodeSeparateXYZ')
    normal = _node(tree, 'ShaderNodeSeparateXYZ')
    tree.links.new(geometry.outputs['Position'], position.inputs[0])
    tree.links.new(geometry.outputs['Normal'], normal.inputs[0])
    height, up = position.outputs['Z'], normal.outputs['Z']
    black = (0.0, 0.0, 0.0, 1.0)

    occlusion = _node(tree, 'ShaderNodeAmbientOcclusion')
    occlusion.inputs['Distance'].default_value = masks.get('ao_dist_m', 0.6)
    cavity = _math(tree, 'MULTIPLY', _math(tree, 'SUBTRACT', 1.0, occlusion.outputs['AO']),
                   masks.get('cavity_strength', 0.45))
    color = _mix(tree, color, black, cavity)

    delta = masks.get('roughness_delta', 0.12)
    flat = _map_range(tree, up, math.cos(math.radians(masks.get('slope_dust_deg', 25.0))), 1.0)
    color = _mix(tree, color, DUST, _math(tree, 'MULTIPLY', flat, 0.35))
    roughness = _math(tree, 'ADD', roughness, _math(tree, 'MULTIPLY', flat, delta), clamp=True)

    if masks.get('height_damp_m', 0.0) > 0:
        damp = _map_range(tree, height, 0.0, masks['height_damp_m'], 1.0, 0.0)
        color = _mix(tree, color, black, _math(tree, 'MULTIPLY', damp, 0.25))
        roughness = _math(tree, 'SUBTRACT', roughness, _math(tree, 'MULTIPLY', damp, abs(delta)), clamp=True)
    if masks.get('puddle_level_m', -10_000.0) > -9_999.0:
        below = _math(tree, 'LESS_THAN', height, masks['puddle_level_m'])
        wet = _math(tree, 'MULTIPLY', below, _map_range(tree, up, 0.95, 1.0))
        color = _mix(tree, color, black, _math(tree, 'MULTIPLY', wet, 0.3))
        dry = _math(tree, 'MULTIPLY', roughness, _math(tree, 'SUBTRACT', 1.0, wet))
        roughness = _math(tree, 'ADD', dry, _math(tree, 'MULTIPLY', wet, 0.05), clamp=True)
    return color, roughness


def _noise(tree, scale, seed):
    """World-space noise, offset by the world seed."""
    position = _node(tree, 'ShaderNodeNewGeometry').outputs['Position']
    offset = _node(tree, 'ShaderNodeVectorMath', operation='ADD')
    tree.links.new(position, offset.inputs[0])
    offset.inputs[1].default_value = (seed * 0.137, seed * 0.291, 0.0)
    noise = _node(tree, 'ShaderNodeTexNoise')
    noise.inputs['Scale'].default_value = scale
    noise.inputs['Detail'].default_value = 5.0
    tree.links.new(offset.outputs['Vector'], noise.inputs['Vector'])
    return noise.outputs['Fac']


def _ellipse(tree, u, v, centre, radius):
    """1 inside a soft-edged ellipse in card UVs, 0 outside."""
    du = _math(tree, 'DIVIDE', _math(tree, 'SUBTRACT', u, centre[0]), radius[0])
    dv = _math(tree, 'DIVIDE', _math(tree, 'SUBTRACT', v, centre[1]), radius[1])
    distance = _math(tree, 'SQRT', _math(tree, 'ADD', _math(tree, 'MULTIPLY', du, du),
                                         _math(tree, 'MULTIPLY', dv, dv)))
    return _map_range(tree, distance, 0.75, 1.0, 1.0, 0.0)


def _ground_alpha(tree, u, v, decal):
    """Coverage of the cards under props and feet. ``u`` runs across the card, ``v`` along it."""
    shape = decal['shape']
    if shape == 'footprint':
        sole = _math(tree, 'MAXIMUM', _ellipse(tree, u, v, (0.5, 0.67), (0.42, 0.3)),
                     _ellipse(tree, u, v, (0.5, 0.2), (0.34, 0.18)))
        sole = _math(tree, 'MAXIMUM', sole, _ellipse(tree, u, v, (0.57, 0.42), (0.24, 0.26)))    # outer arch
        tread = _map_range(tree, _noise(tree, 38.0, decal['seed']), 0.35, 0.6, 0.45, 1.0)
        return _math(tree, 'MULTIPLY', _math(tree, 'MULTIPLY', sole, tread), 0.55, clamp=True)
    du = _math(tree, 'SUBTRACT', _math(tree, 'MULTIPLY', u, 2.0), 1.0)
    dv = _math(tree, 'SUBTRACT', _math(tree, 'MULTIPLY', v, 2.0), 1.0)
    distance = _math(tree, 'SQRT', _math(tree, 'ADD', _math(tree, 'MULTIPLY', du, du),
                                         _math(tree, 'MULTIPLY', dv, dv)))
    if shape == 'contact':          # smooth: an occlusion shadow has no grain
        falloff = _map_range(tree, distance, 0.45, 1.05, 1.0, 0.0)
        return _math(tree, 'MULTIPLY', _math(tree, 'MULTIPLY', falloff, falloff), 0.62, clamp=True)
    falloff = _map_range(tree, distance, 0.35, 1.0, 1.0, 0.0)
    scale, low, strength = (11.0, 0.42, 0.5) if shape == 'dirt' else (5.0, 0.46, 0.28)
    patch = _map_range(tree, _noise(tree, scale, decal['seed']), low, 0.66)
    return _math(tree, 'MULTIPLY', _math(tree, 'MULTIPLY', falloff, patch), strength, clamp=True)


def _base_dirt(tree, height_m, seed, color, roughness):
    """Splash grime on the lowest few centimetres of a prop, in its own coordinates so instances share it."""
    local = _node(tree, 'ShaderNodeSeparateXYZ')
    tree.links.new(_node(tree, 'ShaderNodeTexCoord').outputs['Object'], local.inputs[0])
    low = _map_range(tree, local.outputs['Z'], 0.0, height_m, 1.0, 0.0)
    broken = _map_range(tree, _noise(tree, 24.0, seed), 0.35, 0.65, 0.35, 1.0)
    amount = _math(tree, 'MULTIPLY', low, broken, clamp=True)
    color = _mix(tree, color, BASE_DIRT_TONE, _math(tree, 'MULTIPLY', amount, 0.7))
    roughness = _math(tree, 'ADD', roughness, _math(tree, 'MULTIPLY', amount, 0.15), clamp=True)
    return color, roughness


def _decal_alpha(tree, uv, decal):
    """Soft, broken-up coverage so a card reads as a stain rather than a painted rectangle.

    UVs run 0..1 across the card. Wall-base cards stay solid where they meet the
    floor and fade upward; every other edge is feathered.
    """
    split = _node(tree, 'ShaderNodeSeparateXYZ')
    tree.links.new(uv, split.inputs[0])
    u, v = split.outputs['X'], split.outputs['Y']
    if 'shape' in decal:
        return _ground_alpha(tree, u, v, decal)
    side = _map_range(tree, _math(tree, 'MINIMUM', u, _math(tree, 'SUBTRACT', 1.0, u)), 0.0, 0.3)
    top = _math(tree, 'SUBTRACT', 1.0, v)
    if decal['floor_contact']:
        upright = _map_range(tree, top, 0.0, 0.85)
    else:
        upright = _map_range(tree, _math(tree, 'MINIMUM', v, top), 0.0, 0.3)
    position = _node(tree, 'ShaderNodeNewGeometry').outputs['Position']
    offset = _node(tree, 'ShaderNodeVectorMath', operation='ADD')
    tree.links.new(position, offset.inputs[0])
    offset.inputs[1].default_value = (decal['seed'] * 0.137, decal['seed'] * 0.291, 0.0)
    noise = _node(tree, 'ShaderNodeTexNoise')
    noise.inputs['Scale'].default_value = 7.0
    noise.inputs['Detail'].default_value = 5.0
    tree.links.new(offset.outputs['Vector'], noise.inputs['Vector'])
    patch = _map_range(tree, noise.outputs['Fac'], 0.38, 0.66)
    return _math(tree, 'MULTIPLY', _math(tree, 'MULTIPLY', side, upright),
                 _math(tree, 'MULTIPLY', patch, 0.82), clamp=True)


def _world_look_bridge(bpy, key, record, base, cache):
    material = bpy.data.materials.new(key)
    material.use_nodes = True
    tree = material.node_tree
    tree.nodes.clear()
    output = _node(tree, 'ShaderNodeOutputMaterial')
    shader = _node(tree, 'ShaderNodeBsdfPrincipled')
    tree.links.new(shader.outputs['BSDF'], output.inputs['Surface'])
    uv = _node(tree, 'ShaderNodeUVMap', uv_map=UV_NAME).outputs['UV']
    textures = record['textures']

    color = tuple(record.get('color', (1.0, 1.0, 1.0, 1.0) if textures else (0.8, 0.8, 0.8, 1.0)))
    if 'base_color_tex' in textures:
        sample = _texture(bpy, tree, base, textures['base_color_tex'], cache, uv)
        tint = color
        color = sample.outputs['Color']
        if 'color' in record:
            color = _mix(tree, color, tint, 1.0, 'MULTIPLY')
        if record.get('alpha'):
            tree.links.new(sample.outputs['Alpha'], shader.inputs['Alpha'])
            material.surface_render_method = 'DITHERED'
    pattern = record.get('pattern')
    if pattern:
        brick = _node(tree, 'ShaderNodeTexBrick', offset=0.5 if pattern['kind'] == 'running_bond' else 0.0,
                      offset_frequency=2)
        tree.links.new(uv, brick.inputs['Vector'])
        _wire(tree, color, brick.inputs['Color1'])
        _wire(tree, color, brick.inputs['Color2'])
        brick.inputs['Mortar'].default_value = tuple(pattern['joint_color'])
        # UVs are already in tiles, so one brick is exactly one UV unit.
        for name, value in (('Scale', 1.0), ('Brick Width', 1.0), ('Row Height', 1.0),
                            ('Mortar Size', pattern['joint'])):
            brick.inputs[name].default_value = value
        color = brick.outputs['Color']

    roughness = record['roughness']
    if 'roughness_tex' in textures:
        roughness = _texture(bpy, tree, base, textures['roughness_tex'], cache, uv, True).outputs['Color']
    if 'normal_tex' in textures:
        sample = _texture(bpy, tree, base, textures['normal_tex'], cache, uv, True)
        bump = _node(tree, 'ShaderNodeNormalMap', uv_map=UV_NAME)
        tree.links.new(sample.outputs['Color'], bump.inputs['Color'])
        tree.links.new(bump.outputs['Normal'], shader.inputs['Normal'])

    # Per-object colour tints shared meshes; instanced points carry their own tint.
    info = _node(tree, 'ShaderNodeObjectInfo')
    color = _mix(tree, color, info.outputs['Color'], 1.0, 'MULTIPLY')
    attribute = _node(tree, 'ShaderNodeAttribute', attribute_type='INSTANCER', attribute_name=TINT)
    tinted = _mix(tree, color, attribute.outputs['Color'], 1.0, 'MULTIPLY')
    color = _mix(tree, color, tinted, attribute.outputs['Alpha'])     # alpha is 0 when absent

    if record.get('weathering'):
        color, roughness = _weathering(tree, record['weathering'], color, roughness)
    if record.get('base_dirt_m'):
        color, roughness = _base_dirt(tree, record['base_dirt_m'], record['dirt_seed'], color, roughness)
    _wire(tree, color, shader.inputs['Base Color'])
    _wire(tree, roughness, shader.inputs['Roughness'])
    if record.get('decal'):
        alpha = _decal_alpha(tree, uv, record['decal'])
        cut = shader.inputs['Alpha']
        if cut.is_linked:                       # a cut-out texture still applies inside the soft edge
            alpha = _math(tree, 'MULTIPLY', cut.links[0].from_socket, alpha)
        tree.links.new(alpha, cut)
        material.surface_render_method = 'DITHERED'
    return material


# ---- geometry ----------------------------------------------------------------
def _attribute(mesh, name, kind, values):
    field = {'FLOAT_VECTOR': 'vector', 'FLOAT_COLOR': 'color'}.get(kind, 'value')
    flat = [c for row in values for c in row] if field != 'value' else list(values)
    mesh.attributes.new(name, kind, 'POINT').data.foreach_set(field, flat)


def _mesh(bpy, key, record, materials):
    mesh = bpy.data.meshes.new(key)
    mesh.from_pydata(record['vertices'], [], record['triangles'])
    for name in record['materials']:
        mesh.materials.append(materials[name])
    mesh.polygons.foreach_set('material_index', record['material_index'])
    if 'uvs' in record:
        layer = mesh.uv_layers.new(name=UV_NAME)
        layer.uv.foreach_set('vector', [c for triangle in record['uvs'] for corner in triangle for c in corner])
    for name, values in record.get('attributes', {}).items():
        _attribute(mesh, name, 'FLOAT_VECTOR' if isinstance(values[0], list) else 'FLOAT', values)
    mesh.update()
    if 'normals' in record:
        mesh.normals_split_custom_set_from_vertices(record['normals'])
    return mesh


def _collections(bpy, scene, plan):
    root = bpy.data.collections.new(WORLD_ROOT)
    scene.collection.children.link(root)
    layers, targets = {}, {}
    for entry in plan['collections']:
        layer = entry['layer']
        if layer not in layers:
            layers[layer] = bpy.data.collections.new(layer)
            root.children.link(layers[layer])
        if entry['name'] == layer:
            targets[layer] = layers[layer]
        else:
            targets[entry['name']] = bpy.data.collections.new(entry['name'])
            layers[layer].children.link(targets[entry['name']])
    return root, targets


def _scatter_group(bpy, name, prototypes):
    """Instance ``prototypes[variant]`` on every point with its rotation, scale and tint."""
    group = bpy.data.node_groups.new(name, 'GeometryNodeTree')
    for direction in ('INPUT', 'OUTPUT'):
        group.interface.new_socket(name='Geometry', in_out=direction, socket_type='NodeSocketGeometry')
    start = _node(group, 'NodeGroupInput')
    end = _node(group, 'NodeGroupOutput')
    family = _node(group, 'GeometryNodeCollectionInfo')
    family.inputs['Collection'].default_value = prototypes
    family.inputs['Separate Children'].default_value = True
    family.inputs['Reset Children'].default_value = True

    def named(attribute, kind):
        node = _node(group, 'GeometryNodeInputNamedAttribute', data_type=kind)
        node.inputs['Name'].default_value = attribute
        return node.outputs['Attribute']

    turn = _node(group, 'FunctionNodeEulerToRotation')
    group.links.new(named('studio_rotation', 'FLOAT_VECTOR'), turn.inputs['Euler'])
    place = _node(group, 'GeometryNodeInstanceOnPoints')
    group.links.new(start.outputs['Geometry'], place.inputs['Points'])
    group.links.new(family.outputs['Instances'], place.inputs['Instance'])
    place.inputs['Pick Instance'].default_value = True
    group.links.new(named('studio_variant', 'INT'), place.inputs['Instance Index'])
    group.links.new(turn.outputs['Rotation'], place.inputs['Rotation'])
    group.links.new(named('studio_scale', 'FLOAT'), place.inputs['Scale'])
    keep = _node(group, 'GeometryNodeStoreNamedAttribute', data_type='FLOAT_COLOR', domain='INSTANCE')
    keep.inputs['Name'].default_value = TINT
    group.links.new(place.outputs['Instances'], keep.inputs['Geometry'])
    group.links.new(named('studio_point_tint', 'FLOAT_COLOR'), keep.inputs['Value'])
    group.links.new(keep.outputs['Geometry'], end.inputs['Geometry'])
    return group


def _carrier(bpy, row, meshes):
    tag = hashlib.sha256(row['name'].encode()).hexdigest()[:12]
    prototypes = bpy.data.collections.new(f'PROTO.{tag}')        # reached only through the node group
    for index, key in enumerate(row['prototypes']):
        # Collection Info orders children by name, so the index must sort.
        prototypes.objects.link(bpy.data.objects.new(f'PROTO.{tag}.{index:03d}', meshes[key]))
    points = row['points']
    cloud = bpy.data.meshes.new(f'POINTS.{tag}')
    cloud.from_pydata(points['positions'], [], [])
    _attribute(cloud, 'studio_rotation', 'FLOAT_VECTOR', points['rotations'])
    _attribute(cloud, 'studio_scale', 'FLOAT', points['scales'])
    _attribute(cloud, 'studio_variant', 'INT', points['variants'])
    _attribute(cloud, 'studio_point_tint', 'FLOAT_COLOR', points['colors'])
    cloud.update()
    ob = bpy.data.objects.new(row['name'], cloud)
    modifier = ob.modifiers.new('StudioScatter', 'NODES')
    modifier.node_group = _scatter_group(bpy, f'SCATTER.{tag}', prototypes)
    ob['studio_world_layer'] = row['layer']
    ob['studio_zone'] = row['zone']
    ob['studio_instances'] = len(points['variants'])
    return ob


def _light(bpy, row, base):
    light = bpy.data.lights.new(row['name'], type=row['kind'])
    light.energy = row['energy']
    light.color = row['color']
    if row['kind'] == 'AREA':
        light.size = row['size_m']
    elif row['kind'] in ('POINT', 'SPOT'):
        light.shadow_soft_size = row['size_m'] / 2
    if row['kind'] == 'SPOT':
        light.spot_size = math.radians(row['spot_deg'])
        light.spot_blend = row['blend']
    if 'ies_path' in row:
        light.use_nodes = True
        tree = light.node_tree
        emission = next((n for n in tree.nodes if n.type == 'EMISSION'), None)
        if emission is None:
            emission = _node(tree, 'ShaderNodeEmission')
            tree.links.new(emission.outputs['Emission'], _node(tree, 'ShaderNodeOutputLight').inputs['Surface'])
        profile = _node(tree, 'ShaderNodeTexIES', mode='INTERNAL', ies=bpy.data.texts.load(str(base / row['ies_path'])))
        tree.links.new(profile.outputs['Fac'], emission.inputs['Strength'])
    return light


def _sky(bpy, scene, plan, base, warnings):
    world = bpy.data.worlds.new(f"SKY.{plan['world_id']}")
    scene.world = world
    world.use_nodes = True
    tree = world.node_tree
    tree.nodes.clear()
    output = _node(tree, 'ShaderNodeOutputWorld')
    background = _node(tree, 'ShaderNodeBackground')
    tree.links.new(background.outputs['Background'], output.inputs['Surface'])
    sky = plan.get('sky')
    if sky:
        background.inputs['Strength'].default_value = sky['strength']
        if sky['kind'].endswith('scattering'):
            node = _node(tree, 'ShaderNodeTexSky', sky_type=sky['kind'].upper(),
                         sun_elevation=math.radians(sky['sun_elevation_deg']),
                         sun_rotation=math.radians(sky['sun_azimuth_deg']))
            tree.links.new(node.outputs['Color'], background.inputs['Color'])
        else:
            direction = _node(tree, 'ShaderNodeTexCoord').outputs['Generated']
            if sky['kind'] == 'hdri':
                turn = _node(tree, 'ShaderNodeMapping')
                tree.links.new(direction, turn.inputs['Vector'])
                turn.inputs['Rotation'].default_value = (0.0, 0.0, math.radians(sky['rotation_deg']))
                image = bpy.data.images.load(str(base / sky['path']), check_existing=True)
                image.pack()
                node = _node(tree, 'ShaderNodeTexEnvironment', image=image)
                tree.links.new(turn.outputs['Vector'], node.inputs['Vector'])
                tree.links.new(node.outputs['Color'], background.inputs['Color'])
            else:
                split = _node(tree, 'ShaderNodeSeparateXYZ')
                tree.links.new(direction, split.inputs[0])
                rise = _map_range(tree, split.outputs['Z'], 0.0, 0.6)
                gradient = _mix(tree, tuple(sky['horizon_linear']), tuple(sky['zenith_linear']), rise)
                tree.links.new(gradient, background.inputs['Color'])
    mist = plan.get('mist')
    if mist:
        settings = world.mist_settings
        settings.use_mist = True
        settings.start, settings.depth, settings.height = mist['start_m'], mist['depth_m'], mist['height_m']
        settings.falloff = mist['falloff'].upper()
        world['studio_mist_extinction'] = mist['extinction']
        for view_layer in scene.view_layers:
            view_layer.use_pass_mist = True
        problem = _wire_mist_compositor(bpy, scene, mist, sky)
        if problem:
            warnings.append(problem)
            print('WARNING: ' + problem, file=sys.stderr)
    return world


def _wire_mist_compositor(bpy, scene, mist, sky):
    """Blend the Mist pass into the beauty image so distance haze appears in renders."""
    try:
        if not hasattr(bpy.data, 'node_groups'):
            return 'Distance haze is off: this Blender has no compositor node groups'
        if hasattr(scene, 'render') and hasattr(scene.render, 'use_compositing'):
            scene.render.use_compositing = True
        group = bpy.data.node_groups.new('StudioMistComp', 'CompositorNodeTree')
        if hasattr(scene, 'compositing_node_group'):
            scene.compositing_node_group = group
        else:
            scene.use_nodes = True
            group = scene.node_tree
        group.nodes.clear()
        group.interface.new_socket(name='Image', in_out='OUTPUT', socket_type='NodeSocketColor')
        rl = group.nodes.new('CompositorNodeRLayers')
        mix = group.nodes.new('ShaderNodeMix')
        mix.data_type = 'RGBA'
        out = group.nodes.new('NodeGroupOutput')
        mist_color = tuple(sky['horizon_linear'][:3]) + (1.0,) if (sky and 'horizon_linear' in sky) else (0.78, 0.84, 0.90, 1.0)
        strength = min(max(float(mist.get('extinction', 0.5)), 0.0), 1.0)
        scale = group.nodes.new('ShaderNodeMath')
        scale.operation = 'MULTIPLY'
        scale.use_clamp = True
        scale.inputs[1].default_value = strength
        if 'Mist' in rl.outputs:
            group.links.new(rl.outputs['Mist'], scale.inputs[0])
            group.links.new(scale.outputs['Value'], mix.inputs[0])
            group.links.new(rl.outputs['Image'], mix.inputs[6])
            mix.inputs[7].default_value = mist_color
            group.links.new(mix.outputs[2], out.inputs['Image'])
        else:
            group.links.new(rl.outputs['Image'], out.inputs['Image'])
            return 'Distance haze is off: the render has no Mist pass output'
    except Exception as exc:
        return f'Distance haze setup failed: {type(exc).__name__}: {exc}'
    return None


def assemble(bpy, plan, base):
    """Build the whole plan into the current (empty) file and return an audit."""
    base = Path(base)
    scene = bpy.context.scene
    cache = {}
    materials = {key: _world_look_bridge(bpy, key, record, base, cache)
                 for key, record in plan['materials'].items()}
    meshes = {key: _mesh(bpy, key, record, materials) for key, record in plan['meshes'].items()}
    root, targets = _collections(bpy, scene, plan)

    for row in plan['objects']:
        ob = bpy.data.objects.new(row['name'], meshes[row['mesh']])
        ob.matrix_world = _matrix(row['matrix'])
        ob.color = row['color']
        ob.visible_shadow = row['visible_shadow']
        for key, value in row['properties'].items():
            ob[key] = value
        bevel_m = float(row['properties'].get('studio_bevel_m', 0.0) or 0.0)
        dedicated_uv = bool(row['properties'].get('studio_dedicated_uv', False))
        if (bevel_m > 0.0 or dedicated_uv) and hasattr(ob, 'data') and ob.data is not None:
            ob.data = ob.data.copy()
        if dedicated_uv and hasattr(ob.data, 'uv_layers') and not ob.data.uv_layers:
            uv_layer = ob.data.uv_layers.new(name='UVMap')
            for poly in ob.data.polygons:
                nx, ny, nz = (abs(v) for v in poly.normal)
                for li in poly.loop_indices:
                    co = ob.data.vertices[ob.data.loops[li].vertex_index].co
                    if nz >= nx and nz >= ny:
                        uv_layer.data[li].uv = (co.x, co.y)
                    elif nx >= ny:
                        uv_layer.data[li].uv = (co.y, co.z)
                    else:
                        uv_layer.data[li].uv = (co.x, co.z)
        if bevel_m > 0.0 and hasattr(ob, 'modifiers'):
            bev = ob.modifiers.new('StudioPromoteBevel', 'BEVEL')
            bev.width = bevel_m
            bev.segments = 2
            bev.limit_method = 'ANGLE'
        targets[row['collection']].objects.link(ob)
    for row in plan['carriers']:
        targets[row['collection']].objects.link(_carrier(bpy, row, meshes))
    for row in plan['lights']:
        ob = bpy.data.objects.new(row['name'], _light(bpy, row, base))
        ob.matrix_world = _matrix(row['matrix'])
        ob['studio_zone'] = row['zone']
        targets[row['collection']].objects.link(ob)

    collider = bpy.data.meshes.new(NAV_COLLECTION)
    collider.from_pydata(plan['nav']['vertices'], [], plan['nav']['triangles'])
    collider.update()
    nav = bpy.data.objects.new(NAV_COLLECTION, collider)
    hidden = bpy.data.collections.new(NAV_COLLECTION)
    root.children.link(hidden)
    hidden.objects.link(nav)
    for item in (nav, hidden):
        item.hide_render = True
        item.hide_viewport = True
    nav['studio_nav_collider'] = True

    warnings = []
    _sky(bpy, scene, plan, base, warnings)
    used = {row['mesh'] for row in plan['objects']} | {k for row in plan['carriers'] for k in row['prototypes']}
    return {'world_id': plan['world_id'], 'objects': len(plan['objects']), 'carriers': len(plan['carriers']),
            'lights': len(plan['lights']), 'unique_meshes': len(used), 'mesh_datablocks': len(meshes),
            'collections': sorted(targets), 'warnings': warnings, 'nav_hidden': bool(nav.hide_render and hidden.hide_render),
            'blender': list(bpy.app.version)}


def _proxy_clay(bpy):
    """Grey previs clay that stays readable in a closed room.

    Proxy shots link no lights, so under a roof plain clay renders black. The
    clay therefore adds a camera-only shade from the surface's angle to the view
    and to world up: it lights nothing else and needs no light objects.
    """
    clay = bpy.data.materials.new(CLAY_MATERIAL)
    clay.use_nodes = True
    tree = clay.node_tree
    shader = tree.nodes['Principled BSDF']
    shader.inputs['Base Color'].default_value = CLAY
    shader.inputs['Roughness'].default_value = 0.8
    geometry = _node(tree, 'ShaderNodeNewGeometry')
    facing = _node(tree, 'ShaderNodeVectorMath', operation='DOT_PRODUCT')
    tree.links.new(geometry.outputs['Normal'], facing.inputs[0])
    tree.links.new(geometry.outputs['Incoming'], facing.inputs[1])
    up = _node(tree, 'ShaderNodeSeparateXYZ')
    tree.links.new(geometry.outputs['Normal'], up.inputs[0])
    shade = _math(tree, 'ADD', _math(tree, 'MULTIPLY', _math(tree, 'ABSOLUTE', facing.outputs['Value'], 0.0), 0.22),
                  _math(tree, 'ADD', _math(tree, 'MULTIPLY', up.outputs['Z'], 0.07), 0.09))
    seen = _node(tree, 'ShaderNodeLightPath').outputs['Is Camera Ray']
    shader.inputs['Emission Color'].default_value = (1.0, 1.0, 1.0, 1.0)
    tree.links.new(_math(tree, 'MULTIPLY', shade, seen), shader.inputs['Emission Strength'])
    return clay


def link_shot(bpy, master, selection, scene=None):
    """Link a published master into a shot according to ``assembly_plan.shot_selection``.

    Culled zones are never loaded; indirect zones only contribute bounce light
    and shadows; the proxy profile overrides every material with grey clay.
    """
    scene = scene or bpy.context.scene
    wanted = [*selection['link'], *selection['indirect_only']]
    with bpy.data.libraries.load(str(master), link=True) as (source, target):
        missing = sorted(set(wanted) - set(source.collections))
        if missing:
            raise ValueError('Master lacks collections: ' + ', '.join(missing))
        target.collections = list(wanted)
        target.worlds = list(source.worlds)
    shot = bpy.data.collections.new(SHOT_COLLECTION)
    scene.collection.children.link(shot)
    for collection in target.collections:
        shot.children.link(collection)
    if scene.world is None and target.worlds:
        scene.world = target.worlds[0]
    clay = _proxy_clay(bpy) if selection['clay_override'] else None
    for view_layer in scene.view_layers:
        children = view_layer.layer_collection.children[shot.name].children
        for name in selection['indirect_only']:
            children[name].indirect_only = True
        if clay is not None:
            view_layer.material_override = clay
    return shot


def main(argv):
    import bpy
    if bpy.app.version < (5, 0, 0):
        raise SystemExit('Blender 5.0 or newer is required')
    base = Path(argv[0]).resolve()
    raw = (base / 'plan.json').read_bytes()
    plan = json.loads(raw)
    if plan.get('schema') != 'world-assembly-plan/v1':
        raise SystemExit('plan.json is not a world-assembly-plan/v1')
    bpy.ops.wm.read_factory_settings(use_empty=True)
    audit = assemble(bpy, plan, base)
    audit['plan_sha256'] = hashlib.sha256(raw).hexdigest()
    scene = bpy.context.scene
    scene['studio_world_id'] = plan['world_id']
    scene['studio_plan_sha256'] = audit['plan_sha256']
    bpy.ops.wm.save_as_mainfile(filepath=str(base / f"world_{plan['world_id']}.blend"), compress=False,
                                relative_remap=False)
    (base / 'report.json').write_text(json.dumps(audit, sort_keys=True), encoding='utf-8')


if __name__ == '__main__' and '--' in sys.argv:
    main(sys.argv[sys.argv.index('--') + 1:])
