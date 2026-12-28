"""World contracts: bible, kit assets, zone residency and the story-time state track.

Pure Python in metres, right-handed Z-up. Blender assembly lives in
``world_engine/blender_backend.py``; nothing here touches ``bpy``.

``state-delta/v1`` is owned here and imported downward by physics, VFX and
editorial code, so every consumer reads the same door, prop and light state.
"""
import json
import math
import os
import re
import shutil
import tempfile
from fractions import Fraction
from pathlib import Path

from fabrication_engine.contracts import color, fields, identifier, integer, number, require, text, vector

BIBLE_SCHEMA = 'world-bible/v1'
KIT_SCHEMA = 'kit-asset/v1'
RESIDENCY_SCHEMA = 'zone-residency/v1'
DELTA_SCHEMA = 'state-delta/v1'

SPAN = 100_000.0
SNAP_DISTANCE_M = 0.001
MIN_TEXEL_RATIO = 0.85
CARDINAL = {'+X': (1, 0, 0), '-X': (-1, 0, 0), '+Y': (0, 1, 0), '-Y': (0, -1, 0), '+Z': (0, 0, 1),
            '-Z': (0, 0, -1)}
TRANSFORM_KINDS = ('actor', 'prop', 'kit', 'door')
RESIDUE_KINDS = ('debris', 'cloth_pose', 'decal')
LIGHT_STATES = ('on', 'off', 'dim')


def _rows(value, limit, label, minimum=0):
    require(isinstance(value, list) and minimum <= len(value) <= limit, f'{label}: expected {minimum}..{limit} items')
    return value


def _point(value, label):
    return [float(v) for v in vector(value, 3, -SPAN, SPAN, label)]


def _unit(value, label):
    v = _point(value, label)
    length = math.sqrt(sum(c * c for c in v))
    require(abs(length - 1) <= 1e-4, f'{label}: expected a unit vector')
    return v


def relative_uri(value, label):
    value = text(value, label, 512)
    require(not value.startswith('/') and '\\' not in value and ':' not in value and '..' not in value.split('/'),
            f'{label}: expected a relative path inside the project')
    return value


def _sha256(value, label):
    require(isinstance(value, str) and len(value) == 64 and all(c in '0123456789abcdef' for c in value),
            f'{label}: expected a lowercase SHA-256')
    return value


def _unique(rows, label):
    seen = set()
    for row in rows:
        require(row['id'] not in seen, f'Duplicate {label} id {row["id"]}')
        seen.add(row['id'])
    return rows


# ---- world bible -----------------------------------------------------------
def validate_world_bible(data):
    """The fixed facts every layer of a world is built against."""
    fields(data, ('schema', 'world_id', 'units', 'up', 'seed', 'scale_anchors_m', 'residency_budgets'),
           ('palette_refs', 'era_style_notes', 'biome_profiles', 'lighting_moods', 'weathering_defaults'),
           'world bible')
    require(data['schema'] == BIBLE_SCHEMA, f'Expected schema {BIBLE_SCHEMA}')
    require(data['units'] == 'metres' and data['up'] == 'Z', 'Worlds are authored in metres with Z up')
    anchors = data['scale_anchors_m']
    require(isinstance(anchors, dict) and 1 <= len(anchors) <= 64, 'Give 1..64 named scale anchors')
    budgets = fields(data['residency_budgets'], ('max_triangles', 'max_unique_meshes', 'max_tex_mb'),
                     label='residency budgets')
    palette = []
    for value in _rows(data.get('palette_refs', []), 64, 'palette'):
        color(value)
        palette.append(value)
    weathering = data.get('weathering_defaults', {})
    require(isinstance(weathering, dict) and all(type(v) in (int, float) and math.isfinite(v)
                                                 for v in weathering.values()), 'Weathering defaults are numbers')
    return {
        'schema': BIBLE_SCHEMA, 'world_id': identifier(data['world_id']), 'units': 'metres', 'up': 'Z',
        'seed': integer(data['seed'], 0, 2**63 - 1, 'seed'), 'palette_refs': palette,
        'era_style_notes': text(data['era_style_notes'], 'era_style_notes') if data.get('era_style_notes') else '',
        'scale_anchors_m': {identifier(k): float(number(v, 0.001, 10_000, f'scale anchor {k}'))
                            for k, v in anchors.items()},
        'biome_profiles': [identifier(v) for v in _rows(data.get('biome_profiles', []), 32, 'biomes')],
        'lighting_moods': [identifier(v) for v in _rows(data.get('lighting_moods', []), 32, 'moods')],
        'weathering_defaults': dict(weathering),
        'residency_budgets': {
            'max_triangles': integer(budgets['max_triangles'], 1, 200_000_000, 'max_triangles'),
            'max_unique_meshes': integer(budgets['max_unique_meshes'], 1, 100_000, 'max_unique_meshes'),
            'max_tex_mb': integer(budgets['max_tex_mb'], 1, 65_536, 'max_tex_mb')},
    }


