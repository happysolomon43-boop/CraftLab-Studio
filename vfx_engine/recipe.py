"""``vfx-brief/v1`` to deterministic ``vfx-graph/v1``: phases, layers and seeds. Pure Python."""
from __future__ import annotations

import copy
import hashlib
import json
import math
import re
from dataclasses import dataclass, field
from fractions import Fraction

from fabrication_engine.contracts import fields, integer, number, require, text, vector
from studio_core.types import parse_fps, token

BRIEF_SCHEMA = 'vfx-brief/v1'
GRAPH_SCHEMA = 'vfx-graph/v1'
PHASES = ('anticipation', 'release', 'peak', 'sustain', 'dissipation', 'residue')
CURVES = ('smoothstep', 'bezier', 'stepped')
# Overall level at the end of each phase; anticipation starts from zero.
LEVELS = {'anticipation': 0.15, 'release': 1.0, 'peak': 1.0, 'sustain': 0.7, 'dissipation': 0.15, 'residue': 0.0}
DEFAULT_SPLIT = (0.1, 0.2, 0.3, 0.6, 0.8, 0.95)
# Slot number -> what that slot contributes to the picture or sound.
LAYER_ROLES = {1: 'primary_volume', 2: 'advection_trail', 3: 'core_emitter', 4: 'ballistic_secondary',
               5: 'optical_distortion', 6: 'interactive_light', 7: 'surface_response', 8: 'persistent_residue',
               9: 'compositing', 10: 'audio_cue'}
BUILDERS = ('volumetric', 'liquid', 'geonodes', 'optical', 'destruction', 'npr', 'light', 'compositor', 'audio_cue')
# Layers a shot can only play from a pinned cache.
SIMULATED_BUILDERS = ('volumetric', 'liquid', 'geonodes', 'destruction')
# Slots whose inputs default to the baked results of other slots when those are present.
DEFAULT_INPUTS = {6: (1, 2, 3), 7: (1, 2, 3, 4), 8: (4,), 9: (1, 2, 3, 4, 5, 6), 10: (1, 3, 4, 6)}
STYLE_PROFILES = ('cinematic_pbr', 'stylized_npr', 'voxel_brick', 'hybrid_2d5')
STEPPED = {'on-1s': 1, 'on-2s': 2, 'on-3s': 3}
ID_RE = re.compile(r'[a-z0-9][a-z0-9_-]{1,63}\Z')
MAX_FRAMES = 1_000_000


def canonical(value) -> str:
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False)


def sha256_of(value) -> str:
    return hashlib.sha256(canonical(value).encode('utf-8')).hexdigest()


def seed_for(seed: int, node_id: str) -> int:
    return int.from_bytes(hashlib.sha256(f'{seed}:{node_id}'.encode()).digest()[:4], 'big')


def smoothstep(u: float) -> float:
    u = min(1.0, max(0.0, u))
    return u * u * (3 - 2 * u)


