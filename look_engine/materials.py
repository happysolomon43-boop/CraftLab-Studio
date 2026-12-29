"""One owner for surfaces: protection flags, physically based presets and cinematic surface rules.

Publishers mark materials they authored with four ``studio_*`` flags. Every
function here that would edit a finished material asks :func:`permission` first,
so an automatic look can never repaint native, architectural, fabricated or
printed surfaces.
"""
from __future__ import annotations

import math
from fnmatch import fnmatchcase

from studio_core.types import need

from . import color as C
from .delight import delight, delight_handoff

__all__ = [
    'PRESETS', 'PROTECTION_FLAGS', 'TEXTILES', 'apply_surface_rules', 'build_hair_shader', 'build_layered_surface',
    'build_principled', 'build_skin_shader', 'build_textile_shader', 'choose_rule', 'delight', 'delight_handoff',
    'melanin_colour', 'permission',
]

PRESETS = {
    'water': dict(roughness=.08, metallic=0, transmission=1, ior=1.333, scale=3, bump=.055),
    'glass': dict(roughness=.07, metallic=0, transmission=1, ior=1.45, scale=20, bump=0),
    'metal': dict(roughness=.28, metallic=.85, transmission=0, ior=1.45, scale=25, bump=.025),
    'fabric': dict(roughness=.79, metallic=0, transmission=0, ior=1.45, scale=95, bump=.035),
    'wood': dict(roughness=.48, metallic=0, transmission=0, ior=1.45, scale=7, bump=.045),
    'concrete': dict(roughness=.82, metallic=0, transmission=0, ior=1.45, scale=22, bump=.045),
    'wet': dict(roughness=.20, metallic=0, transmission=0, ior=1.45, scale=12, bump=.022),
    'plastic': dict(roughness=.38, metallic=0, transmission=0, ior=1.46, scale=30, bump=0),
}
# Name tokens that are safe to guess from. Windows and faces are never guessed.
_TOKENS = (('water', ('water', 'poolwater')), ('glass', ('glass',)), ('metal', ('metal', 'steel', 'chrome')),
           ('fabric', ('fabric', 'cloth', 'denim')), ('wood', ('wood', 'timber')),
           ('concrete', ('concrete', 'cement')))


def permission(material, rule, *, explicit):
    """May this surface rule edit ``material``? Explicit rules that would destroy work are errors."""
    if material.get('studio_native_preserve_material', False):
        need(not explicit, 'Revise the native material before applying a cinematic replacement: ' + material.name)
        return False
    if material.get('studio_architectural_finish', False) and not explicit:
        return False
    if material.get('studio_fabricated_surface', False):
        if not explicit:
            return False                       # authored surface properties are not semantic guesses
        need(not (material.get('studio_fabricated_artwork', False) and 'color' in rule),
             'Cinematic color replacement would erase fabricated artwork: ' + material.name)
    return True


def choose_rule(name, rules, *, auto):
    """The first explicit glob rule matching ``name``, else a cautious guess when ``auto`` is on."""
    for rule in rules:
        if fnmatchcase(name.lower(), rule['match'].lower()):
            return rule
    if not auto:
        return None
    tokens = name.lower().replace('-', '_').split('_')
    for kind, names in _TOKENS:
        if any(token in names for token in tokens):
            return {'kind': kind}
    return None


def principled(material):
    if not material.use_nodes:
        return None
    return next((node for node in material.node_tree.nodes if node.type == 'BSDF_PRINCIPLED'), None)


def _set(tree, shader, name, value, *, replace):
    socket = shader.inputs[name]
    if socket.is_linked:
        if not replace:
            return                              # keep an authored texture
        for link in list(socket.links):
            tree.links.remove(link)
    socket.default_value = value


def apply_surface_rules(bpy, settings, report, *, resolve_path):
    """Enhance matching materials per a ``{auto, rules}`` block and record what changed.

    ``resolve_path`` turns a rule's texture reference into a file path.
    """
    rules = settings['rules']
    used, counts = [], [0] * len(rules)
    for material in list(bpy.data.materials):
        rule = choose_rule(material.name, rules, auto=settings['auto'])
        if not rule or not permission(material, rule, explicit=rule in rules):
            continue
        shader = principled(material)
        if shader is None:
            continue
        if rule in rules:
            counts[rules.index(rule)] += 1
        _apply_rule(bpy, material, shader, rule, resolve_path)
        used.append({'name': material.name, 'kind': rule['kind']})
    report['materials'] = used
    for rule, count in zip(rules, counts):
        if not count:
            report['warnings'].append('No material matched rule ' + rule['match'])
    return used


