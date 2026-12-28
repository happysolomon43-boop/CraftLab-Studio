"""One owner for light: rigs, animated light tracks, world light, render profiles and relight proof.

Azimuth is measured from -Y (the front of a model) towards +X, elevation from the
ground plane, both in degrees. All colour comes from :mod:`look_engine.color`.
"""
from __future__ import annotations

import math
from pathlib import Path

from studio_core.types import need

from . import color as C

RIG_SCHEMA = 'light-rig/v1'
WORLD_SCHEMA = 'world-light/v1'
LIGHT_KINDS = ('SUN', 'AREA', 'SPOT', 'POINT')
WORLD_KINDS = ('hdri', 'single_scattering', 'multiple_scattering', 'gradient_sky', 'solid')

# name, azimuth offset from the key, elevation, power relative to the key, size relative to the subject radius
TURNTABLE = (('key', 0.0, 40.0, 1.0, 1.1), ('fill', 105.0, 15.0, 1.0 / 3.0, 1.6), ('rim', 190.0, 50.0, 0.7, 0.8))
TURNTABLE_DISTANCE = 4.0

# Camera-relative setups: (front, right, up) offsets from the target, colour, size; then per-preset powers.
_SETUP = (('key', (7, -5, 6), '#fff0df', 6.0), ('fill', (5, 6, 3), '#dce9ff', 7.0),
          ('rim', (-6, 2, 6), '#fff4d9', 4.0))
CAMERA_PRESETS = {'portrait': (950, 320, 650), 'soft': (650, 440, 350), 'dramatic': (850, 100, 850),
                  'rim': (0, 0, 700)}


def direction(azimuth_deg, elevation_deg):
    """Unit vector from the subject towards a light or camera at these angles."""
    a, e = math.radians(azimuth_deg), math.radians(elevation_deg)
    return (math.cos(e) * math.sin(a), -math.cos(e) * math.cos(a), math.sin(e))


def azimuth_of(vector):
    return math.degrees(math.atan2(vector[0], -vector[1]))


def aim(light_object, target):
    """Point a light's -Z axis at ``target``."""
    from mathutils import Vector

    toward = Vector(target) - light_object.location
    need(toward.length > 1e-5, f'{light_object.name}: the light sits on its own target')
    light_object.rotation_euler = toward.to_track_quat('-Z', 'Y').to_euler()


def new_light(scene, name, kind, position, *, power, colour=(1.0, 1.0, 1.0), target=None, size=0.1, spot_deg=None,
              blend=None, ies_path=None, gobo_path=None, collection=None):
    """Create, aim and link one light. ``colour`` is linear RGB."""
    import bpy

    need(kind in LIGHT_KINDS, 'Light kind is one of ' + ', '.join(LIGHT_KINDS))
    need(kind == 'POINT' or target is not None, f'{name}: a {kind} light needs a target')
    for path in (ies_path, gobo_path):
        if path is not None and not Path(path).is_file():
            raise FileNotFoundError(f'Light {name}: missing {path}')
    need(gobo_path is None or kind == 'SPOT', f'{name}: gobo maps project through SPOT lights')
    data = bpy.data.lights.new(name, kind)
    data.energy = float(power)
    data.color = tuple(colour)
    if kind == 'AREA':
        data.shape, data.size = 'DISK', float(size)
    elif kind == 'SUN':
        data.angle = min(math.pi, float(size))
    else:
        data.shadow_soft_size = float(size)
    if kind == 'SPOT':
        data.spot_size = math.radians(spot_deg if spot_deg is not None else 45.0)
        data.spot_blend = 0.15 if blend is None else float(blend)
    light = bpy.data.objects.new(name, data)
    (collection or scene.collection).objects.link(light)
    light.location = tuple(position)
    if kind != 'POINT':
        aim(light, target)
    if ies_path is not None or gobo_path is not None:
        _light_nodes(data, ies_path, gobo_path)
    return light