# ---- phases ---------------------------------------------------------------------
@dataclass(frozen=True)
class PhaseEnvelope:
    """Six ordered phases on a half-open ``[start, end)`` clock.

    ``bounds[i]`` is the frame where ``PHASES[i]`` ends; anticipation begins at
    ``start`` and the effect is silent from ``bounds[5]`` to ``end``.
    """

    start: int
    end: int
    bounds: tuple
    curves: tuple = tuple({'kind': 'smoothstep'} for _ in PHASES)
    loop: bool = False

    @classmethod
    def build(cls, start, end, bounds=None, curves=None, loop=False):
        start, end = integer(start, 0, MAX_FRAMES, 'start_frame'), integer(end, 1, MAX_FRAMES, 'end_frame')
        require(end > start, 'Effect window must be half-open and non-empty')
        require(type(loop) is bool, 'loop must be true or false')
        if bounds is None:
            span = end - start
            bounds = [start + int(round(span * f)) for f in DEFAULT_SPLIT]
            if not loop:       # a short window still needs a visible onset and tail
                bounds[0] = max(bounds[0], start + 1)
                bounds[5] = max(bounds[5], bounds[4] + 1)
                for i in range(1, 6):
                    bounds[i] = max(bounds[i], bounds[i - 1])
        require(isinstance(bounds, (list, tuple)) and len(bounds) == len(PHASES), 'Give one end frame per phase')
        bounds = tuple(integer(b, 0, MAX_FRAMES, 'phase bound') for b in bounds)
        previous = start
        for name, bound in zip(PHASES, bounds):
            require(bound >= previous, f'Phase {name} ends before it begins')
            previous = bound
        require(bounds[-1] <= end, 'Phases run past end_frame')
        if not loop:
            require(bounds[0] > start and bounds[5] > bounds[4],
                    'A one-shot effect needs anticipation and residue frames (loop trims them)')
        require(bounds[-1] > start, 'Effect has no active frames')
        raw = curves or {}
        require(isinstance(raw, dict) and set(raw) <= set(PHASES), 'Unknown phase in curves')
        resolved = []
        for name in PHASES:
            curve = dict(raw.get(name, {'kind': 'smoothstep'}))
            kind = curve.get('kind')
            require(kind in CURVES, f'{name}: curve kind is one of {", ".join(CURVES)}')
            if kind == 'bezier':
                fields(curve, ('kind', 'c'), label='bezier curve')
                c1, c2 = vector(curve['c'], 2, 0, 1, f'{name}.c')
                require(c1 <= c2, f'{name}: bezier needs 0 <= c1 <= c2 <= 1 to stay monotonic')
                curve = {'kind': kind, 'c': [c1, c2]}
            elif kind == 'stepped':
                fields(curve, ('kind', 'on_n'), label='stepped curve')
                curve = {'kind': kind, 'on_n': integer(curve['on_n'], 1, 12, 'on_n')}
            else:
                fields(curve, ('kind',), label='curve')
            resolved.append(curve)
        return cls(start, end, bounds, tuple(resolved), loop)

    def _span(self, index):
        return (self.start if index == 0 else self.bounds[index - 1]), self.bounds[index]

    def _progress(self, index, frame):
        a, b = self._span(index)
        if frame >= b:
            return 1.0
        if frame < a:
            return 0.0
        curve = self.curves[index]
        if curve['kind'] == 'stepped':
            held = a + (frame - a) // curve['on_n'] * curve['on_n']
            return (held - a) / (b - a)
        u = (frame - a) / (b - a)
        if curve['kind'] == 'bezier':
            c1, c2 = curve['c']
            return 3 * (1 - u) ** 2 * u * c1 + 3 * (1 - u) * u * u * c2 + u ** 3
        return smoothstep(u)

    def phase_at(self, frame):
        frame = self._wrap(frame)
        if frame is None:
            return None
        for i, name in enumerate(PHASES):
            a, b = self._span(i)
            if a <= frame < b:
                return name
        return None

    def _wrap(self, frame):
        if self.loop:
            return self.start + (frame - self.start) % (self.bounds[-1] - self.start)
        return frame if self.start <= frame < self.end else None

    def evaluate(self, frame: int) -> dict:
        """Each phase's progress (0 before, curved while active, 1 after) and the overall ``intensity``."""
        wrapped = self._wrap(frame)
        if wrapped is None:
            return {**{p: 0.0 for p in PHASES}, 'intensity': 0.0}
        weights = {name: self._progress(i, wrapped) for i, name in enumerate(PHASES)}
        level, previous = 0.0, 0.0
        for i, name in enumerate(PHASES):
            a, b = self._span(i)
            if a <= wrapped < b:
                level = previous + (LEVELS[name] - previous) * weights[name]
                break
            previous = LEVELS[name]
        weights['intensity'] = level if wrapped < self.bounds[-1] else 0.0
        return weights

    def intensity(self, frame: int) -> float:
        return self.evaluate(frame)['intensity']

    def to_dict(self):
        return {'start_frame': self.start, 'end_frame': self.end, 'bounds': list(self.bounds),
                'curves': {name: curve for name, curve in zip(PHASES, self.curves)}, 'loop': self.loop}

    @classmethod
    def from_dict(cls, value):
        return cls.build(value['start_frame'], value['end_frame'], value['bounds'], value['curves'], value['loop'])


def envelope(e, t):
    """Fade weight at time ``t`` for a ``{at, until, fade_in, fade_out, intensity}`` window.

    Used by secondary motion and component dynamics. A :class:`PhaseEnvelope`
    may be passed instead, with ``t`` as a frame number.
    """
    if isinstance(e, PhaseEnvelope):
        return e.intensity(int(math.floor(t)))
    if not e['at'] <= t < e['until']:
        return 0.
    a, b = e['fade_in'], e['fade_out']
    return e['intensity'] * min(1., (t - e['at']) / a if a else 1., (e['until'] - t) / b if b else 1.)


