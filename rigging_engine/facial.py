"""Facial performance: the FACS control set, coarticulated visemes and physiological micro-motion.

Pure Python and NumPy, so every timing and limit is testable without Blender;
``visual_asset_engine.modeling.character_craft`` authors the rig. Controls resolve to ARKit-named shape keys,
which the owner-approved base meshes already carry, or to ``DEF_*`` bones on
meshes that declare a bone channel. A mesh never receives both for the same
movement, so nothing is applied twice.

Angles are degrees about a face bone's local axes. Face bones point forward with
local X to the character's left, so positive X is down (opens the jaw, closes an
upper lid).
"""
from __future__ import annotations

import copy
import math
import random

import numpy as np

from motion_engine.dialogue import schedule, GROUPS
from .native_armature import validate_action

PERFORMANCE_SCHEMA = 'face-performance/v1'
CURVES_SCHEMA = 'face-curves/v1'
SIDES = {'L': 'Left', 'R': 'Right'}
BONE_CHANNELS = ('jaw', 'lids', 'tongue')

# ---- the control catalogue -------------------------------------------------------
# name -> (description, {ARKit shape stem: weight}). A stem ending in '*' exists as Left and Right.
FACS = {
    'AU01': ('inner brow raiser', {'browInnerUp': 1.0}),
    'AU02': ('outer brow raiser', {'browOuterUp*': 1.0}),
    'AU04': ('brow lowerer', {'browDown*': 1.0}),
    'AU05': ('upper lid raiser', {'eyeWide*': 1.0}),
    'AU06': ('cheek raiser', {'cheekSquint*': 1.0}),
    'AU07': ('lid tightener', {'eyeSquint*': 1.0}),
    'AU09': ('nose wrinkler', {'noseSneer*': 1.0}),
    'AU10': ('upper lip raiser', {'mouthUpperUp*': 1.0}),
    'AU12': ('lip corner puller', {'mouthSmile*': 1.0}),
    'AU13': ('sharp lip puller', {'mouthSmile*': 0.6, 'mouthShrugUpper': 0.35}),
    'AU14': ('dimpler', {'mouthDimple*': 1.0}),
    'AU15': ('lip corner depressor', {'mouthFrown*': 1.0}),
    'AU16': ('lower lip depressor', {'mouthLowerDown*': 1.0}),
    'AU17': ('chin raiser', {'mouthShrugLower': 1.0, 'mouthShrugUpper': 0.3}),
    'AU18': ('lip pucker', {'mouthPucker': 1.0}),
    'AU20': ('lip stretcher', {'mouthStretch*': 1.0}),
    'AU22': ('lip funneler', {'mouthFunnel': 1.0}),
    'AU23': ('lip tightener', {'mouthRollLower': 0.3, 'mouthRollUpper': 0.3, 'mouthPress*': 0.35}),
    'AU24': ('lip pressor', {'mouthPress*': 1.0}),
    'AU25': ('lips part', {'mouthLowerDown*': 0.35, 'mouthUpperUp*': 0.25}),
    'AU26': ('jaw drop', {'jawOpen': 0.55}),
    'AU27': ('mouth stretch', {'jawOpen': 1.0}),
    'AU28': ('lip suck', {'mouthRollLower': 1.0, 'mouthRollUpper': 1.0}),
    'AU34': ('cheek puff', {'cheekPuff': 1.0}),
    'AU43': ('eyes closed', {'eyeBlink*': 1.0}),
    'AU45': ('blink', {'eyeBlink*': 1.0}),
}
# Articulators FACS does not name, needed by speech and animal vocal channels.
ARTICULATORS = {
    'tongue_out': ('tongue protrusion', {'tongueOut': 1.0}),
    'tongue_tip': ('tongue tip to the alveolar ridge', {}),
    'lip_bite': ('lower lip under the upper teeth (f, v)', {'mouthRollLower': 0.75, 'mouthUpperUp*': 0.2}),
}
CONTROLS = {**FACS, **ARTICULATORS}