# ---- kit assets --------------------------------------------------------------
def validate_kit_asset(data):
    """A modular piece: pitch, sockets, trim sheet and its collider."""
    fields(data, ('schema', 'kit_id', 'grid_pitch_m', 'height_m', 'sockets', 'trim_sheet', 'collider_mesh',
                  'mesh_uri'), ('lod_specs',), 'kit asset')
    require(data['schema'] == KIT_SCHEMA, f'Expected schema {KIT_SCHEMA}')
    sockets = []
    for raw in _rows(data['sockets'], 64, 'sockets', 1):
        fields(raw, ('id', 'local_pos_m', 'local_normal', 'cardinal_dir', 'compatible_tags'), label='socket')
        normal = _unit(raw['local_normal'], 'local_normal')
        require(raw['cardinal_dir'] in CARDINAL, 'cardinal_dir is one of +X -X +Y -Y +Z -Z')
        require(sum(a * b for a, b in zip(normal, CARDINAL[raw['cardinal_dir']])) > 0.999,
                f"Socket {raw['id']}: local_normal does not point along {raw['cardinal_dir']}")
        tags = [identifier(t) for t in _rows(raw['compatible_tags'], 16, 'compatible_tags', 1)]
        sockets.append({'id': identifier(raw['id']), 'local_pos_m': _point(raw['local_pos_m'], 'local_pos_m'),
                        'local_normal': normal, 'cardinal_dir': raw['cardinal_dir'], 'compatible_tags': tags})
    _unique(sockets, 'socket')

    sheet = fields(data['trim_sheet'], ('atlas_uri', 'strips', 'target_px_per_m', 'actual_px_per_m'),
                   label='trim sheet')
    target = float(number(sheet['target_px_per_m'], 8, 8192, 'target_px_per_m'))
    actual = float(number(sheet['actual_px_per_m'], 1, 16_384, 'actual_px_per_m'))
    require(actual >= MIN_TEXEL_RATIO * target,
            f'Trim sheet is too coarse: {actual:g} px/m is under {MIN_TEXEL_RATIO:.0%} of the {target:g} px/m target')
    strips = []
    for raw in _rows(sheet['strips'], 64, 'trim strips', 1):
        fields(raw, ('id', 'v0', 'v1', 'world_height_m'), label='trim strip')
        v0 = float(number(raw['v0'], 0, 1, 'v0'))
        v1 = float(number(raw['v1'], 0, 1, 'v1'))
        require(v1 > v0, 'Trim strip needs v1 above v0')
        strips.append({'id': identifier(raw['id']), 'v0': v0, 'v1': v1,
                       'world_height_m': float(number(raw['world_height_m'], 0.001, 100, 'world_height_m'))})
    _unique(strips, 'trim strip')

    lods = []
    for raw in _rows(data.get('lod_specs', []), 8, 'lod_specs'):
        fields(raw, ('level', 'max_triangles', 'from_distance_m'), label='lod spec')
        lods.append({'level': integer(raw['level'], 0, 7, 'lod level'),
                     'max_triangles': integer(raw['max_triangles'], 1, 5_000_000, 'max_triangles'),
                     'from_distance_m': float(number(raw['from_distance_m'], 0, 100_000, 'from_distance_m'))})
    for near, far in zip(lods, lods[1:]):
        require(far['level'] > near['level'] and far['from_distance_m'] > near['from_distance_m']
                and far['max_triangles'] <= near['max_triangles'], 'LODs must get farther and cheaper')

    return {'schema': KIT_SCHEMA, 'kit_id': identifier(data['kit_id']),
            'grid_pitch_m': float(number(data['grid_pitch_m'], 0.05, 50, 'grid_pitch_m')),
            'height_m': float(number(data['height_m'], 0.05, 100, 'height_m')), 'lod_specs': lods,
            'sockets': sockets,
            'trim_sheet': {'atlas_uri': relative_uri(sheet['atlas_uri'], 'atlas_uri'), 'strips': strips,
                           'target_px_per_m': target, 'actual_px_per_m': actual},
            'collider_mesh': relative_uri(data['collider_mesh'], 'collider_mesh'),
            'mesh_uri': relative_uri(data['mesh_uri'], 'mesh_uri')}