# ---- shared force fields ----------------------------------------------------------
# One field is one analytic function of position and time. The same definition drives
# geometry-node particles, deformers and (through effectors) solver bodies.
FIELD_SHAPES = ('uniform', 'radial', 'vortex', 'turbulence')
_FIELD_REQUIRED = ('id', 'shape', 'strength_mps2')
_FIELD_OPTIONAL = ('origin_m', 'direction', 'radius_m', 'falloff', 'front_speed_mps', 'front_width_m',
                   'scale_m', 'freq_hz', 'start_frame', 'end_frame')


def _force(raw, start, end):
    fields(raw, _FIELD_REQUIRED, _FIELD_OPTIONAL, 'force')
    require(isinstance(raw['id'], str) and ID_RE.match(raw['id']), 'force id must match ^[a-z0-9][a-z0-9_-]{1,63}$')
    label = 'force ' + raw['id']
    require(raw['shape'] in FIELD_SHAPES, f'{label}: shape is one of {", ".join(FIELD_SHAPES)}')
    direction = vector(raw.get('direction', [0, 0, 1]), 3, -1e6, 1e6, f'{label}.direction')
    norm = math.sqrt(sum(c * c for c in direction))
    require(norm > 1e-9, f'{label}: direction cannot be zero')
    out = {'id': raw['id'], 'shape': raw['shape'],
           'strength_mps2': number(raw['strength_mps2'], -1e4, 1e4, f'{label}.strength_mps2'),
           'origin_m': vector(raw.get('origin_m', [0, 0, 0]), 3, -1e6, 1e6, f'{label}.origin_m'),
           'direction': [c / norm for c in direction],
           'radius_m': number(raw.get('radius_m', 0), 0, 1e6, f'{label}.radius_m'),
           'falloff': number(raw.get('falloff', 1), 0, 4, f'{label}.falloff'),
           'front_speed_mps': number(raw.get('front_speed_mps', 0), 0, 1e5, f'{label}.front_speed_mps'),
           'front_width_m': number(raw.get('front_width_m', 1), 1e-3, 1e5, f'{label}.front_width_m'),
           'scale_m': number(raw.get('scale_m', 1), 1e-3, 1e5, f'{label}.scale_m'),
           'freq_hz': number(raw.get('freq_hz', 0), 0, 1e3, f'{label}.freq_hz'),
           'start_frame': integer(raw.get('start_frame', start), 0, MAX_FRAMES, f'{label}.start_frame'),
           'end_frame': integer(raw.get('end_frame', end), 1, MAX_FRAMES, f'{label}.end_frame')}
    require(out['end_frame'] > out['start_frame'], f'{label}: window must be half-open and non-empty')
    require(not out['front_speed_mps'] or out['shape'] == 'radial', f'{label}: only a radial field has a front')
    return out


def turbulence_phases(field_id: str) -> tuple:
    """Three fixed phase offsets per field, so equal shapes with different ids differ."""
    digest = hashlib.sha256(field_id.encode()).digest()
    return tuple(int.from_bytes(digest[i:i + 2], 'big') / 65536 * math.tau for i in (0, 2, 4))


def field_acceleration(force: dict, position, seconds: float, elapsed: float | None = None) -> tuple:
    """Acceleration in m/s² that one compiled force applies at ``position``.

    ``seconds`` is the time since the field's ``start_frame``; the caller decides
    whether the window is open. ``elapsed`` overrides the age of a moving front.
    """
    p = [float(a) - float(b) for a, b in zip(position, force['origin_m'])]
    axis, strength, radius = force['direction'], force['strength_mps2'], force['radius_m']
    distance = math.sqrt(sum(c * c for c in p))

    def fade(r):
        return max(0.0, 1.0 - r / radius) ** force['falloff'] if radius > 0 else 1.0

    shape = force['shape']
    if shape == 'uniform':
        w = strength * fade(distance)
        return tuple(w * c for c in axis)
    if shape == 'radial':
        if distance < 1e-9:
            return (0.0, 0.0, 0.0)
        if force['front_speed_mps'] > 0:
            front = force['front_speed_mps'] * (seconds if elapsed is None else elapsed)
            u = (distance - front) / (force['front_width_m'] / 2)
            w = strength * max(0.0, 1.0 - u * u) ** 2 * fade(distance)
        else:
            w = strength * fade(distance)
        return tuple(w * c / distance for c in p)
    if shape == 'vortex':
        t = (axis[1] * p[2] - axis[2] * p[1], axis[2] * p[0] - axis[0] * p[2], axis[0] * p[1] - axis[1] * p[0])
        r = math.sqrt(sum(c * c for c in t))           # distance from the axis
        if r < 1e-9:
            return (0.0, 0.0, 0.0)
        w = strength * fade(r)
        return tuple(w * c / r for c in t)
    # Divergence-free ABC flow: swirls without sources or sinks.
    k = math.tau / force['scale_m']
    drift = math.tau * force['freq_hz'] * seconds
    a, b, c = (phase + drift for phase in turbulence_phases(force['id']))
    x, y, z = (k * v for v in p)
    w = strength * fade(distance) / 2
    return (w * (math.sin(z + a) + math.cos(y + c)),
            w * (math.sin(x + b) + math.cos(z + a)),
            w * (math.sin(y + c) + math.cos(x + b)))