def _apply_rule(bpy, material, shader, rule, resolve_path):
    tree = material.node_tree
    nodes, link = tree.nodes, tree.links.new
    kind = rule['kind']
    options = {**PRESETS[kind], **rule}
    for socket, key in (('Roughness', 'roughness'), ('Metallic', 'metallic'), ('IOR', 'ior'),
                        ('Transmission Weight', 'transmission')):
        _set(tree, shader, socket, options[key], replace=key in rule or kind in ('glass', 'water'))
    if 'color' in rule:
        _set(tree, shader, 'Base Color', (*C.hex_to_linear(rule['color'])[:3], 1.0), replace=True)
    if kind == 'fabric':
        _set(tree, shader, 'Sheen Weight', .15, replace=False)
    if kind == 'wet':
        _set(tree, shader, 'Coat Weight', .35, replace=False)
        _set(tree, shader, 'Coat Roughness', .12, replace=False)
    if kind in ('glass', 'water') and hasattr(material, 'use_raytrace_refraction'):
        material.use_raytrace_refraction = True

    def data_texture(key):
        node = nodes.new('ShaderNodeTexImage')
        node.image = bpy.data.images.load(str(resolve_path(rule[key])), check_existing=False)
        node.image.colorspace_settings.name = 'Non-Color'
        return node

    if 'roughness_map' in rule:
        link(data_texture('roughness_map').outputs['Color'], shader.inputs['Roughness'])
    normal = None
    if 'normal' in rule:
        normal_map = nodes.new('ShaderNodeNormalMap')
        link(data_texture('normal').outputs['Color'], normal_map.inputs['Color'])
        normal = normal_map.outputs['Normal']
    elif shader.inputs['Normal'].is_linked:
        normal = shader.inputs['Normal'].links[0].from_socket
    if options['bump'] > 0:
        if kind == 'water':
            coordinates = nodes.new('ShaderNodeTexCoord')
            wave = nodes.new('ShaderNodeTexWave')
            wave.wave_type, wave.rings_direction = 'RINGS', 'Z'
            wave.inputs['Scale'].default_value = options['scale']
            wave.inputs['Distortion'].default_value = 3.0
            link(coordinates.outputs['Object'], wave.inputs['Vector'])
            height = wave.outputs['Color']
        else:
            noise = nodes.new('ShaderNodeTexNoise')
            noise.inputs['Scale'].default_value = options['scale']
            noise.inputs['Detail'].default_value = 2.0
            height = noise.outputs['Fac']
        bump = nodes.new('ShaderNodeBump')
        bump.inputs['Strength'].default_value = .3
        bump.inputs['Distance'].default_value = options['bump']
        link(height, bump.inputs['Height'])
        if normal is not None:
            link(normal, bump.inputs['Normal'])
        normal = bump.outputs['Normal']
    if normal is not None:
        link(normal, shader.inputs['Normal'])


# ---- builders ------------------------------------------------------------------------------
PROTECTION_FLAGS = ('studio_native_preserve_material', 'studio_architectural_finish',
                    'studio_fabricated_surface', 'studio_fabricated_artwork')
TRIPLANAR_BLEND = 0.2
TEXTILES = {
    'cotton': dict(roughness=.86, bump_m=.0004, scale=180, inputs={'Sheen Weight': .25, 'Sheen Roughness': .60}),
    'denim_twill': dict(roughness=.82, bump_m=.0007, scale=220, inputs={'Sheen Weight': .20}),
    'silk': dict(roughness=.28, bump_m=.00015, scale=240,
                 inputs={'Anisotropic': .75, 'Sheen Weight': .35, 'Coat Weight': .15}),
    'knitted_wool': dict(roughness=.94, bump_m=.0018, scale=65,
                         inputs={'Sheen Weight': .85, 'Sheen Roughness': .45, 'Subsurface Weight': .08,
                                 'Subsurface Scale': .002}),
    'leather': dict(roughness=.50, bump_m=.0006, scale=140, roughness_range=(.42, .58),
                    inputs={'Coat Weight': .25, 'Coat Roughness': .35, 'Specular IOR Level': .55}),
}