# control -> (bone channel, shape stems the bones replace, {bone: (axis, degrees at 1.0)})
BONES = {
    'AU26': ('jaw', ('jawOpen',), {'DEF_jaw': ('x', 14.0)}),
    'AU27': ('jaw', ('jawOpen',), {'DEF_jaw': ('x', 24.0)}),
    'AU43': ('lids', ('eyeBlink*',), {'DEF_eyelid_upper.*': ('x', 30.0), 'DEF_eyelid_lower.*': ('x', -8.0)}),
    'AU45': ('lids', ('eyeBlink*',), {'DEF_eyelid_upper.*': ('x', 30.0), 'DEF_eyelid_lower.*': ('x', -8.0)}),
    'tongue_tip': ('tongue', (), {'DEF_tongue_02': ('x', -10.0), 'DEF_tongue_03': ('x', -28.0)}),
}
BONE_LIMITS = {'DEF_jaw': (0.0, 30.0)}

# Pairs whose joint activation needs a corrective shape, where the mesh carries one.
CORRECTIVES = {'corr_smile_cheek': ('AU12', 'AU06'), 'corr_brow_lips': ('AU04', 'AU25'),
               'corr_jaw_stretch': ('AU27', 'AU20'), 'corr_jaw_drop_stretch': ('AU26', 'AU20')}

GAZE_YAW_DEG = 32.0
GAZE_PITCH_DEG = (-25.0, 20.0)
LID_FOLLOW = 0.30
# ARKit eye-look shapes. Positive yaw is the character's left, so the left eye
# looks *out* and the right eye looks *in*; positive pitch is up.
GAZE_SHAPES = {
    'eyeLookOutLeft': ('yaw', 1), 'eyeLookInRight': ('yaw', 1),
    'eyeLookInLeft': ('yaw', -1), 'eyeLookOutRight': ('yaw', -1),
    'eyeLookUpLeft': ('pitch', 1), 'eyeLookUpRight': ('pitch', 1),
    'eyeLookDownLeft': ('pitch', -1), 'eyeLookDownRight': ('pitch', -1),
}

# ---- speech ----------------------------------------------------------------------
VISEMES = {
    'a': {'AU26': 0.95, 'AU25': 0.55}, 'e': {'AU26': 0.45, 'AU20': 0.45, 'AU25': 0.6},
    'o': {'AU26': 0.65, 'AU22': 0.7}, 'u': {'AU26': 0.3, 'AU18': 0.85, 'AU22': 0.35},
    'm': {'AU24': 0.75}, 'f': {'AU26': 0.12, 'lip_bite': 0.85},
    'l': {'AU26': 0.3, 'AU25': 0.4, 'tongue_tip': 0.8}, 'rest': {},
}
assert set(VISEMES) == set(GROUPS)
ANTICIPATION_S = (0.030, 0.060)

# ---- blink timing ----------------------------------------------------------------
BLINK_CLOSE_S, BLINK_HOLD_S, BLINK_OPEN_S = 0.055, 0.025, 0.130
BLINK_OFFSET_S = (0.020, 0.060)
SACCADE_S = (0.030, 0.060)
DRIFT_DEG = 0.4

RATE_HZ = 200
MAX_DURATION_S = 90.0        # 18 000 samples: within the action format's 20 000 key limit


def _finite(value, lo, hi, label):
    if type(value) not in (int, float) or not math.isfinite(value) or not lo <= value <= hi:
        raise ValueError(f'{label} must be a number in [{lo}, {hi}]')
    return float(value)


def _only(row, required, optional, label):
    if not isinstance(row, dict) or not set(required) <= set(row) or set(row) - set(required) - set(optional):
        raise ValueError(f'{label} needs {sorted(required)} and may carry {sorted(optional)}')
    return row


def split_control(name):
    """``('AU12', 'L')`` for ``AU12_L``; side is ``None`` for a bilateral control."""
    if isinstance(name, str):
        if name in CONTROLS:
            return name, None
        base, _, side = name.rpartition('_')
        if base in CONTROLS and side in SIDES:
            if not any(stem.endswith('*') for stem in CONTROLS[base][1]):
                raise ValueError(f'{base} has no left and right')
            return base, side
    raise ValueError(f'Unknown face control {name!r}')


def _smooth(x):
    x = np.clip(x, 0.0, 1.0)
    return x * x * (3 - 2 * x)


def _envelope(times, start, end, attack, release):
    """0 to 1: rises over ``attack`` before ``start``, holds, falls over ``release`` after ``end``."""
    rise = _smooth((times - (start - attack)) / max(attack, 1e-6))
    fall = 1 - _smooth((times - end) / max(release, 1e-6))
    return np.minimum(rise, fall)


def _add(curves, times, name, values):
    split_control(name)
    curves[name] = np.maximum(curves.get(name, np.zeros(len(times))), np.clip(values, 0, 1))