def _apply(matrix, point, direction=False):
    w = 0.0 if direction else 1.0
    return [sum(matrix[r][c] * point[c] for c in range(3)) + matrix[r][3] * w for r in range(3)]


def socket_graph(bays, kits):
    """Edges between bay sockets that physically meet; a touching but incompatible pair fails."""
    placed = []
    for bay in bays:
        kit = kits[bay['kit_asset_id']]
        by_id = {s['id']: s for s in kit['sockets']}
        for name in (bay['socket_a'], bay['socket_b']):
            require(name in by_id, f"Kit bay {bay['id']}: kit {kit['kit_id']} has no socket {name}")
        for socket in kit['sockets']:
            placed.append((bay['id'], socket, _apply(bay['transform_4x4'], socket['local_pos_m']),
                           _apply(bay['transform_4x4'], socket['local_normal'], direction=True)))
    cells, edges = {}, []
    for index, (bay_id, socket, position, normal) in enumerate(placed):
        key = tuple(math.floor(v / SNAP_DISTANCE_M) for v in position)
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for dz in (-1, 0, 1):
                    for other in cells.get((key[0] + dx, key[1] + dy, key[2] + dz), ()):
                        o_bay, o_socket, o_position, o_normal = placed[other]
                        if o_bay == bay_id or math.dist(position, o_position) > SNAP_DISTANCE_M:
                            continue
                        where = f"{o_bay}.{o_socket['id']} / {bay_id}.{socket['id']}"
                        require(set(socket['compatible_tags']) & set(o_socket['compatible_tags']),
                                'Incompatible sockets meet: ' + where)
                        require(sum(a * b for a, b in zip(normal, o_normal)) < -0.999,
                                'Meeting sockets must face each other: ' + where)
                        edges.append({'a': f"{o_bay}.{o_socket['id']}", 'b': f"{bay_id}.{socket['id']}"})
        cells.setdefault(key, []).append(index)
    return sorted(edges, key=lambda e: (e['a'], e['b']))


# ---- zone residency ----------------------------------------------------------
def _zone_box(zone):
    xs, ys = [p[0] for p in zone['polygon_xy_m']], [p[1] for p in zone['polygon_xy_m']]
    return (min(xs), min(ys), zone['z_min_m']), (max(xs), max(ys), zone['z_max_m'])


def _inside_zone(point, zone):
    if not zone['z_min_m'] <= point[2] <= zone['z_max_m']:
        return False
    x, y, inside = point[0], point[1], False
    polygon = zone['polygon_xy_m']
    for (ax, ay), (bx, by) in zip(polygon, polygon[1:] + polygon[:1]):
        if (ay > y) != (by > y) and x < ax + (y - ay) * (bx - ax) / (by - ay):
            inside = not inside
    return inside


def _cross(a, b):
    return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]


def _normalise(v, label):
    length = math.sqrt(sum(c * c for c in v))
    require(length > 1e-9, label)
    return [c / length for c in v]


def frustum_planes(camera):
    """Six inward planes ``(normal, offset)`` with ``dot(n, p) + offset >= 0`` inside."""
    fields(camera, ('position_m', 'target_m', 'fov_h_deg', 'fov_v_deg'), ('up', 'near_m', 'far_m'), 'camera')
    eye = _point(camera['position_m'], 'camera position')
    forward = _normalise([t - e for t, e in zip(_point(camera['target_m'], 'camera target'), eye)],
                         'Camera target equals its position')
    up = _point(camera.get('up', [0, 0, 1]), 'camera up')
    right = _cross(forward, up)
    if math.sqrt(sum(c * c for c in right)) < 1e-6:        # looking straight up or down
        right = _cross(forward, [0.0, 1.0, 0.0])
    right = _normalise(right, 'Camera up is parallel to the view')
    top = _cross(right, forward)
    near = float(number(camera.get('near_m', 0.05), 0.001, 100, 'near_m'))
    far = float(number(camera.get('far_m', 500.0), 0.1, SPAN, 'far_m'))
    require(far > near, 'far_m must exceed near_m')
    half_h = math.radians(float(number(camera['fov_h_deg'], 1, 179, 'fov_h_deg'))) / 2
    half_v = math.radians(float(number(camera['fov_v_deg'], 1, 179, 'fov_v_deg'))) / 2

    def through(normal, point):
        return normal, -sum(n * p for n, p in zip(normal, point))

    side = [through([math.sin(half) * f + s * math.cos(half) * a for f, a in zip(forward, axis)], eye)
            for axis, half in ((right, half_h), (top, half_v)) for s in (1, -1)]
    return side + [through(forward, [e + near * f for e, f in zip(eye, forward)]),
                   through([-f for f in forward], [e + far * f for e, f in zip(eye, forward)])]


