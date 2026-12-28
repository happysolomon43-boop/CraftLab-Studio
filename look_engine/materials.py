"""One owner for surfaces: protection flags, physically based presets and cinematic surface rules.

Publishers mark materials they authored with four ``studio_*`` flags. Every
function here that would edit a finished material asks :func:`permission` first,
so an automatic look can never repaint native, architectural, fabricated or
printed surfaces.
"""
from __future__ import annotations

from fnmatch import fnmatchcase

from studio_core.types import need

from . import color as C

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
