"""Metric navigation over real geometry: triangle BVH, multi-storey nav graph, capsule A*.

All coordinates are metres, right-handed, Z up. Surfaces come from the actual
world triangles, so overlapping storeys, stairs and overhangs are handled.
"""
import heapq
import math

import numpy as np

from fabrication_engine.contracts import number, require, vector

from .solids import inside_polygon

ROUTE_SCHEMA = 'world-route/v2'
MAX_TRIANGLES = 1_500_000
MAX_NODES = 250_000
MAX_CELLS = 600_000
LEAF = 8
CHORD_TOLERANCE = 0.06  # a smoothed leg may leave the ground by no more than this
STAIR_ALLOWANCE = 0.45  # two of the tallest legal risers are steppable on a flight
COLUMN = 0.5            # metres per bin of the vertical-query index
BATCH = 4096


class _Columns:
    """Triangles binned by their XY extent, for batched vertical and capsule queries."""

    def __init__(self, lo, hi):
        span = hi[:, :2].max(0) - lo[:, :2].min(0)
        self.size = max(COLUMN, float(np.sqrt(max(span[0] * span[1], 1.0) / 1_000_000)))
        self.origin = lo[:, :2].min(0) - self.size
        self.dims = ((hi[:, :2].max(0) - self.origin) / self.size).astype(np.int64) + 2
        first, last = self._cells(lo[:, :2], hi[:, :2])
        key, tri = self._expand(first, last)
        require(len(key) <= 40_000_000, 'Navigation triangles span too many columns')
        order = np.argsort(key, kind='stable')
        self.items = tri[order]
        self.start = np.searchsorted(key[order], np.arange(int(self.dims.prod()) + 1))

    def _cells(self, lo, hi):
        clip = self.dims - 1
        return (np.clip(((lo - self.origin) // self.size).astype(np.int64), 0, clip),
                np.clip(((hi - self.origin) // self.size).astype(np.int64), 0, clip))

    def _expand(self, first, last):
        """(cell key, row) for every cell each row's range covers."""
        spans = last - first + 1
        counts = spans[:, 0] * spans[:, 1]
        row = np.repeat(np.arange(len(first)), counts)
        offset = np.arange(len(row)) - np.repeat(np.cumsum(counts) - counts, counts)
        x = first[row, 0] + offset % spans[row, 0]
        y = first[row, 1] + offset // spans[row, 0]
        return x * self.dims[1] + y, row

    def pairs(self, lo, hi):
        """(query, triangle) candidates for XY boxes; a triangle may repeat."""
        key, query = self._expand(*self._cells(lo, hi))
        counts = self.start[key + 1] - self.start[key]
        query = np.repeat(query, counts)
        offset = np.arange(len(query)) - np.repeat(np.cumsum(counts) - counts, counts)
        return query, self.items[np.repeat(self.start[key], counts) + offset]


class NavBVH:
    """Packed float32 triangles with a median-split bounding volume hierarchy."""

    def __init__(self, triangles, tags, links=()):
        tris = np.asarray(triangles, np.float32).reshape(-1, 3, 3)
        require(0 < len(tris) <= MAX_TRIANGLES, 'Navigation needs 1..%d triangles' % MAX_TRIANGLES)
        require(np.isfinite(tris).all(), 'Navigation triangles must be finite')
        self.tri = tris.astype(np.float64)
        self.tags = list(tags)
        require(len(self.tags) == len(self.tri), 'Every triangle needs a tag')
        normal = np.cross(self.tri[:, 1] - self.tri[:, 0], self.tri[:, 2] - self.tri[:, 0])
        length = np.linalg.norm(normal, axis=1)
        self.normal = normal / np.where(length > 1e-12, length, 1)[:, None]
        self.walkable = np.array([bool(t['walkable']) for t in self.tags])
        self.links = list(links)
        self.tri_lo, self.tri_hi = self.tri.min(1), self.tri.max(1)
        self._build()
        self.columns = _Columns(self.tri_lo, self.tri_hi)

    @classmethod
    def from_world(cls, terrain=None, shell=None, kits=(), hero_props=(), dressing_colliders=()):
        """Collect W0 terrain, W1 shell and W2-W4 colliders.

        ``kits``, ``hero_props`` and ``dressing_colliders`` are mesh dicts with
        ``vertices``/``triangles`` (and optionally ``walkable`` and ``zone_id``).
        """
        triangles, tags, links = [], [], []

        def add(mesh, layer, walkable, zone=None, obj=None):
            v = np.asarray(mesh['vertices'], np.float64)
            f = np.asarray(mesh['triangles'], np.int64)
            if not len(f):
                return
            triangles.append(v[f])
            tag = {'layer': layer, 'zone_id': zone, 'walkable': walkable, 'object': obj}
            mask = mesh.get('walkable_triangles')       # e.g. terrain under deep water
            if mask is None:
                tags.extend([tag] * len(f))
            else:
                require(len(mask) == len(f), 'walkable_triangles must match the triangles')
                wet = {**tag, 'walkable': False}
                tags.extend(tag if ok else wet for ok in mask)

        if terrain is not None:
            add(terrain.mesh(), 'W0', True, obj='terrain')
        if shell is not None:
            for o in shell['objects']:
                if o.get('collide', True):
                    add(o, o.get('layer', 'W1'), o.get('walkable', False), o.get('zone_id'), o['id'])
            links.extend(shell.get('links', ()))
        for layer, group in (('W2', kits), ('W3', hero_props), ('W4', dressing_colliders)):
            for i, mesh in enumerate(group):
                add(mesh, layer, mesh.get('walkable', False), mesh.get('zone_id'), mesh.get('id', f'{layer}_{i}'))
        require(triangles, 'Navigation world has no collision geometry')
        bvh = cls(np.concatenate(triangles), tags, links)
        if shell is not None:
            bvh.zones = shell.get('zones', [])
        return bvh

    zones = ()

    def _build(self):
        lo, hi = self.tri.min(1), self.tri.max(1)
        centre = (lo + hi) / 2
        order = np.arange(len(self.tri))
        nodes = []  # [lo, hi, start, count, left, right]

        def build(start, end):
            index = len(nodes)
            ids = order[start:end]
            node = [lo[ids].min(0), hi[ids].max(0), start, end - start, -1, -1]
            nodes.append(node)
            if end - start > LEAF:
                axis = int(np.argmax(np.ptp(centre[ids], axis=0)))
                order[start:end] = ids[np.argsort(centre[ids, axis], kind='stable')]
                mid = (start + end) // 2
                node[3] = 0
                node[4] = build(start, mid)
                node[5] = build(mid, end)
            return index

        build(0, len(self.tri))
        self.order = order
        self.box_lo = [tuple(map(float, n[0])) for n in nodes]
        self.box_hi = [tuple(map(float, n[1])) for n in nodes]
        self.nodes = [(n[2], n[3], n[4], n[5]) for n in nodes]
        self.lo, self.hi = nodes[0][0], nodes[0][1]

    def query_box(self, lo, hi):
        """Indices of triangles whose leaf boxes overlap the query box."""
        stack, found = [0], []
        while stack:
            i = stack.pop()
            a, b = self.box_lo[i], self.box_hi[i]
            if a[0] > hi[0] or b[0] < lo[0] or a[1] > hi[1] or b[1] < lo[1] or a[2] > hi[2] or b[2] < lo[2]:
                continue
            start, count, left, right = self.nodes[i]
            if count:
                found.append(self.order[start:start + count])
            else:
                stack += [left, right]
        return np.concatenate(found) if found else np.empty(0, np.int64)

    def hits(self, origin, direction, max_dist):
        """All ``(distance, triangle_index)`` intersections along a ray, nearest first."""
        o = [float(v) for v in origin]
        d = np.asarray(direction, float)
        norm = float(np.linalg.norm(d))
        require(norm > 1e-12, 'Ray direction is zero')
        d = d / norm
        inverse = [1.0 / v if abs(v) > 1e-12 else math.inf for v in d]
        stack, ids = [0], []
        while stack:
            i = stack.pop()
            a, b = self.box_lo[i], self.box_hi[i]
            near, far = 0.0, float(max_dist)
            for k in range(3):
                if inverse[k] == math.inf:
                    if o[k] < a[k] - 1e-7 or o[k] > b[k] + 1e-7:
                        near = math.inf
                        break
                    continue
                t0, t1 = (a[k] - 1e-7 - o[k]) * inverse[k], (b[k] + 1e-7 - o[k]) * inverse[k]
                if t0 > t1:
                    t0, t1 = t1, t0
                near, far = max(near, t0), min(far, t1)
            if near > far:
                continue
            start, count, left, right = self.nodes[i]
            if count:
                ids.append(self.order[start:start + count])
            else:
                stack += [left, right]
        if not ids:
            return []
        ids = np.concatenate(ids)
        t = self.tri[ids]
        e1, e2 = t[:, 1] - t[:, 0], t[:, 2] - t[:, 0]
        p = np.cross(d, e2)
        det = np.einsum('ij,ij->i', e1, p)
        ok = np.abs(det) > 1e-12
        inv = np.where(ok, 1.0 / np.where(ok, det, 1), 0)
        s = np.asarray(o) - t[:, 0]
        u = np.einsum('ij,ij->i', s, p) * inv
        q = np.cross(s, e1)
        v = q @ d * inv
        dist = np.einsum('ij,ij->i', e2, q) * inv
        ok &= (u >= -1e-7) & (v >= -1e-7) & (u + v <= 1 + 1e-7) & (dist >= -1e-7) & (dist <= max_dist + 1e-7)
        return sorted(zip(dist[ok].tolist(), ids[ok].tolist()))

    def _hit(self, origin, direction, distance, index):
        d = np.asarray(direction, float)
        d = d / np.linalg.norm(d)
        tag = self.tags[index]
        normal = self.normal[index]
        return {'hit_pos_m': [round(float(v), 6) for v in np.asarray(origin, float) + d * distance],
                'normal': [round(float(v), 6) for v in normal], 'triangle_id': int(index), 'layer': tag['layer'],
                'zone_id': tag['zone_id'], 'object': tag.get('object'), 'distance_m': round(float(distance), 6)}

    def raycast_surface(self, origin, direction, max_dist_m=1000.0):
        found = self.hits(origin, direction, max_dist_m)
        return self._hit(origin, direction, *found[0]) if found else None

    def vertical_hits(self, xy):
        """All ``(point, triangle, z)`` crossings of vertical lines through ``xy`` (M, 2)."""
        xy = np.asarray(xy, float).reshape(-1, 2)
        found = []
        for base in range(0, len(xy), BATCH):
            chunk = xy[base:base + BATCH]
            point, tri = self.columns.pairs(chunk, chunk)
            t = self.tri[tri]
            ab, ac, ap = t[:, 1] - t[:, 0], t[:, 2] - t[:, 0], chunk[point] - t[:, 0, :2]
            den = ab[:, 0] * ac[:, 1] - ab[:, 1] * ac[:, 0]
            ok = np.abs(den) > 1e-12                              # walls have no vertical crossing
            den = np.where(ok, den, 1)
            u = (ap[:, 0] * ac[:, 1] - ap[:, 1] * ac[:, 0]) / den
            v = (ab[:, 0] * ap[:, 1] - ab[:, 1] * ap[:, 0]) / den
            ok &= (u >= -1e-7) & (v >= -1e-7) & (u + v <= 1 + 1e-7)
            z = t[:, 0, 2] + u * ab[:, 2] + v * ac[:, 2]
            found.append((point[ok] + base, tri[ok], z[ok]))
        if not found:
            return np.empty(0, np.int64), np.empty(0, np.int64), np.empty(0)
        return tuple(np.concatenate(v) for v in zip(*found))

    def ground_many(self, xy, top, drop):
        """Highest walkable surface in ``[top - drop, top]`` per point: (z, triangle or -1)."""
        point, tri, z = self.vertical_hits(xy)
        top = np.broadcast_to(np.asarray(top, float), (len(np.asarray(xy).reshape(-1, 2)),))
        keep = self.walkable[tri] & (self.normal[tri, 2] > 0.2) & (z <= top[point] + 1e-7) \
            & (z >= top[point] - drop - 1e-7)
        point, tri, z = point[keep], tri[keep], z[keep]
        height, triangle = np.full(len(top), np.nan), np.full(len(top), -1)
        order = np.lexsort((tri, -z, point))
        lead = order[np.r_[True, point[order][1:] != point[order][:-1]]] if len(order) else order
        height[point[lead]], triangle[point[lead]] = z[lead], tri[lead]
        return height, triangle

    def surface_z_at(self, x, y, z_hint=None, max_drop_m=2.5):
        """The walkable surface under a point. ``z_hint`` picks the storey."""
        top = float(self.hi[2]) + 0.1 if z_hint is None else float(z_hint) + 0.3
        drop = top - float(self.lo[2]) + 0.2 if z_hint is None else max_drop_m + 0.3
        height, triangle = self.ground_many([(x, y)], top, drop)
        if triangle[0] < 0:
            return None
        return self._hit((x, y, top), (0, 0, -1), top - float(height[0]), int(triangle[0]))


# ---- capsule tests ---------------------------------------------------------
def _dot(a, b):
    return np.einsum('ij,ij->i', a, b)


def _segment_triangle_distance(p, q, tri):
    """Distance from each segment ``p[i]-q[i]`` to triangle ``tri[i]``."""
    a, b, c = tri[:, 0], tri[:, 1], tri[:, 2]
    ab, ac = b - a, c - a
    n = np.cross(ab, ac)
    nn = _dot(n, n)
    nn = np.where(nn > 1e-18, nn, 1)

    def point_distance(x):
        ap = x - a
        h = _dot(ap, n) / nn
        proj = ap - n * h[:, None]
        d00, d01, d11 = _dot(ab, ab), _dot(ab, ac), _dot(ac, ac)
        d20, d21 = _dot(proj, ab), _dot(proj, ac)
        den = d00 * d11 - d01 * d01
        den = np.where(np.abs(den) > 1e-18, den, 1)
        v = (d11 * d20 - d01 * d21) / den
        w = (d00 * d21 - d01 * d20) / den
        inside = (v >= 0) & (w >= 0) & (v + w <= 1)
        return np.where(inside, np.abs(h) * np.sqrt(nn), np.inf)

    d1 = q - p
    aa = _dot(d1, d1)
    aa_safe = np.where(aa > 1e-18, aa, 1)

    def segment_segment(e0, e1):
        d2, r = e1 - e0, p - e0
        ee, f, cc, bb = _dot(d2, d2), _dot(d2, r), _dot(r, d1), _dot(d2, d1)
        ee_safe = np.where(ee > 1e-18, ee, 1)
        den = aa * ee - bb * bb
        s = np.where(den > 1e-18, np.clip((bb * f - cc * ee) / np.where(den > 1e-18, den, 1), 0, 1), 0.0)
        t = (bb * s + f) / ee_safe
        s = np.where(t < 0, np.clip(-cc / aa_safe, 0, 1), np.where(t > 1, np.clip((bb - cc) / aa_safe, 0, 1), s))
        s = np.where(aa > 1e-18, s, 0.0)
        t = np.clip(np.where(aa > 1e-18, t, f / ee_safe), 0, 1)
        return np.linalg.norm(r + d1 * s[:, None] - d2 * t[:, None], axis=1)

    best = np.minimum(point_distance(p), point_distance(q))
    for e0, e1 in ((a, b), (b, c), (c, a)):
        best = np.minimum(best, segment_segment(e0, e1))
    # A segment that pierces the face has distance zero.
    pv = np.cross(d1, ac)
    det = _dot(ab, pv)
    ok = np.abs(det) > 1e-12
    inv = np.where(ok, 1 / np.where(ok, det, 1), 0)
    s = p - a
    u = _dot(s, pv) * inv
    qv = np.cross(s, ab)
    v = _dot(qv, d1) * inv
    t = _dot(ac, qv) * inv
    pierces = ok & (u >= 0) & (v >= 0) & (u + v <= 1) & (t >= 0) & (t <= 1)
    return np.where(pierces, 0.0, best)


def capsules_blocked(bvh, a, b, radius, height, step, margin=1e-4, interior=False):
    """Per segment: does a standing capsule swept from foot ``a[i]`` to ``b[i]`` hit geometry?

    Everything lower than ``step`` above the feet is steppable. ``interior`` skips
    the end points, for edges whose nodes were already tested.
    """
    a, b = np.asarray(a, float).reshape(-1, 3), np.asarray(b, float).reshape(-1, 3)
    low = min(step + radius, height - radius)
    high = max(height - radius, low)
    length = np.linalg.norm(b - a, axis=1)
    if interior:
        parts = np.maximum(2, np.ceil(length / radius)).astype(int)
        counts, first = parts - 1, 1
    else:
        parts = np.where(length > 1e-9, np.ceil(length / max(radius * 0.5, 0.02)), 0).astype(int)
        counts, first = parts + 1, 0
    segment = np.repeat(np.arange(len(a)), counts)
    index = np.arange(len(segment)) - np.repeat(np.cumsum(counts) - counts, counts) + first
    f = index / np.maximum(parts[segment], 1)
    base = a[segment] + (b - a)[segment] * f[:, None]
    blocked = np.zeros(len(a), bool)
    for start in range(0, len(base), BATCH):
        chunk, owner = base[start:start + BATCH], segment[start:start + BATCH]
        lo = chunk + (-radius, -radius, low - radius)
        hi = chunk + (radius, radius, high + radius)
        sample, tri = bvh.columns.pairs(lo[:, :2], hi[:, :2])
        keep = np.all(bvh.tri_lo[tri] <= hi[sample], axis=1) & np.all(bvh.tri_hi[tri] >= lo[sample], axis=1)
        sample, tri = sample[keep], tri[keep]
        if not len(sample):
            continue
        near = _segment_triangle_distance(chunk[sample] + (0, 0, low), chunk[sample] + (0, 0, high),
                                          bvh.tri[tri]) < radius - margin
        blocked[owner[sample[near]]] = True
    return blocked


def capsule_blocked(bvh, a, b, radius, height, step, margin=1e-4):
    return bool(capsules_blocked(bvh, [a], [b], radius, height, step, margin)[0])


# ---- graph ------------------------------------------------------------------
class NavGraph:
    def __init__(self, bvh, radius, height, slope, step, cell):
        self.bvh, self.radius, self.height = bvh, radius, height
        self.max_slope, self.max_step, self.cell = slope, step, cell
        self.pos, self.meta, self.edges, self.columns = [], [], [], {}
        # A doorway is crossed only through its own link, so a route always knows which door it uses.
        self.gates = []
        for link in bvh.links:
            if link['kind'] == 'door':
                a, b = np.asarray(link['from_m'], float), np.asarray(link['to_m'], float)
                through = (b - a)[:2] / np.linalg.norm((b - a)[:2])
                self.gates.append(((a + b) / 2, np.array([-through[1], through[0]]),
                                   link.get('width_m', 1.0) / 2 + 0.1))

    def crosses_door(self, a, b):
        for mid, along, half in self.gates:
            if max(a[2], b[2]) < mid[2] - 0.5 or min(a[2], b[2]) > mid[2] + 1.5:
                continue
            across = np.array([along[1], -along[0]])
            da = (np.asarray(a[:2]) - mid[:2]) @ across
            db = (np.asarray(b[:2]) - mid[:2]) @ across
            if (da < 0) == (db < 0):
                continue
            point = np.asarray(a[:2]) + (np.asarray(b[:2]) - np.asarray(a[:2])) * (da / (da - db))
            if abs((point - mid[:2]) @ along) <= half:
                return True
        return False

    def add(self, pos, tri, column=None):
        require(len(self.pos) < MAX_NODES, 'Navigation graph budget exceeded; raise cell_m')
        index = len(self.pos)
        self.pos.append(tuple(float(v) for v in pos))
        tag = self.bvh.tags[tri]
        self.meta.append((tri, tag['zone_id'] or self.zone_at(pos)))
        self.edges.append({})
        if column is not None:
            self.columns.setdefault(column, []).append(index)
        return index

    def zone_at(self, pos):
        for z in self.bvh.zones:
            if z['z_min_m'] - 0.05 <= pos[2] <= z['z_max_m'] and inside_polygon(pos[:2], [tuple(p) for p in z['polygon_xy_m']]):
                return z['id']
        return None

    def connect(self, i, j, cost, kind='', meta=None):
        self.edges[i][j] = (cost, kind, meta)
        self.edges[j][i] = (cost, kind, meta)

    def nearest(self, point, reach=0.6, rise=0.5):
        best = None
        for i, p in enumerate(self.pos):
            if abs(p[2] - point[2]) <= rise:
                d = math.hypot(p[0] - point[0], p[1] - point[1])
                if d <= reach and (best is None or (d, i) < best):
                    best = (d, i)
        return None if best is None else best[1]

    def passable_many(self, a, b, chord=None, interior=False):
        """Walkable straight segments: continuous ground within step and slope, clear for the capsule.

        With ``chord`` set, the ground must also stay within that distance of the
        straight line, so a smoothed leg can neither float over a dip nor sink into a rise.
        """
        a, b = np.asarray(a, float).reshape(-1, 3), np.asarray(b, float).reshape(-1, 3)
        ok = ~np.array([self.crosses_door(p, q) for p, q in zip(a, b)], bool) if self.gates \
            else np.ones(len(a), bool)
        flat = np.linalg.norm((b - a)[:, :2], axis=1)
        samples = np.maximum(1, np.ceil(flat / 0.1)).astype(int)
        steep = math.cos(math.radians(self.max_slope)) - 1e-6
        previous = a[:, 2].copy()
        for i in range(1, int(samples.max(initial=0)) + 1):
            live = np.flatnonzero(ok & (i <= samples))
            if not len(live):
                break
            point = a[live] + (b - a)[live] * (i / samples[live])[:, None]
            top = np.maximum(point[:, 2], previous[live]) + 0.3
            level, tri = self.bvh.ground_many(point[:, :2], top, self.max_step + 0.4)
            good = tri >= 0
            good[good] &= (self.bvh.normal[tri[good], 2] >= steep) \
                & (np.abs(level[good] - previous[live][good]) <= self.max_step + 1e-6)
            if chord is not None:
                good[good] &= np.abs(level[good] - point[good, 2]) <= chord
            ok[live[~good]] = False
            previous[live[good]] = level[good]
        ok &= np.abs(previous - b[:, 2]) <= self.max_step + 1e-6
        live = np.flatnonzero(ok)
        if len(live):
            ok[live] = ~capsules_blocked(self.bvh, a[live], b[live], self.radius, self.height, self.max_step,
                                         interior=interior)
        return ok

    def passable(self, a, b, chord=None):
        return bool(self.passable_many([a], [b], chord)[0])


def build_navgraph(bvh, capsule_radius_m=0.3, capsule_height_m=1.75, max_slope_deg=38.0, max_step_m=0.22,
                   cell_m=None):
    """Sample walkable spans on a grid, keep those with head room and clearance, and join them."""
    radius = number(capsule_radius_m, 0.05, 2.0, 'capsule_radius_m')
    height = number(capsule_height_m, 0.3, 5.0, 'capsule_height_m')
    require(height >= 2 * radius, 'Capsule height must be at least its diameter')
    slope = number(max_slope_deg, 0, 60, 'max_slope_deg')
    step = number(max_step_m, 0.0, 0.6, 'max_step_m')
    cell = number(cell_m if cell_m is not None else min(0.25, radius), 0.05, 2.0, 'cell_m')
    steep = math.cos(math.radians(slope)) - 1e-6
    walk = bvh.walkable & (bvh.normal[:, 2] >= steep)
    require(walk.any(), 'No walkable surface within the slope limit')
    v = bvh.tri[walk].reshape(-1, 3)
    x0, y0 = v[:, 0].min(), v[:, 1].min()
    nx, ny = int((v[:, 0].max() - x0) / cell) + 1, int((v[:, 1].max() - y0) / cell) + 1
    require(nx * ny <= MAX_CELLS, 'Navigation grid too large; raise cell_m')
    graph = NavGraph(bvh, radius, height, slope, step, cell)
    graph.origin = (x0 + cell / 2, y0 + cell / 2)
    occupied = np.zeros((nx, ny), bool)
    spans = np.stack([(bvh.tri_lo[walk][:, 0] - x0) / cell, (bvh.tri_hi[walk][:, 0] - x0) / cell,
                      (bvh.tri_lo[walk][:, 1] - y0) / cell, (bvh.tri_hi[walk][:, 1] - y0) / cell], 1).astype(int)
    for i0, i1, j0, j1 in np.unique(spans, axis=0):
        occupied[max(0, i0 - 1):i1 + 2, max(0, j0 - 1):j1 + 2] = True
    column_i, column_j = np.nonzero(occupied)
    xy = np.stack([graph.origin[0] + column_i * cell, graph.origin[1] + column_j * cell], axis=1)
    point, tri, z = bvh.vertical_hits(xy)
    keep = walk[tri]
    point, tri, z = point[keep], tri[keep], z[keep]
    order = np.lexsort((tri, -z, point))
    point, tri, z = point[order], tri[order], z[order]
    # One node per surface: coincident triangles (shared edges, coplanar slabs) merge.
    distinct = np.r_[True, (point[1:] != point[:-1]) | (z[:-1] - z[1:] >= 0.05)] if len(z) else np.zeros(0, bool)
    point, tri, z = point[distinct], tri[distinct], z[distinct]
    foot = np.column_stack([xy[point], z])
    clear = ~capsules_blocked(bvh, foot, foot, radius, height, step)
    for index in np.flatnonzero(clear):
        k = point[index]
        graph.add(foot[index], tri[index], (int(column_i[k]), int(column_j[k])))
    require(graph.pos, 'No position fits the capsule')
    limit = math.tan(math.radians(slope))
    pairs = []
    for (i, j), here in sorted(graph.columns.items()):
        for di, dj in ((1, 0), (0, 1), (1, 1), (1, -1)):
            for a in here:
                for b in graph.columns.get((i + di, j + dj), ()):
                    pairs.append((a, b))
    if pairs:
        pairs = np.array(pairs)
        positions = np.asarray(graph.pos)
        p, q = positions[pairs[:, 0]], positions[pairs[:, 1]]
        flat = np.linalg.norm((q - p)[:, :2], axis=1)
        near = np.abs(q[:, 2] - p[:, 2]) <= np.maximum(step, flat * limit) + 1e-6
        pairs, p, q = pairs[near], p[near], q[near]
        for (a, b), good in zip(pairs.tolist(), graph.passable_many(p, q, interior=True)):
            if good:
                graph.connect(a, b, math.dist(graph.pos[a], graph.pos[b]))
    for link in bvh.links:
        _add_link(graph, link)
    return graph


def _add_link(graph, link):
    """Explicit off-mesh connections for doors, passages, stairs and ladders."""
    a, b = tuple(link['from_m']), tuple(link['to_m'])
    if 2 * graph.radius > link.get('width_m', math.inf) + 1e-9:
        return
    if graph.height > link.get('clear_height_m', math.inf) + 1e-9:
        return
    ends = []
    for point in (a, b):
        ground = graph.bvh.surface_z_at(point[0], point[1], point[2], 0.6)
        if ground is None:
            return
        foot = tuple(ground['hit_pos_m'])
        if capsule_blocked(graph.bvh, foot, foot, graph.radius, graph.height, graph.max_step):
            return
        node = graph.add(foot, ground['triangle_id'])
        ends.append(node)
        for other, p in enumerate(graph.pos[:node]):
            if (math.hypot(p[0] - foot[0], p[1] - foot[1]) <= max(graph.cell * 1.6, 0.4)
                    and abs(p[2] - foot[2]) <= graph.max_step and graph.passable(foot, p)):
                graph.connect(node, other, math.dist(foot, p))
    start, end = ends
    kind = link['kind']
    points = [graph.pos[start]]
    if kind == 'door':
        mid = (np.asarray(a, float) + np.asarray(b, float)) / 2
        ground = graph.bvh.surface_z_at(mid[0], mid[1], mid[2], 0.6)
        points.append(tuple(ground['hit_pos_m']) if ground else tuple(mid))
    if kind in ('stair', 'ramp', 'ladder'):
        # Follow the flight itself so intermediate waypoints carry the right height.
        fa, fb = np.asarray(a, float), np.asarray(b, float)
        count = max(2, math.ceil(math.dist(a[:2], b[:2]) / 0.28))
        for i in range(1, count):
            p = fa + (fb - fa) * (i / count)
            ground = graph.bvh.surface_z_at(p[0], p[1], p[2] + 0.2, 0.8)
            points.append(tuple(ground['hit_pos_m']) if ground else tuple(p))
    points.append(graph.pos[end])
    # Head room and width must hold the whole way, not only at the two ends.
    if kind != 'ladder':
        allowance = max(graph.max_step, STAIR_ALLOWANCE) if kind in ('stair', 'ramp') else graph.max_step
        for p, q in zip(points, points[1:]):
            if capsule_blocked(graph.bvh, p, q, graph.radius, graph.height, allowance):
                return
    length = sum(math.dist(p, q) for p, q in zip(points, points[1:]))
    wait = number(link.get('cost_s', 0.0), 0, 3600, 'link cost_s')
    cost = wait * 1.4 + length
    meta = {'points': points, 'from': start, 'id': link.get('id'), 'cost_s': wait,
            **({'door_id': link['id'], 'required_clearance_m': round(2 * graph.radius, 4)}
               if kind == 'door' else {})}
    graph.connect(start, end, cost, kind, meta)


# ---- routes -----------------------------------------------------------------
def plan_route(graph, start_m, goal_m, speed_mps=1.35, actor_capsule=None):
    """A* with line-of-sight smoothing. Raises when the goal is not reachable."""
    speed = number(speed_mps, 0.05, 15, 'speed_mps')
    capsule = actor_capsule or {'radius_m': graph.radius, 'height_m': graph.height}
    require(capsule['radius_m'] <= graph.radius + 1e-9 and capsule['height_m'] <= graph.height + 1e-9,
            'Actor is larger than the capsule this graph was built for')
    start = vector(list(start_m), 3, -1e5, 1e5, 'start_m')
    goal = vector(list(goal_m), 3, -1e5, 1e5, 'goal_m')
    reach = max(graph.cell * 1.5, 0.6)
    a, b = graph.nearest(start, reach), graph.nearest(goal, reach)
    require(a is not None and b is not None, 'No navigable path: an endpoint is not on walkable ground')
    target = graph.pos[b]
    cost, previous = {a: 0.0}, {}
    heap = [(math.dist(graph.pos[a], target), 0.0, a)]
    while heap:
        _, g, u = heapq.heappop(heap)
        if g > cost[u]:
            continue
        if u == b:
            break
        for v, (step_cost, _, _) in sorted(graph.edges[u].items()):
            total = g + step_cost
            if total < cost.get(v, math.inf):
                cost[v] = total
                previous[v] = u
                heapq.heappush(heap, (total + math.dist(graph.pos[v], target), total, v))
    require(b in cost, 'No navigable path')
    nodes = [b]
    while nodes[-1] != a:
        nodes.append(previous[nodes[-1]])
    nodes.reverse()

    # Smooth runs of ordinary grid edges; off-mesh links are kept exactly.
    path = [(graph.pos[nodes[0]], nodes[0], '', None)]
    waiting = 0.0
    i = 0
    while i < len(nodes) - 1:
        _, kind, meta = graph.edges[nodes[i]][nodes[i + 1]]
        if kind:
            points = meta['points'] if meta['from'] == nodes[i] else meta['points'][::-1]
            waiting += meta['cost_s']
            path.extend((p, nodes[i + 1], kind, meta) for p in points[1:])
            i += 1
            continue
        j = i + 1
        while j + 1 < len(nodes) and not graph.edges[nodes[j]][nodes[j + 1]][1] \
                and graph.passable(graph.pos[nodes[i]], graph.pos[nodes[j + 1]], CHORD_TOLERANCE):
            j += 1
        path.append((graph.pos[nodes[j]], nodes[j], '', None))
        i = j

    # Start and finish exactly where asked rather than at the nearest grid node.
    for point, end, inner in ((start, 0, 1), (goal, -1, -2)):
        ground = graph.bvh.surface_z_at(point[0], point[1], point[2], 0.6)
        if ground is None:
            continue
        foot = tuple(ground['hit_pos_m'])
        neighbour, node = path[end][0], path[end][1]
        if math.dist(foot, neighbour) <= 1e-4:
            continue
        # Drop the grid node when the next leg can start at the real point: no backtracking.
        link_end = path[0 if end == 0 else -1][2] or path[inner][2] if len(path) > 1 else ''
        if len(path) > 1 and not link_end and graph.passable(foot, path[inner][0], CHORD_TOLERANCE):
            path[end] = (foot, node, '', None)
        elif graph.passable(foot, neighbour):
            row = (foot, node, '', None)
            if end == 0:
                path.insert(0, row)
            else:
                path.append(row)

    flights = {link['id'] for link in graph.bvh.links if link['kind'] in ('stair', 'ramp')}
    waypoints = []
    for p, node, kind, meta in path:
        ground = graph.bvh.surface_z_at(p[0], p[1], p[2], 0.6)
        if not kind and ground and ground['object'] in flights:
            kind = 'stair'       # walked on the treads, so animation still needs to know
        row = {'pos_m': [round(float(v), 4) for v in p],
               'normal': ground['normal'] if ground else [0.0, 0.0, 1.0],
               'zone_id': graph.zone_at(p) or graph.meta[node][1] or '', 'link_kind': kind}
        if meta and 'door_id' in meta:
            row['door_id'] = meta['door_id']
            row['required_clearance_m'] = meta['required_clearance_m']
        if not waypoints or math.dist(waypoints[-1]['pos_m'], row['pos_m']) > 1e-4:
            waypoints.append(row)
    total = sum(math.dist(p['pos_m'], q['pos_m']) for p, q in zip(waypoints, waypoints[1:]))
    return {'schema': ROUTE_SCHEMA, 'waypoints': waypoints, 'total_length_m': round(total, 4),
            'duration_s': round(total / speed + waiting, 4)}
