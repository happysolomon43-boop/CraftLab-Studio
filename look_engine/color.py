"""One owner for colour: conversions, OCIO view transform, audits, colour scripts and grading.

Scene-linear is the working space. Display encoding happens once, in the view
transform (AgX), and every grade here (CDL, bloom, vignette) happens before it.
"""
from __future__ import annotations

import contextlib
import math

from studio_core.types import need

VIEW_TRANSFORMS = ('AgX', 'Filmic', 'Standard')
DEFAULT_LOOK = 'AgX - Medium High Contrast'
CDL_MODE = 'Offset/Power/Slope (ASC-CDL)'
KELVIN_RANGE = (1000.0, 40000.0)
LUMA_709 = (0.2126, 0.7152, 0.0722)
MAX_EXPOSURE_STEP_EV = 1.5
MAX_WHITE_BALANCE_STEP_K = 1800.0
DATA_SOCKETS = ('Roughness', 'Metallic', 'Normal', 'Alpha', 'Height', 'Strength', 'Specular IOR Level',
                'Coat Roughness', 'Coat Weight', 'Sheen Weight', 'Sheen Roughness', 'Transmission Weight',
                'Subsurface Weight', 'Anisotropic', 'Coat Normal', 'Tangent', 'Displacement', 'Density')
COLOUR_SOCKETS = ('Base Color', 'Emission Color')


# ---- conversions ---------------------------------------------------------------
def _decode(channel):
    return channel / 12.92 if channel <= 0.04045 else ((channel + 0.055) / 1.055) ** 2.4


def _encode(channel):
    return channel * 12.92 if channel <= 0.0031308 else 1.055 * channel ** (1 / 2.4) - 0.055


def _per_channel(value, scalar, array):
    """Apply a transfer curve to a float, a sequence of floats or a numpy array."""
    if hasattr(value, 'dtype'):
        import numpy as np
        return array(np, np.asarray(value))
    if isinstance(value, (int, float)):
        return scalar(float(value))
    return tuple(scalar(float(v)) for v in value)


def srgb_to_linear(rgb):
    """Undo the sRGB transfer curve. Accepts a channel, a sequence or a numpy array in [0, 1]."""
    return _per_channel(rgb, _decode,
                        lambda np, c: np.where(c <= 0.04045, c / 12.92, ((np.clip(c, 0, None) + 0.055) / 1.055) ** 2.4))


def linear_to_srgb(rgb):
    """Apply the sRGB transfer curve. Accepts a channel, a sequence or a numpy array."""
    return _per_channel(rgb, _encode,
                        lambda np, c: np.where(c <= 0.0031308, c * 12.92,
                                               1.055 * np.clip(c, 0, None) ** (1 / 2.4) - 0.055))


def hex_to_linear(hex_str, alpha=None):
    """``#rrggbb`` or ``#rrggbbaa`` to linear RGB, or RGBA when an alpha is present or given."""
    need(isinstance(hex_str, str) and len(hex_str) in (7, 9) and hex_str[0] == '#',
         f'Expected #rrggbb or #rrggbbaa, got {hex_str!r}')
    try:
        parts = [int(hex_str[i:i + 2], 16) / 255 for i in range(1, len(hex_str), 2)]
    except ValueError:
        need(False, f'Expected #rrggbb or #rrggbbaa, got {hex_str!r}')
    rgb = tuple(_decode(v) for v in parts[:3])
    if alpha is None and len(parts) == 3:
        return rgb
    return (*rgb, float(alpha) if alpha is not None else parts[3])