def speech_curves(segments, duration, times, anticipation=0.045):
    """Coarticulated visemes with bilabial priority.

    Neighbouring mouth shapes blend instead of switching, but ``m``/``b``/``p``
    override the blend: the lips must be shut for them however open the vowels
    on either side are.
    """
    _finite(anticipation, *ANTICIPATION_S, 'anticipation')
    events = schedule(segments, duration)
    spans = [(row['at'], events[i + 1]['at'], row['viseme'])
             for i, row in enumerate(events[:-1]) if row['viseme'] != 'rest']
    total, blend, closure = np.zeros(len(times)), {}, np.zeros(len(times))
    for start, end, viseme in spans:
        weight = _envelope(times, start, end, anticipation, anticipation)
        if viseme == 'm':
            closure = np.maximum(closure, weight)
            continue
        total += weight
        for name, value in VISEMES[viseme].items():
            blend[name] = blend.get(name, 0.0) + weight * value
    curves = {name: values / np.maximum(total, 1.0) for name, values in blend.items()}
    if closure.any():
        for name in set(curves) | set(VISEMES['m']):
            open_value = curves.get(name, np.zeros(len(times)))
            curves[name] = open_value * (1 - closure) + VISEMES['m'].get(name, 0.0) * closure
    return curves, closure


def lip_clamp(curves):
    """Stop the lips crossing: pressing them leaves no room to part or roll them further."""
    press = None
    for name in ('AU24', 'AU24_L', 'AU24_R', 'AU23'):
        if name in curves:
            press = curves[name] if press is None else np.maximum(press, curves[name])
    if press is None:
        return curves
    out = dict(curves)
    for name, values in curves.items():
        base = split_control(name)[0]
        if base in ('AU10', 'AU16', 'AU25'):
            out[name] = values * (1 - press)
        elif base in ('AU28', 'lip_bite'):
            out[name] = np.minimum(values, 1 - 0.5 * press)
    return out


# ---- animal and breath channels ---------------------------------------------------
def _pulses(times, start, end, period, attack, decay):
    phase = np.mod(times - start, period)
    shape = np.where(phase < attack, _smooth(phase / attack), 1 - _smooth((phase - attack) / decay))
    return np.where((times >= start) & (times < end), shape, 0.0)


def _vocal(kind, times, start, end):
    """``{control: curve}`` for one non-speech vocalisation at full intensity."""
    hold = _envelope(times, start + 0.08, end - 0.08, 0.08, 0.08)
    if kind == 'pant':
        beat = 0.5 + 0.5 * np.sin(2 * math.pi * 4.0 * (times - start))
        return {'AU26': hold * (0.35 + 0.35 * beat), 'AU25': hold * 0.6, 'tongue_out': hold * 0.75}
    if kind == 'bark':
        hit = _pulses(times, start, end, 0.36, 0.045, 0.16)
        return {'AU27': 0.75 * hit, 'AU10': 0.5 * hit, 'AU09': 0.3 * hit}
    if kind == 'growl':
        tremor = 1 + 0.08 * np.sin(2 * math.pi * 22.0 * (times - start))
        return {'AU09': hold * 0.65 * tremor, 'AU10': hold * 0.7 * tremor, 'AU26': hold * 0.2 * tremor,
                'AU04': hold * 0.6}
    if kind == 'roar':
        swell = _envelope(times, start + 0.25, end - 0.2, 0.25, 0.2)
        return {'AU27': swell, 'AU10': swell * 0.85, 'AU09': swell * 0.75, 'AU05': swell * 0.4}
    if kind == 'hiss':
        return {'AU26': hold * 0.35, 'AU10': hold * 0.65, 'AU20': hold * 0.6, 'AU07': hold * 0.5,
                'AU25': hold * 0.8}
    if kind == 'chirp':
        hit = _pulses(times, start, end, 0.13, 0.025, 0.06)
        return {'AU26': 0.45 * hit, 'AU25': 0.5 * hit}
    if kind == 'snarl':
        return {'AU09_L': hold * 0.9, 'AU10_L': hold * 0.85, 'AU09_R': hold * 0.35, 'AU10_R': hold * 0.3,
                'AU25': hold * 0.45, 'AU04': hold * 0.5}
    if kind == 'sigh':
        middle = start + 0.4 * (end - start)
        breath = _envelope(times, middle, middle, middle - start, end - middle)
        return {'AU26': 0.35 * breath, 'AU01': 0.35 * breath, 'AU43': 0.45 * breath}
    if kind == 'gasp':
        jolt = _envelope(times, start + 0.08, start + 0.3, 0.08, max(0.1, end - start - 0.3))
        return {'AU27': 0.7 * jolt, 'AU05': 0.85 * jolt, 'AU01': 0.7 * jolt, 'AU02': 0.5 * jolt}
    raise ValueError(f'Unknown vocal channel {kind!r}')