def _material(bpy, name, material=None):
    """A clean node tree: a new material, or ``material`` if nothing protects its current graph."""
    if material is None:
        material = bpy.data.materials.new(name)
    else:
        held = [flag for flag in PROTECTION_FLAGS if material.get(flag, False)]
        need(not held, f'{material.name} is protected ({held[0] if held else ""}) and cannot be rebuilt')
    material.use_nodes = True
    material.node_tree.nodes.clear()
    return material


def _node(tree, kind, inputs=None, **settings):
    node = tree.nodes.new(kind)
    for name, value in settings.items():
        setattr(node, name, value)
    for key, value in (inputs or {}).items():
        socket = node.inputs[key]
        if isinstance(value, (int, float, tuple, list)):
            socket.default_value = value
        else:
            tree.links.new(value, socket)
    return node


def _maths(tree, operation, a, b=None):
    values = {0: a} if b is None else {0: a, 1: b}
    return _node(tree, 'ShaderNodeMath', values, operation=operation).outputs[0]


def _mix_colour(tree, factor, first, second, blend='MIX'):
    node = _node(tree, 'ShaderNodeMix', data_type='RGBA', blend_type=blend)
    sockets = {socket.identifier: socket for socket in node.inputs}
    for key, value in (('Factor_Float', factor), ('A_Color', first), ('B_Color', second)):
        if isinstance(value, (int, float, tuple, list)):
            sockets[key].default_value = value
        else:
            tree.links.new(value, sockets[key])
    return next(o for o in node.outputs if o.identifier == 'Result_Color')


def _surface(tree, inputs, target='ALL'):
    """A Principled BSDF wired to its own material output."""
    shader = _node(tree, 'ShaderNodeBsdfPrincipled', inputs)
    output = _node(tree, 'ShaderNodeOutputMaterial', target=target)
    tree.links.new(shader.outputs[0], output.inputs['Surface'])
    return shader


def _image(bpy, tree, path, *, data, vector=None, box=False):
    node = _node(tree, 'ShaderNodeTexImage')
    node.image = bpy.data.images.load(str(path), check_existing=True)
    node.image.colorspace_settings.name = 'Non-Color' if data else 'sRGB'
    if box:
        node.projection, node.projection_blend = 'BOX', TRIPLANAR_BLEND
    if vector is not None:
        tree.links.new(vector, node.inputs['Vector'])
    return node


def build_principled(bpy, name, base_color, *, roughness=.6, metallic=0.0, ior=1.45, coat=0.0, sss=0.0,
                     transmission=0.0, maps=None, tile_size_m=1.0, material=None):
    """A physically based surface. ``maps`` (``base_color``/``roughness``/``normal``) are box projected.

    ``base_color`` is ``#rrggbb`` or a linear triple. Box projection uses object
    space, so it suits rigid things; deforming surfaces need UVs.
    """
    maps = maps or {}
    need(set(maps) <= {'base_color', 'roughness', 'normal'}, 'maps are base_color, roughness and normal')
    need(tile_size_m > 0, 'tile_size_m must be positive')
    made = _material(bpy, name, material)
    tree = made.node_tree
    colour = (*C.light_colour(base_color), 1.0)
    shader = _surface(tree, {'Base Color': colour, 'Roughness': roughness, 'Metallic': metallic, 'IOR': ior,
                             'Coat Weight': coat, 'Subsurface Weight': sss, 'Transmission Weight': transmission})
    if transmission:
        made.use_raytrace_refraction = True
    if maps:
        coordinates = _node(tree, 'ShaderNodeTexCoord')
        vector = _node(tree, 'ShaderNodeMapping', {'Vector': coordinates.outputs['Object'],
                                                   'Scale': (1 / tile_size_m,) * 3}).outputs[0]
        if 'base_color' in maps:
            tree.links.new(_image(bpy, tree, maps['base_color'], data=False, vector=vector, box=True)
                           .outputs['Color'], shader.inputs['Base Color'])
        if 'roughness' in maps:
            tree.links.new(_image(bpy, tree, maps['roughness'], data=True, vector=vector, box=True)
                           .outputs['Color'], shader.inputs['Roughness'])
        if 'normal' in maps:
            texture = _image(bpy, tree, maps['normal'], data=True, vector=vector, box=True)
            normal = _node(tree, 'ShaderNodeNormalMap', {'Color': texture.outputs['Color']})
            tree.links.new(normal.outputs[0], shader.inputs['Normal'])
    return made


