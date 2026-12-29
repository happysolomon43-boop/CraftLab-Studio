"""Multilayer EXR passes and the scene-linear VFX compositor, ahead of the view transform.

The stages run in the order light meets them: atmosphere haze, refraction through
disturbed air, depth merge with flat planes, light wrap, then lens bloom. Each
stage ends in a switch tagged with its layer slot, so bypassing a slot gives back
exactly the pixels that entered it.

``compositor`` graph nodes set haze, planes, wrap and bloom. Optical ``shimmer``
nodes turn on the refraction stage, which reads the ``vfx_displace`` AOV their
shells write. Importing this module needs no Blender.
"""
from __future__ import annotations

import re
from pathlib import Path

from look_engine import color as C
from studio_core.types import need
from vfx_engine import builders as B

PASSES = ('CryptoObject', 'CryptoMaterial', 'Mist', 'Emission', 'Volume Direct', 'Volume Indirect', 'Vector')
ENGINE_OMITS = {'CYCLES': (), 'BLENDER_EEVEE': ('Volume Indirect',)}
EXR_DEPTHS = ('16', '32')
EXR_CODECS = ('ZIP', 'DWAA')          # Blender writes the data passes losslessly under either
EXR_DIRECTORY = 'masters/exr'
CRYPTO_LEVELS = 6
MAX_DISPERSION_PX = 2.5               # between the red and blue images
GROUP_NAME = 'vfx_composite'
_SAVED, _SAVED_USE = 'vfx_previous_compositor', 'vfx_previous_use'
_SHOT_ID = re.compile(r'[A-Za-z0-9][A-Za-z0-9_-]{0,63}\Z')


def _names(limit):
    def check(value, label):
        value = [value] if isinstance(value, str) else value
        need(isinstance(value, list) and len(value) <= limit and all(isinstance(v, str) and v for v in value),
             f'{label} lists at most {limit} names')
        return list(value)
    return check


def _depths(value, label):
    value = value if isinstance(value, list) else [value]
    return [B.num(0.001, 1e6)(v, label) for v in value]


COMPOSITOR_PARAMS = {
    'bloom': (0.0, B.num(0, 8)), 'bloom_threshold': (0.8, B.num(0, 1000)), 'bloom_size': (0.5, B.num(0, 1)),
    'haze': (0.0, B.num(0, 1)), 'haze_color': (C.hex_to_linear('#8c99a6')[:3], B.colour),
    'haze_start_m': (5.0, B.num(0, 1e6)), 'haze_depth_m': (40.0, B.num(0.001, 1e6)),
    'wrap': (0.0, B.num(0, 2)), 'wrap_px': (12.0, B.num(1, 256)), 'wrap_objects': ([], _names(64)),
    'planes': ([], _names(8)), 'plane_depths_m': ([], _depths),
}


# ---- passes ----------------------------------------------------------------------
def engine_passes(engine) -> tuple:
    need(engine in ENGINE_OMITS, f'VFX passes are defined for {", ".join(ENGINE_OMITS)}, not {engine}')
    return tuple(p for p in PASSES if p not in ENGINE_OMITS[engine])


def exr_settings(profile=None) -> dict:
    profile = dict(profile or {})
    need(set(profile) <= {'color_depth', 'codec'}, 'An EXR profile has color_depth and codec')
    depth, codec = str(profile.get('color_depth', '16')), profile.get('codec', 'ZIP')
    need(depth in EXR_DEPTHS, 'color_depth is 16 or 32')
    need(codec in EXR_CODECS, 'codec is ZIP or DWAA')
    return {'color_depth': depth, 'codec': codec}


def enable_aov_passes(scene, view_layer=None, exr_profile=None) -> dict:
    """Turn on every pass the engine has and report the layers a master will hold."""
    engine = scene.render.engine
    wanted = engine_passes(engine)
    layer = view_layer or scene.view_layers[0]
    profile = exr_settings(exr_profile)
    layer.use_pass_cryptomatte_object = layer.use_pass_cryptomatte_material = True
    layer.pass_cryptomatte_depth = CRYPTO_LEVELS
    layer.use_pass_mist = layer.use_pass_emit = layer.use_pass_vector = layer.use_pass_z = True
    if engine == 'CYCLES':
        layer.cycles.use_pass_volume_direct = layer.cycles.use_pass_volume_indirect = True
    else:
        layer.eevee.use_pass_volume_direct = True
    return {'engine': engine, 'view_layer': layer.name, 'passes': list(wanted), 'profile': profile}