VOCAL_CHANNELS = ('pant', 'bark', 'growl', 'roar', 'hiss', 'chirp', 'snarl', 'sigh', 'gasp')


# ---- eyes ------------------------------------------------------------------------
def blink_times(duration, rng, rate_s=(2.2, 5.5)):
    at, out = rng.uniform(0.5, 2.5), []
    while at + BLINK_CLOSE_S + BLINK_HOLD_S + BLINK_OPEN_S <= duration:
        out.append(round(at, 4))
        at += rng.uniform(*rate_s)
    return out


def blink_curve(times, onsets):
    """Lid closure: 55 ms shut, 25 ms held, 130 ms open."""
    out = np.zeros(len(times))
    for onset in onsets:
        t = times - onset
        closing = _smooth(t / BLINK_CLOSE_S)
        opening = 1 - _smooth((t - BLINK_CLOSE_S - BLINK_HOLD_S) / BLINK_OPEN_S)
        out = np.maximum(out, np.where(t < 0, 0.0, np.minimum(closing, opening)))
    return out


def _saccades(times, duration, rng):
    """Small quick jumps between fixations plus slow drift, per axis in degrees."""
    out = np.zeros((2, len(times)))
    at, here = 0.0, np.zeros(2)
    while True:
        at += rng.uniform(0.25, 1.2)
        if at >= duration:
            break
        jump = rng.uniform(*SACCADE_S)
        there = np.array([rng.uniform(-1.6, 1.6), rng.uniform(-0.9, 0.9)])
        step = _smooth((times - at) / jump)
        out += np.outer(there - here, step)
        here = there
    for axis in range(2):
        frequency, phase = rng.uniform(0.25, 0.7), rng.uniform(0, 2 * math.pi)
        out[axis] += DRIFT_DEG * np.sin(2 * math.pi * frequency * times + phase)
    return out


def gaze_tracks(rows, times, duration, *, head_follow=True):
    """``(eye, head)`` arrays of yaw/pitch degrees. Eyes move first; the head follows and they recentre.

    Positive yaw looks to the character's left, positive pitch up. The sum of
    head and eye angles stays on the authored target once the head has moved.
    A new key starts from wherever the eyes and head are at that moment.
    """
    gaze, head = np.zeros((2, len(times))), np.zeros((2, len(times)))
    last = -1.0
    for row in rows:
        _only(row, ('at', 'yaw_deg', 'pitch_deg'), (), 'gaze key')
        at = _finite(row['at'], 0, duration, 'gaze time')
        if at <= last:
            raise ValueError('Gaze keys must be in time order')
        last = at
        target = np.array([_finite(row['yaw_deg'], -90, 90, 'yaw_deg'), _finite(row['pitch_deg'], -60, 60, 'pitch_deg')])
        gaze_now = np.array([np.interp(at, times, gaze[i]) for i in range(2)])
        head_now = np.array([np.interp(at, times, head[i]) for i in range(2)])
        shift = target - gaze_now
        turn = 0.4 if head_follow and np.linalg.norm(shift) > 12 else 0.0
        active = times >= at
        eyes = _smooth((times[active] - at) / 0.05)                       # a saccade: eyes lead
        heads = _smooth((times[active] - at - 0.14) / 0.40)               # the head arrives later
        gaze[:, active] = gaze_now[:, None] + np.outer(shift, eyes)
        head[:, active] = head_now[:, None] + np.outer(turn * shift, heads)
    return gaze - head, head


def clamp_gaze(yaw, pitch):
    return np.clip(yaw, -GAZE_YAW_DEG, GAZE_YAW_DEG), np.clip(pitch, *GAZE_PITCH_DEG)