def kelvin_to_linear_rgb(kelvin):
    """Black-body colour (Tanner Helland fit) in scene-linear RGB, peak channel at most 1."""
    need(isinstance(kelvin, (int, float)) and KELVIN_RANGE[0] <= kelvin <= KELVIN_RANGE[1],
         f'Colour temperature must be {KELVIN_RANGE[0]:.0f}..{KELVIN_RANGE[1]:.0f} K')
    t = kelvin / 100.0
    r = 255.0 if t <= 66 else 329.698727446 * (t - 60) ** -0.1332047592
    g = 99.4708025861 * math.log(t) - 161.1195681661 if t <= 66 else 288.1221695283 * (t - 60) ** -0.0755148492
    b = 255.0 if t >= 66 else 0.0 if t <= 19 else 138.5177312231 * math.log(t - 10) - 305.0447927307
    return tuple(_decode(min(max(v, 0.0), 255.0) / 255) for v in (r, g, b))


def light_colour(value):
    """A light's colour from ``#rrggbb``, a linear triple or a Kelvin number."""
    if isinstance(value, str):
        return hex_to_linear(value)[:3]
    if isinstance(value, (int, float)):
        return kelvin_to_linear_rgb(value)
    need(len(value) == 3 and all(0 <= float(v) <= 1 for v in value), 'A light RGB is three values in [0, 1]')
    return tuple(float(v) for v in value)


def luminance(rgb):
    return sum(w * float(v) for w, v in zip(LUMA_709, rgb))


# ---- colour management ----------------------------------------------------------
def apply_color_management(scene, *, view_transform='AgX', look=DEFAULT_LOOK, exposure=0.0, gamma=1.0,
                           allow_standard_2d=False):
    """Set the scene's display transform. ``Standard`` is refused unless a flat 2D medium asks for it."""
    need(view_transform in VIEW_TRANSFORMS, 'view_transform is one of ' + ', '.join(VIEW_TRANSFORMS))
    need(allow_standard_2d or view_transform != 'Standard',
         'The Standard view transform clips highlights; it is allowed only for flat 2D media (allow_standard_2d)')
    settings = scene.view_settings
    settings.view_transform = view_transform
    # Looks are specific to a view transform, so an unsupported combination is an error, not a silent skip.
    settings.look = look or 'None'
    settings.exposure = float(exposure)
    settings.gamma = float(gamma)
    return read_view(scene)


def read_view(scene):
    """The display settings actually in force, for render receipts."""
    settings = scene.view_settings
    return {'view_transform': settings.view_transform, 'look': settings.look,
            'exposure': round(float(settings.exposure), 6), 'gamma': round(float(settings.gamma), 6)}


@contextlib.contextmanager
def data_encoding(scene, *, colour):
    """Temporarily write pixels without a look: ``Standard`` for colour maps, ``Raw`` for data maps.

    This is for saving baked textures, never for rendering a picture.
    """
    settings = scene.view_settings
    before = (settings.view_transform, settings.look, settings.exposure, settings.gamma)
    try:
        settings.view_transform = 'Standard' if colour else 'Raw'
        settings.look = 'None'
        settings.exposure, settings.gamma = 0.0, 1.0
        yield
    finally:
        settings.view_transform = before[0]
        settings.look, settings.exposure, settings.gamma = before[1:]


# ---- texture audits ---------------------------------------------------------------
def _destinations(socket, seen=None):
    """``[(node, input socket name)]`` where the value of ``socket`` finally lands."""
    seen = set() if seen is None else seen
    out = []
    for link in socket.links:
        node, target = link.to_node, link.to_socket
        if node.bl_idname.startswith('ShaderNodeBsdf') or node.bl_idname in (
                'ShaderNodeEmission', 'ShaderNodeOutputMaterial', 'ShaderNodeVolumePrincipled'):
            out.append((node, target.name))
        elif node.bl_idname == 'ShaderNodeNormalMap':
            out.append((node, 'Normal'))
        elif node.bl_idname in ('ShaderNodeBump', 'ShaderNodeDisplacement'):
            out.append((node, 'Height' if target.name == 'Height' else target.name))
        elif (node.name, target.identifier) not in seen:
            seen.add((node.name, target.identifier))
            for output in node.outputs:
                out += _destinations(output, seen)
    return out


