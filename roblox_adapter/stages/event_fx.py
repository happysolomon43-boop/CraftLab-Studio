"""Legacy story events (dust, sparkle, impact) drawn by ``vfx_engine``'s burst builder.

The adapter's stories carry short accents as ``{kind, t, pos, ...}``. Each becomes one
or more keyframed Grease Pencil bursts, so any frame renders on its own. Lengths are
scene units. Other kinds (``sfx``, ``flash``) belong to audio and post.
"""
import math
import random

from vfx_engine.builders import build_npr_fx
from vfx_engine.recipe import seed_for

KINDS = ('dust', 'sparkle', 'impact')
SEED = 3
DUST, WHITE = (0.81, 0.79, 0.75), (1.0, 1.0, 1.0)


def _whole(value, low=1):
    return max(low, int(round(value)))


def _stroke(name, first, frames, at, *, radius, width, strokes, color, billboard, profile='streaks'):
    return {'name': name, 'start_frame': first, 'end_frame': first + frames, 'location': at,
            'billboard': billboard,
            'params': {'mode': 'burst', 'hold_frames': 1, 'speed_mps': 0.0, 'scale_m': radius,
                       'freq_hz': 0.0, 'origin_m': [0.0, 0.0, 0.0], 'normal': [0.0, 0.0, 1.0],
                       'radius_m': radius, 'width_m': width, 'strokes': min(200, max(3, int(strokes))),
                       'color': list(color), 'profile': profile}}


def event_bursts(events, fps) -> list:
    """Pure translation of story events into burst descriptions, in event order."""
    rng = random.Random(SEED)
    k = fps / 30.0                      # story effect timings are in 30-fps frames
    out = []
    for index, e in enumerate(events):
        kind = e.get('kind')
        if kind not in KINDS:
            continue
        first = int(round(e['t'] * fps)) + 1
        x, y, z = (float(v) for v in e['pos'])
        name = f'story_{kind}_{index:03d}'
        if kind == 'dust':
            size = float(e.get('size', 0.55))
            out.append(_stroke(name, first, max(4, _whole(e.get('dur', 0.45) * fps)) + 1, (x, y, z + 0.25),
                               radius=float(e.get('spread', 2.0)) + 0.45, width=size * 0.3,
                               strokes=int(e.get('n', 7)) * 2, color=DUST, billboard=False))
        elif kind == 'sparkle':
            area, size = float(e.get('area', 0.0)), float(e.get('size', 0.8))
            hold = _whole(e.get('hold', 3) * k)
            for i in range(int(e.get('n', 1))):
                delay = int(round(i * e.get('every', 4.5) * k + (rng.uniform(-1, 1) * k if i else 0)))
                jitter = [rng.uniform(-1, 1) * area if i else 0.0 for _ in range(3)]
                scale = size * (rng.uniform(0.6, 1.1) if i else 1.0)
                out.append(_stroke(f'{name}_{i}', max(1, first + delay), hold + 2,
                                   (x + jitter[0], y + jitter[1], z + jitter[2]),
                                   radius=scale * 0.8, width=scale * 0.2, strokes=4, color=WHITE,
                                   billboard=True, profile='star'))
        else:
            ground = e.get('style') == 'ground'
            radius = float(e.get('radius', 1.6))
            out.append(_stroke(name, first, _whole(e.get('frames', 2) * k), (x, y, z + 0.06 if ground else z),
                               radius=radius * 1.4, width=radius * 0.07, strokes=int(e.get('n', 7)),
                               color=WHITE, billboard=not ground))
    return out


def build_event_fx(bpy, data, billboard) -> list:
    """Build every accent in the current scene. ``billboard(obj)`` turns one to the camera."""
    built = []
    for row in event_bursts(data.get('effects') or [], data['fps']):
        node = {'id': row['name'], 'layer': 3, 'type': 'npr', 'seed_derived': seed_for(SEED, row['name']),
                'start_frame': row['start_frame'], 'end_frame': row['end_frame'], 'params': row['params']}
        for name in build_npr_fx(bpy, node).names:
            obj = bpy.data.objects[name]
            obj.location = row['location']
            obj.visible_shadow = False
            if row['billboard']:
                billboard(obj)
            built.append(name)
    return built