def _visible(zone, planes):
    """Conservative: a zone is rejected only when one plane has every corner outside it."""
    corners = [(x, y, z) for x, y in zone['polygon_xy_m'] for z in (zone['z_min_m'], zone['z_max_m'])]
    return not any(all(sum(n * c for n, c in zip(normal, p)) + offset < 0 for p in corners)
                   for normal, offset in planes)


def _shadow_reaches(caster, receiver, sun_dir, reach):
    """Whether the caster's box, swept away from the sun, ever overlaps the receiver's box.

    Rooms that only share a face do not count: the overlap must have some volume.
    """
    (a_lo, a_hi), (b_lo, b_hi) = _zone_box(caster), _zone_box(receiver)
    start, end = 0.0, reach
    for axis in range(3):
        velocity = -sun_dir[axis]
        low, high = b_lo[axis] - a_hi[axis], b_hi[axis] - a_lo[axis]     # offsets that overlap
        if abs(velocity) < 1e-9:
            if low > -1e-6 or high < 1e-6:
                return False
            continue
        t0, t1 = sorted((low / velocity, high / velocity))
        start, end = max(start, t0), min(end, t1)
    return end - start > 1e-9


def _box_distance(point, zone):
    low, high = _zone_box(zone)
    return math.sqrt(sum(max(l - p, 0.0, p - h) ** 2 for p, l, h in zip(point, low, high)))


def solve_zone_residency(assembly, camera_frustum, active_portals=(), sun_dir=None, reflection_probes=(),
                         portal_depth=2, shadow_reach_m=200.0):
    """Split zones into what a shot must link, what only lights it, and what it can drop.

    ``sun_dir`` points from the scene towards the sun. ``active_portals`` are the
    portal ids that are open in this shot.
    """
    zones = assembly['zones']
    require(zones, 'The world has no activity zones to solve')
    by_id = {z['id']: z for z in zones}
    require(len(by_id) == len(zones), 'Duplicate zone id')
    portal_depth = integer(portal_depth, 0, 16, 'portal_depth')
    planes = frustum_planes(camera_frustum)
    reasons = {z['id']: 'camera frustum' for z in zones if _visible(z, planes)}

    eye = camera_frustum['position_m']
    frontier = [z['id'] for z in zones if _inside_zone(eye, z)]
    for name in frontier:
        reasons[name] = 'holds the camera'
    opened, seen = set(active_portals), set(frontier)
    for depth in range(1, portal_depth + 1):
        reached = []
        for name in frontier:
            for portal in set(by_id[name]['portals']) & opened:
                for other in zones:
                    if other['id'] not in seen and portal in other['portals']:
                        seen.add(other['id'])
                        reached.append(other['id'])
                        reasons.setdefault(other['id'], f'open portal {portal}, depth {depth}')
        frontier = reached
    primary = set(reasons)

    indirect = {}
    if sun_dir is not None:
        sun = _normalise(_point(sun_dir, 'sun_dir'), 'sun_dir is zero')
        for zone in zones:
            if zone['id'] not in primary:
                hit = next((p for p in sorted(primary)
                            if _shadow_reaches(zone, by_id[p], sun, shadow_reach_m)), None)
                if hit:
                    indirect[zone['id']] = f'casts sun shadow into {hit}'
    for probe in reflection_probes:
        fields(probe, ('id', 'position_m', 'radius_m'), label='reflection probe')
        centre = _point(probe['position_m'], 'probe position')
        radius = float(number(probe['radius_m'], 0.1, 10_000, 'probe radius_m'))
        if not any(_box_distance(centre, by_id[p]) <= radius for p in primary):
            continue
        for zone in zones:
            if zone['id'] not in primary and _box_distance(centre, zone) <= radius:
                indirect.setdefault(zone['id'], f"seen by reflection probe {probe['id']}")

    order = [z['id'] for z in zones]
    return {'schema': RESIDENCY_SCHEMA,
            'primary_zones': [z for z in order if z in primary],
            'indirect_zones': [z for z in order if z in indirect],
            'culled_zones': [z for z in order if z not in primary and z not in indirect],
            'reasons': {**{k: reasons[k] for k in primary}, **indirect}}