def build_textile_shader(bpy, name, preset, base_color, *, uv_map='UVMap', material=None):
    """One of five woven, knitted or grain surfaces, read in UV space so it never crawls on moving cloth."""
    need(preset in TEXTILES, 'Textile preset is one of ' + ', '.join(TEXTILES))
    spec = TEXTILES[preset]
    made = _material(bpy, name, material)
    tree = made.node_tree
    uv = _node(tree, 'ShaderNodeUVMap', uv_map=uv_map).outputs['UV']
    base = (*C.light_colour(base_color), 1.0)
    shade = lambda factor: (*(min(1.0, channel * factor) for channel in base[:3]), 1.0)

    def wave(direction, scale, vector=uv, **inputs):
        return _node(tree, 'ShaderNodeTexWave', {'Vector': vector, 'Scale': scale, **inputs},
                     wave_type='BANDS', bands_direction=direction).outputs['Fac']

    roughness = spec['roughness']
    colour = base
    if preset == 'cotton':
        height = _maths(tree, 'MULTIPLY', wave('X', spec['scale']), wave('Y', spec['scale']))
        colour = _mix_colour(tree, height, shade(.88), shade(1.08))
    elif preset == 'denim_twill':
        diagonal = wave('DIAGONAL', spec['scale'])
        weft = wave('Y', spec['scale'] * 1.7)
        height = _maths(tree, 'ADD', _maths(tree, 'MULTIPLY', diagonal, .8), _maths(tree, 'MULTIPLY', weft, .2))
        colour = _mix_colour(tree, diagonal, shade(.72), _mix_colour(tree, .35, base, (.55, .6, .68, 1.0)))
    elif preset == 'silk':
        height = wave('DIAGONAL', spec['scale'])
    elif preset == 'knitted_wool':
        rib = wave('X', spec['scale'] / 2, Distortion=2.0, Detail=1.0)
        loops = _node(tree, 'ShaderNodeTexVoronoi', {'Vector': uv, 'Scale': spec['scale']}).outputs['Distance']
        height = _maths(tree, 'ADD', _maths(tree, 'MULTIPLY', rib, .6),
                        _maths(tree, 'MULTIPLY', _maths(tree, 'SUBTRACT', 1.0, loops), .4))
        colour = _mix_colour(tree, height, shade(.7), shade(1.1))
    else:                                                                    # leather
        pebble = _node(tree, 'ShaderNodeTexVoronoi', {'Vector': uv, 'Scale': spec['scale']}).outputs['Distance']
        crease = _node(tree, 'ShaderNodeTexNoise', {'Vector': uv, 'Scale': spec['scale'] / 9, 'Detail': 6.0,
                                                    'Roughness': .65}).outputs['Fac']
        height = _maths(tree, 'ADD', _maths(tree, 'MULTIPLY', pebble, .6), _maths(tree, 'MULTIPLY', crease, .4))
        low, high = spec['roughness_range']
        roughness = _node(tree, 'ShaderNodeMapRange', {'Value': crease, 'To Min': high, 'To Max': low}).outputs[0]
        colour = _mix_colour(tree, crease, shade(.78), shade(1.12))
    bump = _node(tree, 'ShaderNodeBump', {'Height': height, 'Distance': spec['bump_m'], 'Strength': 1.0})
    inputs = {'Base Color': colour, 'Roughness': roughness, 'Normal': bump.outputs[0], **spec['inputs']}
    if preset == 'silk':
        inputs['Tangent'] = _node(tree, 'ShaderNodeTangent', direction_type='UV_MAP', uv_map=uv_map).outputs[0]
    _surface(tree, inputs)
    made['studio_textile'] = preset
    return made