def audit_textures_colorspace(materials):
    """Find colour-space mistakes: data maps read as sRGB, albedo read as data, and paper-white albedo."""
    findings = []
    for material in materials:
        tree = getattr(material, 'node_tree', None)
        if tree is None:
            continue
        for node in tree.nodes:
            if node.bl_idname in ('ShaderNodeTexImage', 'ShaderNodeTexEnvironment') and node.image is not None:
                space = node.image.colorspace_settings.name
                targets = {name for output in node.outputs for _, name in _destinations(output)}
                data = sorted(t for t in targets if t in DATA_SOCKETS)
                colour = sorted(t for t in targets if t in COLOUR_SOCKETS)
                row = {'material': material.name, 'node': node.name, 'image': node.image.name, 'colorspace': space}
                if data and not colour and space != 'Non-Color' and not node.image.is_float:
                    findings.append({**row, 'issue': 'data_map_decoded_as_colour', 'sockets': data,
                                     'expected': 'Non-Color'})
                elif colour and space == 'Non-Color':
                    findings.append({**row, 'issue': 'colour_map_read_as_data', 'sockets': colour, 'expected': 'sRGB'})
            if node.bl_idname == 'ShaderNodeBsdfPrincipled':
                base = node.inputs['Base Color']
                if not base.is_linked and min(base.default_value[:3]) > 0.85:
                    findings.append({'material': material.name, 'node': node.name, 'issue': 'albedo_above_physical',
                                     'sockets': ['Base Color'], 'expected': '<= 0.85 linear'})
    return findings


def audit_alpha_premult(images):
    """Cutout textures need straight alpha and colour bled under transparent texels, or edges go dark."""
    import numpy as np

    findings = []
    for image in images:
        width, height = image.size
        if image.channels != 4 or not width or not height:
            continue
        name = (image.filepath or image.name).lower()
        expected = 'PREMUL' if name.endswith('.exr') else 'STRAIGHT'
        if image.alpha_mode not in (expected, 'CHANNEL_PACKED'):
            findings.append({'image': image.name, 'issue': 'alpha_mode', 'found': image.alpha_mode,
                             'expected': expected})
        pixels = np.empty(width * height * 4, np.float32)
        image.pixels.foreach_get(pixels)
        pixels = pixels.reshape(height, width, 4)
        halo = edge_halo_fraction(pixels)
        if expected == 'STRAIGHT' and halo > 0.25:
            findings.append({'image': image.name, 'issue': 'dark_edge_halo', 'fraction': round(halo, 3)})
    return findings


def edge_halo_fraction(rgba):
    """Share of transparent texels beside an opaque one that are near black while that neighbour is not."""
    import numpy as np

    alpha, colour = rgba[..., 3], rgba[..., :3] @ np.asarray(LUMA_709, np.float32)
    clear, solid = alpha <= 1e-3, alpha >= 0.5
    edges, dark = 0, 0
    for axis, shift in ((0, 1), (0, -1), (1, 1), (1, -1)):
        neighbour_solid = np.roll(solid, shift, axis)
        neighbour_luma = np.roll(colour, shift, axis)
        border = clear & neighbour_solid
        edges += int(border.sum())
        dark += int((border & (colour < 0.02) & (neighbour_luma > 0.08)).sum())
    return dark / edges if edges else 0.0