# ---- node helpers ----------------------------------------------------------------
def _socket(sockets, identifier):
    return next(s for s in sockets if s.identifier == identifier)


def _mix(tree, a, b, factor=1.0, blend='MIX'):
    node = tree.nodes.new('ShaderNodeMix')
    node.data_type, node.blend_type, node.clamp_factor = 'RGBA', blend, False
    for identifier, value in (('Factor_Float', factor), ('A_Color', a), ('B_Color', b)):
        socket = _socket(node.inputs, identifier)
        if hasattr(value, 'is_linked'):
            tree.links.new(value, socket)
        else:
            socket.default_value = value
    return _socket(node.outputs, 'Result_Color'), node


def _key(socket, pairs):
    for frame, value in pairs:
        socket.default_value = value
        socket.keyframe_insert('default_value', frame=frame)


def _keyed_value(tree, levels, gain, first, stop, label):
    """A scalar that is ``gain * envelope level`` inside the node window and zero outside it."""
    node = tree.nodes.new('ShaderNodeValue')
    node.name = node.label = label
    _key(node.outputs[0], [(first - 1, 0.0), *((frame, gain * level) for frame, level in levels), (stop, 0.0)])
    return node.outputs[0]


def _channels(tree, image):
    return B.shader(tree, 'CompositorNodeSeparateColor', {'Image': image}).outputs


def _with_alpha(tree, image, alpha_from):
    """``image`` carrying the alpha of ``alpha_from``; effects never change coverage."""
    colour = _channels(tree, image)
    return B.shader(tree, 'CompositorNodeCombineColor',
                    {'Red': colour['Red'], 'Green': colour['Green'], 'Blue': colour['Blue'],
                     'Alpha': _channels(tree, alpha_from)['Alpha']}).outputs[0]


def _blur(tree, image, pixels):
    node = B.shader(tree, 'CompositorNodeBlur', {'Image': image, 'Size': (pixels, pixels)})
    node.inputs['Type'].default_value = 'Gaussian'
    return node.outputs[0]


def _stage(tree, upstream, name, node, build):
    """Run ``build``, put its result behind a bypass switch and tag everything it made."""
    before = {n.name for n in tree.nodes}
    processed = build()
    switch = B.shader(tree, 'CompositorNodeSwitch', {'Off': upstream, 'On': processed})
    switch.inputs['Switch'].default_value = True
    switch.label = f'{name} bypass'
    switch['vfx_switch'] = True
    for made in tree.nodes:
        if made.name not in before:
            B.tag(made, node)
            made['vfx_stage'] = name
    return switch.outputs[0]


# ---- stages ----------------------------------------------------------------------
def _haze(tree, image, layers, p, levels, window):
    def build():
        strength = _keyed_value(tree, levels, p['haze'], *window, 'vfx_haze')
        factor = B.shader(tree, 'ShaderNodeMapRange', {'Value': layers['Mist'], 'To Max': strength},
                          clamp=True).outputs['Result']
        mixed, _ = _mix(tree, image, (*p['haze_color'], 1.0), factor)
        return _with_alpha(tree, mixed, image)
    return build


def _refraction(tree, image, layers, dispersion):
    def build():
        offset = _channels(tree, layers[B.DISPLACE_AOV])
        half = MAX_DISPERSION_PX / 2
        extra = [B.maths(tree, 'MAXIMUM', B.maths(tree, 'MINIMUM', B.maths(tree, 'MULTIPLY', offset[c], dispersion),
                                                  half), -half) for c in ('Red', 'Green')]

        def shifted(sign):
            x, y = (offset['Red'], offset['Green']) if not sign else (
                B.maths(tree, 'ADD' if sign > 0 else 'SUBTRACT', offset['Red'], extra[0]),
                B.maths(tree, 'ADD' if sign > 0 else 'SUBTRACT', offset['Green'], extra[1]))
            vector = B.shader(tree, 'ShaderNodeCombineXYZ', {'X': x, 'Y': y}).outputs[0]
            node = B.shader(tree, 'CompositorNodeDisplace', {'Image': image, 'Displacement': vector})
            node.inputs['Interpolation'].default_value = 'Bilinear'
            node.inputs['Extension X'].default_value = node.inputs['Extension Y'].default_value = 'Extend'
            return _channels(tree, node.outputs[0])

        green = shifted(0)
        red, blue = (shifted(1), shifted(-1)) if dispersion > 0 else (green, green)
        merged = B.shader(tree, 'CompositorNodeCombineColor',
                          {'Red': red['Red'], 'Green': green['Green'], 'Blue': blue['Blue'],
                           'Alpha': _channels(tree, image)['Alpha']})
        return merged.outputs[0]
    return build


