"""Stylized looks that stay still on moving things: cel bands, hatching, grain and contours.

The rule every look here follows: a pattern on a deforming actor is read from
its UVs or its stored ``rest_position``, never from the screen, the camera or
the live world position. :func:`validate_temporal_stability` enforces that on
any node graph, and :func:`verify_temporal_stability` measures the result on
rendered frames.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

from studio_core.types import need

from . import color as C

REST_ATTRIBUTES = ('rest_position', 'rest_normal')
CEL_BANDS = ((0.0, 0.36), (0.22, 0.66), (0.62, 1.0))     # (lit fraction where the band starts, brightness)
HULL_WIDTH_PX = (0.8, 3.0)
MIN_CREASE_DEG = 135.0
FLICKER_MAX_RMS = 0.025
EDGE_JITTER_MAX_PX = 1.5
KEY_NODE = 'studio_key_direction'

_PROCEDURAL = ('ShaderNodeTexNoise', 'ShaderNodeTexVoronoi', 'ShaderNodeTexWave', 'ShaderNodeTexChecker',
               'ShaderNodeTexBrick', 'ShaderNodeTexMagic', 'ShaderNodeTexGradient', 'ShaderNodeTexWhiteNoise',
               'ShaderNodeTexGabor', 'ShaderNodeTexEnvironment')
_TEXTURES = _PROCEDURAL + ('ShaderNodeTexImage',)
_SCREEN_OUTPUTS = ('Window', 'Camera', 'Reflection')


# ---- static graph validation -----------------------------------------------------------------
def _linked(socket, stack):
    """The (output socket, group stack) feeding ``socket``, looking through reroutes and group walls."""
    if not socket.is_linked:
        return None
    link = socket.links[0]
    if getattr(link, 'is_muted', False):
        return None
    output, node = link.from_socket, link.from_node
    if node.bl_idname == 'NodeReroute':
        return _linked(node.inputs[0], stack)
    if node.bl_idname == 'NodeGroupInput':
        if not stack:
            return None
        outer = stack[-1]
        match = next((s for s in outer.inputs if s.identifier == output.identifier), None)
        return _linked(match, stack[:-1]) if match is not None else None
    if node.bl_idname == 'ShaderNodeGroup' and node.node_tree is not None:
        for inner in node.node_tree.nodes:
            if inner.bl_idname == 'NodeGroupOutput' and inner.is_active_output:
                match = next((s for s in inner.inputs if s.identifier == output.identifier), None)
                return _linked(match, stack + (node,)) if match is not None else None
        return None
    return output, stack


def _walk(socket, stack=(), seen=None):
    """Every (node, output socket, stack) upstream of ``socket``."""
    seen = set() if seen is None else seen
    source = _linked(socket, stack)
    if source is None:
        return
    output, stack = source
    node = output.node
    key = (node.as_pointer(), output.identifier, tuple(n.as_pointer() for n in stack))
    if key in seen:
        return
    seen.add(key)
    yield node, output, stack
    for upstream in node.inputs:
        yield from _walk(upstream, stack, seen)


def _source_problem(node, output, deforming):
    """Why reading this output makes a pattern swim, or ``None``."""
    kind, name = node.bl_idname, output.name
    if kind == 'ShaderNodeCameraData':
        return 'camera data is screen space'
    if kind == 'ShaderNodeTexCoord':
        if name in _SCREEN_OUTPUTS:
            return f'{name} coordinates are screen space'
        if deforming and name != 'UV':
            return f'{name} coordinates slide over a deforming surface; use UVs or rest_position'
    if deforming and kind == 'ShaderNodeNewGeometry' and name == 'Position':
        return 'live world Position slides over a moving surface; use UVs or rest_position'
    if deforming and kind == 'ShaderNodeAttribute' and node.attribute_name == 'position':
        return 'the live position attribute slides over a moving surface; use rest_position'
    return None


def _coordinate_problems(socket, stack):
    """A texture coordinate on a deforming actor may only come from UVs, rest data or constants."""
    source = _linked(socket, stack)
    if source is None:
        return []
    output, stack = source
    node = output.node
    kind = node.bl_idname
    if kind == 'ShaderNodeUVMap' or kind == 'ShaderNodeHairInfo' or kind in ('ShaderNodeValue', 'ShaderNodeRGB'):
        return []
    if kind == 'ShaderNodeTexCoord':
        return [] if output.name == 'UV' else [f'{output.name} texture coordinates']
    if kind == 'ShaderNodeAttribute':
        uv = node.attribute_name in REST_ATTRIBUTES or node.attribute_name.lower().startswith('uv')
        return [] if uv else [f'attribute {node.attribute_name!r} used as texture coordinates']
    if kind in ('ShaderNodeMapping', 'ShaderNodeMath', 'ShaderNodeVectorMath', 'ShaderNodeCombineXYZ',
                'ShaderNodeSeparateXYZ', 'ShaderNodeMapRange', 'ShaderNodeClamp', 'ShaderNodeMix') + _TEXTURES:
        inputs = node.inputs
        if kind in _TEXTURES:           # a warp texture: its own coordinates are what matter
            inputs = [s for s in node.inputs if s.name == 'Vector']
        return [p for upstream in inputs for p in _coordinate_problems(upstream, stack)]
    return [f'{node.name} ({kind}) used as texture coordinates']


def temporal_findings(material, *, deforming=True):
    """Every way ``material`` would crawl on a moving surface, as readable strings."""
    if not material.use_nodes or material.node_tree is None:
        return []
    findings = []
    for output_node in material.node_tree.nodes:
        if output_node.bl_idname != 'ShaderNodeOutputMaterial':
            continue
        for socket in output_node.inputs:
            for node, output, stack in _walk(socket):
                problem = _source_problem(node, output, deforming)
                if problem:
                    findings.append(f'{node.name}: {problem}')
                if not deforming or node.bl_idname not in _TEXTURES:
                    continue
                vector = next((s for s in node.inputs if s.name == 'Vector'), None)
                if vector is None:
                    continue
                if not vector.is_linked:
                    if node.bl_idname in _PROCEDURAL:
                        findings.append(f'{node.name}: unconnected Vector reads Generated coordinates')
                    continue
                findings += [f'{node.name}: {p}' for p in _coordinate_problems(vector, stack)]
    return sorted(set(findings))


def validate_temporal_stability(material, *, deforming=True):
    findings = temporal_findings(material, deforming=deforming)
    need(not findings, f'{material.name} is not temporally stable: ' + '; '.join(findings))


def ensure_rest_position(obj):
    """Ask Blender to keep the undeformed position, which ``rest`` coordinates read."""
    need(obj.type == 'MESH', f'{obj.name}: rest_position needs a mesh')
    obj.add_rest_position_attribute = True


# ---- cel shading -------------------------------------------------------------------------------
def validate_bands(bands):
    need(2 <= len(bands) <= 8, 'Cel shading needs 2..8 bands')
    starts = [float(b[0]) for b in bands]
    need(starts[0] == 0 and starts == sorted(starts) and len(set(starts)) == len(starts) and starts[-1] < 1,
         'Band starts rise from 0 and stay below 1')
    need(all(0 <= float(b[1]) <= 1.5 for b in bands), 'Band brightness is 0..1.5')
    return [(float(a), float(b)) for a, b in bands]


def _band_ramp(tree, source, base, shadow_tint, bands):
    ramp = tree.nodes.new('ShaderNodeValToRGB')
    ramp.color_ramp.interpolation = 'CONSTANT'
    elements = ramp.color_ramp.elements
    while len(elements) < len(bands):
        elements.new(0.5)
    while len(elements) > len(bands):
        elements.remove(elements[-1])
    low, high = bands[0][1], bands[-1][1]
    for element, (start, brightness) in zip(elements, bands):
        element.position = start
        cool = 0.0 if high == low else 1.0 - (brightness - low) / (high - low)   # shadows lean to the tint
        element.color = (*(min(1.0, c * brightness * (1 - cool + cool * t)) for c, t in zip(base, shadow_tint)), 1.0)
    tree.links.new(source, ramp.inputs['Fac'])
    return ramp


def build_cel_shader(bpy, name, base_color, *, bands=CEL_BANDS, key_direction=(0.4, -0.7, 0.6),
                     shadow_tint='#aab4e6', light_level=1.0, self_light=0.75, hatching=None, grain=0.0,
                     coordinates='uv', uv_map='UVMap', material=None):
    """Hard-edged cel bands for EEVEE and Cycles from one material.

    EEVEE turns the real lighting into bands with ``Shader to RGB``. Cycles has no
    such node, so it bands ``dot(N, key)`` and keeps a little ``Toon`` BSDF for
    cast shadows. ``hatching={'scale', 'strength', 'angle_deg'}`` and ``grain``
    are drawn only from UVs or ``rest_position``.
    """
    from .materials import _maths, _material, _mix_colour, _node

    bands = validate_bands(bands)
    need(coordinates in ('uv', 'rest'), "coordinates are 'uv' or 'rest'")
    need(0 < light_level <= 1000 and 0 <= self_light <= 1 and 0 <= grain <= 1, 'light_level, self_light and grain')
    length = math.sqrt(sum(float(v) ** 2 for v in key_direction))
    need(length > 1e-6, 'key_direction must not be zero')
    base, tint = C.light_colour(base_color), C.light_colour(shadow_tint)
    made = _material(bpy, name, material)
    tree = made.node_tree

    if coordinates == 'rest':
        place = _node(tree, 'ShaderNodeAttribute', attribute_name='rest_position').outputs['Vector']
    else:
        place = _node(tree, 'ShaderNodeUVMap', uv_map=uv_map).outputs['UV']

    def inked(colour_out, lit):
        if hatching:
            need(set(hatching) <= {'scale', 'strength', 'angle_deg', 'below'}, 'hatching keys')
            scale, strength = float(hatching.get('scale', 40.0)), float(hatching.get('strength', 0.45))
            need(scale > 0 and 0 <= strength <= 1, 'hatching scale and strength')
            turned = _node(tree, 'ShaderNodeMapping', {
                'Vector': place, 'Rotation': (0.0, 0.0, math.radians(float(hatching.get('angle_deg', 45.0))))})
            wave = _node(tree, 'ShaderNodeTexWave', {'Vector': turned.outputs[0], 'Scale': scale},
                         wave_type='BANDS', bands_direction='X').outputs['Fac']
            below = float(hatching.get('below', bands[1][0]))
            stroke = _maths(tree, 'MULTIPLY', _maths(tree, 'GREATER_THAN', wave, 0.72),
                            _maths(tree, 'LESS_THAN', lit, below))
            colour_out = _mix_colour(tree, _maths(tree, 'MULTIPLY', stroke, strength), colour_out,
                                     (0.0, 0.0, 0.0, 1.0))
        if grain:
            noise = _node(tree, 'ShaderNodeTexNoise', {'Vector': place, 'Scale': 60.0, 'Detail': 2.0}).outputs['Fac']
            factor = _node(tree, 'ShaderNodeMapRange', {'Value': noise, 'To Min': 1 - 0.35 * grain,
                                                        'To Max': 1 + 0.35 * grain}).outputs[0]
            scaled = _node(tree, 'ShaderNodeVectorMath', {0: colour_out, 'Scale': factor}, operation='SCALE')
            colour_out = scaled.outputs['Vector']
        return colour_out

    def emit(colour):
        return _node(tree, 'ShaderNodeEmission', {'Color': colour, 'Strength': 1.0}).outputs[0]

    # EEVEE: band the real lighting of a white diffuse surface
    diffuse = _node(tree, 'ShaderNodeBsdfDiffuse', {'Color': (1.0, 1.0, 1.0, 1.0)})
    shaded = _node(tree, 'ShaderNodeShaderToRGB', {'Shader': diffuse.outputs[0]}).outputs['Color']
    value = _node(tree, 'ShaderNodeRGBToBW', {'Color': shaded}).outputs[0]
    lit = _node(tree, 'ShaderNodeMapRange', {'Value': value, 'From Min': 0.0, 'From Max': light_level}).outputs[0]
    ramp = _band_ramp(tree, lit, base, tint, bands)
    eevee = _node(tree, 'ShaderNodeOutputMaterial', target='EEVEE')
    tree.links.new(emit(inked(ramp.outputs['Color'], lit)), eevee.inputs['Surface'])

    # Cycles: band N.L against a stored key direction
    key = _node(tree, 'ShaderNodeCombineXYZ', {axis: float(v) / length for axis, v in zip('XYZ', key_direction)})
    key.name = key.label = KEY_NODE
    normal = _node(tree, 'ShaderNodeNewGeometry').outputs['Normal']
    facing = _node(tree, 'ShaderNodeVectorMath', {0: normal, 1: key.outputs[0]}, operation='DOT_PRODUCT')
    lit_cycles = _node(tree, 'ShaderNodeMapRange', {'Value': facing.outputs['Value']}, clamp=True).outputs[0]
    ramp_cycles = _band_ramp(tree, lit_cycles, base, tint, bands)
    colour = inked(ramp_cycles.outputs['Color'], lit_cycles)
    toon = _node(tree, 'ShaderNodeBsdfToon', {'Color': colour, 'Size': 0.9, 'Smooth': 0.0})
    mix = _node(tree, 'ShaderNodeMixShader', {0: self_light, 1: toon.outputs[0], 2: emit(colour)})
    cycles = _node(tree, 'ShaderNodeOutputMaterial', target='CYCLES')
    tree.links.new(mix.outputs[0], cycles.inputs['Surface'])
    made['studio_style'] = 'cel'
    return made


def set_key_direction(material, direction, *, frame=None):
    """Aim the Cycles band light, optionally keyed. ``direction`` points from the surface to the key."""
    node = material.node_tree.nodes.get(KEY_NODE)
    need(node is not None, f'{material.name} has no cel key direction')
    length = math.sqrt(sum(float(v) ** 2 for v in direction))
    need(length > 1e-6, 'direction must not be zero')
    for socket, value in zip(node.inputs, direction):
        socket.default_value = float(value) / length
        if frame is not None:
            socket.keyframe_insert('default_value', frame=frame)


# ---- contours ----------------------------------------------------------------------------------
def _hull_material(bpy, name, colour):
    """Ink seen only by camera rays on front faces, so the shell never shades or shadows the model."""
    from .materials import _maths, _material, _node

    made = _material(bpy, name)
    tree = made.node_tree
    camera = _node(tree, 'ShaderNodeLightPath').outputs['Is Camera Ray']
    backfacing = _node(tree, 'ShaderNodeNewGeometry').outputs['Backfacing']
    visible = _maths(tree, 'MULTIPLY', camera, _maths(tree, 'SUBTRACT', 1.0, backfacing))
    clear = _node(tree, 'ShaderNodeBsdfTransparent').outputs[0]
    ink = _node(tree, 'ShaderNodeEmission', {'Color': (*C.light_colour(colour), 1.0)}).outputs[0]
    mix = _node(tree, 'ShaderNodeMixShader', {0: visible, 1: clear, 2: ink})
    output = _node(tree, 'ShaderNodeOutputMaterial')
    tree.links.new(mix.outputs[0], output.inputs['Surface'])
    made.use_backface_culling = True
    if hasattr(made, 'use_backface_culling_shadow'):
        made.use_backface_culling_shadow = True
    made['studio_style'] = 'hull_ink'
    return made


def pixel_size_per_metre(camera_data, resolution):
    """World size of one pixel at one metre (perspective), or at any distance (orthographic)."""
    width, height = resolution
    fit = camera_data.sensor_fit
    horizontal = fit == 'HORIZONTAL' or (fit == 'AUTO' and width >= height)
    pixels = width if horizontal else height
    if camera_data.type == 'ORTHO':
        return camera_data.ortho_scale / max(width, height)
    need(camera_data.type == 'PERSP', 'Contours support perspective and orthographic cameras')
    sensor = camera_data.sensor_height if fit == 'VERTICAL' else camera_data.sensor_width
    return sensor / camera_data.lens / pixels


_BODY_BONES = ('hips', 'pelvis', 'torso', 'spine', 'root')


def hull_anchor(obj):
    """The ``(object, bone name)`` whose position stands for ``obj`` on screen.

    A skinned mesh keeps its object origin still while the armature carries the
    body away, so its distance to the camera has to be read from a body bone.
    """
    for modifier in obj.modifiers:
        rig = modifier.object if modifier.type == 'ARMATURE' else None
        if rig is None or rig.type != 'ARMATURE':
            continue
        bones = list(rig.pose.bones)
        for token in _BODY_BONES:
            found = next((b for b in bones if token in b.name.lower()), None)
            if found is not None:
                return rig, found.name
        return rig, next((b.name for b in bones if b.parent is None), '')
    return obj, ''


def add_inverted_hull(bpy, obj, camera, *, resolution, width_px=1.6, colour='#0c0907', name='studio_hull',
                      anchor=None):
    """A flipped ``Solidify`` shell that draws a silhouette line of constant pixel width.

    The width is clamped to 0.8..3 px. A driver follows the distance from the
    camera to ``anchor`` (an object or ``(armature, bone)``; found by
    :func:`hull_anchor` when omitted), so the line does not thicken as either one
    moves closer. Returns a record.
    """
    need(obj.type == 'MESH' and camera is not None and camera.type == 'CAMERA', 'Hull needs a mesh and a camera')
    need(name not in obj.modifiers, f'{obj.name} already has a contour hull')
    need(width_px > 0, 'width_px must be positive')
    width = min(max(float(width_px), HULL_WIDTH_PX[0]), HULL_WIDTH_PX[1])
    target, bone = hull_anchor(obj) if anchor is None else anchor if isinstance(anchor, tuple) else (anchor, '')
    need(not bone or bone in target.pose.bones, f'Hull anchor bone {bone!r} is missing')
    scale = sum(abs(s) for s in obj.matrix_world.to_scale()) / 3.0
    need(scale > 1e-6, f'{obj.name} has a zero scale')
    ink = _hull_material(bpy, f'{name}_{obj.name}', colour)
    if not obj.data.materials:
        obj.data.materials.append(bpy.data.materials.new(f'{obj.name}_base'))
    slots = len(obj.data.materials)
    for _ in range(slots):              # face slot i of the shell becomes slot i + slots
        obj.data.materials.append(ink)
    modifier = obj.modifiers.new(name, 'SOLIDIFY')
    modifier.offset = 1.0
    modifier.use_flip_normals = True
    modifier.use_rim = False
    modifier.use_even_offset = False    # even offset spikes on creases and reads as jitter
    modifier.use_quality_normals = True
    modifier.material_offset = slots
    factor = width * pixel_size_per_metre(camera.data, resolution) / scale
    if camera.data.type == 'ORTHO':
        modifier.thickness = factor
    else:
        curve = modifier.driver_add('thickness')
        driver = curve.driver
        driver.type = 'SCRIPTED'
        variable = driver.variables.new()
        variable.name, variable.type = 'd', 'LOC_DIFF'
        variable.targets[0].id, variable.targets[1].id = camera, target
        variable.targets[1].bone_target = bone
        driver.expression = f'd*{factor:.10f}'       # a simple expression: runs without auto-run scripts
    return {'kind': 'inverted_hull', 'object': obj.name, 'modifier': modifier.name, 'width_px': width,
            'thickness_per_metre': factor, 'anchor': [target.name, bone]}


def add_line_art(bpy, scene, source, *, radius_m=0.004, crease_deg=140.0, colour='#0c0907', name='studio_lineart'):
    """A Grease Pencil Line Art object tracing ``source`` (an object or a collection)."""
    need(crease_deg >= MIN_CREASE_DEG and crease_deg <= 180, f'crease_deg is {MIN_CREASE_DEG:g}..180')
    need(0 < radius_m <= 0.5, 'radius_m is 0..0.5')
    data = bpy.data.grease_pencils.new(name)
    layer = data.layers.new('lines')
    layer.frames.new(scene.frame_start)
    layer.use_lights = False
    ink = bpy.data.materials.new(f'{name}_ink')
    bpy.data.materials.create_gpencil_data(ink)
    ink.grease_pencil.color = (*C.light_colour(colour), 1.0)
    data.materials.append(ink)
    obj = bpy.data.objects.new(name, data)
    scene.collection.objects.link(obj)
    modifier = obj.modifiers.new('lineart', 'LINEART')
    if isinstance(source, bpy.types.Collection):
        modifier.source_type, modifier.source_collection = 'COLLECTION', source
    else:
        need(source.type == 'MESH', 'Line art traces meshes')
        modifier.source_type, modifier.source_object = 'OBJECT', source
    modifier.target_layer = layer.name
    modifier.target_material = ink
    modifier.radius = radius_m
    modifier.use_contour = True
    modifier.use_crease = True
    modifier.use_crease_on_sharp = True
    modifier.crease_threshold = math.radians(crease_deg)
    # fixed chaining: no screen-space merging heuristics that regroup strokes from frame to frame
    modifier.chaining_image_threshold = 0.001
    modifier.use_loose_edge_chain = False
    modifier.smooth_tolerance = 0.0
    return obj


STYLE_PLAN_KEYS = ('shading', 'contour', 'allow_standard_2d', 'hatching', 'grain', 'bands', 'width_px', 'crease_deg')


_CEL_WORDS = ('cel', 'toon', 'flat', 'painterly', 'ink', 'hatch', 'shader_to_rgb')
_PLANAR_FAMILIES = ('2d', 'gpv3_hybrid')


def style_plan_from_profile(profile):
    """Which builders a ``StyleProfile`` asks for. ``shading_model`` and ``linework`` decide."""
    need(isinstance(profile, dict), 'A StyleProfile record is required')
    shading = str(profile.get('shading_model') or 'pbr_ggx').lower()
    linework = profile.get('linework') or {}
    family = str(profile.get('render_family') or '')
    cel = any(word in shading for word in _CEL_WORDS)
    contour = None
    if linework.get('enabled'):
        # A hull needs volume; planar cards are traced by Line Art instead.
        traced = 'art' in str(linework.get('method', '')).lower() or family in _PLANAR_FAMILIES
        contour = 'lineart' if traced else 'inverted_hull'
    width = linework.get('width_px', linework.get('ink_thickness_px',
                                                  (profile.get('post_rules') or {}).get('ink_thickness_px', 1.6)))
    hatching = {'scale': 40.0, 'strength': 0.45} if 'hatch' in shading or linework.get('hatching') else None
    return {'shading': 'cel' if cel else 'pbr', 'contour': contour,
            'allow_standard_2d': family in _PLANAR_FAMILIES, 'hatching': hatching,
            'grain': 0.3 if 'painterly' in shading else 0.0, 'bands': CEL_BANDS,
            'width_px': float(width), 'crease_deg': float(linework.get('crease_deg', 140.0))}


_UNSUPPORTED_SHADING_MODELS = {
    'controlled_roughness_bands': 'shading_model=controlled_roughness_bands',
    'voxel_pbr': 'shading_model=voxel_pbr',
    'abs_plastic_pbr': 'shading_model=abs_plastic_pbr',
    'clay_pbr': 'shading_model=clay_pbr',
    'card_composite': 'shading_model=card_composite',
}
_UNSUPPORTED_PALETTE_KEYS = (
    'brush_directionality',
    'chunk_grid_size',
    'micro_bevel_width',
    'pitch_mm',
    'plate_h_mm',
    'stud_d_mm',
    'seam_gap_mm',
    'tint_jitter',
    'displacement_jitter_m',
    'thumbprint_relief',
    'gpv3_parallax_order',
    'depth_sorted_occlusion',
    'card_aspect_lock',
)
_UNSUPPORTED_LIGHTING_KEYS = ('pushed_rim_light', 'miniature_practical')
_UNSUPPORTED_POST_KEYS = ('edge_pigment_bleed',)
_UNSUPPORTED_LINEWORK_KEYS = ('edge_pigment_bleed',)


def unsupported_render_rules(profile):
    """Sorted list of ``StyleProfile`` rules that ``apply_to_scene`` cannot honour faithfully."""
    need(isinstance(profile, dict), 'A StyleProfile record is required')
    out = []
    shading = str(profile.get('shading_model') or 'pbr_ggx').lower()
    if shading in _UNSUPPORTED_SHADING_MODELS:
        out.append(_UNSUPPORTED_SHADING_MODELS[shading])
    palette = profile.get('palette_rules') or {}
    for key in _UNSUPPORTED_PALETTE_KEYS:
        if palette.get(key) not in (None, False):
            out.append(f'palette_rules.{key}')
    if palette.get('terminator_bands') is not None and int(palette['terminator_bands']) != len(CEL_BANDS):
        out.append(f"palette_rules.terminator_bands={palette['terminator_bands']}")
    lighting = profile.get('lighting_rules') or {}
    for key in _UNSUPPORTED_LIGHTING_KEYS:
        if lighting.get(key) not in (None, False):
            out.append(f'lighting_rules.{key}')
    post = profile.get('post_rules') or {}
    for key in _UNSUPPORTED_POST_KEYS:
        if post.get(key) not in (None, False):
            out.append(f'post_rules.{key}')
    linework = profile.get('linework') or {}
    for key in _UNSUPPORTED_LINEWORK_KEYS:
        if linework.get(key) not in (None, False):
            out.append(f'linework.{key}')
    return sorted(set(out))


# ---- measured temporal stability ----------------------------------------------------------------
@dataclass(frozen=True)
class FlickerReport:
    frames: int
    luminance_rms: float            # worst frame pair
    mean_luminance_rms: float
    edge_jitter_px: float           # worst frame pair
    min_overlap_pixels: int
    passed: bool
    pairs: tuple

    def to_dict(self):
        return {'frames': self.frames, 'luminance_rms': self.luminance_rms,
                'mean_luminance_rms': self.mean_luminance_rms, 'edge_jitter_px': self.edge_jitter_px,
                'min_overlap_pixels': self.min_overlap_pixels, 'passed': self.passed, 'pairs': list(self.pairs)}


def _display_luminance(frame):
    import numpy as np

    rgb = np.clip(np.asarray(frame, float)[..., :3], 0.0, 1.0)
    return C.linear_to_srgb(rgb) @ np.array(C.LUMA_709)


def _bilinear(image, x, y):
    import numpy as np

    height, width = image.shape
    x0 = np.clip(np.floor(x).astype(int), 0, width - 2)
    y0 = np.clip(np.floor(y).astype(int), 0, height - 2)
    fx, fy = np.clip(x - x0, 0.0, 1.0), np.clip(y - y0, 0.0, 1.0)
    top = image[y0, x0] * (1 - fx) + image[y0, x0 + 1] * fx
    bottom = image[y0 + 1, x0] * (1 - fx) + image[y0 + 1, x0 + 1] * fx
    return top * (1 - fy) + bottom * fy


def _binary_erosion(mask, iterations=1):
    import numpy as np

    try:
        from scipy.ndimage import binary_erosion
        return binary_erosion(mask, iterations=iterations)
    except ModuleNotFoundError:
        out = np.asarray(mask, bool).copy()
        for _ in range(int(iterations)):
            padded = np.pad(out, 1, mode='constant', constant_values=False)
            out = (padded[1:-1, 1:-1] & padded[:-2, 1:-1] & padded[2:, 1:-1]
                   & padded[1:-1, :-2] & padded[1:-1, 2:])
        return out


def _distance_to_true(target):
    """Exact Euclidean distance from every pixel to the nearest True pixel."""
    import numpy as np

    try:
        from scipy.ndimage import distance_transform_edt
        return distance_transform_edt(~np.asarray(target, bool))
    except ModuleNotFoundError:
        target = np.asarray(target, bool)
        h, w = target.shape
        pts = np.argwhere(target).astype(float)
        if not len(pts):
            return np.full((h, w), np.inf, float)
        yy, xx = np.mgrid[0:h, 0:w].astype(float)
        coords = np.column_stack((yy.ravel(), xx.ravel()))
        best = np.full(coords.shape[0], np.inf, float)
        for start in range(0, len(coords), 2048):
            chunk = coords[start:start + 2048]
            dy = chunk[:, None, 0] - pts[None, :, 0]
            dx = chunk[:, None, 1] - pts[None, :, 1]
            best[start:start + 2048] = np.min(dy * dy + dx * dx, axis=1)
        return np.sqrt(best).reshape(h, w)


def verify_temporal_stability(frames, motion_vectors, masks, *, max_rms=FLICKER_MAX_RMS,
                              max_edge_jitter_px=EDGE_JITTER_MAX_PX, min_frames=24, erode_px=2):
    """Warp each previous frame onto the next along the render's motion vectors and measure what is left.

    ``frames`` are linear RGB arrays, ``masks`` mark the actor, and
    ``motion_vectors[t][y, x]`` is ``(dx, dy)`` from a pixel of frame ``t`` to the
    same surface point in frame ``t-1`` (image coordinates, ``y`` down).
    """
    import numpy as np

    need(len(frames) == len(motion_vectors) == len(masks), 'frames, motion_vectors and masks must align')
    need(len(frames) >= max(2, min_frames), f'A stability proof needs at least {max(2, min_frames)} frames')
    shape = np.asarray(masks[0]).shape
    y, x = np.mgrid[0:shape[0], 0:shape[1]].astype(float)
    pairs = []
    previous_light, previous_mask = _display_luminance(frames[0]), np.asarray(masks[0], bool)
    for index in range(1, len(frames)):
        light, mask = _display_luminance(frames[index]), np.asarray(masks[index], bool)
        vector = np.asarray(motion_vectors[index], float)
        need(light.shape == shape and mask.shape == shape and vector.shape == shape + (2,), 'Frame sizes differ')
        need(np.isfinite(vector[mask]).all(), 'Motion vectors are not finite on the actor')
        px, py = x + np.nan_to_num(vector[..., 0]), y + np.nan_to_num(vector[..., 1])
        inside = _binary_erosion(mask, iterations=erode_px) if erode_px else mask
        before = previous_mask
        if erode_px:
            before = _binary_erosion(previous_mask, iterations=erode_px)
        valid = inside & (_bilinear(before.astype(float), px, py) > 0.999)
        count = int(valid.sum())
        warped = _bilinear(previous_light, px, py)
        rms = float(np.sqrt(np.mean((light[valid] - warped[valid]) ** 2))) if count else float('inf')

        # silhouette: each outline pixel, carried back a frame, should land on the previous outline
        edge = mask & ~_binary_erosion(mask)
        old_edge = previous_mask & ~_binary_erosion(previous_mask)
        if edge.any() and old_edge.any():
            far = _distance_to_true(old_edge)
            jitter = float(np.median(_bilinear(far, px[edge], py[edge])))
        else:
            jitter = float('inf')
        pairs.append({'frame': index, 'luminance_rms': round(rms, 6), 'edge_jitter_px': round(jitter, 4),
                      'overlap_pixels': count})
        previous_light, previous_mask = light, mask
    worst = max(p['luminance_rms'] for p in pairs)
    jitter = max(p['edge_jitter_px'] for p in pairs)
    overlap = min(p['overlap_pixels'] for p in pairs)
    return FlickerReport(len(frames), worst, round(sum(p['luminance_rms'] for p in pairs) / len(pairs), 6), jitter,
                         overlap, bool(worst <= max_rms and jitter <= max_edge_jitter_px and overlap >= 50),
                         tuple(pairs))


def capture_stability_frames(bpy, scene, actors, out_dir, *, frames):
    """Render ``frames`` with beauty, alpha and motion vectors, with everything but ``actors`` held out.

    Returns ``(frames, motion_vectors, masks)`` in the layout
    :func:`verify_temporal_stability` reads. The scene's compositor and output
    settings are restored afterwards. Passes go to a scratch folder inside
    ``out_dir`` that is removed again, so nothing else there is touched. Cycles only.
    """
    import tempfile
    from pathlib import Path

    import numpy as np

    need(scene.render.engine == 'CYCLES', 'The vector pass is read from Cycles')
    parent = Path(out_dir)
    parent.mkdir(parents=True, exist_ok=True)
    scratch = tempfile.TemporaryDirectory(prefix='stability_', dir=parent, ignore_cleanup_errors=True)
    out_dir = Path(scratch.name)
    names = {a.name for a in actors}
    held = [(o, o.is_holdout) for o in scene.objects if o.type == 'MESH' and o.name not in names]
    before = (scene.compositing_node_group, scene.render.use_compositing, scene.render.film_transparent,
              scene.render.use_motion_blur, scene.frame_current)
    layer = scene.view_layers[0]
    had_vector = layer.use_pass_vector
    tree = bpy.data.node_groups.new('studio_stability', 'CompositorNodeTree')
    try:
        for obj, _ in held:
            obj.is_holdout = True
        scene.render.film_transparent, scene.render.use_motion_blur = True, False
        layer.use_pass_vector = True
        scene.compositing_node_group, scene.render.use_compositing = tree, True
        source = tree.nodes.new('CompositorNodeRLayers')
        writer = tree.nodes.new('CompositorNodeOutputFile')
        writer.directory = str(out_dir)
        writer.file_name = 'pass_'
        writer.format.media_type = 'IMAGE'
        writer.format.file_format = 'OPEN_EXR'
        writer.format.color_depth = '32'
        writer.format.color_mode = 'RGBA'
        for label, output in (('beauty', 'Image'), ('vector', 'Vector')):
            writer.file_output_items.new('RGBA', label)
            tree.links.new(source.outputs[output], writer.inputs[label])
        beauty, vectors, masks = [], [], []
        for frame in frames:
            scene.frame_set(frame)
            bpy.ops.render.render(write_still=False)
            found = {}
            for label in ('beauty', 'vector'):
                matches = sorted(out_dir.glob(f'pass_*{label}*.exr'))
                need(matches, f'Blender did not write the {label} pass')
                found[label] = _read_exr(bpy, matches[-1], data=label == 'vector')
                for path in matches:
                    path.unlink()
            rgba = found['beauty']
            alpha = rgba[..., 3]
            colour = rgba[..., :3] / np.clip(alpha[..., None], 1e-4, None)
            beauty.append(colour * (alpha[..., None] > 0))
            masks.append(alpha > 0.5)
            # Blender stores (x, y) to the previous frame with y up; images here are y down.
            vectors.append(np.stack([found['vector'][..., 0], -found['vector'][..., 1]], axis=-1))
        return beauty, vectors, masks
    finally:
        for obj, value in held:
            obj.is_holdout = value
        (scene.compositing_node_group, scene.render.use_compositing, scene.render.film_transparent,
         scene.render.use_motion_blur) = before[:4]
        scene.frame_set(before[4])
        layer.use_pass_vector = had_vector
        bpy.data.node_groups.remove(tree)
        scratch.cleanup()


def _read_exr(bpy, path, *, data):
    import numpy as np

    image = bpy.data.images.load(str(path), check_existing=False)
    try:
        image.colorspace_settings.name = 'Non-Color' if data else 'Linear Rec.709'
        width, height = image.size
        pixels = np.empty(width * height * 4, np.float32)
        image.pixels.foreach_get(pixels)
        return pixels.reshape(height, width, 4)[::-1].copy()
    finally:
        bpy.data.images.remove(image)