def _light_nodes(data, ies_path, gobo_path):
    import bpy

    data.use_nodes = True
    tree = data.node_tree
    emission = next((n for n in tree.nodes if n.type == 'EMISSION'), None)
    if emission is None:
        emission = tree.nodes.new('ShaderNodeEmission')
        output = tree.nodes.new('ShaderNodeOutputLight')
        tree.links.new(emission.outputs['Emission'], output.inputs['Surface'])
    if ies_path is not None:
        profile = tree.nodes.new('ShaderNodeTexIES')
        profile.mode, profile.ies = 'INTERNAL', bpy.data.texts.load(str(ies_path))
        tree.links.new(profile.outputs['Fac'], emission.inputs['Strength'])
    if gobo_path is not None:
        coordinates = tree.nodes.new('ShaderNodeTexCoord')
        image = tree.nodes.new('ShaderNodeTexImage')
        image.image, image.extension = bpy.data.images.load(str(gobo_path), check_existing=True), 'CLIP'
        place = tree.nodes.new('ShaderNodeMapping')
        place.inputs['Location'].default_value = (0.5, 0.5, 0.0)
        tree.links.new(coordinates.outputs['Normal'], place.inputs['Vector'])
        tree.links.new(place.outputs['Vector'], image.inputs['Vector'])
        tree.links.new(image.outputs['Color'], emission.inputs['Color'])


# ---- the one turntable rig ----------------------------------------------------------
def apply_turntable_rig(scene, center, radius, *, azimuth_deg=-45.0, key_power=250.0, collection=None,
                        prefix='_turntable'):
    """Three-point key, fill and rim for reviewing an asset of this radius. Returns the three lights.

    Power scales with the radius squared because the lights stand four radii away,
    so a ring and a wardrobe receive the same irradiance.
    """
    need(radius > 0, 'Turntable radius must be positive')
    made = []
    for name, offset, elevation, power, size in TURNTABLE:
        toward = direction(azimuth_deg + offset, elevation)
        position = tuple(c + d * radius * TURNTABLE_DISTANCE for c, d in zip(center, toward))
        made.append(new_light(scene, f'{prefix}_{name}', 'AREA', position, target=tuple(center),
                              power=key_power * power * radius * radius, size=size * radius, collection=collection))
    return made


# ---- shot rigs ------------------------------------------------------------------------
def camera_relative_rig(camera_position, target, preset='portrait', *, strength=1.0, softness=1.0):
    """A ``light-rig/v1`` whose key, fill and rim follow the camera, so faces read from any angle."""
    need(preset in CAMERA_PRESETS, 'Rig preset is one of ' + ', '.join(CAMERA_PRESETS))
    front = [camera_position[0] - target[0], camera_position[1] - target[1], 0.0]
    length = math.hypot(front[0], front[1])
    front = [front[0] / length, front[1] / length, 0.0] if length >= 0.001 else [0.0, -1.0, 0.0]
    right = [-front[1], front[0], 0.0]
    lights = []
    for (name, (f, r, u), colour, size), power in zip(_SETUP, CAMERA_PRESETS[preset]):
        if power:
            position = [target[i] + front[i] * f + right[i] * r + (u if i == 2 else 0.0) for i in range(3)]
            lights.append({'id': name, 'kind': 'AREA', 'position_m': position, 'target_m': list(target),
                           'power': power * strength, 'color': colour, 'size_m': size * softness})
    return {'schema': RIG_SCHEMA, 'lights': lights}


def sample_light_track(light, count):
    """Per-frame ``position, power, color (linear), size[, target]`` with smoothstep between keys.

    ``light`` uses the shot-profile keys ``type, position, target, power, color, size, keys``.
    """
    initial = {'position': light['position'], 'power': light['power'],
               'color': C.hex_to_linear(light.get('color', '#ffffff'))[:3], 'size': light.get('size', 1.0)}
    if light['type'] != 'point':
        initial['target'] = light['target']
    keys = light.get('keys', [])
    need(not keys or keys[-1]['frame'] < count, 'Light key lies outside the baked shot')
    tracks = {name: [(0, value)] for name, value in initial.items()}
    for key in keys:
        for name, value in key.items():
            if name != 'frame':
                tracks[name].append((key['frame'], C.hex_to_linear(value)[:3] if name == 'color' else value))
    cursors = {name: 0 for name in tracks}
    result = []
    for frame in range(count if keys else 1):
        row = {}
        for name, track in tracks.items():
            j = cursors[name]
            while j + 1 < len(track) and frame >= track[j + 1][0]:
                j += 1
            cursors[name] = j
            at, value = track[j]
            if j == len(track) - 1:
                row[name] = value
                continue
            then, target = track[j + 1]
            u = (frame - at) / (then - at)
            u = u * u * (3 - 2 * u)
            row[name] = tuple(a + (b - a) * u for a, b in zip(value, target)) if isinstance(value, (list, tuple)) \
                else value + (target - value) * u
        need('target' not in row or sum((a - b) ** 2 for a, b in zip(row['target'], row['position'])) >= 1e-10,
             f'Light position and target coincide at frame {frame}')
        result.append(row)
    return result