def verify_colorchecker_patches(image_path, roi_map):
    """Read a rendered six-patch chart and check that AgX placed it where a calibrated scene should.

    ``roi_map`` gives ``(x0, y0, x1, y1)`` pixel boxes for ``black``, ``grey18``, ``white``,
    ``red``, ``green`` and ``blue``.
    """
    import numpy as np
    from PIL import Image

    wanted = ('black', 'grey18', 'white', 'red', 'green', 'blue')
    need(set(roi_map) == set(wanted), 'roi_map needs exactly: ' + ', '.join(wanted))
    with Image.open(image_path) as image:
        pixels = np.asarray(image.convert('RGB'), np.float32) / 255
    patches = {}
    for name, (x0, y0, x1, y1) in roi_map.items():
        region = pixels[y0:y1, x0:x1]
        need(region.size > 0, f'Empty patch {name}')
        patches[name] = [round(float(v), 4) for v in np.median(region.reshape(-1, 3), axis=0)]
    grey = luminance(patches['grey18'])
    checks = {
        'mid_grey_in_agx_band': 0.42 <= grey <= 0.47,
        'neutrals_ordered': luminance(patches['black']) < grey < luminance(patches['white']),
        'neutrals_untinted': all(max(patches[n]) - min(patches[n]) < 0.03 for n in ('black', 'grey18', 'white')),
        'primaries_dominant': all(patches[name][i] == max(patches[name]) and patches[name][i] - min(patches[name]) > 0.2
                                  for i, name in enumerate(('red', 'green', 'blue'))),
    }
    return {'patches': patches, 'mid_grey': round(grey, 4), 'checks': checks, 'passed': all(checks.values())}


# ---- ASC CDL ----------------------------------------------------------------------
def validate_cdl(spec):
    """``{slope, offset, power, saturation}`` with identity defaults."""
    spec = dict(spec or {})
    need(set(spec) <= {'slope', 'offset', 'power', 'saturation'}, 'A CDL has slope, offset, power and saturation')
    out = {}
    for key, default, low, high in (('slope', 1.0, 0.0, 10.0), ('offset', 0.0, -1.0, 1.0), ('power', 1.0, 0.1, 10.0)):
        value = spec.get(key, [default] * 3)
        value = [value] * 3 if isinstance(value, (int, float)) else list(value)
        need(len(value) == 3 and all(isinstance(v, (int, float)) and low <= v <= high for v in value),
             f'CDL {key}: three numbers in {low}..{high}')
        out[key] = [float(v) for v in value]
    saturation = spec.get('saturation', 1.0)
    need(isinstance(saturation, (int, float)) and 0 <= saturation <= 4, 'CDL saturation: 0..4')
    out['saturation'] = float(saturation)
    return out


def apply_cdl(rgb, cdl):
    """The ASC CDL on a numpy array of scene-linear RGB, for checks outside Blender."""
    import numpy as np

    cdl = validate_cdl(cdl)
    rgb = np.asarray(rgb, np.float64)
    out = np.clip(rgb * cdl['slope'] + cdl['offset'], 0, None) ** np.asarray(cdl['power'])
    luma = out @ np.asarray(LUMA_709)
    return luma[..., None] + (out - luma[..., None]) * cdl['saturation']


# ---- colour script ------------------------------------------------------------------
SCRIPT_SCHEMA = 'color-script/v1'
_LOOK_KEYS = ('exposure_ev', 'white_balance_k', 'view_transform', 'look', 'cdl', 'motivation')
_DEFAULT_SHOT = {'exposure_ev': 0.0, 'white_balance_k': 6500.0, 'view_transform': 'AgX', 'look': DEFAULT_LOOK,
                 'cdl': None, 'motivation': None}


def _validate_look(row, label):
    need(isinstance(row, dict) and set(row) <= set(_LOOK_KEYS), f'{label}: keys are ' + ', '.join(_LOOK_KEYS))
    if 'exposure_ev' in row:
        need(isinstance(row['exposure_ev'], (int, float)) and -10 <= row['exposure_ev'] <= 10, f'{label}: exposure_ev')
    if 'white_balance_k' in row:
        need(isinstance(row['white_balance_k'], (int, float))
             and KELVIN_RANGE[0] <= row['white_balance_k'] <= KELVIN_RANGE[1], f'{label}: white_balance_k')
    if 'view_transform' in row:
        need(row['view_transform'] in VIEW_TRANSFORMS, f'{label}: view_transform')
    if row.get('cdl') is not None:
        validate_cdl(row['cdl'])
    return row