def _planes(bpy, tree, image, layers, node, p):
    """Depth-merge flat images at fixed camera distances with the rendered picture."""
    def build():
        current, depth = image, layers['Depth']
        for name, distance in zip(p['planes'], p['plane_depths_m']):
            source = bpy.data.images.get(name)
            need(source is not None, f'{node["id"]}: no image named {name}')
            flat = B.shader(tree, 'CompositorNodeImage', image=source).outputs['Image']
            scaled = B.shader(tree, 'CompositorNodeScale', {'Image': flat})
            scaled.inputs['Type'].default_value = 'Render Size'
            merged = B.shader(tree, 'CompositorNodeZcombine',
                              {'A': current, 'Depth A': depth, 'B': scaled.outputs[0], 'Depth B': distance})
            merged.inputs['Use Alpha'].default_value = True
            merged.inputs['Anti-Alias'].default_value = True
            current, depth = merged.outputs['Result'], merged.outputs['Depth']
        return current
    return build


def _wrap(tree, image, layers, scene, view_layer, names, p, levels, window):
    """Let blurred background light spill over the inside edge of the named objects."""
    def build():
        matte = tree.nodes.new('CompositorNodeCryptomatteV2')
        matte.source, matte.scene = 'RENDER', scene
        matte.layer_name = f'{view_layer.name}.CryptoObject'
        matte.matte_id = ','.join(names)
        tree.links.new(image, matte.inputs['Image'])
        inside = matte.outputs['Matte']
        outside = B.maths(tree, 'SUBTRACT', 1.0, inside)
        spread = _blur(tree, outside, p['wrap_px'])
        behind, _ = _mix(tree, image, outside, 1.0, 'MULTIPLY')
        # Normalise by the blurred coverage so the foreground does not darken the light it receives.
        light, _ = _mix(tree, _blur(tree, behind, p['wrap_px']),
                        B.maths(tree, 'MAXIMUM', spread, 1e-4), 1.0, 'DIVIDE')
        edge = B.maths(tree, 'MINIMUM', B.maths(tree, 'MULTIPLY', B.maths(tree, 'MULTIPLY', inside, spread), 2.0), 1.0)
        amount = B.maths(tree, 'MULTIPLY', edge, _keyed_value(tree, levels, p['wrap'], *window, 'vfx_wrap'))
        added, _ = _mix(tree, image, light, amount, 'ADD')
        return _with_alpha(tree, added, image)
    return build


def _bloom(tree, image, layers, passes, p, levels, window):
    """Glare from emitted and volume light only, so bright diffuse surfaces stay crisp."""
    def build():
        source = layers['Emission']
        for name in ('Volume Direct', 'Volume Indirect'):
            if name in passes:
                source, _ = _mix(tree, source, layers[name], 1.0, 'ADD')
        glare = B.shader(tree, 'CompositorNodeGlare', {'Image': source})
        glare.inputs['Type'].default_value = 'Bloom'
        glare.inputs['Highlights Threshold'].default_value = p['bloom_threshold']
        glare.inputs['Size'].default_value = p['bloom_size']
        strength = _keyed_value(tree, levels, p['bloom'], *window, 'vfx_bloom')
        added, _ = _mix(tree, image, glare.outputs['Glare'], strength, 'ADD')
        return _with_alpha(tree, added, image)
    return build