# ---- the performance -------------------------------------------------------------
def _keys(times, values, tolerance):
    """Ramer-Douglas-Peucker on a sampled curve: keep only the keys that matter."""
    keep = np.zeros(len(values), bool)
    keep[[0, -1]] = True
    stack = [(0, len(values) - 1)]
    while stack:
        a, b = stack.pop()
        if b <= a + 1:
            continue
        line = values[a] + (values[b] - values[a]) * (times[a:b + 1] - times[a]) / (times[b] - times[a])
        gap = np.abs(values[a:b + 1] - line)
        worst = int(np.argmax(gap))
        if gap[worst] > tolerance:
            keep[a + worst] = True
            stack += [(a, a + worst), (a + worst, b)]
    return [[round(float(t), 5), round(float(v), 5) + 0.0] for t, v in zip(times[keep], values[keep])]


def perform(spec):
    """A deterministic ``face-curves/v1`` record from a ``face-performance/v1`` direction."""
    _only(spec, ('schema', 'duration'), ('seed', 'phonemes', 'anticipation', 'expressions', 'gaze', 'vocal',
                                        'blinks', 'saccades', 'head_follow'), 'performance')
    if spec['schema'] != PERFORMANCE_SCHEMA:
        raise ValueError(f'Expected schema {PERFORMANCE_SCHEMA}')
    duration = _finite(spec['duration'], 0.1, MAX_DURATION_S, 'duration')
    seed = spec.get('seed', 0)
    if type(seed) is not int or not 0 <= seed < 2**63:
        raise ValueError('seed must be a non-negative integer')
    times = np.linspace(0.0, duration, int(math.ceil(duration * RATE_HZ)) + 1)
    curves, closure = {}, np.zeros(len(times))

    if spec.get('phonemes'):
        spoken, closure = speech_curves(spec['phonemes'], duration, times, spec.get('anticipation', 0.045))
        for name, values in spoken.items():
            _add(curves, times, name, values)
    for row in spec.get('expressions', []):
        _only(row, ('start', 'end', 'controls'), ('attack', 'release'), 'expression')
        start = _finite(row['start'], 0, duration, 'expression start')
        end = _finite(row['end'], start, duration, 'expression end')
        envelope = _envelope(times, start, end, _finite(row.get('attack', 0.18), 0.01, 5, 'attack'),
                             _finite(row.get('release', 0.3), 0.01, 5, 'release'))
        if not isinstance(row['controls'], dict) or not row['controls']:
            raise ValueError('expression controls must name at least one control')
        for name, value in row['controls'].items():
            _add(curves, times, name, envelope * _finite(value, 0, 1, name))
    for row in spec.get('vocal', []):
        _only(row, ('channel', 'start', 'end'), ('intensity',), 'vocal cue')
        start = _finite(row['start'], 0, duration, 'vocal start')
        end = _finite(row['end'], start + 0.1, duration, 'vocal end')
        strength = _finite(row.get('intensity', 1.0), 0, 1, 'intensity')
        for name, values in _vocal(row['channel'], times, start, end).items():
            _add(curves, times, name, strength * values)

    # Lips stay shut for bilabials even when an expression or a vocal opens the jaw.
    for name in list(curves):
        if split_control(name)[0] in ('AU26', 'AU27', 'AU25'):
            curves[name] = curves[name] * (1 - closure)
    curves = lip_clamp(curves)

    rng = random.Random(seed)
    blinks = spec.get('blinks', {})
    _only(blinks, (), ('mode', 'times', 'offset_s'), 'blinks')
    if blinks.get('mode', 'auto') not in ('auto', 'none', 'authored'):
        raise ValueError('blinks.mode is auto, authored or none')
    onsets = []
    if blinks.get('mode', 'auto') == 'auto':
        onsets = blink_times(duration, rng)
    elif blinks.get('mode') == 'authored':
        onsets = [_finite(t, 0, duration, 'blink time') for t in blinks.get('times', [])]
    offset = blinks.get('offset_s', 0.0)
    if offset:
        _finite(abs(offset), *BLINK_OFFSET_S, 'blink offset')
    if onsets:
        # A positive offset makes the right eye lag the left; negative, the reverse.
        for side, delay in (('L', max(0.0, -offset)), ('R', max(0.0, offset))):
            _add(curves, times, f'AU45_{side}', blink_curve(times, [t + delay for t in onsets]))

    eye, head = gaze_tracks(spec.get('gaze', []), times, duration, head_follow=spec.get('head_follow', True))
    if spec.get('saccades', True):
        eye = eye + _saccades(times, duration, rng)
    yaw, pitch = clamp_gaze(eye[0], eye[1])

    return {'schema': CURVES_SCHEMA, 'duration': duration, 'seed': seed, 'blinks': onsets,
            'controls': {name: _keys(times, values, 0.004) for name, values in sorted(curves.items())
                         if values.max() > 1e-4},
            'gaze': {'yaw': _keys(times, yaw, 0.1), 'pitch': _keys(times, pitch, 0.1)},
            'head': {'yaw': _keys(times, head[0], 0.1), 'pitch': _keys(times, head[1], 0.1)}}