# ---- state-delta/v1 ----------------------------------------------------------
def _fps(value):
    require(isinstance(value, str) and value.count('/') == 1, 'fps_rational looks like "24000/1001"')
    top, bottom = value.split('/')
    require(top.isdigit() and bottom.isdigit() and int(bottom) > 0, 'fps_rational needs positive integers')
    rate = Fraction(int(top), int(bottom))
    require(1 <= rate <= 240, 'Frame rate is 1..240')
    return rate


def _transform(row):
    fields(row, ('entity_id', 'kind', 'pos_m', 'quat_wxyz'), ('vel_mps', 'omega_rps', 'attached_to'), 'transform')
    require(row['kind'] in TRANSFORM_KINDS, f'Transform kind is one of {TRANSFORM_KINDS}')
    quat = [float(v) for v in vector(row['quat_wxyz'], 4, -1.001, 1.001, 'quat_wxyz')]
    require(abs(math.sqrt(sum(v * v for v in quat)) - 1) <= 1e-4, 'quat_wxyz must be a unit quaternion')
    attached = row.get('attached_to')
    return {'entity_id': text(row['entity_id'], 'entity_id', 160), 'kind': row['kind'],
            'pos_m': _point(row['pos_m'], 'pos_m'), 'quat_wxyz': quat,
            'vel_mps': _point(row.get('vel_mps', [0, 0, 0]), 'vel_mps'),
            'omega_rps': _point(row.get('omega_rps', [0, 0, 0]), 'omega_rps'),
            'attached_to': None if attached is None else text(attached, 'attached_to', 160)}


def _joint(row):
    fields(row, ('id', 'angle_rad', 'open_frac'), label='joint')
    return {'id': text(row['id'], 'joint id', 160),
            'angle_rad': float(number(row['angle_rad'], -100, 100, 'angle_rad')),
            'open_frac': float(number(row['open_frac'], 0, 1, 'open_frac'))}


def _prop(row):
    fields(row, ('id', 'state_tag', 'damaged_frac'), label='prop state')
    return {'id': text(row['id'], 'prop id', 160), 'state_tag': identifier(row['state_tag']),
            'damaged_frac': float(number(row['damaged_frac'], 0, 1, 'damaged_frac'))}


def _residue(row):
    fields(row, ('id', 'kind', 'artifact_uri', 'sha256'), label='sim residue')
    require(row['kind'] in RESIDUE_KINDS, f'Residue kind is one of {RESIDUE_KINDS}')
    return {'id': text(row['id'], 'residue id', 160), 'kind': row['kind'],
            'artifact_uri': relative_uri(row['artifact_uri'], 'artifact_uri'),
            'sha256': _sha256(row['sha256'], 'residue sha256')}


def _decal(row):
    fields(row, ('id', 'surface_id', 'pos_m', 'normal', 'size_m', 'material'), label='decal')
    return {'id': text(row['id'], 'decal id', 160), 'surface_id': text(row['surface_id'], 'surface_id', 160),
            'pos_m': _point(row['pos_m'], 'decal pos_m'), 'normal': _unit(row['normal'], 'decal normal'),
            'size_m': [float(v) for v in vector(row['size_m'], 2, 0.001, 100, 'decal size_m')],
            'material': identifier(row['material'])}


def _light(row):
    fields(row, ('id', 'state'), ('level',), 'light state')
    require(row['state'] in LIGHT_STATES, f'Light state is one of {LIGHT_STATES}')
    level = float(number(row.get('level', 0.0 if row['state'] == 'off' else 1.0), 0, 1, 'light level'))
    require((row['state'] != 'off' or level == 0) and (row['state'] != 'dim' or 0 < level < 1)
            and (row['state'] != 'on' or level == 1), f"Light level {level} contradicts state {row['state']}")
    return {'id': text(row['id'], 'light id', 160), 'state': row['state'], 'level': level}


def _deformation(row):
    fields(row, ('id', 'artifact_uri', 'sha256'), label='deformation')
    return {'id': text(row['id'], 'deformation id', 160),
            'artifact_uri': relative_uri(row['artifact_uri'], 'artifact_uri'),
            'sha256': _sha256(row['sha256'], 'deformation sha256')}