# ---- the brief -------------------------------------------------------------------
def _param(value, label):
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return number(value, -1e9, 1e9, label)
    if isinstance(value, str):
        return text(value, label, 256)
    require(isinstance(value, list) and len(value) <= 16, f'{label}: parameters are numbers, text or short lists')
    return [_param(v, label) for v in value]


def _layer(slot, raw):
    label = f'layer {slot}'
    fields(raw, ('builder', 'scale_m'), ('speed_mps', 'freq_hz', 'params', 'phases', 'inputs'), label)
    require(raw['builder'] in BUILDERS, f'{label}: builder is one of {", ".join(BUILDERS)}')
    scale = number(raw['scale_m'], 0, 1e4, f'{label}.scale_m')
    require(scale > 0, f'{label}: scale_m must be positive')
    params = raw.get('params', {})
    require(isinstance(params, dict) and len(params) <= 64, f'{label}: params must be a small object')
    out = {'builder': raw['builder'], 'scale_m': scale,
           'speed_mps': number(raw.get('speed_mps', 0), 0, 1e4, f'{label}.speed_mps'),
           'freq_hz': number(raw.get('freq_hz', 0), 0, 1e4, f'{label}.freq_hz'),
           'params': {text(k, f'{label}.param name', 64): _param(v, f'{label}.{k}') for k, v in params.items()}}
    if 'phases' in raw:
        require(isinstance(raw['phases'], list) and raw['phases'] and set(raw['phases']) <= set(PHASES),
                f'{label}: phases lists phase names')
        out['phases'] = [p for p in PHASES if p in raw['phases']]
    if 'inputs' in raw:
        require(isinstance(raw['inputs'], list), f'{label}: inputs lists slot numbers')
        out['inputs'] = sorted({integer(i, 1, 10, f'{label}.input') for i in raw['inputs']})
        require(slot not in out['inputs'], f'{label} cannot feed itself')
    return out


def _anchors(raw):
    fields(raw, (), ('emitter', 'colliders', 'targets'), 'anchors')
    out = {}
    if 'emitter' in raw:
        emitter = fields(raw['emitter'], ('object_id',), ('socket',), 'emitter')
        out['emitter'] = {k: text(v, f'emitter.{k}', 128) for k, v in emitter.items()}
    colliders = raw.get('colliders', [])
    require(isinstance(colliders, list) and len(colliders) <= 64, 'colliders is a list of at most 64')
    seen = set()
    for row in colliders:
        fields(row, ('object_id', 'hash'), label='collider')
        name = text(row['object_id'], 'collider.object_id', 128)
        require(name not in seen, 'Duplicate collider ' + name)
        seen.add(name)
        require(re.fullmatch(r'(sha256:)?[0-9a-f]{64}', str(row['hash'])) is not None,
                f'collider {name}: hash is the sha256 of its evaluated geometry')
    out['colliders'] = sorted(({'object_id': r['object_id'], 'hash': r['hash'].removeprefix('sha256:')}
                               for r in colliders), key=lambda r: r['object_id'])
    targets = raw.get('targets', [])
    require(isinstance(targets, list) and len(targets) <= 64, 'targets is a list of names')
    out['targets'] = [text(t, 'target', 128) for t in targets]
    return out