# ---- routing to a particular mesh --------------------------------------------------
def _sample(keys, times):
    k = np.asarray(keys, float)
    return np.interp(times, k[:, 0], k[:, 1])


def _shape_names(stem, side):
    if not stem.endswith('*'):
        return [stem]
    return [stem[:-1] + SIDES[s] for s in ((side,) if side else SIDES)]


def route(controls, available_shapes, bone_channels=(), *, strict=True):
    """Turn control curves into shape and bone curves for one mesh.

    ``bone_channels`` names which movements this mesh makes with bones; for those,
    the equivalent shapes are not driven. With ``strict`` a control that would
    move nothing at all on this mesh is an error rather than a silent no-op.
    Returns ``{'times', 'shapes': {name: values}, 'bones': {bone: {axis: degrees}}, 'skipped': [...]}``.
    """
    if set(bone_channels) - set(BONE_CHANNELS):
        raise ValueError('bone_channels are ' + ', '.join(BONE_CHANNELS))
    available = set(available_shapes)
    times = sorted({t for keys in controls.values() for t, _ in keys}) or [0.0]
    times = np.array(times)
    shapes, bones, skipped = {}, {}, []
    active = {name: _sample(keys, times) for name, keys in controls.items()}

    for name, values in active.items():
        base, side = split_control(name)
        replaced = ()
        moved = False
        if base in BONES and BONES[base][0] in bone_channels:
            _, replaced, targets = BONES[base]
            for pattern, (axis, degrees) in targets.items():
                names = [pattern[:-1] + s for s in ((side,) if side else SIDES)] if pattern.endswith('*') else [pattern]
                for bone in names:
                    track = bones.setdefault(bone, {}).setdefault(axis, np.zeros(len(times)))
                    wanted = degrees * values
                    bones[bone][axis] = np.where(np.abs(wanted) > np.abs(track), wanted, track)
            moved = True
        for stem, weight in CONTROLS[base][1].items():
            if stem in replaced:
                continue
            for shape in _shape_names(stem, side):
                if shape in available:
                    shapes[shape] = np.maximum(shapes.get(shape, 0.0), np.clip(weight * values, 0, 1))
                    moved = True
        if not moved:
            skipped.append(name)
    for shape, (first, second) in CORRECTIVES.items():
        if shape in available:
            a = max((active[n] for n in active if split_control(n)[0] == first), key=np.max, default=None)
            b = max((active[n] for n in active if split_control(n)[0] == second), key=np.max, default=None)
            if a is not None and b is not None and np.minimum(a, b).max() > 0:
                shapes[shape] = np.minimum(a, b)
    if strict and skipped:
        raise ValueError('This mesh cannot perform: ' + ', '.join(sorted(skipped)))
    return {'times': times, 'shapes': shapes, 'bones': bones, 'skipped': sorted(skipped)}


def _quat_multiply(a, b):
    w1, x1, y1, z1 = a
    w2, x2, y2, z2 = b
    return [w1*w2 - x1*x2 - y1*y2 - z1*z2, w1*x2 + x1*w2 + y1*z2 - z1*y2,
            w1*y2 - x1*z2 + y1*w2 + z1*x2, w1*z2 + x1*y2 - y1*x2 + z1*w2]


def _axis_quat(axis, degrees):
    half = math.radians(degrees) / 2
    out = [math.cos(half), 0.0, 0.0, 0.0]
    out[1 + 'xyz'.index(axis)] = math.sin(half)
    return out


def _slerp(a, b, u):
    dot = sum(p * q for p, q in zip(a, b))
    if dot < 0:
        b, dot = [-v for v in b], -dot
    if dot > 0.9995:
        out = [p + u * (q - p) for p, q in zip(a, b)]
    else:
        theta = math.acos(dot)
        out = [(math.sin((1 - u) * theta) * p + math.sin(u * theta) * q) / math.sin(theta) for p, q in zip(a, b)]
    size = math.sqrt(sum(v * v for v in out))
    return [v / size for v in out]