# ---- the graph -------------------------------------------------------------------
def _plan(graph) -> tuple:
    """``(compositor nodes with their parameters, shimmer nodes, dispersion)``."""
    composite, shimmer, dispersion = [], [], 0.0
    for node in graph['nodes']:
        if node['type'] == 'compositor':
            p = B.read_params(node, COMPOSITOR_PARAMS)
            need(len(p['planes']) == len(p['plane_depths_m']), f'{node["id"]}: give one plane_depths_m per plane')
            if p['wrap'] > 0:
                p['wrap_objects'] = p['wrap_objects'] or list(graph['anchors'].get('targets', []))
                need(p['wrap_objects'], f'{node["id"]}: light wrap needs wrap_objects or anchors.targets')
            composite.append((node, p))
        elif node['type'] == 'optical' and node['params'].get('mode') == 'shimmer':
            shimmer.append(node)
            dispersion = max(dispersion, B.read_params(node, B.OPTICAL_PARAMS)['dispersion'])
    return composite, shimmer, dispersion


def _exr_writer(tree, sources, settings, shot_id, exr_root):
    need(isinstance(shot_id, str) and _SHOT_ID.match(shot_id), 'shot_id is letters, digits, _ and -')
    writer = tree.nodes.new('CompositorNodeOutputFile')
    writer.name = 'vfx_exr'
    writer.directory = f'//{EXR_DIRECTORY}/' if exr_root is None else str(Path(exr_root) / EXR_DIRECTORY)
    writer.file_name = f'{shot_id}_####'
    writer.format.media_type = 'MULTI_LAYER_IMAGE'
    writer.format.file_format = 'OPEN_EXR_MULTILAYER'
    writer.format.color_depth = settings['color_depth']
    writer.format.exr_codec = settings['codec']
    kinds = {'RGBA': 'RGBA', 'VALUE': 'FLOAT', 'VECTOR': 'VECTOR'}
    for label, socket in sources:
        writer.file_output_items.new(kinds[socket.type], label)
        tree.links.new(socket, writer.inputs[label])
    return {'directory': writer.directory, 'file_name': writer.file_name, 'layers': [n for n, _ in sources]}