def _light_role(raw):
    fields(raw, ('casts_shadows', 'peak_kelvin_or_rgb', 'spill_radius_m', 'exposure_ev'), label='light_role')
    require(type(raw['casts_shadows']) is bool, 'casts_shadows must be true or false')
    color = raw['peak_kelvin_or_rgb']
    require(isinstance(color, dict) and len(color) == 1 and set(color) <= {'kelvin', 'rgb'},
            'peak_kelvin_or_rgb is {"kelvin": K} or {"rgb": [r, g, b]}')
    color = ({'kelvin': number(color['kelvin'], 1000, 40000, 'kelvin')} if 'kelvin' in color
             else {'rgb': vector(color['rgb'], 3, 0, 1, 'rgb')})
    ev = number(raw['exposure_ev'], -10, 16, 'exposure_ev')
    require(raw['casts_shadows'] or ev <= 0.05, 'A light brighter than 0.05 EV must cast shadows')
    radius = number(raw['spill_radius_m'], 0, 1e4, 'spill_radius_m')
    require(radius > 0, 'spill_radius_m must be positive')
    return {'casts_shadows': raw['casts_shadows'], 'peak_kelvin_or_rgb': color, 'spill_radius_m': radius,
            'exposure_ev': ev}


@dataclass(frozen=True)
class VFXBrief:
    data: dict = field(repr=False)

    @property
    def id(self):
        return self.data['id']

    @property
    def envelope(self):
        return PhaseEnvelope.from_dict(self.data['envelope'])

    @classmethod
    def from_dict(cls, raw):
        fields(raw, ('schema', 'id', 'driver', 'style_profile', 'scale_m', 'seed', 'time_span', 'layers'),
               ('anchors', 'light_role', 'omitted_layers', 'state_delta_out', 'phases', 'forces'), 'vfx brief')
        require(raw['schema'] == BRIEF_SCHEMA, f'Expected {BRIEF_SCHEMA}')
        require(isinstance(raw['id'], str) and ID_RE.match(raw['id']), 'id must match ^[a-z0-9][a-z0-9_-]{1,63}$')
        driver = text(raw['driver'], 'driver', 2000)
        require(driver.strip(), 'driver describes the physical cause in words')
        style = text(raw['style_profile'], 'style_profile', 80)
        require(style in STYLE_PROFILES or (style.startswith('custom:') and ID_RE.match(style[7:])),
                'style_profile is a known profile or custom:<id>')
        scale = number(raw['scale_m'], 0, 1e4, 'scale_m')
        require(scale > 0, 'scale_m must be positive')
        span = fields(raw['time_span'], ('start_frame', 'end_frame', 'fps_num', 'fps_den'), ('loop',), 'time_span')
        num, den = integer(span['fps_num'], 1, 1_000_000, 'fps_num'), integer(span['fps_den'], 1, 100_000, 'fps_den')
        rate = parse_fps(Fraction(num, den))
        phases = raw.get('phases', {})
        fields(phases, (), ('bounds', 'curves'), 'phases')
        env = PhaseEnvelope.build(span['start_frame'], span['end_frame'], phases.get('bounds'),
                                  phases.get('curves'), span.get('loop', False))
        require(isinstance(raw['layers'], dict) and raw['layers'], 'layers needs at least one slot')
        layers = {}
        for key, value in raw['layers'].items():
            require(isinstance(key, str) and key.isdigit() and 1 <= int(key) <= 10, 'Layer slots are "1".."10"')
            require(str(int(key)) == key, f'Write slot {key} without leading zeros')
            layers[key] = _layer(int(key), value)
        anchors = _anchors(raw.get('anchors', {}))
        forces = raw.get('forces', [])
        require(isinstance(forces, list) and len(forces) <= 16, 'forces is a list of at most 16 fields')
        forces = [_force(f, env.start, env.end) for f in forces]
        require(len({f['id'] for f in forces}) == len(forces), 'Force ids must be unique')
        role = _light_role(raw['light_role']) if 'light_role' in raw else None
        require('6' not in layers or role is not None, 'Layer 6 (interactive light) needs light_role')
        require(all(v['builder'] == 'light' for k, v in layers.items() if k == '6'), 'Layer 6 is built by "light"')
        omitted = raw.get('omitted_layers', {})
        require(isinstance(omitted, dict) and not set(omitted) & set(layers), 'A slot cannot be used and omitted')
        out = raw.get('state_delta_out')
        if out is not None:
            out = text(out, 'state_delta_out', 512)
            require(not out.startswith('/') and '..' not in out.split('/') and '\\' not in out and ':' not in out,
                    'state_delta_out is a relative path inside the project')
        data = ({'schema': BRIEF_SCHEMA, 'id': raw['id'], 'driver': driver, 'style_profile': style,
                    'scale_m': scale, 'seed': integer(raw['seed'], 0, 2 ** 32 - 1, 'seed'),
                    'fps_num': rate.num, 'fps_den': rate.den, 'envelope': env.to_dict(), 'layers': layers,
                    'anchors': anchors, 'light_role': role,
                    'omitted_layers': {str(k): text(v, 'omission reason', 400) for k, v in omitted.items()},
                    'state_delta_out': out})
        if forces:                  # absent when unused, so field-free recipes keep their hashes
            data['forces'] = forces
        return cls(data)