def gaze_shape_curves(yaw, pitch):
    """``{ARKit shape: weights}`` for eye angles in degrees, for meshes without eye bones."""
    yaw, pitch = clamp_gaze(np.asarray(yaw, float), np.asarray(pitch, float))
    up = np.clip(pitch / GAZE_PITCH_DEG[1], 0, 1)
    down = np.clip(pitch / GAZE_PITCH_DEG[0], 0, 1)
    out = {}
    for shape, (axis, sign) in GAZE_SHAPES.items():
        if axis == 'yaw':
            out[shape] = np.clip(sign * yaw / GAZE_YAW_DEG, 0, 1)
        else:
            out[shape] = up if sign > 0 else down
    return out


def _head_quat(rest_rotation, yaw, pitch):
    """A head turn in armature space (up +Z, left +X, facing -Y) as a parent-space quaternion."""
    rest = np.asarray(rest_rotation, float)
    # Axes are expressed in the bone's rest frame so the result does not depend on bone roll.
    up, left = rest.T @ [0.0, 0.0, 1.0], rest.T @ [1.0, 0.0, 0.0]
    out = [1.0, 0.0, 0.0, 0.0]
    for axis, degrees in ((up, yaw), (left, -pitch)):
        half = math.radians(float(degrees)) / 2
        out = _quat_multiply(out, [math.cos(half), *(math.sin(half) * axis)])
    return [float(v) for v in out]


def bake(action, curves, object_name, available_shapes, bone_channels=(), *, strict=True, head_bone=None):
    """Merge a performance into a ``skeletal-action/v1``. The input is not modified.

    Face bones that move must already be in the action's rig. Eye bones receive
    the clamped gaze directly, with upper lids following at 0.3 of eye pitch. A
    mesh without eye bones gets the same gaze on its ARKit ``eyeLook*`` shapes.
    ``head_bone`` names the bone that makes the head's share of a gaze shift;
    without one the eyes cover the whole angle, so they still reach the target.
    """
    validate_action(action)
    if curves.get('schema') != CURVES_SCHEMA:
        raise ValueError(f'Expected {CURVES_SCHEMA}')
    if not isinstance(object_name, str) or not object_name:
        raise ValueError('object_name is required')
    end = action['frames'][-1]['time']
    if curves['duration'] > end + 1e-6:
        raise ValueError(f"Performance lasts {curves['duration']} s but the action ends at {end} s")
    routed = route(curves['controls'], available_shapes, bone_channels, strict=strict)
    rig = {b['name'] for b in action['rig']['bones']}

    times = {f['time'] for f in action['frames']}
    times |= {t for row in (curves['gaze'], curves['head']) for keys in row.values() for t, _ in keys if t <= end}
    times |= {float(t) for t in routed['times'] if t <= end}
    times = np.array(sorted(times))

    angles = {bone: {axis: np.interp(times, routed['times'], values) for axis, values in axes.items()}
              for bone, axes in routed['bones'].items()}
    if head_bone is not None and head_bone not in rig:
        raise ValueError(f'The action rig lacks the head bone {head_bone}')
    yaw = _sample(curves['gaze']['yaw'], times)
    pitch = _sample(curves['gaze']['pitch'], times)
    head_yaw = _sample(curves['head']['yaw'], times)
    head_pitch = _sample(curves['head']['pitch'], times)
    if head_bone is None:
        yaw, pitch = clamp_gaze(yaw + head_yaw, pitch + head_pitch)
    eye_bones = any(f'DEF_eye.{side}' in rig for side in SIDES)
    for side in SIDES:
        eye = f'DEF_eye.{side}'
        if eye in rig:
            angles[eye] = {'z': -yaw, 'x': -pitch}
        lid = f'DEF_eyelid_upper.{side}'
        if lid in rig and 'lids' in bone_channels:
            track = angles.setdefault(lid, {}).get('x', np.zeros(len(times)))
            angles[lid]['x'] = track - LID_FOLLOW * pitch
    missing = sorted(set(angles) - rig)
    if missing:
        raise ValueError('The action rig lacks face bones: ' + ', '.join(missing))
    for bone, (lo, hi) in BONE_LIMITS.items():
        if bone in angles:
            angles[bone] = {axis: np.clip(v, lo, hi) for axis, v in angles[bone].items()}

    rest = {b['name']: b.get('rest_rotation') for b in action['rig']['bones']}
    source = action['frames']
    stamps = [f['time'] for f in source]
    frames = []
    for row, t in enumerate(times):
        i = max(0, min(int(np.searchsorted(stamps, t, side='right')) - 1, len(source) - 2))
        u = min(1.0, max(0.0, (t - stamps[i]) / (stamps[i + 1] - stamps[i])))
        rotations = {}
        for bone in rig:
            q = _slerp(source[i]['rotation_quaternions'][bone], source[i + 1]['rotation_quaternions'][bone], u)
            for axis in ('z', 'x', 'y'):
                if bone in angles and axis in angles[bone]:
                    q = _quat_multiply(q, _axis_quat(axis, float(angles[bone][axis][row])))
            rotations[bone] = q
        if head_bone is not None:
            turn = _head_quat(rest[head_bone], head_yaw[row], head_pitch[row])
            rotations[head_bone] = _quat_multiply(turn, rotations[head_bone])
        frames.append({'time': float(t), 'rotation_quaternions': rotations, 'missing_bones': []})

    result = copy.deepcopy(action)
    if 'root_motion' in result and len(frames) != len(source):
        raise ValueError('Bake the face performance before adding root motion')
    result['frames'] = frames
    tracks = result.setdefault('shape_tracks', [])
    taken = {(r['object'], r['shape']) for r in tracks}
    for shape, values in sorted(routed['shapes'].items()):
        if (object_name, shape) in taken:
            raise ValueError('Facial shape conflicts with existing authored track')
        tracks.append({'object': object_name, 'shape': shape,
                       'keys': [[float(t), float(v)] for t, v in zip(routed['times'], values)]})
    if not eye_bones:
        # Gaze has its own key times; a shape the mesh lacks is left alone.
        stamps_gaze = times[times <= curves['duration'] + 1e-9]
        looks = gaze_shape_curves(yaw[:len(stamps_gaze)], pitch[:len(stamps_gaze)])
        for shape, values in sorted(looks.items()):
            if shape not in available_shapes or values.max() <= 1e-4:
                continue
            if (object_name, shape) in taken:
                raise ValueError('Facial shape conflicts with existing authored track')
            tracks.append({'object': object_name, 'shape': shape,
                           'keys': [[float(t), float(v)] for t, v in zip(stamps_gaze, values)]})
    return validate_action(result)