# channel -> (validator, identity key)
CHANNELS = {
    'transforms': (_transform, 'entity_id'),
    'joints_and_doors': (_joint, 'id'),
    'prop_states': (_prop, 'id'),
    'sim_residues': (_residue, 'id'),
    'decals': (_decal, 'id'),
    'lights': (_light, 'id'),
    'deformations': (_deformation, 'id'),
}
ID_CHANNELS = ('spawned', 'removed')


def validate_state_delta(data):
    fields(data, ('schema', 'source_shot_id', 'end_frame', 'fps_rational'), tuple(CHANNELS) + ID_CHANNELS,
           'state delta')
    require(data['schema'] == DELTA_SCHEMA, f'Expected schema {DELTA_SCHEMA}')
    _fps(data['fps_rational'])
    out = {'schema': DELTA_SCHEMA, 'source_shot_id': text(data['source_shot_id'], 'source_shot_id', 160),
           'end_frame': integer(data['end_frame'], 0, 10**9, 'end_frame'), 'fps_rational': data['fps_rational']}
    for channel, (check, key) in CHANNELS.items():
        rows = [check(row) for row in _rows(data.get(channel, []), 4096, channel)]
        names = [row[key] for row in rows]
        require(len(set(names)) == len(names), f'{channel}: one state per id')
        out[channel] = rows
    for channel in ID_CHANNELS:
        names = [text(v, channel, 160) for v in _rows(data.get(channel, []), 4096, channel)]
        require(len(set(names)) == len(names), f'{channel}: duplicate id')
        out[channel] = names
    require(not set(out['spawned']) & set(out['removed']), 'An id cannot be both spawned and removed')
    return out


class StoryTrack:
    """One ordered story-time event track per scene.

    Shots are windows onto it, so two angles on the same instant always read the
    same door, prop and light state. Times are exact rational seconds.
    """

    def __init__(self, scene_id):
        self.scene_id = identifier(scene_id)
        self._events = []

    @staticmethod
    def _time(value):
        require(isinstance(value, (int, str, Fraction)) and not isinstance(value, bool),
                'Story time is an integer, a "num/den" string or a Fraction, never a float')
        try:
            t = Fraction(value)
        except (ValueError, ZeroDivisionError):
            require(False, f'Invalid story time {value!r}')
        require(t >= 0, 'Story time starts at zero')
        return t

    def add(self, at, channel, row):
        require(channel in CHANNELS or channel in ID_CHANNELS, 'Unknown state channel')
        t = self._time(at)
        if channel in ID_CHANNELS:
            name, value = text(row, channel, 160), None
        else:
            check, key = CHANNELS[channel]
            value = check(row)
            name = value[key]
        self._events.append((t, len(self._events), channel, name, value))

    def apply(self, delta, at):
        """Seed this track with the state another shot or scene ended on."""
        delta = validate_state_delta(delta)
        for channel in CHANNELS:
            for row in delta[channel]:
                self.add(at, channel, row)
        for channel in ID_CHANNELS:
            for name in delta[channel]:
                self.add(at, channel, name)

    def state_at(self, at):
        """The latest value of every entity at ``at``; later insertions win ties."""
        limit = self._time(at)
        state = {channel: {} for channel in CHANNELS}
        lifecycle = {}
        for t, _, channel, name, value in sorted(self._events, key=lambda e: (e[0], e[1])):
            if t > limit:
                break
            if channel in ID_CHANNELS:
                lifecycle[name] = channel
            else:
                state[channel][name] = value
        out = {channel: [dict(rows[k]) for k in sorted(rows)] for channel, rows in state.items()}
        for channel in ID_CHANNELS:
            out[channel] = sorted(k for k, v in lifecycle.items() if v == channel)
        return out

    def snapshot(self, shot_id, start, frames, fps_rational):
        """The ``state-delta/v1`` record on the last frame of a shot window."""
        integer(frames, 1, 10**7, 'frames')
        end = self._time(start) + Fraction(frames - 1) / _fps(fps_rational)
        return validate_state_delta({'schema': DELTA_SCHEMA, 'source_shot_id': shot_id, 'end_frame': frames - 1,
                                     'fps_rational': fps_rational, **self.state_at(end)})


# ---- publication -------------------------------------------------------------
ASSEMBLY_SCHEMA = 'world-assembly/v1'
MANIFEST_NAME = 'world_assembly.json'
LEAF_TEXTURE_PX = 512