# ---- the graph -------------------------------------------------------------------
@dataclass(frozen=True)
class VFXGraph:
    data: dict = field(repr=False)

    def __getitem__(self, key):
        return self.data[key]

    @property
    def nodes(self):
        return self.data['nodes']

    def node(self, node_id):
        for row in self.data['nodes']:
            if row['id'] == node_id:
                return row
        raise KeyError(node_id)

    @property
    def envelope(self):
        return PhaseEnvelope.from_dict(self.data['envelope'])

    @property
    def sha256(self):
        return self.data['graph_sha256']

    def to_dict(self):
        return copy.deepcopy(self.data)

    def to_json(self):
        return canonical(self.data)

    @classmethod
    def from_dict(cls, value):
        require(isinstance(value, dict) and value.get('schema') == GRAPH_SCHEMA, f'Expected {GRAPH_SCHEMA}')
        body = {k: v for k, v in value.items() if k != 'graph_sha256'}
        require(value.get('graph_sha256') == sha256_of(body), 'VFX graph differs from its hash')
        return cls(copy.deepcopy(value))


def _order(layers):
    """Slots in dependency order (ties by slot number). Missing inputs are dropped."""
    needs = {}
    for key, layer in layers.items():
        slot = int(key)
        wanted = layer.get('inputs', DEFAULT_INPUTS.get(slot, ()))
        if 'inputs' in layer:
            missing = [i for i in wanted if str(i) not in layers]
            require(not missing, f'Layer {slot} reads missing layers {missing}')
        needs[slot] = sorted(i for i in wanted if str(i) in layers and i != slot)
    done, order = set(), []
    while len(order) < len(needs):
        ready = sorted(s for s in needs if s not in done and set(needs[s]) <= done)
        require(ready, 'Layer inputs form a cycle')
        order.append(ready[0])
        done.add(ready[0])
    return order, needs


def compile_recipe(brief, clock, style_profile=None) -> VFXGraph:
    """Deterministic graph for one brief on one shot clock.

    ``clock`` is a :class:`production_engine.time_contracts.FrameClock` or a
    mapping with ``fps``, ``start`` and ``end``.
    """
    if not isinstance(brief, VFXBrief):
        brief = VFXBrief.from_dict(brief)
    data = brief.data
    rate = parse_fps(clock['fps'])
    require((rate.num, rate.den) == (data['fps_num'], data['fps_den']),
            f'Effect runs at {data["fps_num"]}/{data["fps_den"]} fps but the clock is {rate.num}/{rate.den}')
    env = data['envelope']
    require(clock['start'] <= env['start_frame'] and env['end_frame'] <= clock['end'],
            f'Effect frames [{env["start_frame"]}, {env["end_frame"]}) leave the clock '
            f'[{clock["start"]}, {clock["end"]})')
    style = style_profile or {}
    cadence = (style.get('animation_rules') or {}).get('exposure_cadence', style.get('framerate_cadence', 'on-1s'))
    hold = STEPPED.get(cadence, 1)
    envelope_ = PhaseEnvelope.from_dict(env)
    order, needs = _order(data['layers'])
    identity = {slot: f'layer_{slot}_{data["layers"][str(slot)]["builder"]}' for slot in order}
    nodes, cues = [], []
    for slot in order:
        layer = data['layers'][str(slot)]
        node_id = identity[slot]
        phases = layer.get('phases', list(PHASES))
        spans = [envelope_._span(PHASES.index(p)) for p in phases]
        start = min(a for a, _ in spans)
        end = env['end_frame'] if 'residue' in phases else max(b for _, b in spans)
        if envelope_.loop:
            start, end = env['start_frame'], env['end_frame']
        require(end > start, f'Layer {slot} is active for no frames')
        node = {'id': node_id, 'layer': slot, 'role': LAYER_ROLES[slot], 'type': layer['builder'],
                'inputs': [identity[i] for i in needs[slot]], 'seed_derived': seed_for(data['seed'], node_id),
                'start_frame': start, 'end_frame': end, 'phases': phases,
                'params': {'scale_m': layer['scale_m'], 'speed_mps': layer['speed_mps'],
                           'freq_hz': layer['freq_hz'], **layer['params']}}
        if layer['builder'] == 'npr':
            node['params']['hold_frames'] = hold
        nodes.append(node)
        if layer['builder'] == 'audio_cue':
            cues.append({'id': node_id, 'start_frame': start, 'end_frame': end,
                         'gain_source': next((identity[i] for i in needs[slot] if i == 6), None),
                         'asset': node['params'].get('asset')})
    graph = {'schema': GRAPH_SCHEMA, 'brief_id': data['id'], 'brief_sha256': sha256_of(data),
             'driver': data['driver'], 'clock': {'fps_num': data['fps_num'], 'fps_den': data['fps_den']},
             'seed': data['seed'], 'scale_m': data['scale_m'],
             'style': {'profile': data['style_profile'], 'cadence': cadence, 'hold_frames': hold},
             'envelope': env, 'anchors': data['anchors'], 'light_role': data['light_role'], 'nodes': nodes,
             'audio_cues': cues, 'state_delta_out': data['state_delta_out']}
    if data.get('forces'):
        graph['forces'] = data['forces']
    graph['graph_sha256'] = sha256_of(graph)
    return VFXGraph(graph)