# ---- backward-compatible phoneme mapping -----------------------------------------
def apply(action,segments,object_name,mapping,transition=.045):
    validate_action(action);duration=action['frames'][-1]['time']
    if not isinstance(object_name,str) or not object_name or not isinstance(mapping,dict) or set(mapping)-set(GROUPS) or not mapping or not math.isfinite(transition) or not 0<=transition<=.2:raise ValueError('Invalid facial mapping or transition')
    shapes=set()
    for row in mapping.values():
        if not isinstance(row,dict) or any(not isinstance(k,str) or not k or type(v) not in (int,float) or not 0<=v<=1 for k,v in row.items()):raise ValueError('Invalid named facial shape weights')
        shapes.update(row)
    if not 1<=len(shapes)<=128:raise ValueError('Invalid shape count')
    events={0.:'rest',duration:'rest'}
    for e in schedule(segments,duration):events[e['at']]=e['viseme']
    if any(v!='rest' and v not in mapping for v in events.values()):raise ValueError('Missing mapped phoneme/viseme')
    times=sorted(events);weights=lambda v:{n:mapping.get(v,{}).get(n,0.) for n in shapes};keys={0.:weights(events[0.])}
    for i,t in enumerate(times[1:],1):
        previous=weights(events[times[i-1]]);current=weights(events[t]);half=min(transition/2,(t-times[i-1])/2,(times[i+1]-t)/2 if i+1<len(times) else transition/2)
        if half>0:
            keys[t-half]=previous;keys[min(duration,t+half)]=current
        else:keys[t]=current
    keys[duration]=weights(events[duration]);result=copy.deepcopy(action);tracks=result.setdefault('shape_tracks',[]);existing={(r['object'],r['shape']) for r in tracks}
    for shape in sorted(shapes):
        if (object_name,shape) in existing:raise ValueError('Facial shape conflicts with existing authored track')
        tracks.append({'object':object_name,'shape':shape,'keys':[[float(t),float(keys[t][shape])] for t in sorted(keys)]})
    return validate_action(result)