def validate_color_script(script):
    need(isinstance(script, dict) and script.get('schema') == SCRIPT_SCHEMA, f'Expected schema {SCRIPT_SCHEMA}')
    need(set(script) <= {'schema', 'default', 'shots'}, 'A colour script has schema, default and shots')
    _validate_look(script.get('default', {}), 'default')
    need(isinstance(script.get('shots', {}), dict), 'shots is a map of shot id to look')
    for shot, row in script.get('shots', {}).items():
        _validate_look(row, f'shot {shot}')
    return script


def resolve_shot_look(script, shot_id):
    """The full look of one shot: built-in defaults, then the script default, then the shot."""
    validate_color_script(script)
    out = {**_DEFAULT_SHOT, **script.get('default', {}), **script.get('shots', {}).get(shot_id, {})}
    out['motivation'] = script.get('shots', {}).get(shot_id, {}).get('motivation')
    out['shot_id'] = shot_id
    return out


def audit_cut_continuity(shot_a, shot_b):
    """Flag an exposure or white-balance jump across a cut that the incoming shot does not motivate."""
    exposure = abs(shot_b['exposure_ev'] - shot_a['exposure_ev'])
    balance = abs(shot_b['white_balance_k'] - shot_a['white_balance_k'])
    jumps = []
    if exposure > MAX_EXPOSURE_STEP_EV:
        jumps.append({'kind': 'exposure', 'step_ev': round(exposure, 3), 'limit': MAX_EXPOSURE_STEP_EV})
    if balance > MAX_WHITE_BALANCE_STEP_K:
        jumps.append({'kind': 'white_balance', 'step_k': round(balance, 1), 'limit': MAX_WHITE_BALANCE_STEP_K})
    motivated = bool(shot_b.get('motivation'))
    return {'from': shot_a.get('shot_id'), 'to': shot_b.get('shot_id'), 'jumps': jumps, 'motivated': motivated,
            'passed': motivated or not jumps}


# ---- compositor -----------------------------------------------------------------------
def _socket(node, *names):
    for name in names:
        for socket in node.inputs:
            if socket.identifier == name or socket.name == name:
                return socket
    raise KeyError(f'{node.bl_idname} has none of {names}')


def install_cdl_compositor(scene, cdl_spec=None, *, saturation=1.0, contrast=0.0, gains=None, bloom=0.0,
                           vignette=0.0, alpha_over=None):
    """Grade in scene-linear before the view transform: bloom, ASC CDL, saturation, contrast, gains, vignette.

    Replaces the scene's compositor. Returns the node group.
    """
    import bpy

    cdl = validate_cdl(cdl_spec)
    need(0 <= bloom <= 1 and 0 <= vignette <= 0.95, 'bloom is 0..1 and vignette 0..0.95')
    tree = bpy.data.node_groups.new('studio_grade', 'CompositorNodeTree')
    tree.interface.new_socket(name='Image', in_out='OUTPUT', socket_type='NodeSocketColor')
    scene.compositing_node_group = tree
    nodes, link = tree.nodes, tree.links.new
    current = nodes.new('CompositorNodeRLayers').outputs['Image']

    if bloom > 0:
        glare = nodes.new('CompositorNodeGlare')
        _socket(glare, 'Type').default_value = 'Bloom'
        _socket(glare, 'Threshold').default_value = 1.2
        _socket(glare, 'Strength').default_value = bloom
        _socket(glare, 'Size').default_value = 0.35
        link(current, _socket(glare, 'Image'))
        current = glare.outputs['Image']
    current = append_cdl(tree, current, cdl, saturation=saturation)
    if contrast:
        bright = nodes.new('CompositorNodeBrightContrast')
        _socket(bright, 'Contrast').default_value = contrast * 100
        link(current, _socket(bright, 'Image'))
        current = bright.outputs['Image']
    if gains is not None and tuple(gains) != (1.0, 1.0, 1.0):
        current = _multiply(tree, current, (*gains, 1.0))
    if vignette:
        current = _vignette(tree, current, vignette)
    if alpha_over is not None:
        current = alpha_over(tree, current)
    link(current, nodes.new('NodeGroupOutput').inputs[0])
    scene.render.use_compositing = True
    return tree