def validate_light_rig(rig):
    need(isinstance(rig, dict) and rig.get('schema') == RIG_SCHEMA, f'Expected schema {RIG_SCHEMA}')
    need(set(rig) <= {'schema', 'lights'} and isinstance(rig.get('lights'), list) and len(rig['lights']) <= 64,
         'A light rig holds at most 64 lights')
    allowed = {'id', 'kind', 'position_m', 'target_m', 'power', 'color', 'kelvin', 'size_m', 'spot_deg', 'blend',
               'ies_path', 'gobo_path', 'keys'}
    seen = set()
    for row in rig['lights']:
        need(isinstance(row, dict) and set(row) <= allowed, 'Unknown light field: ' +
             ', '.join(sorted(set(row) - allowed)))
        need(isinstance(row.get('id'), str) and row['id'] and row['id'] not in seen, 'Light ids must be unique')
        seen.add(row['id'])
        need(row.get('kind') in LIGHT_KINDS, f"{row['id']}: kind is one of " + ', '.join(LIGHT_KINDS))
        need(not ('color' in row and 'kelvin' in row), f"{row['id']}: give color or kelvin, not both")
        need(isinstance(row.get('power'), (int, float)) and row['power'] >= 0, f"{row['id']}: power")
        previous = 0
        for key in row.get('keys', []):
            need(isinstance(key.get('frame'), int) and key['frame'] > previous, f"{row['id']}: keys must ascend")
            need(set(key) <= {'frame', 'position_m', 'target_m', 'power', 'color', 'kelvin', 'size_m'},
                 f"{row['id']}: unknown key field")
            previous = key['frame']
    return rig


def _hex_or_linear(row):
    if 'kelvin' in row:
        return C.light_colour(row['kelvin'])
    return C.light_colour(row.get('color', '#ffffff'))


def build_light_rig(scene, rig, *, frames=None, base_dir=None, collection=None, prefix=''):
    """Build a ``light-rig/v1``. ``frames`` is needed when any light has keys; returns the light objects."""
    validate_light_rig(rig)
    made = []
    for row in rig['lights']:
        resolve = lambda key: None if row.get(key) is None else str(Path(base_dir or '.') / row[key])
        light = new_light(scene, prefix + row['id'], row['kind'], row['position_m'], target=row.get('target_m'),
                          power=row['power'], colour=_hex_or_linear(row), size=row.get('size_m', 0.1),
                          spot_deg=row.get('spot_deg'), blend=row.get('blend'), ies_path=resolve('ies_path'),
                          gobo_path=resolve('gobo_path'), collection=collection)
        if row.get('keys'):
            need(frames, f"{row['id']}: a keyed light needs the shot's frame count")
            animate_light(light, _rig_track(row, frames))
        made.append(light)
    return made


def _rig_track(row, frames):
    """Sample a rig light's keys with the shot-profile sampler, in linear colour."""
    state = {'position': list(row['position_m']), 'power': row['power'], 'color': list(_hex_or_linear(row)),
             'size': row.get('size_m', 0.1)}
    if row['kind'] != 'POINT':
        state['target'] = list(row['target_m'])
    tracks = {name: [(0, value)] for name, value in state.items()}
    names = {'position_m': 'position', 'target_m': 'target', 'size_m': 'size', 'power': 'power'}
    for key in row['keys']:
        need(key['frame'] < frames, 'Light key lies outside the baked shot')
        for name, value in key.items():
            if name in names:
                tracks[names[name]].append((key['frame'], value))
        if 'color' in key or 'kelvin' in key:
            tracks['color'].append((key['frame'], list(_hex_or_linear(key))))
    out = []
    for frame in range(frames):
        sample = {}
        for name, track in tracks.items():
            j = max(i for i, (at, _) in enumerate(track) if at <= frame)
            at, value = track[j]
            if j + 1 < len(track):
                then, target = track[j + 1]
                u = (frame - at) / (then - at)
                u = u * u * (3 - 2 * u)
                value = [a + (b - a) * u for a, b in zip(value, target)] if isinstance(value, (list, tuple)) \
                    else value + (target - value) * u
            sample[name] = value
        out.append(sample)
    return out


