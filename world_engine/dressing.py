"""W4 dressing: six deterministic grammars over a metric, raycast world.

The director supplies a ``dressing-kit/v1`` of rights-reviewed items and names
where each grammar applies. Python places them: grounded to the collision
geometry within 1 mm, never intersecting each other or the architecture, out of
actor paths and hero-face sight lines. The same seed always gives the same set.
"""
import hashlib
import json
import math

import numpy as np

from fabrication_engine.contracts import fields, identifier, integer, number, require, vector

from . import grounding as grounding_cards

KIT_SCHEMA = 'dressing-kit/v1'
RESULT_SCHEMA = 'dressing-result/v1'
GRAMMARS = ('shelf_row', 'table_cluster', 'edge_accumulate', 'wall_grid', 'beam_hang', 'biome_scatter')
HUNG_GRAMMARS = ('wall_grid', 'beam_hang')
GROUND_TOLERANCE_M = 0.001
CONTACT_SLACK_M = 0.0005       # surfaces may touch; this much overlap is not a collision
EYE_BAND_M = (1.2, 1.8)
SUPPORTING_SW, HERO_SW, SUPPORTING_DISTANCE_M = 0.08, 0.25, 10.0
MAX_PLACEMENTS = 20_000
STRIDE_M = 0.7
_CELL = 1.0