def append_cdl(tree, image, cdl_spec=None, *, saturation=1.0):
    """An ASC CDL and saturation after ``image`` in an existing compositor tree; identity adds nothing."""
    cdl = validate_cdl(cdl_spec)
    nodes, link, current = tree.nodes, tree.links.new, image
    if cdl['slope'] != [1.0] * 3 or cdl['offset'] != [0.0] * 3 or cdl['power'] != [1.0] * 3:
        balance = nodes.new('CompositorNodeColorBalance')
        _socket(balance, 'Type').default_value = CDL_MODE
        for key, identifier in (('slope', 'Color Slope'), ('offset', 'Color Offset'), ('power', 'Color Power')):
            _socket(balance, identifier).default_value = (*cdl[key], 1.0)
        link(current, _socket(balance, 'Image'))
        current = balance.outputs['Image']
    combined = saturation * cdl['saturation']
    if combined != 1.0:
        hue = nodes.new('CompositorNodeHueSat')
        _socket(hue, 'Saturation').default_value = combined
        link(current, _socket(hue, 'Image'))
        current = hue.outputs['Image']
    return current


def _vignette(tree, image, strength):
    """Darken towards the corners by a smoothstep of the squared radius, in scene-linear light."""
    nodes, link = tree.nodes, tree.links.new
    coordinates = nodes.new('CompositorNodeImageCoordinates')
    link(image, coordinates.inputs['Image'])
    split = nodes.new('ShaderNodeSeparateXYZ')
    link(coordinates.outputs['Uniform'], split.inputs[0])

    def math_node(operation, a, b=None, clamp=False):
        node = nodes.new('ShaderNodeMath')
        node.operation, node.use_clamp = operation, clamp
        for index, value in enumerate((a, b)):
            if value is None:
                continue
            if isinstance(value, (int, float)):
                node.inputs[index].default_value = value
            else:
                link(value, node.inputs[index])
        return node.outputs[0]

    # Uniform coordinates run -0.5..0.5 along the longer side, so 4r^2 is 1 at its edge.
    radius = math_node('MULTIPLY', math_node('ADD', math_node('MULTIPLY', split.outputs['X'], split.outputs['X']),
                                              math_node('MULTIPLY', split.outputs['Y'], split.outputs['Y'])), 4.0)
    ramp = math_node('MULTIPLY', math_node('SUBTRACT', radius, 0.22), 1.0 / 1.1, clamp=True)
    smooth = math_node('MULTIPLY', math_node('MULTIPLY', ramp, ramp),
                       math_node('SUBTRACT', 3.0, math_node('MULTIPLY', 2.0, ramp)))
    factor = math_node('SUBTRACT', 1.0, math_node('MULTIPLY', smooth, strength))
    return _multiply(tree, image, factor)


def _multiply(tree, image, factor):
    """``image * factor`` where the factor is a socket or a constant RGBA; alpha is preserved."""
    mix = tree.nodes.new('ShaderNodeMix')
    mix.data_type, mix.blend_type = 'RGBA', 'MULTIPLY'
    _socket(mix, 'Factor_Float').default_value = 1.0
    tree.links.new(image, _socket(mix, 'A_Color'))
    if isinstance(factor, tuple):
        _socket(mix, 'B_Color').default_value = factor
    else:
        tree.links.new(factor, _socket(mix, 'B_Color'))
    return next(o for o in mix.outputs if o.identifier == 'Result_Color')