def build_skin_shader(bpy, name, tone, *, uv_map='UVMap', pore_depth_m=.00012, oiliness=.12, material=None):
    """Skin with subsurface scattering, patchy tone variation, pore micro-relief and an oil sheen."""
    need(0 <= oiliness <= 1, 'oiliness is 0..1')
    made = _material(bpy, name, material)
    tree = made.node_tree
    uv = _node(tree, 'ShaderNodeUVMap', uv_map=uv_map).outputs['UV']
    base = C.light_colour(tone)
    flushed = (min(1.0, base[0] * 1.12), base[1] * .88, base[2] * .88, 1.0)
    deeper = (base[0] * .78, base[1] * .72, base[2] * .68, 1.0)
    noise = lambda scale: _node(tree, 'ShaderNodeTexNoise', {'Vector': uv, 'Scale': scale, 'Detail': 3.0}).outputs['Fac']
    spread = lambda source, low, high: _node(tree, 'ShaderNodeMapRange',
                                             {'Value': source, 'From Min': low, 'From Max': high}).outputs[0]
    colour = _mix_colour(tree, spread(noise(7.0), .45, .75), (*base, 1.0), flushed)     # blood near the surface
    colour = _mix_colour(tree, spread(noise(23.0), .58, .78), colour, deeper)            # melanin mottling
    pores = _node(tree, 'ShaderNodeTexVoronoi', {'Vector': uv, 'Scale': 420.0}).outputs['Distance']
    bump = _node(tree, 'ShaderNodeBump', {'Height': pores, 'Distance': pore_depth_m, 'Strength': 1.0})
    roughness = _node(tree, 'ShaderNodeMapRange', {'Value': noise(5.0), 'To Min': .38, 'To Max': .56}).outputs[0]
    _surface(tree, {'Base Color': colour, 'Roughness': roughness, 'Normal': bump.outputs[0], 'IOR': 1.4,
                    'Subsurface Weight': 1.0, 'Subsurface Scale': .006, 'Subsurface Radius': (1.0, .42, .22),
                    'Coat Weight': oiliness, 'Coat Roughness': .28})
    made['studio_skin'] = True
    return made


def build_layered_surface(bpy, name, base_color, *, roughness=.55, metallic=0.0, wear_color='#b9b4aa',
                          grime_color='#2b2118', wear=.5, grime=.4, masks=None, uv_map='UVMap', material=None):
    """A base coat with worn edges and grime in the cavities, so nothing reads as uniform plastic.

    ``masks`` (``edge``, ``cavity``, ``grime`` images baked over ``uv_map``) are
    preferred. Without them the edges and cavities come from mesh pointiness,
    which only Cycles computes.
    """
    masks = masks or {}
    need(set(masks) <= {'edge', 'cavity', 'grime'}, 'masks are edge, cavity and grime')
    need(0 <= wear <= 1 and 0 <= grime <= 1, 'wear and grime are 0..1')
    made = _material(bpy, name, material)
    tree = made.node_tree
    coordinates = _node(tree, 'ShaderNodeTexCoord')
    uv = _node(tree, 'ShaderNodeUVMap', uv_map=uv_map).outputs['UV']
    pointiness = _node(tree, 'ShaderNodeNewGeometry').outputs['Pointiness']
    noise = lambda scale: _node(tree, 'ShaderNodeTexNoise', {'Vector': coordinates.outputs['Object'],
                                                            'Scale': scale, 'Detail': 8.0,
                                                            'Roughness': .62}).outputs['Fac']
    ramp = lambda source, low, high: _node(tree, 'ShaderNodeMapRange',
                                           {'Value': source, 'From Min': low, 'From Max': high}).outputs[0]

    def mask(key, fallback):
        if key in masks:
            return _image(bpy, tree, masks[key], data=True, vector=uv).outputs['Color']
        return fallback()

    edge = mask('edge', lambda: ramp(pointiness, .501, .535))
    cavity = mask('cavity', lambda: ramp(pointiness, .498, .46))
    dirt = mask('grime', lambda: ramp(noise(3.0), .48, .72))
    chips = _maths(tree, 'MULTIPLY', _maths(tree, 'MULTIPLY', edge, ramp(noise(28.0), .38, .62)), wear)
    scuffs = _maths(tree, 'MULTIPLY', ramp(noise(11.0), .66, .74), wear * .6)
    worn = _node(tree, 'ShaderNodeMapRange', {'Value': _maths(tree, 'ADD', chips, scuffs)}, clamp=True).outputs[0]
    dirty = _node(tree, 'ShaderNodeMapRange',
                  {'Value': _maths(tree, 'MULTIPLY', _maths(tree, 'ADD', cavity, dirt), grime)}, clamp=True).outputs[0]
    base = (*C.light_colour(base_color), 1.0)
    colour = _mix_colour(tree, worn, base, (*C.light_colour(wear_color), 1.0))
    colour = _mix_colour(tree, dirty, colour, (*C.light_colour(grime_color), 1.0))
    rough = _node(tree, 'ShaderNodeMapRange', {'Value': dirty, 'To Min': roughness,
                                               'To Max': min(1.0, roughness + .35)}).outputs[0]
    rough = _maths(tree, 'SUBTRACT', rough, _maths(tree, 'MULTIPLY', worn, .12))
    bump = _node(tree, 'ShaderNodeBump', {'Height': _maths(tree, 'SUBTRACT', noise(90.0), worn),
                                          'Distance': .0006, 'Strength': .6})
    _surface(tree, {'Base Color': colour, 'Roughness': rough, 'Metallic': metallic, 'Normal': bump.outputs[0]})
    return made