def _sha(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def _v(value, label, n=3, limit=100_000):
    return [float(x) for x in vector(value, n, -limit, limit, label)]


def _range(value, lo, hi, label):
    a, b = vector(value, 2, lo, hi, label)
    require(a <= b, f'{label} is reversed')
    return float(a), float(b)


def validate_kit(data):
    fields(data, ('schema', 'id', 'items'), label='dressing kit')
    require(data['schema'] == KIT_SCHEMA, f'Expected schema {KIT_SCHEMA}')
    require(isinstance(data['items'], list) and 1 <= len(data['items']) <= 128, 'Give 1..128 kit items')
    items = {}
    for raw in data['items']:
        fields(raw, ('id', 'size_m'), ('weight', 'tags', 'variants', 'tints'), 'dressing item')
        name = identifier(raw['id'])
        require(name not in items, f'Duplicate dressing item {name}')
        items[name] = {'id': name, 'size_m': [float(v) for v in vector(raw['size_m'], 3, 0.001, 100, 'size_m')],
                       'weight': float(number(raw.get('weight', 1.0), 0.001, 1000, 'weight')),
                       'tags': [identifier(t) for t in raw.get('tags', [])],
                       'variants': integer(raw.get('variants', 1), 1, 64, 'variants'),
                       'tints': integer(raw.get('tints', 1), 1, 256, 'tints')}
    return {'schema': KIT_SCHEMA, 'id': identifier(data['id']), 'items': items}


# ---- oriented boxes ----------------------------------------------------------
def rotation(yaw, pitch=0.0, roll=0.0):
    cz, sz = math.cos(yaw), math.sin(yaw)
    cy, sy = math.cos(pitch), math.sin(pitch)
    cx, sx = math.cos(roll), math.sin(roll)
    z = np.array([[cz, -sz, 0], [sz, cz, 0], [0, 0, 1]])
    y = np.array([[cy, 0, sy], [0, 1, 0], [-sy, 0, cy]])
    x = np.array([[1, 0, 0], [0, cx, -sx], [0, sx, cx]])
    return z @ y @ x


def box_of(placement):
    """``(centre, axes-as-columns, half extents)`` of a placement resting on its base centre."""
    axes = rotation(placement['yaw_rad'], *placement.get('tilt_rad', (0.0, 0.0)))
    half = np.asarray(placement['size_m'], float) / 2
    return np.asarray(placement['pos_m'], float) + axes[:, 2] * half[2], axes, half


def boxes_overlap(a, b, slack=CONTACT_SLACK_M):
    """Separating-axis test for two oriented boxes; touching within ``slack`` is not overlap."""
    (ca, aa, ha), (cb, ab, hb) = a, b
    candidates = [aa[:, i] for i in range(3)] + [ab[:, i] for i in range(3)]
    candidates += [np.cross(aa[:, i], ab[:, j]) for i in range(3) for j in range(3)]
    offset = cb - ca
    for axis in candidates:
        length = np.linalg.norm(axis)
        if length < 1e-9:
            continue
        axis = axis / length
        reach = np.abs(axis @ aa) @ ha + np.abs(axis @ ab) @ hb
        if abs(offset @ axis) >= reach - slack:
            return False
    return True


def box_hits_triangles(box, triangles, slack=GROUND_TOLERANCE_M):
    """Whether any world triangle enters the box shrunk by ``slack`` (so resting contact passes)."""
    centre, axes, half = box
    half = half - slack
    if not len(triangles) or (half <= 0).any():
        return False
    t = (np.asarray(triangles, float) - centre) @ axes          # into the box frame
    alive = np.ones(len(t), bool)
    for k in range(3):
        alive &= (t[:, :, k].min(1) < half[k]) & (t[:, :, k].max(1) > -half[k])
    if not alive.any():
        return False
    t = t[alive]
    edges = np.stack([t[:, 1] - t[:, 0], t[:, 2] - t[:, 1], t[:, 0] - t[:, 2]], 1)
    normal = np.cross(edges[:, 0], edges[:, 1])
    inside = np.abs(np.einsum('ij,ij->i', normal, t[:, 0])) < np.abs(normal) @ half
    for e in range(3):
        for k in range(3):
            unit = np.zeros(3)
            unit[k] = 1
            axis = np.cross(np.broadcast_to(unit, (len(t), 3)), edges[:, e])
            projected = np.einsum('ij,ikj->ik', axis, t)
            radius = np.abs(axis) @ half
            usable = np.linalg.norm(axis, axis=1) > 1e-9
            inside &= ~usable | ((projected.min(1) < radius) & (projected.max(1) > -radius))
    return bool(inside.any())


# ---- transactional placement state -------------------------------------------
class DressingState:
    """Placements in a spatial grid, with nested undo transactions."""

    def __init__(self):
        self.placements = {}
        self._grid = {}
        self._journal = []

    @staticmethod
    def _bounds(box):
        centre, axes, half = box
        reach = np.abs(axes) @ half
        return centre - reach, centre + reach

    def _cells(self, box):
        lo, hi = self._bounds(box)
        first, last = np.floor(lo / _CELL).astype(int), np.floor(hi / _CELL).astype(int)
        return [(i, j, k) for i in range(first[0], last[0] + 1) for j in range(first[1], last[1] + 1)
                for k in range(first[2], last[2] + 1)]

    def collides(self, box, ignore=()):
        near = set()
        for cell in self._cells(box):
            near |= self._grid.get(cell, set())
        return any(boxes_overlap(box, box_of(self.placements[name])) for name in sorted(near - set(ignore)))

    def _insert(self, placement):
        self.placements[placement['id']] = placement
        for cell in self._cells(box_of(placement)):
            self._grid.setdefault(cell, set()).add(placement['id'])

    def _delete(self, name):
        placement = self.placements.pop(name)
        for cell in self._cells(box_of(placement)):
            self._grid[cell].discard(name)
        return placement

    def add(self, placement):
        require(placement['id'] not in self.placements, 'Duplicate placement ' + placement['id'])
        require(len(self.placements) < MAX_PLACEMENTS, 'Dressing budget exceeded')
        self._insert(placement)
        if self._journal:
            self._journal[-1].append(('add', placement['id']))

    def remove(self, name):
        require(name in self.placements, 'Unknown placement ' + name)
        placement = self._delete(name)
        if self._journal:
            self._journal[-1].append(('remove', placement))

    def push(self):
        self._journal.append([])

    def commit(self):
        require(self._journal, 'No open transaction')
        done = self._journal.pop()
        if self._journal:
            self._journal[-1].extend(done)

    def rollback(self):
        require(self._journal, 'No open transaction')
        for action, value in reversed(self._journal.pop()):
            if action == 'add':
                self._delete(value)
            else:
                self._insert(value)

    def ordered(self):
        return [self.placements[k] for k in sorted(self.placements)]

    def fingerprint(self):
        return _sha(self.ordered())


# ---- the world the grammars see ----------------------------------------------
def _point_segment(p, a, b):
    ab = b - a
    t = 0.0 if not ab @ ab else min(max((p - a) @ ab / (ab @ ab), 0.0), 1.0)
    return float(np.linalg.norm(p - (a + ab * t)))


def _inside_polygon(x, y, polygon):
    inside = False
    for (ax, ay), (bx, by) in zip(polygon, polygon[1:] + polygon[:1]):
        if (ay > y) != (by > y) and x < ax + (y - ay) * (bx - ax) / (by - ay):
            inside = not inside
    return inside


class _Context:
    def __init__(self, bvh, keep_out, obstacles, paths, path_clearance, camera, hero_faces):
        self.bvh = bvh
        self.keep_out = []
        for raw in keep_out:
            fields(raw, ('polygon_xy_m', 'z_min_m', 'z_max_m'), ('id',), 'keep-out volume')
            require(len(raw['polygon_xy_m']) >= 3, 'Keep-out polygons need three corners')
            self.keep_out.append(([_v(p, 'keep-out point', 2) for p in raw['polygon_xy_m']],
                                  float(raw['z_min_m']), float(raw['z_max_m'])))
        self.obstacles = []
        for raw in obstacles:
            fields(raw, ('pos_m', 'size_m', 'yaw_rad'), ('id', 'tilt_rad'), 'obstacle')
            self.obstacles.append(box_of(raw))
        self.paths = [[np.asarray(_v(p, 'path point'), float) for p in path] for path in paths]
        self.path_clearance = float(number(path_clearance, 0, 10, 'path_clearance_m'))
        self.camera = None
        self.faces = []
        if camera is not None:
            fields(camera, ('position_m', 'target_m', 'fov_v_deg'), ('fov_h_deg',), 'camera')
            self.camera = {'position_m': _v(camera['position_m'], 'camera position'),
                           'target_m': _v(camera['target_m'], 'camera target'),
                           'fov_v_deg': float(number(camera['fov_v_deg'], 1, 170, 'fov_v_deg'))}
        for raw in hero_faces:
            fields(raw, ('pos_m', 'clear_radius_m'), label='hero face')
            require(self.camera is not None, 'Hero-face clearance needs the camera')
            self.faces.append((np.asarray(_v(raw['pos_m'], 'face position')),
                               float(number(raw['clear_radius_m'], 0.01, 5, 'clear_radius_m'))))

    def down(self, x, y, z, reach):
        """The first upward-facing surface at or below ``z``."""
        for distance, index in self.bvh.hits((x, y, z), (0, 0, -1), reach):
            if self.bvh.normal[index][2] > 0.2:
                return z - distance, index
        return None

    def rest(self, x, y, z, yaw, size, reach=1.0, level=True):
        """Height and support of a footprint, or None unless every corner bears within 1 mm."""
        centre = self.down(x, y, z, reach)
        if centre is None:
            return None
        height, index = centre
        if level:
            c, s = math.cos(yaw), math.sin(yaw)
            for u, v in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
                du, dv = u * size[0] * 0.49, v * size[1] * 0.49
                corner = self.down(x + c * du - s * dv, y + s * du + c * dv, height + 0.05, 0.1)
                if corner is None or abs(corner[0] - height) > GROUND_TOLERANCE_M:
                    return None
        tag = self.bvh.tags[index]
        n = self.bvh.normal[index]
        return height, {'layer': tag['layer'], 'object': tag.get('object'), 'normal': [round(float(v), 4) for v in n]}, tag.get('zone_id'), n

    def blocked(self, placement, state, on_path=False, bedded=False):
        """The reason a placement is unusable, or None."""
        box = box_of(placement)
        centre, axes, half = box
        lo, hi = DressingState._bounds(box)
        for polygon, z0, z1 in self.keep_out:
            if lo[2] < z1 and hi[2] > z0 and _inside_polygon(centre[0], centre[1], polygon):
                return 'keep_out'
        if state.collides(box):
            return 'overlap'
        if any(boxes_overlap(box, other) for other in self.obstacles):
            return 'obstacle'
        near = self.bvh.query_box(lo, hi)
        if bedded:       # scatter settles into the ground it lies on; built things still stop it
            near = [i for i in near if self.bvh.tags[i]['layer'] != 'W0']
        if box_hits_triangles(box, self.bvh.tri[near]):
            return 'architecture'
        if not on_path and self.paths:
            radius = math.hypot(half[0], half[1]) + self.path_clearance
            flat = centre[:2]
            for path in self.paths:
                for a, b in zip(path, path[1:]):
                    if lo[2] < max(a[2], b[2]) + 1.9 and hi[2] > min(a[2], b[2]) + 0.02 \
                            and _point_segment(flat, a[:2], b[:2]) < radius:
                        return 'actor_path'
        if self.faces:
            eye = np.asarray(self.camera['position_m'])
            reach = float(np.linalg.norm(half))
            for face, clear in self.faces:
                to_face, to_item = face - eye, centre - eye
                df, di = np.linalg.norm(to_face), np.linalg.norm(to_item)
                if df < 1e-6 or di < 1e-6:
                    continue
                angle = math.acos(min(max(float(to_face @ to_item / (df * di)), -1.0), 1.0))
                if angle < math.atan2(clear, df) + math.atan2(min(reach, di), di):
                    return 'hero_face'
        return None


# ---- W4 to W3 promotion ------------------------------------------------------
def promotion(placement, cameras, hero_distance_m=2.5, actor_contact=False, story_override=False):
    """Tier by screen size, camera distance, contact and story (plan rule 3.1)."""
    centre = box_of(placement)[0]
    height = placement['size_m'][2]
    screen, distance = 0.0, math.inf
    for camera in cameras:
        d = float(np.linalg.norm(centre - np.asarray(camera['position_m'], float)))
        distance = min(distance, d)
        screen = max(screen, height / (2 * max(d, 1e-3) * math.tan(math.radians(camera['fov_v_deg']) / 2)))
    reasons = [name for name, hit in (('screen_height', screen >= HERO_SW), ('camera_distance',
               distance <= hero_distance_m), ('actor_contact', actor_contact), ('story_override', story_override)) if hit]
    if reasons:
        tier, layer = 'HERO', 'W3'
    elif screen >= SUPPORTING_SW or distance <= SUPPORTING_DISTANCE_M:
        tier, layer = 'SUPPORTING', 'W3'
        reasons = ['screen_height' if screen >= SUPPORTING_SW else 'camera_distance']
    else:
        tier, layer = 'AMBIENT', 'W4'
    extra = {'dedicated_uv': True, 'bevel_m': 0.006 if tier == 'HERO' else 0.004} if layer == 'W3' else {
        'dedicated_uv': False, 'bevel_m': 0.0}
    return {**placement, 'layer': layer, 'tier': tier, 'promotion_reasons': reasons,
            'screen_height': round(min(screen, 100.0), 5),
            'min_camera_distance_m': None if math.isinf(distance) else round(distance, 4),
            **extra}


# ---- grammars ----------------------------------------------------------------
class _Rule:
    def __init__(self, raw, kit, seed):
        self.raw = raw
        self.id = identifier(raw['id'])
        self.items = [kit['items'][identifier(n)] if identifier(n) in kit['items'] else None for n in raw['items']]
        require(self.items and None not in self.items, f'Rule {self.id} names items missing from the kit')
        self.rng = np.random.default_rng([seed, int.from_bytes(hashlib.sha256(self.id.encode()).digest()[:4], 'big')])
        self.count = integer(raw['count'], 1, MAX_PLACEMENTS, 'count')
        self.min_count = integer(raw.get('min_count', 1), 0, self.count, 'min_count')
        self.scale = _range(raw.get('scale_range', [1, 1]), 0.05, 20, 'scale_range')
        self.on_path = bool(raw.get('allow_on_path', False))
        self.made = 0
        self.rejected = {}

    def pick(self, items=None):
        items = items or self.items
        weights = np.array([i['weight'] for i in items])
        return items[int(self.rng.choice(len(items), p=weights / weights.sum()))]

    def size(self, item):
        scale = float(self.rng.uniform(*self.scale))
        return scale, [round(v * scale, 6) for v in item['size_m']]

    def record(self, item, scale, size, pos, yaw, support, zone, tilt=(0.0, 0.0)):
        # A hung or wall-mounted item rests on nothing below it, so it casts no contact card there.
        shadow = 0.0 if self.raw['grammar'] in HUNG_GRAMMARS else round(math.hypot(size[0], size[1]) * 0.6, 4)
        return {'id': f'{self.id}.{self.made:04d}', 'rule': self.id, 'item': item['id'],
                'pos_m': [round(float(v), 6) for v in pos], 'yaw_rad': round(float(yaw), 6),
                'tilt_rad': [round(float(v), 6) for v in tilt], 'scale': round(scale, 6), 'size_m': size,
                'support': support, 'zone_id': zone, 'layer': 'W4', 'tier': 'AMBIENT',
                'variant_idx': int(self.rng.integers(item['variants'])),
                'tint_id': int(self.rng.integers(item['tints'])),
                'grounding': {'contact_shadow_radius_m': shadow,
                              'dirt_blend_m': round(min(size[2] * 0.15, 0.08), 4)}}

    def place(self, record, context, state):
        if record is None:
            self.rejected['unsupported'] = self.rejected.get('unsupported', 0) + 1
            return False
        reason = context.blocked(record, state, self.on_path, bool(record.get('instanced')))
        if reason:
            self.rejected[reason] = self.rejected.get(reason, 0) + 1
            return False
        state.add(record)
        self.made += 1
        return True

    def grounded(self, item, scale, size, x, y, z, yaw, context, level=True, reach=1.0):
        hit = context.rest(x, y, z, yaw, size, reach, level)
        if hit is None:
            return None
        height, support, zone, _ = hit
        return self.record(item, scale, size, (x, y, height), yaw, support, zone)


def _shelf_row(rule, context, state):
    p = fields(rule.raw['plank'], ('start_m', 'end_m', 'depth_m'), label='plank')
    start, end = np.asarray(_v(p['start_m'], 'plank start')), np.asarray(_v(p['end_m'], 'plank end'))
    require(abs(start[2] - end[2]) < 1e-6, 'A shelf plank is level')
    length = float(np.linalg.norm(end - start))
    require(length > 0.01, 'Plank has no length')
    along = (end - start) / length
    across = np.array([-along[1], along[0], 0.0])
    depth = float(number(p['depth_m'], 0.02, 3, 'plank depth_m'))
    gap = _range(rule.raw.get('gap_m', [0.01, 0.04]), 0, 2, 'gap_m')
    yaw = math.atan2(along[1], along[0])
    order = rule.raw.get('order', 'mixed')
    require(order in ('mixed', 'grouped'), 'Shelf order is mixed or grouped')
    cursor, failures = 0.0, 0
    while rule.made < rule.count and failures < 8:
        # Grouped shelves fill one item kind at a time, in the order given.
        item = (rule.items[min(rule.made * len(rule.items) // rule.count, len(rule.items) - 1)]
                if order == 'grouped' else rule.pick())
        scale, size = rule.size(item)
        jitter = float(rule.rng.uniform(*gap))
        if cursor + size[0] > length + 1e-9 or size[1] > depth:
            failures += 1
            continue
        slack = (depth - size[1]) / 2
        point = start + along * (cursor + size[0] / 2) + across * float(rule.rng.uniform(-slack, slack)) * 0.9
        record = rule.grounded(item, scale, size, point[0], point[1], start[2] + 0.02, yaw, context, reach=0.05)
        if rule.place(record, context, state):
            cursor += size[0] + jitter
            failures = 0
        else:
            cursor += max(gap[1], size[0] / 2)
            failures += 1


def _table_cluster(rule, context, state):
    t = fields(rule.raw['table'], ('polygon_xy_m', 'z_m'), label='table')
    polygon = [_v(q, 'table corner', 2) for q in t['polygon_xy_m']]
    require(len(polygon) >= 3, 'Table top needs three corners')
    top = float(number(t['z_m'], -1000, 1000, 'table z_m'))
    centre = np.mean(polygon, axis=0) if 'center_xy_m' not in rule.raw else np.asarray(
        _v(rule.raw['center_xy_m'], 'cluster centre', 2))
    radius = float(number(rule.raw.get('radius_m', 0.5), 0.02, 10, 'radius_m'))
    inset = float(number(rule.raw.get('inset_m', 0.03), 0, 1, 'inset_m'))
    anchor = identifier(rule.raw['anchor']) if 'anchor' in rule.raw else None
    anchors = [i for i in rule.items if i['id'] == anchor]
    require(anchor is None or anchors, 'The anchor must be one of the rule items')
    others = [i for i in rule.items if i['id'] != anchor] or rule.items

    def fits(x, y, yaw, size):
        c, s = math.cos(yaw), math.sin(yaw)
        for u, v in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
            du, dv = u * (size[0] / 2 + inset), v * (size[1] / 2 + inset)
            if not _inside_polygon(x + c * du - s * dv, y + s * du + c * dv, polygon):
                return False
        return True

    for attempt in range(rule.count * 40):
        if rule.made >= rule.count:
            break
        first = anchors and rule.made == 0 and attempt < 8
        item = anchors[0] if first else rule.pick(others)
        scale, size = rule.size(item)
        yaw = float(rule.rng.uniform(-math.pi, math.pi))
        r = 0.0 if first and attempt == 0 else radius * math.sqrt(rule.rng.random())
        a = rule.rng.uniform(0, 2 * math.pi)
        x, y = centre[0] + r * math.cos(a), centre[1] + r * math.sin(a)
        if not fits(x, y, yaw, size):
            rule.rejected['off_table'] = rule.rejected.get('off_table', 0) + 1
            continue
        rule.place(rule.grounded(item, scale, size, x, y, top + 0.02, yaw, context, reach=0.05), context, state)


def _sample_mask_weight(terrain, x, y):
    """Return a positive litter-accumulation weight from W0 moisture & cavity masks (1.0 when absent)."""
    if terrain is None or not hasattr(terrain, 'masks'):
        return 1.0
    try:
        origin = getattr(terrain, 'origin_xy_m', (0.0, 0.0))
        cell = float(getattr(terrain, 'cell_size_m', 1.0))
        moisture = terrain.masks.get('moisture')
        curvature = terrain.masks.get('mean_curvature')
        ref = moisture if moisture is not None else curvature
        if ref is None:
            return 1.0
        h, w = ref.shape
        cx = int(min(max(round((x - origin[0]) / max(cell, 1e-6)), 0), w - 1))
        cy = int(min(max(round((y - origin[1]) / max(cell, 1e-6)), 0), h - 1))
        weight = 1.0
        if moisture is not None:
            m_val = float(moisture[cy, cx])
            weight *= 0.35 + max(0.0, min(m_val, 2.0))
        if curvature is not None:
            # Concave troughs (negative curvature) trap more litter and silt.
            c_val = float(curvature[cy, cx])
            weight *= 0.5 + max(0.0, min(-c_val * 2.0 + 0.5, 1.5))
        return max(0.05, weight)
    except (IndexError, TypeError, ValueError):
        return 1.0


def _edge_accumulate(rule, context, state, terrain=None):
    edges = []
    for raw in rule.raw['edges']:
        fields(raw, ('a_m', 'b_m', 'inward'), label='edge')
        a, b = np.asarray(_v(raw['a_m'], 'edge start')), np.asarray(_v(raw['b_m'], 'edge end'))
        inward = np.asarray(_v(raw['inward'], 'edge inward'))
        require(np.linalg.norm(b - a) > 0.05 and abs(np.linalg.norm(inward) - 1) < 1e-4
                and abs(inward @ (b - a)) < 1e-4 * np.linalg.norm(b - a) and abs(inward[2]) < 1e-6,
                'An edge needs length and a horizontal unit normal pointing into the room')
        edges.append((a, b, inward))
    require(edges, 'edge_accumulate needs edges')
    lengths = np.array([np.linalg.norm(b - a) for a, b, _ in edges])
    spread = float(number(rule.raw.get('spread_m', 0.12), 0, 2, 'spread_m'))
    corner = float(number(rule.raw.get('corner_bias', 0.6), 0, 1, 'corner_bias'))
    use_masks = terrain is not None and bool(getattr(terrain, 'masks', None))
    for _ in range(rule.count * 40):
        if rule.made >= rule.count:
            break
        a, b, inward = edges[int(rule.rng.choice(len(edges), p=lengths / lengths.sum()))]
        u = rule.rng.random()
        if rule.rng.random() < corner:        # litter collects where walls meet
            u = 0.5 - 0.5 * math.copysign(abs(2 * u - 1) ** 0.35, 0.5 - u)
        item = rule.pick()
        scale, size = rule.size(item)
        yaw = math.atan2(b[1] - a[1], b[0] - a[0]) + float(rule.rng.uniform(-0.6, 0.6))
        half = (abs(size[0] * math.sin(yaw - math.atan2(b[1] - a[1], b[0] - a[0])))
                + abs(size[1] * math.cos(yaw - math.atan2(b[1] - a[1], b[0] - a[0])))) / 2
        point = a + (b - a) * u + inward * (half + 0.002 + float(rule.rng.random() ** 2) * spread)
        if use_masks:
            w = _sample_mask_weight(terrain, float(point[0]), float(point[1]))
            # Rejection-accept against normalized mask weight so wet/concave spots collect more litter.
            if rule.rng.random() > min(1.0, w / 2.0):
                rule.rejected['mask_dry'] = rule.rejected.get('mask_dry', 0) + 1
                continue
        rule.place(rule.grounded(item, scale, size, point[0], point[1], a[2] + 0.1, yaw, context, reach=0.3),
                   context, state)


def _wall_grid(rule, context, state):
    w = fields(rule.raw['wall'], ('origin_m', 'u_axis', 'normal', 'width_m', 'height_m'), label='wall')
    origin = np.asarray(_v(w['origin_m'], 'wall origin'))
    u_axis, normal = np.asarray(_v(w['u_axis'], 'u_axis')), np.asarray(_v(w['normal'], 'wall normal'))
    require(abs(np.linalg.norm(u_axis) - 1) < 1e-4 and abs(np.linalg.norm(normal) - 1) < 1e-4
            and abs(u_axis @ normal) < 1e-4 and abs(u_axis[2]) < 1e-6 and abs(normal[2]) < 1e-6,
            'u_axis and normal are horizontal unit vectors at right angles')
    width = float(number(w['width_m'], 0.1, 500, 'width_m'))
    height = float(number(w['height_m'], 0.1, 100, 'height_m'))
    cell = [float(v) for v in vector(rule.raw.get('cell_m', [0.6, 0.6]), 2, 0.05, 20, 'cell_m')]
    exclusions = [_v(e, 'opening exclusion', 4) for e in rule.raw.get('exclusions_uv_m', [])]
    eye = bool(rule.raw.get('eye_line', True))
    slots = []
    for i in range(int(width // cell[0])):
        for j in range(int(height // cell[1])):
            u = (width - int(width // cell[0]) * cell[0]) / 2 + (i + 0.5) * cell[0]
            v = (j + 0.5) * cell[1]
            if not eye or EYE_BAND_M[0] <= v <= EYE_BAND_M[1]:
                slots.append((u, v))
    rule.rng.shuffle(slots)
    # The item's local -Y is its back, so it faces out along the wall normal.
    yaw = math.atan2(normal[0], -normal[1])
    for u, v in slots:
        if rule.made >= rule.count:
            break
        item = rule.pick()
        scale, size = rule.size(item)
        low, high = v - size[2] / 2, v + size[2] / 2
        if size[0] > cell[0] or size[2] > cell[1] or any(
                u - size[0] / 2 < x1 and u + size[0] / 2 > x0 and low < y1 and high > y0
                for x0, y0, x1, y1 in exclusions):
            rule.rejected['opening'] = rule.rejected.get('opening', 0) + 1
            continue
        face = origin + u_axis * u + np.array([0, 0, v])
        bearing = True
        gaps = []
        for du, dv in ((0, 0), (-0.45, -0.45), (0.45, -0.45), (0.45, 0.45), (-0.45, 0.45)):
            start = face + u_axis * du * size[0] + np.array([0, 0, dv * size[2]]) + normal * 0.05
            found = context.bvh.hits(start, -normal, 0.1)
            if not found:
                bearing = False
                break
            gaps.append(found[0][0] - 0.05)
        record = None
        if bearing and max(gaps) - min(gaps) <= GROUND_TOLERANCE_M:
            index = context.bvh.hits(face + normal * 0.05, -normal, 0.1)[0][1]
            tag = context.bvh.tags[index]
            position = face - normal * gaps[0] + normal * (size[1] / 2) - np.array([0, 0, size[2] / 2])
            record = rule.record(item, scale, size, position, yaw,
                                 {'layer': tag['layer'], 'object': tag.get('object'),
                                  'normal': [round(float(v), 4) for v in normal]},
                                 tag.get('zone_id'))
        rule.place(record, context, state)


def _beam_hang(rule, context, state):
    anchors = [_v(a, 'hang anchor') for a in rule.raw['anchors_m']]
    require(anchors, 'beam_hang needs anchors')
    drop = _range(rule.raw.get('drop_m', [0.0, 0.3]), 0, 20, 'drop_m')
    clearance = float(number(rule.raw.get('floor_clearance_m', 2.1), 0, 20, 'floor_clearance_m'))
    for x, y, z in anchors:
        if rule.made >= rule.count:
            break
        item = rule.pick()
        scale, size = rule.size(item)
        above = context.bvh.hits((x, y, z), (0, 0, 1), 30.0)
        below = context.down(x, y, z, 30.0)
        record = None
        if above and below is not None:
            ceiling = z + above[0][0]
            floor = below[0]
            length = float(rule.rng.uniform(*drop))
            bottom = ceiling - length - size[2]
            if bottom - floor >= clearance - 1e-9:
                tag = context.bvh.tags[above[0][1]]
                record = rule.record(item, scale, size, (x, y, bottom), rule.rng.uniform(-math.pi, math.pi),
                                     {'layer': tag['layer'], 'object': tag.get('object'), 'normal': [0.0, 0.0, -1.0]},
                                     tag.get('zone_id'))
                record.update(anchor_m=[x, y, round(ceiling, 6)], drop_m=round(length, 6))
        rule.place(record, context, state)


def _floating(record, context):
    """Whether any base corner hangs visibly above the ground under it."""
    centre, axes, half = box_of(record)
    limit = max(0.02, record['size_m'][2] * 0.1)
    for u, v in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
        corner = centre + axes @ (half * np.array([u, v, -1]))
        under = context.down(corner[0], corner[1], corner[2] + 0.5, 2.0)
        if under is None or corner[2] - under[0] > limit:
            return True
    return False


def _biome_scatter(rule, context, state, terrain):
    from .terrain_env import scatter_points
    require(terrain is not None, 'biome_scatter needs the terrain field')
    spec = dict(rule.raw.get('scatter', {}))
    largest = max(max(i['size_m'][:2]) for i in rule.items) * rule.scale[1]
    spec.setdefault('min_spacing_m', max(largest, 0.05))
    spec.update(count=rule.count, variants=max(i['variants'] for i in rule.items),
                tints=max(i['tints'] for i in rule.items), scale_range=list(rule.scale))
    tilt = float(number(rule.raw.get('max_tilt_deg', 30), 0, 45, 'max_tilt_deg'))
    for point in scatter_points(terrain, spec, int(rule.rng.integers(2**31))):
        item = rule.pick()
        size = [round(v * point['scale'], 6) for v in item['size_m']]
        x, y, z = point['pos_m']
        hit = context.down(x, y, z + 0.05, 0.2)
        record = None
        # Only the terrain itself: scatter never lands on roofs, floors or props.
        if hit is not None and context.bvh.tags[hit[1]]['layer'] == 'W0':
            normal = context.bvh.normal[hit[1]]
            local = rotation(-point['yaw_rad']) @ normal
            limit = math.radians(tilt)
            lean = (max(-limit, min(limit, math.atan2(local[0], local[2]))),
                    max(-limit, min(limit, -math.asin(max(-1.0, min(1.0, local[1]))))))
            record = rule.record(item, point['scale'], size, (x, y, hit[0]), point['yaw_rad'],
                                 {'layer': 'W0', 'object': 'terrain'}, context.bvh.tags[hit[1]].get('zone_id'), lean)
            record.update(variant_idx=point['variant_idx'] % item['variants'],
                          tint_id=point['tint_id'] % item['tints'], instanced=True)
            if _floating(record, context):
                record = None
        rule.place(record, context, state)


_COMMON = ('id', 'grammar', 'items', 'count')
_OPTIONAL = ('min_count', 'scale_range', 'allow_on_path')
_GRAMMAR_FIELDS = {
    'shelf_row': (('plank',), ('gap_m', 'order')),
    'table_cluster': (('table',), ('anchor', 'center_xy_m', 'radius_m', 'inset_m')),
    'edge_accumulate': (('edges',), ('spread_m', 'corner_bias')),
    'wall_grid': (('wall',), ('cell_m', 'exclusions_uv_m', 'eye_line')),
    'beam_hang': (('anchors_m',), ('drop_m', 'floor_clearance_m')),
    'biome_scatter': ((), ('scatter', 'max_tilt_deg')),
}
_GRAMMARS = {'shelf_row': _shelf_row, 'table_cluster': _table_cluster, 'edge_accumulate': _edge_accumulate,
             'wall_grid': _wall_grid, 'beam_hang': _beam_hang}


def footprints(paths, bvh):
    """Alternating footfalls along each actor path, on the ground, for scuffs and dust cues."""
    marks = []
    for number_, path in enumerate(paths):
        points = [np.asarray(p, float) for p in path]
        travelled, side, carry = 0.0, 1, 0.0
        for a, b in zip(points, points[1:]):
            length = float(np.linalg.norm(b - a))
            if length < 1e-9:
                continue
            step = carry
            while step < length:
                along = (b - a) / length
                p = a + along * step + np.array([-along[1], along[0], 0]) * 0.09 * side
                hit = bvh.surface_z_at(float(p[0]), float(p[1]), z_hint=float(p[2]))
                if hit:
                    marks.append({'path': number_, 'pos_m': hit['hit_pos_m'],
                                  'layer': hit['layer'], 'zone_id': hit['zone_id'],
                                  'yaw_rad': round(math.atan2(along[1], along[0]), 6),
                                  'foot': 'left' if side > 0 else 'right',
                                  'distance_m': round(travelled + step, 4)})
                side = -side
                step += STRIDE_M
            carry = step - length
            travelled += length
    return marks


_TARGET_FIELD = {'edge_accumulate': 'edges', 'wall_grid': 'wall', 'beam_hang': 'anchors_m', 'table_cluster': 'table'}


def _fill_target(raw, targets):
    """Give a rule without a hand-written target the discovered one; hand-written always wins."""
    field = _TARGET_FIELD.get(raw['grammar'])
    if field is None or field in raw:
        return raw
    if field == 'edges':
        value = [{k: e[k] for k in ('a_m', 'b_m', 'inward')} for e in targets['edges']]
    elif field == 'anchors_m':
        value = targets['anchors_m']
    else:
        rows = targets['walls' if field == 'wall' else 'tables']
        size = (lambda r: r['width_m']) if field == 'wall' else (lambda r: np.ptp(r['polygon_xy_m'], axis=0).prod())
        keys = ('origin_m', 'u_axis', 'normal', 'width_m', 'height_m') if field == 'wall' else ('polygon_xy_m', 'z_m')
        value = {k: max(rows, key=size)[k] for k in keys} if rows else None
    require(value, f"Rule {raw.get('id')} has no '{field}' and the shell offers none")
    return {**raw, field: value}


def dress(kit, rules, bvh, *, seed=0, terrain=None, keep_out=(), obstacles=(), actor_paths=(), path_clearance_m=0.35,
          camera=None, hero_faces=(), extra_cameras=(), hero_distance_m=2.5, actor_contacts=(), story_overrides=(),
          hand_overrides=(), shell=None, framing=None, grounding=None):
    """Run every rule in order and return the replayable dressing result.

    ``bvh`` is the collision world (``navmesh.NavBVH``). ``hand_overrides`` are
    the director's persistent edits to placement ids: move, turn or remove.
    With ``shell``, rules that name no target use discovered ones. ``framing``
    (``{'item': id}``) adds foreground props for ``camera``.
    ``grounding`` switches ``contact_shadows``, ``base_dirt``, ``footprints`` and
    ``wear`` on or off; all are on unless the director turns one off.
    """
    kit = validate_kit(kit)
    seed = integer(seed, 0, 2**63 - 1, 'seed')
    require(isinstance(rules, list) and 1 <= len(rules) <= 256, 'Give 1..256 dressing rules')
    switches = dict.fromkeys(('contact_shadows', 'base_dirt', 'footprints', 'wear'), True)
    given = fields(grounding or {}, (), tuple(switches), 'grounding switches')
    require(all(isinstance(v, bool) for v in given.values()), 'Grounding switches are true or false')
    switches.update(given)
    context = _Context(bvh, keep_out, obstacles, actor_paths, path_clearance_m, camera, hero_faces)
    state = DressingState()
    seen, report = set(), []
    targets = discover_dressing_targets(shell) if shell is not None else None
    for raw in rules:
        require(isinstance(raw, dict) and raw.get('grammar') in GRAMMARS, f'Grammar is one of {GRAMMARS}')
        if targets is not None:
            raw = _fill_target(raw, targets)
        required, optional = _GRAMMAR_FIELDS[raw['grammar']]
        fields(raw, _COMMON + required, _OPTIONAL + optional, raw['grammar'])
        rule = _Rule(raw, kit, seed)
        require(rule.id not in seen, f'Duplicate dressing rule {rule.id}')
        seen.add(rule.id)
        state.push()
        if raw['grammar'] == 'biome_scatter':
            _biome_scatter(rule, context, state, terrain)
        elif raw['grammar'] == 'edge_accumulate':
            _edge_accumulate(rule, context, state, terrain)
        else:
            _GRAMMARS[raw['grammar']](rule, context, state)
        if rule.made < rule.min_count:
            state.rollback()
            require(False, f'Rule {rule.id} placed {rule.made} of at least {rule.min_count}; '
                           f'rejections: {rule.rejected or "no candidate fitted"}')
        state.commit()
        report.append({'id': rule.id, 'grammar': raw['grammar'], 'placed': rule.made, 'rejected': rule.rejected})

    if framing is not None:
        fields(framing, ('item',), ('distance_m', 'side_offset_frac'), 'framing')
        require(camera is not None, 'Foreground framing needs a camera')
        require('fg_frame' not in seen, 'The rule id fg_frame is reserved for framing')
        made = place_foreground_framing(kit, framing['item'], camera, bvh, seed=seed, context=context, state=state,
                                        **{k: v for k, v in framing.items() if k != 'item'})
        report.append({'id': 'fg_frame', 'grammar': 'table_cluster', 'placed': len(made), 'rejected': {}})

    edited = set()
    for raw in hand_overrides:
        fields(raw, ('id',), ('remove', 'pos_m', 'yaw_rad'), 'hand override')
        name = raw['id']
        require(name in state.placements, f'Hand override targets a placement that no longer exists: {name}')
        require(name not in edited, f'Two hand overrides for {name}')
        edited.add(name)
        current = state.placements[name]
        state.remove(name)
        if raw.get('remove'):
            continue
        moved = {**current, 'hand_edited': True}
        if 'pos_m' in raw:
            moved['pos_m'] = [round(v, 6) for v in _v(raw['pos_m'], 'override pos_m')]
        if 'yaw_rad' in raw:
            moved['yaw_rad'] = float(number(raw['yaw_rad'], -10, 10, 'yaw_rad'))
        # A hand edit is the director's call, but it must still not intersect anything.
        reason = context.blocked(moved, state, True, bool(moved.get('instanced')))
        require(reason is None, f'Hand override for {name} collides ({reason})')
        state.add(moved)

    cameras = [c for c in ([context.camera] if context.camera else []) + list(extra_cameras)]
    contacts, overrides = set(actor_contacts), set(story_overrides)
    unknown = sorted((contacts | overrides) - set(state.placements))
    require(not unknown, 'Contact or story override names unknown placements: ' + ', '.join(unknown))
    placements = [promotion(p, cameras, hero_distance_m, p['id'] in contacts, p['id'] in overrides)
                  for p in state.ordered()]
    marks = footprints(context.paths, bvh)
    cards = []
    for index, placement in enumerate(placements):
        grounded, own = grounding_cards.prop_cards(bvh, placement, switches['contact_shadows'], switches['base_dirt'])
        cards += own
        # Base grime sits on the lowest part of a prop, never on one that hangs or is wall mounted.
        dirt = placement['grounding']['dirt_blend_m'] if grounded and switches['base_dirt'] else 0.0
        placements[index] = {**placement, 'grounding': {**placement['grounding'], 'grounded': grounded,
                                                        'dirt_blend_m': dirt}}
    if switches['footprints']:
        cards += grounding_cards.print_cards(bvh, marks)
    if switches['wear']:
        cards += grounding_cards.wear_cards(bvh, context.paths)
    require(len(cards) <= grounding_cards.MAX_CARDS, 'Grounding card budget exceeded')
    result = {'schema': RESULT_SCHEMA, 'kit_id': kit['id'], 'seed': seed, 'placements': placements,
              'contact_marks': marks, 'footfall_cues': grounding_cards.footfall_cues(marks),
              'grounding_cards': cards, 'rules': report}
    result['sha256'] = _sha(result)
    return result


# ---- auto-discovery & camera-aware foreground framing ------------------------
def _wall_frame(verts, triangles):
    """Return a wall's own axes and extents, at any angle: (u, n, u_lo, u_hi, n_lo, n_hi)."""
    xy = verts[:, :2]
    corners = verts[np.asarray(triangles, int)]
    normals = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
    upright = np.where(np.abs(normals[:, 2:]) < 1e-6, normals, 0.0)[:, :2]     # vertical faces only
    face = upright[np.argmax(np.einsum('ij,ij->i', upright, upright))]          # the biggest is a long side
    u = np.array([face[1], -face[0]]) / np.linalg.norm(face)
    if u[0] < -1e-9 or (abs(u[0]) <= 1e-9 and u[1] < 0):
        u = -u
    n = np.array([-u[1], u[0]])
    along, across = xy @ u, xy @ n
    return u, n, along.min(), along.max(), across.min(), across.max()


def _inside(points, polygon):
    """Vectorised even-odd test: which of ``points`` lie inside ``polygon``."""
    a = np.asarray(polygon, float)
    b = np.roll(a, -1, axis=0)
    x, y = points[:, 0, None], points[:, 1, None]
    spans = (a[:, 1] > y) != (b[:, 1] > y)
    rise = np.where(b[:, 1] == a[:, 1], 1.0, b[:, 1] - a[:, 1])
    cross = a[:, 0] + (y - a[:, 1]) * (b[:, 0] - a[:, 0]) / rise
    return (spans & (x < cross)).sum(axis=1) % 2 == 1


def _room_sides(shell, level, u, n, u_lo, u_hi, n_lo, n_hi):
    """Return which sides of a wall (+1.0 / -1.0 along ``n``) face into a room."""
    zones = [z for z in shell.get('zones', ()) if level in (None, z.get('level_id'))]
    along = u_lo + (u_hi - u_lo) * np.array([0.1, 0.5, 0.9])
    found = []
    for sign, face in ((-1.0, n_lo), (1.0, n_hi)):
        probes = along[:, None] * u + (face + sign * 0.05) * n
        if any(_inside(probes, z['polygon_xy_m']).any() for z in zones):
            found.append(sign)
    if found or zones:
        return found
    # No zones declared: face the middle of the shell.
    x0, y0, x1, y1 = shell['bounds_m']
    middle = np.array([(x0 + x1) / 2, (y0 + y1) / 2]) @ n
    return [1.0 if middle >= (n_lo + n_hi) / 2 else -1.0]


def discover_dressing_targets(shell):
    """Extract reusable dressing targets (wall edges, wall grids, beam hang anchors, surfaces) from a compiled world-shell/v2."""
    edges, walls, anchors, tables = [], [], [], []
    for obj in shell.get('objects', ()):
        role = str(obj.get('role', '')).lower()
        verts = np.asarray(obj.get('vertices', ()), float)
        if verts.ndim != 2 or len(verts) < 3:
            continue
        lo, hi = verts.min(axis=0), verts.max(axis=0)
        span = hi - lo
        if role == 'wall' or str(obj.get('id', '')).startswith('wall_'):
            u, n, u_lo, u_hi, n_lo, n_hi = _wall_frame(verts, obj['triangles'])
            width = float(u_hi - u_lo)
            if width <= 0.2:
                continue
            sides = _room_sides(shell, obj.get('level_id'), u, n, u_lo, u_hi, n_lo, n_hi)
            for sign in sides:
                face = n_hi if sign > 0 else n_lo
                a, b = ([*np.round(t * u + face * n, 6).tolist(), float(lo[2])] for t in (u_lo, u_hi))
                inward = [*(sign * n).tolist(), 0.0]
                name = obj['id'] if len(sides) == 1 else f"{obj['id']}{'_pos' if sign > 0 else '_neg'}"
                edges.append({'id': name, 'a_m': a, 'b_m': b, 'inward': inward})
                walls.append({'id': name, 'origin_m': list(a), 'u_axis': [*u.tolist(), 0.0], 'normal': list(inward),
                              'width_m': width, 'height_m': float(span[2]), 'exclusions_uv_m': []})
        elif role in ('ceiling', 'beam', 'soffit', 'roof') or any(k in str(obj.get('id', '')).lower() for k in ('ceiling', 'roof')):
            anchors.append([round(float((lo[0] + hi[0]) * 0.5), 4),
                            round(float((lo[1] + hi[1]) * 0.5), 4),
                            round(float(lo[2] - 0.05), 4)])
        elif role in ('table', 'counter', 'shelf', 'bench') and span[0] > 0.2 and span[1] > 0.2:
            tables.append({'id': obj['id'], 'z_m': round(float(hi[2]), 4),
                           'polygon_xy_m': [[float(lo[0]), float(lo[1])], [float(hi[0]), float(lo[1])],
                                            [float(hi[0]), float(hi[1])], [float(lo[0]), float(hi[1])]]})
    return {'edges': edges, 'walls': walls, 'anchors_m': anchors, 'tables': tables}


def place_foreground_framing(kit, item_id, camera, bvh, *, distance_m=1.6, side_offset_frac=0.38,
                             hero_faces=(), seed=0, context=None, state=None):
    """Place left/right outer-third foreground framing props without blocking hero-face sightlines."""
    if context is None:
        kit = validate_kit(kit)      # dress() passes its already validated kit
    require(item_id in kit['items'], f'Unknown framing item: {item_id}')
    item = kit['items'][item_id]
    eye = np.asarray(_v(camera['position_m'], 'camera position'), float)
    target = np.asarray(_v(camera['target_m'], 'camera target'), float)
    fov_v = float(number(camera['fov_v_deg'], 1, 170, 'fov_v_deg'))
    forward = target - eye
    dist_t = float(np.linalg.norm(forward))
    require(dist_t > 1e-4, 'Camera target coincides with camera position')
    forward /= dist_t
    right = np.cross(forward, np.array([0.0, 0.0, 1.0]))
    if np.linalg.norm(right) < 1e-6:
        right = np.array([1.0, 0.0, 0.0])
    right /= np.linalg.norm(right)
    half_h = math.tan(math.radians(fov_v) / 2.0) * distance_m * 1.7778
    context = context or _Context(bvh, (), (), (), 0.35, camera, hero_faces)
    state = state or DressingState()
    rule = _Rule({'id': 'fg_frame', 'grammar': 'table_cluster', 'items': [item_id], 'count': 2}, kit, seed)
    placed = []
    for side in (-1.0, 1.0):
        pos_xy = eye + forward * distance_m + right * (side * side_offset_frac * half_h)
        yaw = math.atan2(-forward[1], -forward[0]) + side * 0.25
        rec = rule.grounded(item, 1.0, list(item['size_m']), float(pos_xy[0]), float(pos_xy[1]),
                            float(eye[2]) + 0.5, yaw, context, reach=4.0, level=False)
        if rec is not None and rule.place(rec, context, state):
            rec['foreground_framing'] = True
            placed.append(rec)
    return placed