def animate_light(light, states, *, first_frame=1):
    """Key one sample per frame, then make object and data curves linear.

    Both matter: motion blur samples between frames, and Bezier handles on either
    side would overshoot a hard cue.
    """
    from mathutils import Vector

    data = light.data
    light.rotation_mode = 'QUATERNION'
    previous = None
    for index, state in enumerate(states):
        frame = first_frame + index
        light.location = state['position']
        light.keyframe_insert('location', frame=frame)
        data.energy, data.color = state['power'], state['color']
        data.keyframe_insert('energy', frame=frame)
        data.keyframe_insert('color', frame=frame)
        channel = 'size' if data.type == 'AREA' else 'angle' if data.type == 'SUN' else 'shadow_soft_size'
        setattr(data, channel, state['size'])
        data.keyframe_insert(channel, frame=frame)
        if data.type != 'POINT':
            turn = (Vector(state['target']) - Vector(state['position'])).to_track_quat('-Z', 'Y')
            if previous is not None and turn.dot(previous) < 0:
                turn.negate()
            previous = turn.copy()
            light.rotation_quaternion = turn
            light.keyframe_insert('rotation_quaternion', frame=frame)
    set_linear_interpolation(light)
    set_linear_interpolation(data)


def animation_curves(owner):
    """Every F-curve of an ID's action, layered (Blender 5) or legacy."""
    data = owner.animation_data
    if data is None or data.action is None:
        return []
    action = data.action
    layers = getattr(action, 'layers', None)
    if layers:
        slot = getattr(data, 'action_slot', None)
        curves = []
        for layer in layers:
            for strip in layer.strips:
                for bag in strip.channelbags:
                    if slot is None or bag.slot_handle == slot.handle:
                        curves += list(bag.fcurves)
        return curves
    return list(getattr(action, 'fcurves', []))


def set_linear_interpolation(owner):
    for curve in animation_curves(owner):
        for point in curve.keyframe_points:
            point.interpolation = 'LINEAR'


# ---- world light -------------------------------------------------------------------------
def validate_world_light(spec):
    need(isinstance(spec, dict) and spec.get('schema') == WORLD_SCHEMA, f'Expected schema {WORLD_SCHEMA}')
    need(set(spec) <= {'schema', 'kind', 'strength', 'rotation_deg', 'path', 'color', 'horizon', 'zenith',
                       'sun_elevation_deg', 'sun_rotation_deg', 'visible_to_camera'}, 'Unknown world-light field')
    need(spec.get('kind') in WORLD_KINDS, 'World light kind is one of ' + ', '.join(WORLD_KINDS))
    strength = spec.get('strength', 1.0)
    need(isinstance(strength, (int, float)) and 0 <= strength <= 100, 'World strength: 0..100')
    required = {'hdri': ('path',), 'gradient_sky': ('horizon', 'zenith'), 'solid': ('color',)}
    for key in required.get(spec['kind'], ()):
        need(key in spec, f"A {spec['kind']} world needs {key}")
    return spec


def apply_world_light(scene, spec, *, base_dir=None):
    """Light the scene from its world. A missing HDRI is an error, never a silent black sky.

    ``visible_to_camera: False`` keeps the current world as the backdrop and uses
    the new one only to light the scene.
    """
    import bpy

    validate_world_light(spec)
    path = None
    if spec['kind'] == 'hdri':
        path = Path(spec['path'])
        path = path if path.is_absolute() else Path(base_dir or '.') / path
        if not path.is_file():
            raise FileNotFoundError(f'HDRI not found: {path}')
    world = scene.world
    if world is None:
        world = scene.world = bpy.data.worlds.new('studio_world')
    world.use_nodes = True
    tree = world.node_tree
    nodes, link = tree.nodes, tree.links.new
    output = next((n for n in nodes if n.type == 'OUTPUT_WORLD'), None) or nodes.new('ShaderNodeOutputWorld')
    backdrop = None
    if not spec.get('visible_to_camera', True) and output.inputs['Surface'].links:
        backdrop = output.inputs['Surface'].links[0].from_socket
    background = nodes.new('ShaderNodeBackground')
    background.inputs['Strength'].default_value = float(spec.get('strength', 1.0))
    colour = _world_colour(tree, spec, path)
    if isinstance(colour, tuple):
        background.inputs['Color'].default_value = colour
    else:
        link(colour, background.inputs['Color'])
    surface = background.outputs[0]
    if backdrop is not None:
        rays = nodes.new('ShaderNodeLightPath')
        mix = nodes.new('ShaderNodeMixShader')
        link(rays.outputs['Is Camera Ray'], mix.inputs[0])
        link(surface, mix.inputs[1])
        link(backdrop, mix.inputs[2])
        surface = mix.outputs[0]
    link(surface, output.inputs['Surface'])
    return world