# ---- a director's effect intent --------------------------------------------------
# A creative score says what an effect is for and where it happens. Its ``recipe``
# says how it is built; everything else in the brief is derived from the intent.
_AUTHORED = ('light_role', 'forces', 'anchors', 'phases', 'omitted_layers', 'state_delta_out')
# Builders that stand somewhere when nothing else places them.
_PLACED_BUILDERS = ('geonodes', 'optical', 'npr', 'light')
# Render family of the shot's style -> recipe style profile.
_FAMILY_PROFILES = {'pbr': 'cinematic_pbr', 'stylized_pbr': 'cinematic_pbr', 'npr': 'stylized_npr',
                    'npr_cel': 'stylized_npr', 'stylized_voxel': 'voxel_brick', 'stylized_brick': 'voxel_brick'}


def brief_from_intent(intent: dict, *, fps, render_family: str | None = None) -> dict:
    """``vfx-brief/v1`` for a director's ``{brief_id, physical_intent, span_frames, ...}`` and its recipe.

    ``span_frames`` are half-open film frames. The effect stands at the centre of
    ``target_bounds_m`` and is as large as their longest side unless the recipe
    says otherwise. The seed follows from the id, so rescoring keeps the picture.
    """
    recipe = intent['recipe']
    fields(recipe, ('layers',), _AUTHORED + ('seed', 'scale_m', 'style_profile', 'loop'), 'vfx recipe')
    low, high = intent['target_bounds_m']['min'], intent['target_bounds_m']['max']
    require(all(a <= b for a, b in zip(low, high)), 'target_bounds_m: min exceeds max')
    centre = [(a + b) / 2 for a, b in zip(low, high)]
    scale = recipe.get('scale_m', max(b - a for a, b in zip(low, high)))
    require(isinstance(recipe['layers'], dict), 'vfx recipe.layers is an object of slots "1".."10"')
    emitter = (recipe.get('anchors') or {}).get('emitter')
    layers = copy.deepcopy(recipe['layers'])
    for layer in layers.values():
        if isinstance(layer, dict) and layer.get('builder') in _PLACED_BUILDERS and not emitter:
            params = layer.setdefault('params', {})
            if isinstance(params, dict):
                params.setdefault('origin_m', list(centre))
    style = recipe.get('style_profile') or _FAMILY_PROFILES.get(render_family,
                                                               'custom:' + str(intent['style_profile_id']))
    rate = parse_fps(fps)
    start, end = intent['span_frames']
    brief = {'schema': BRIEF_SCHEMA, 'id': intent['brief_id'], 'driver': intent['physical_intent'],
             'style_profile': style, 'scale_m': scale,
             # Kept below the creative score's numeric limit, so a compiled entry can be copied into one.
             'seed': recipe.get('seed', seed_for(0, str(intent['brief_id'])) % 100_000_000),
             'time_span': {'start_frame': start, 'end_frame': end, 'fps_num': rate.num, 'fps_den': rate.den},
             'layers': layers}
    if recipe.get('loop'):
        brief['time_span']['loop'] = recipe['loop']
    brief.update({k: copy.deepcopy(recipe[k]) for k in _AUTHORED if k in recipe})
    VFXBrief.from_dict(brief)
    return brief