def _run_blender(base):
    from blender_runtime import run_managed
    run_managed(Path(__file__).with_name('blender_backend.py'), [str(base)], project_dir=base,
                timeout_s=3600, log_path=base / 'blender.log')


def _stage_resources(plan, root, staging, budget_mb):
    """Copy every pinned input into the staging folder and generate the leaf cards."""
    from PIL import Image
    import numpy as np
    from .assembly_plan import pin_files, sha256
    from .terrain_env import leaf_alpha

    cards = {key: record.pop('leaf_card') for key, record in plan['materials'].items() if 'leaf_card' in record}
    habits = {card['habit']: card['seed'] for key, card in cards.items()
              if 'base_color_tex' not in plan['materials'][key]['textures']}
    pins = pin_files(plan, root, budget_mb, extra_texels=len(habits) * LEAF_TEXTURE_PX**2)
    (staging / 'resources').mkdir()
    staged = {}
    for name, digest in pins['files'].items():
        staged[name] = f'resources/{digest}{Path(name).suffix.lower()}'
        shutil.copyfile(Path(root) / name, staging / staged[name])
        require(sha256((staging / staged[name]).read_bytes()) == digest, f'World resource changed mid-build: {name}')
    for record in plan['materials'].values():
        record['textures'] = {key: staged[name] for key, name in record['textures'].items()}
    if plan['sky'] and plan['sky']['kind'] == 'hdri':
        plan['sky'] = {**plan['sky'], 'path': staged[plan['sky']['path']]}
    for light in plan['lights']:
        if 'ies_path' in light:
            light['ies_path'] = staged[light['ies_path']]
    for habit, seed in habits.items():
        pixels = np.round(np.clip(leaf_alpha(habit, seed, LEAF_TEXTURE_PX), 0, 1) * 255).astype(np.uint8)
        Image.fromarray(pixels[::-1].copy()).save(staging / f'resources/leaf_{habit}.png')   # PNG rows run top down
    for key, card in cards.items():
        if card['habit'] in habits:
            plan['materials'][key]['textures']['base_color_tex'] = f"resources/leaf_{card['habit']}.png"
        plan['materials'][key]['alpha'] = True
    return pins


def _world_sockets(instances, kits):
    result = []
    for piece in instances:
        for socket in kits[piece['kit_asset_id']]['sockets']:
            normal = _apply(piece['transform_4x4'], socket['local_normal'], direction=True)
            length = math.sqrt(sum(c * c for c in normal))
            result.append({'id': f"{piece['id']}.{socket['id']}", 'kit_asset_id': piece['kit_asset_id'],
                           'pos_m': [round(v, 6) for v in _apply(piece['transform_4x4'], socket['local_pos_m'])],
                           'normal': [round(c / length, 6) for c in normal],
                           'compatible_tags': socket['compatible_tags']})
    return result