def _world_colour(tree, spec, path):
    import bpy

    nodes, link = tree.nodes, tree.links.new
    kind = spec['kind']
    if kind == 'solid':
        return (*C.light_colour(spec['color']), 1.0)
    if kind in ('single_scattering', 'multiple_scattering'):
        sky = nodes.new('ShaderNodeTexSky')
        sky.sky_type = kind.upper()
        sky.sun_elevation = math.radians(spec.get('sun_elevation_deg', 30.0))
        sky.sun_rotation = math.radians(spec.get('sun_rotation_deg', 0.0))
        return sky.outputs['Color']
    # Generated coordinates of a world are the view direction; Normal is not.
    coordinates = nodes.new('ShaderNodeTexCoord')
    mapping = nodes.new('ShaderNodeMapping')
    mapping.inputs['Rotation'].default_value[2] = math.radians(spec.get('rotation_deg', 0.0))
    link(coordinates.outputs['Generated'], mapping.inputs['Vector'])
    if kind == 'hdri':
        texture = nodes.new('ShaderNodeTexEnvironment')
        texture.image = bpy.data.images.load(str(path), check_existing=True)
        link(mapping.outputs['Vector'], texture.inputs['Vector'])
        return texture.outputs['Color']
    split = nodes.new('ShaderNodeSeparateXYZ')
    link(mapping.outputs['Vector'], split.inputs[0])
    ramp = nodes.new('ShaderNodeValToRGB')
    link(split.outputs['Z'], ramp.inputs[0])
    low, high = ramp.color_ramp.elements[0], ramp.color_ramp.elements[1]
    low.position, high.position = 0.0, 0.8
    low.color, high.color = (*C.light_colour(spec['horizon']), 1.0), (*C.light_colour(spec['zenith']), 1.0)
    return ramp.outputs['Color']


# ---- render profile --------------------------------------------------------------------------
PROFILE_KEYS = ('use_raytracing', 'use_shadows', 'use_fast_gi', 'use_volumetric_shadows', 'use_motion_blur',
                'motion_blur_shutter', 'use_dof')


def render_profile_from_style(style):
    """The renderer switches a ``StyleProfile`` implies. Fresh Blender scenes leave most of them off."""
    family = style.get('render_family') or {'npr': 'npr'}.get(style.get('medium'), 'pbr')
    lit = family in ('pbr', 'stylized_pbr')
    camera = style.get('camera_rules') or {}
    on_twos = (style.get('framerate_cadence') or 'on-1s') != 'on-1s'
    return {'use_raytracing': lit, 'use_shadows': True, 'use_fast_gi': lit, 'use_volumetric_shadows': lit,
            'use_dof': bool(camera.get('physical_dof', lit)),
            'use_motion_blur': lit and not on_twos, 'motion_blur_shutter': float(camera.get('shutter', 0.5))}


def apply_render_profile(scene, profile):
    """Apply renderer switches that exist on this engine. Returns what was set."""
    need(set(profile) <= set(PROFILE_KEYS), 'Unknown render profile key: ' + ', '.join(set(profile) - set(PROFILE_KEYS)))
    applied = {}

    def put(owner, name, value):
        if owner is not None and hasattr(owner, name):
            setattr(owner, name, value)
            applied[name] = value

    for key in ('use_motion_blur', 'motion_blur_shutter'):
        if key in profile:
            put(getattr(scene, 'render', None), key, profile[key])
    for key in ('use_raytracing', 'use_shadows', 'use_fast_gi', 'use_volumetric_shadows'):
        if key in profile:
            put(getattr(scene, 'eevee', None), key, bool(profile[key]))
    if 'use_dof' in profile and getattr(scene, 'camera', None) is not None:
        put(scene.camera.data.dof, 'use_dof', bool(profile['use_dof']))
    return applied


# ---- relight proof -----------------------------------------------------------------------------
def _read_linear(path):
    import bpy
    import numpy as np

    image = bpy.data.images.load(str(path), check_existing=False)
    width, height = image.size
    pixels = np.empty(width * height * 4, np.float32)
    image.pixels.foreach_get(pixels)
    bpy.data.images.remove(image)
    return pixels.reshape(height, width, 4)[::-1]                # row 0 at the top