def melanin_colour(melanin, redness=0.3):
    """Approximate linear hair colour for a melanin concentration, for engines without a hair BSDF."""
    need(0 <= melanin <= 1 and 0 <= redness <= 1, 'melanin and redness are 0..1')
    absorption = (0.84 - 0.34 * redness, 1.39 + 0.10 * redness, 2.74)
    amount = -2.4 * math.log(max(1.0 - 0.96 * melanin, 0.04))
    return tuple(round(0.72 * math.exp(-amount * k / 1.4), 5) for k in absorption)


def build_hair_shader(bpy, name, melanin=.55, roughness=.3, *, redness=.3, random=.25, material=None):
    """Melanin hair for Cycles, with an anisotropic fallback that EEVEE picks up by itself."""
    need(0 <= roughness <= 1 and 0 <= random <= 1, 'roughness and random are 0..1')
    colour = melanin_colour(melanin, redness)
    made = _material(bpy, name, material)
    tree = made.node_tree
    info = _node(tree, 'ShaderNodeHairInfo')
    centred = _maths(tree, 'SUBTRACT', info.outputs['Random'], .5)
    strand = _node(tree, 'ShaderNodeMapRange',
                   {'Value': _maths(tree, 'ADD', melanin, _maths(tree, 'MULTIPLY', centred, random * .5))},
                   clamp=True).outputs[0]
    hair = _node(tree, 'ShaderNodeBsdfHairPrincipled', parametrization='MELANIN')
    for key, value in {'Melanin': strand, 'Melanin Redness': redness, 'Roughness': roughness,
                       'Radial Roughness': min(1.0, roughness + .1), 'Coat': .15,
                       'Random Color': random * .4, 'Random Roughness': random * .4,
                       'Random': info.outputs['Random']}.items():
        socket = next((s for s in hair.inputs if s.identifier == key or s.name == key), None)
        if socket is None:
            continue
        if isinstance(value, (int, float)):
            socket.default_value = value
        else:
            tree.links.new(value, socket)
    cycles = _node(tree, 'ShaderNodeOutputMaterial', target='CYCLES')
    tree.links.new(hair.outputs[0], cycles.inputs['Surface'])
    # roots darker than tips, so the fallback keeps some depth
    along = _mix_colour(tree, info.outputs['Intercept'], (*(c * .65 for c in colour), 1.0), (*colour, 1.0))
    tangent = _node(tree, 'ShaderNodeNewGeometry').outputs['Tangent']
    _surface(tree, {'Base Color': along, 'Roughness': roughness, 'Anisotropic': .85, 'Specular IOR Level': .6,
                    'Tangent': tangent}, target='EEVEE')
    made['studio_hair'] = True
    return made