# ---- an effect placed in a shot ----------------------------------------------------
# What a plan beat stores under ``physics.vfx``: the brief, where it sits on the film
# clock and which pinned caches its simulated layers stream.
def _relative(path, label):
    value = text(path, label, 512)
    parts = value.split('/')
    require(not value.startswith('/') and '..' not in parts and '\\' not in value and ':' not in value,
            f'{label} is a relative path inside the studio')
    return value


def scene_effect(raw) -> dict:
    """Validated ``{brief, caches, segment_start_frame, cadence}``.

    Brief frames are film frames; ``segment_start_frame`` is where this shot
    segment begins on that clock, so a cut keeps the effect's phase.
    """
    fields(raw, ('brief',), ('caches', 'segment_start_frame', 'cadence'), 'vfx entry')
    brief = VFXBrief.from_dict(raw['brief'])
    caches = raw.get('caches', {})
    require(isinstance(caches, dict) and len(caches) <= 10, 'vfx caches maps layer node ids to manifest paths')
    out = {'brief': copy.deepcopy(raw['brief']),
           'caches': {text(k, 'cache node id', 64): _relative(v, f'cache of {k}') for k, v in sorted(caches.items())},
           'segment_start_frame': integer(raw.get('segment_start_frame', 0), 0, MAX_FRAMES, 'segment_start_frame'),
           'cadence': raw.get('cadence', 'on-1s')}
    require(out['cadence'] in STEPPED, f'cadence is one of {", ".join(STEPPED)}')
    require(brief.id == out['brief']['id'], 'brief id changed')
    return out


def compile_scene_effect(entry: dict, fps) -> VFXGraph:
    """The graph for one placed effect. Every shot that shows it compiles the same graph."""
    brief = VFXBrief.from_dict(entry['brief'])
    end = brief.data['envelope']['end_frame']
    return compile_recipe(brief, {'fps': fps, 'start': 0, 'end': end},
                          {'framerate_cadence': entry.get('cadence', 'on-1s')})


def capabilities(graph: VFXGraph) -> list:
    """What a requirement may ask of a compiled effect."""
    out = {node['role'] for node in graph.nodes}
    out.add('anchored_effect' if graph['anchors'].get('emitter') else 'world_space_effect')
    role = graph['light_role']
    if role and role['casts_shadows'] and any(node['type'] == 'light' for node in graph.nodes):
        out.add('shadow_casting_light')
    return sorted(out)


def effect_revision(graph: VFXGraph, cache_digests: dict) -> str:
    """Changes when the recipe or any pinned cache changes. ``cache_digests``: node id -> manifest SHA-256."""
    return token({'algorithm': 'studio-vfx/v1', 'graph_sha256': graph.sha256,
                  'caches': {k: v for k, v in sorted(cache_digests.items())}})


def uncached_layers(graph: VFXGraph, paths: dict) -> list:
    """Simulated node ids that have no pinned cache."""
    return sorted(n['id'] for n in graph.nodes if n['type'] in SIMULATED_BUILDERS and n['id'] not in paths)


def effect_record(entry: dict, graph: VFXGraph, cache_digests: dict) -> dict:
    """One placed effect as the bake reports it and the renderer must reproduce it."""
    env = graph['envelope']
    return {'id': graph['brief_id'], 'revision': effect_revision(graph, cache_digests),
            'graph_sha256': graph.sha256, 'caches': dict(sorted(cache_digests.items())),
            'capabilities': capabilities(graph), 'start_frame': env['start_frame'], 'end_frame': env['end_frame'],
            'segment_start_frame': entry['segment_start_frame']}


def effects_loaded(baked: list, loaded: list) -> bool:
    """The renderer built exactly the effects the bake pinned, at the same revisions."""
    return ([(r['id'], r['revision']) for r in baked] == [(r.get('id'), r.get('revision')) for r in loaded]
            and all(r.get('nodes') for r in loaded))