def relight_report(warm, cool):
    """Judge two linear RGBA renders keyed from camera-left (warm) and camera-right (cool)."""
    import numpy as np

    sides = {}
    for name, image in (('warm_left', warm), ('cool_right', cool)):
        mask = image[..., 3] > 0.5
        need(mask.any(), 'The hero is not in frame')
        columns = np.nonzero(mask.any(axis=0))[0]
        middle = (columns[0] + columns[-1] + 1) // 2
        left, right = mask.copy(), mask.copy()
        left[:, middle:], right[:, :middle] = False, False
        luma = image[..., :3] @ np.asarray(C.LUMA_709)
        mean = image[..., :3][mask].mean(axis=0)
        sides[name] = {'left': float(luma[left].mean()), 'right': float(luma[right].mean()),
                       'r_over_b': float(mean[0] / max(mean[2], 1e-6))}
    checks = {'warm_key_lights_the_left': sides['warm_left']['left'] > sides['warm_left']['right'],
              'cool_key_lights_the_right': sides['cool_right']['right'] > sides['cool_right']['left'],
              'warm_cool_chromaticity': sides['warm_left']['r_over_b'] - sides['cool_right']['r_over_b'] >= 0.15}
    return {'sides': {k: {m: round(v, 5) for m, v in row.items()} for k, row in sides.items()}, 'checks': checks,
            'passed': all(checks.values())}


def verify_relight_integrity(scene, hero, out_dir, *, samples=16, resolution=192):
    """Render the hero keyed 3400 K from camera-left then 6500 K from camera-right and compare.

    Proves the materials respond to light instead of carrying it baked in. The
    scene is restored afterwards.
    """
    import bpy
    from mathutils import Vector

    need(scene.camera is not None, 'Relight verification needs a scene camera')
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    bpy.context.view_layer.update()                    # matrix_world is stale until transforms are evaluated
    corners = [hero.matrix_world @ Vector(c) for c in hero.bound_box]
    centre = sum(corners, Vector()) / 8
    radius = max((c - centre).length for c in corners)
    toward = scene.camera.matrix_world.translation - centre
    camera_azimuth = azimuth_of(toward)

    render, settings = scene.render, scene.render.image_settings
    saved = {'world': scene.world, 'film': render.film_transparent, 'path': render.filepath,
             'format': settings.file_format, 'media': getattr(settings, 'media_type', None),
             'engine': render.engine, 'x': render.resolution_x, 'y': render.resolution_y,
             'percent': render.resolution_percentage, 'compositing': render.use_compositing,
             'samples': scene.cycles.samples}
    hidden = {ob: ob.hide_render for ob in scene.objects if ob.type in ('LIGHT', 'MESH') and ob != hero}
    made = []
    try:
        for ob in hidden:
            ob.hide_render = True
        scene.world = None
        render.film_transparent, render.use_compositing = True, False
        render.engine = 'CYCLES'
        scene.cycles.samples = samples
        render.resolution_x = render.resolution_y = resolution
        render.resolution_percentage = 100
        if saved['media'] is not None:
            settings.media_type = 'IMAGE'
        settings.file_format = 'OPEN_EXR'
        images = []
        # camera-left of the subject is a smaller azimuth, camera-right a larger one
        for name, offset, kelvin in (('warm', -70.0, 3400), ('cool', 70.0, 6500)):
            position = centre + Vector(direction(camera_azimuth + offset, 20.0)) * radius * 4
            light = new_light(scene, f'_relight_{name}', 'AREA', position, target=centre,
                              power=300 * radius * radius, size=radius, colour=C.kelvin_to_linear_rgb(kelvin))
            made.append(light)
            render.filepath = str(out_dir / f'relight_{name}.exr')
            bpy.ops.render.render(write_still=True)
            images.append(_read_linear(render.filepath))
            light.hide_render = True
        return relight_report(*images)
    finally:
        for light in made:
            data = light.data
            bpy.data.objects.remove(light)
            bpy.data.lights.remove(data)
        for ob, state in hidden.items():
            ob.hide_render = state
        scene.world = saved['world']
        render.film_transparent, render.filepath = saved['film'], saved['path']
        render.engine, render.use_compositing = saved['engine'], saved['compositing']
        render.resolution_x, render.resolution_y = saved['x'], saved['y']
        render.resolution_percentage = saved['percent']
        scene.cycles.samples = saved['samples']
        if saved['media'] is not None:
            settings.media_type = saved['media']
        settings.file_format = saved['format']