def publish_world(bible, out_dir, *, root, terrain=None, shell=None, kits=None, kit_meshes=None, dressing=None,
                  item_meshes=None, scatters=(), heroes=(), weathering=None, vistas=None, materials=None,
                  assemble=None, registry=None, source_license='unspecified'):
    """Build ``masters/world_<id>/`` once, atomically, and register it as immutable.

    ``root`` is the project folder that texture, HDRI and IES paths are relative
    to. ``assemble(staging_dir)`` defaults to headless Blender. ``registry`` is an
    ``AssetRegistry``; ``None`` uses the one under ``root`` and ``False`` skips it.
    """
    from .assembly_plan import build_plan, canonical, sha256

    bible = validate_world_bible(bible)
    kits = {name: validate_kit_asset(record) for name, record in (kits or {}).items()}
    require(all(name == record['kit_id'] for name, record in kits.items()), 'Kit keys must equal their kit_id')
    graph = socket_graph((shell or {}).get('kit_bays', []), kits)
    world = f"world_{bible['world_id']}"
    # The registry's ID rule, checked before an expensive Blender run rather than after it.
    require(re.fullmatch(r'[a-z][a-z0-9_]{0,63}', world),
            'world_id must be lowercase letters, digits or underscores, at most 58 characters')
    masters = Path(out_dir).resolve() / 'masters'
    final = masters / world
    require(not final.exists(), f'{world} is already published; worlds are immutable, so use a new world_id')
    plan = build_plan(bible, terrain=terrain, shell=shell, kits=kits, kit_meshes=kit_meshes, dressing=dressing,
                      item_meshes=item_meshes, scatters=scatters, heroes=heroes, weathering=weathering,
                      vistas=vistas, materials=materials)

    masters.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=f'.{world}-', dir=masters))
    try:
        pins = _stage_resources(plan, root, staging, bible['residency_budgets']['max_tex_mb'])
        encoded = canonical(plan)
        (staging / 'plan.json').write_bytes(encoded)
        (assemble or _run_blender)(staging)

        blend = staging / f'{world}.blend'
        require(blend.is_file(), 'Blender did not write the world master')
        data = blend.read_bytes()
        require(data[:7] == b'BLENDER', 'The world master is not an uncompressed .blend')
        audit = json.loads((staging / 'report.json').read_text(encoding='utf-8'))
        require(audit.get('plan_sha256') == sha256(encoded), 'Blender assembled a different plan')
        for key in ('objects', 'carriers', 'lights'):
            require(audit.get(key) == len(plan[key]), f'Assembled {key} count differs from the plan')
        require(audit.get('nav_hidden') is True, 'NAV_COLLISION must be hidden from renders')

        layers = {}
        for row in plan['objects']:
            layers[row['layer']] = layers.get(row['layer'], 0) + 1
        for row in plan['carriers']:
            layers[row['layer']] = layers.get(row['layer'], 0) + len(row['points']['variants'])
        manifest = {
            'schema': ASSEMBLY_SCHEMA, 'world_id': bible['world_id'], 'units': 'metres', 'up': 'Z',
            'seed': bible['seed'], 'blend': {'name': blend.name, 'sha256': sha256(data), 'bytes': len(data)},
            'plan_sha256': audit['plan_sha256'], 'source_files': pins['files'], 'texture_mb': pins['texture_mb'],
            'collections': plan['collections'], 'layer_counts': layers, 'stats': plan['stats'],
            'zones': plan['zones'], 'levels': (shell or {}).get('levels', []),
            'openings': (shell or {}).get('openings', []), 'bounds_m': (shell or {}).get('bounds_m'),
            'kit_instances': plan['kit_instances'], 'mounts': plan['mounts'],
            'grading': list(terrain.pads) if terrain is not None else [],
            'footfall_cues': plan['footfall_cues'],
            'forms': [f['id'] for f in (shell or {}).get('evidence', {}).get('forms', [])],
            'reconstruction': (shell or {}).get('reconstruction'), 'sockets': _world_sockets(plan['kit_instances'], kits),
            'socket_graph': graph, 'lights': plan['lights'], 'materials': sorted(plan['materials']),
            'sky': plan['sky'], 'mist': plan['mist'], 'blender': audit.get('blender'),
        }
        (staging / MANIFEST_NAME).write_bytes(canonical(manifest) + b'\n')
        # Textures, HDRI and IES profiles are packed into the .blend, so staged copies go too.
        published = {MANIFEST_NAME, 'plan.json', blend.name}
        for leftover in staging.iterdir():            # logs, reports and broker scratch are not the world
            if leftover.name not in published:
                shutil.rmtree(leftover) if leftover.is_dir() else leftover.unlink()
        os.rename(staging, final)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise

    if registry is not False:
        try:
            if registry is None:
                from production_engine.asset_registry import AssetRegistry
                registry = AssetRegistry(root)
            names = (MANIFEST_NAME, 'plan.json', f'{world}.blend')
            registry.register_asset(
                world, {name: final / name for name in names}, source_license=source_license,
                provenance={'kind': 'world', 'immutable': True, 'directory': str(final)},
                tags=('world', 'immutable'), epistemic_tag='authored',
                revision_id=sha256((final / MANIFEST_NAME).read_bytes())[:12], alias=None)
        except BaseException:
            shutil.rmtree(final, ignore_errors=True)  # an unregistered master would block a retry
            raise
    return manifest


def load_world(directory):
    """Read a published world, refusing a changed master."""
    from .assembly_plan import sha256
    directory = Path(directory)
    manifest = json.loads((directory / MANIFEST_NAME).read_text(encoding='utf-8'))
    require(manifest.get('schema') == ASSEMBLY_SCHEMA, f'Expected schema {ASSEMBLY_SCHEMA}')
    name = manifest['blend']['name']
    require(Path(name).name == name, 'Unsafe master file name')
    require(sha256((directory / name).read_bytes()) == manifest['blend']['sha256'], 'World master changed')
    return manifest