def install_vfx_compositor(bpy, scene, graph, look_profile=None, *, shot_id=None, exr_root=None,
                           exr_profile=None, envelope=None, frame_offset: int = 0, replace: bool = False) -> dict:
    """Build the composite for ``graph`` on ``scene`` and, with ``shot_id``, write multilayer masters.

    ``look_profile`` is a look_engine shot look: ``view_transform`` (AgX by
    default), ``look``, ``exposure_ev`` and an optional ``cdl`` applied after the
    effects. Masters hold the raw passes and the ungraded ``Composite``. An
    existing compositor is only replaced when ``replace`` is true.
    """
    need(bpy.app.version >= (5, 0, 0), 'The VFX compositor needs Blender 5.0 or later')
    profile = dict(look_profile or {})
    unknown = sorted(set(profile) - {'view_transform', 'look', 'exposure_ev', 'cdl', 'motivation', 'shot_id',
                                     'white_balance_k'})
    need(not unknown, 'Unknown look_profile keys: ' + ', '.join(unknown))
    # Refused rather than ignored: white balance belongs to the lights and the grade, not to this graph.
    need(profile.get('white_balance_k', 6500.0) == 6500.0, 'Apply white balance in look_engine before compositing')
    composite, shimmer, dispersion = _plan(graph)

    previous = scene.compositing_node_group
    ours = previous is not None and bool(previous.get('vfx_compositor'))
    need(previous is None or ours or replace,
         'The scene already has a compositor; pass replace=True to take its place')

    view_layer = scene.view_layers[0]
    aov = enable_aov_passes(scene, view_layer, exr_profile)
    if shimmer:
        B.ensure_aov(view_layer, B.DISPLACE_AOV)
    hazed = [p for _, p in composite if p['haze'] > 0]
    if hazed:
        need(len(hazed) == 1, 'Only one compositor layer may set the haze distances')
        if scene.world is None:
            # A black world changes no lighting; it only carries the mist distances.
            scene.world = bpy.data.worlds.new('vfx_mist_world')
            background = scene.world.node_tree and scene.world.node_tree.nodes.get('Background')
            if background:
                background.inputs['Color'].default_value = (0.0, 0.0, 0.0, 1.0)
            scene.world.color = (0.0, 0.0, 0.0)
        mist = scene.world.mist_settings
        mist.start, mist.depth, mist.falloff = hazed[0]['haze_start_m'], hazed[0]['haze_depth_m'], 'LINEAR'

    if ours:                       # rebuild over whatever the earlier install had replaced
        remove_vfx_compositor(bpy, scene)
        previous = scene.compositing_node_group
    saved = (previous.name if previous else '', bool(scene.render.use_compositing))
    tree = bpy.data.node_groups.new(GROUP_NAME, 'CompositorNodeTree')
    try:
        tree['vfx_compositor'] = True
        tree[_SAVED], tree[_SAVED_USE] = saved
        if previous:
            previous.use_fake_user = True
        tree.interface.new_socket(name='Image', in_out='OUTPUT', socket_type='NodeSocketColor')
        source = tree.nodes.new('CompositorNodeRLayers')
        source.scene, source.layer = scene, view_layer.name
        layers = {s.name: s for s in source.outputs if s.enabled}
        passes = [n for n in layers if n in PASSES or n.startswith('Crypto')]
        missing = [n for n in aov['passes'] if not any(o.startswith(n) for o in passes)]
        need(not missing, 'The render layer lacks passes: ' + ', '.join(missing))

        current, stages = layers['Image'], []

        def add(name, node, build):
            nonlocal current
            current = _stage(tree, current, name, node, build)
            stages.append({'stage': name, 'layer': int(node['layer']), 'node_id': node['id']})

        def timing(node):
            return B.frame_levels(node, envelope, frame_offset), B.window(node, frame_offset)

        for node, p in composite:
            if p['haze'] > 0:
                add('haze', node, _haze(tree, current, layers, p, *timing(node)))
        if shimmer:
            add('refraction', shimmer[0], _refraction(tree, current, layers, dispersion))
        for node, p in composite:
            if p['planes']:
                add('planes', node, _planes(bpy, tree, current, layers, node, p))
        for node, p in composite:
            if p['wrap'] > 0:
                absent = [n for n in p['wrap_objects'] if bpy.data.objects.get(n) is None]
                need(not absent, f'{node["id"]}: no object named {", ".join(absent)}')
                levels, window = timing(node)
                add('wrap', node, _wrap(tree, current, layers, scene, view_layer, p['wrap_objects'], p, levels, window))
        for node, p in composite:
            if p['bloom'] > 0:
                add('bloom', node, _bloom(tree, current, layers, aov['passes'], p, *timing(node)))

        exr = None
        if shot_id is not None:
            sources = [(n, s) for n, s in layers.items() if n != 'Noisy Image']
            sources.append(('Composite', current))
            exr = _exr_writer(tree, sources, aov['profile'], shot_id, exr_root)
        if profile.get('cdl') is not None:
            current = C.append_cdl(tree, current, profile['cdl'])
        output = tree.nodes.new('NodeGroupOutput')
        tree.links.new(current, output.inputs[0])
        view = C.apply_color_management(scene, view_transform=profile.get('view_transform', 'AgX'),
                                        look=profile.get('look', C.DEFAULT_LOOK),
                                        exposure=profile.get('exposure_ev', 0.0))
        scene.compositing_node_group = tree
        scene.render.use_compositing = True
    except Exception:
        bpy.data.node_groups.remove(tree)
        raise
    return {'group': tree.name, 'graph_sha256': graph['graph_sha256'], 'stages': stages, 'aov': aov, 'exr': exr,
            'view': view, 'replaced': saved[0] or None}


def set_bypass(bpy, scene, layer=None, bypass: bool = True) -> int:
    """Switch the stages of one layer slot (or all of them) off or back on; returns how many."""
    tree = scene.compositing_node_group
    need(tree is not None and tree.get('vfx_compositor'), 'The VFX compositor is not installed')
    switches = [n for n in tree.nodes if n.get('vfx_switch') and (layer is None or n['vfx_layer_id'] == layer)]
    for node in switches:
        node.inputs['Switch'].default_value = not bypass
    return len(switches)


def remove_vfx_compositor(bpy, scene) -> bool:
    """Delete the graph and put back the compositor that was there before it."""
    tree = scene.compositing_node_group
    if tree is None or not tree.get('vfx_compositor'):
        return False
    name, used = tree[_SAVED], tree[_SAVED_USE]
    scene.compositing_node_group = bpy.data.node_groups.get(name) if name else None
    scene.render.use_compositing = bool(used)
    bpy.data.node_groups.remove(tree)
    return True