# ---- reversible surface response -------------------------------------------------
def build_surface_delta(bpy, source, name, *, origin_m=(0, 0, 0), radius_m=1.0, edge_m=0.15, breakup=0.5,
                        tint='#202020', tint_amount=0.0, roughness_to=None, coat_add=0.0, alpha_cells=None):
    """A copy of ``source`` with a spreading wet, scorched or worn region, or a cellular dissolve.

    The source material is never edited. The region grows from ``origin_m`` (world
    space) to ``radius_m`` as the returned value node goes from 0 to 1, so the
    caller keys one number. ``alpha_cells`` (cells per metre) instead removes the
    surface cell by cell as that value rises.
    """
    need(radius_m > 0 and edge_m > 0, 'radius_m and edge_m must be positive')
    if source is None:
        made = _material(bpy, name, None)
        _surface(made.node_tree, {'Base Color': (*C.light_colour('#808080'), 1.0), 'Roughness': 0.6})
    else:
        made = source.copy()
        made.name = name
    need(made.node_tree is not None, f'{name}: the source material has no node tree')
    tree = made.node_tree
    surface = next((n for n in tree.nodes if n.type == 'BSDF_PRINCIPLED'), None)
    need(surface is not None, f'{name}: a surface response needs a Principled BSDF')

    coverage = _node(tree, 'ShaderNodeValue')
    coverage.name = 'vfx_coverage'
    coverage.outputs[0].default_value = 0.0
    position = _node(tree, 'ShaderNodeNewGeometry').outputs['Position']

    if alpha_cells is not None:
        cells = _node(tree, 'ShaderNodeTexVoronoi', {'Vector': position, 'Scale': float(alpha_cells)})
        pick = _node(tree, 'ShaderNodeSeparateColor', {0: cells.outputs['Color']}).outputs[0]
        # A cell survives while its random value is at or above the dissolve progress.
        keep = _maths(tree, 'GREATER_THAN', pick, _maths(tree, 'SUBTRACT', coverage.outputs[0], 1e-5))
        old = surface.inputs['Alpha']
        before = old.links[0].from_socket if old.is_linked else old.default_value
        tree.links.new(_maths(tree, 'MULTIPLY', keep, before), old)
        made.surface_render_method = 'DITHERED'
        return made, coverage

    offset = _node(tree, 'ShaderNodeVectorMath', {0: position, 1: tuple(map(float, origin_m))},
                   operation='SUBTRACT').outputs[0]
    distance = _node(tree, 'ShaderNodeVectorMath', {0: offset}, operation='LENGTH').outputs['Value']
    noise = _node(tree, 'ShaderNodeTexNoise', {'Vector': position, 'Scale': 3.0 / radius_m, 'Detail': 4.0}).outputs[0]
    ragged = _maths(tree, 'ADD', distance,
                    _maths(tree, 'MULTIPLY', _maths(tree, 'SUBTRACT', noise, 0.5), float(breakup * radius_m)))
    reach = _maths(tree, 'MULTIPLY', coverage.outputs[0], float(radius_m + edge_m))
    mask = _node(tree, 'ShaderNodeMapRange',
                 {'Value': _maths(tree, 'SUBTRACT', reach, ragged), 'From Min': 0.0, 'From Max': float(edge_m)},
                 interpolation_type='SMOOTHSTEP', clamp=True).outputs['Result']

    def current(socket_name):
        socket = surface.inputs[socket_name]
        return (socket.links[0].from_socket if socket.is_linked else socket.default_value), socket

    if tint_amount > 0:
        before, socket = current('Base Color')
        amount = _maths(tree, 'MULTIPLY', mask, float(tint_amount))
        before = before if hasattr(before, 'is_linked') else tuple(before)
        tree.links.new(_mix_colour(tree, amount, before, (*C.light_colour(tint), 1.0)), socket)
    for socket_name, goal in (('Roughness', roughness_to),
                              ('Coat Weight', None if coat_add == 0 else float(coat_add))):
        if goal is None:
            continue
        before, socket = current(socket_name)
        if socket_name == 'Coat Weight':
            after = _maths(tree, 'ADD', before, _maths(tree, 'MULTIPLY', mask, goal))
        else:
            after = _maths(tree, 'ADD', before,
                           _maths(tree, 'MULTIPLY', mask, _maths(tree, 'SUBTRACT', float(goal), before)))
        tree.links.new(after, socket)
    return made, coverage
