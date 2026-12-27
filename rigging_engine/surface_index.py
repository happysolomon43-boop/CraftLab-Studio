"""Exact nearest-triangle queries over large surfaces, in pure NumPy.

Triangles are sorted along a Morton curve and grouped into leaves; each level
above pairs neighbouring boxes. Queries descend the whole batch level by level.
"""
import numpy as np

LEAF = 8
CHUNK = 2048
MAX_PAIRS_AT_ONCE = 400_000


def _spread(values):
    """Insert two zero bits after each of the low 10 bits."""
    x = values.astype(np.uint64)
    for shift, mask in ((16, 0x030000FF), (8, 0x0300F00F), (4, 0x030C30C3), (2, 0x09249249)):
        x = (x | (x << np.uint64(shift))) & np.uint64(mask)
    return x


def point_triangle(p, a, b, c):
    """Closest point and squared distance for matched rows of p and (a, b, c)."""
    ab, ac = b - a, c - a
    n = np.cross(ab, ac)
    area2 = np.sum(n * n, axis=1)
    safe = np.where(area2 > 0, area2, 1.0)
    height = np.sum((p - a) * n, axis=1) / safe
    q = p - height[:, None] * n
    z = q - a
    s = np.sum(np.cross(z, ac) * n, axis=1) / safe
    t = np.sum(np.cross(ab, z) * n, axis=1) / safe
    inside = (area2 > 0) & (s >= 0) & (t >= 0) & (s + t <= 1)
    best = np.where(inside, np.sum((p - q) ** 2, axis=1), np.inf)
    chosen = q.copy()
    for u, v in ((a, b), (b, c), (c, a)):
        edge = v - u
        length2 = np.sum(edge * edge, axis=1)
        w = np.clip(np.divide(np.sum((p - u) * edge, axis=1), length2, out=np.zeros(len(u)), where=length2 > 0), 0, 1)
        candidate = u + w[:, None] * edge
        distance = np.sum((p - candidate) ** 2, axis=1)
        take = distance < best
        chosen[take] = candidate[take]
        best[take] = distance[take]
    return chosen, best


class TriangleIndex:
    def __init__(self, triangles):
        triangles = np.asarray(triangles, float)
        if triangles.ndim != 3 or triangles.shape[1:] != (3, 3) or not len(triangles) or not np.isfinite(triangles).all():
            raise ValueError('Surface index needs finite (T, 3, 3) triangles')
        self.triangles = triangles
        centre = triangles.mean(axis=1)
        low, span = centre.min(0), np.ptp(centre, axis=0).max() or 1.0
        cell = np.clip((centre - low) / span * 1023, 0, 1023).astype(np.uint32)
        code = _spread(cell[:, 0]) | (_spread(cell[:, 1]) << np.uint64(1)) | (_spread(cell[:, 2]) << np.uint64(2))
        self.order = np.argsort(code, kind='stable')
        ordered = triangles[self.order]
        starts = np.arange(0, len(triangles), LEAF)
        self.levels = [(np.minimum.reduceat(ordered.min(axis=1), starts, axis=0),
                        np.maximum.reduceat(ordered.max(axis=1), starts, axis=0))]
        while len(self.levels[-1][0]) > 1:
            lo, hi = self.levels[-1]
            pairs = np.arange(0, len(lo), 2)
            self.levels.append((np.minimum.reduceat(lo, pairs, axis=0), np.maximum.reduceat(hi, pairs, axis=0)))

    def _box2(self, level, nodes, points):
        lo, hi = self.levels[level]
        gap = np.maximum(np.maximum(lo[nodes] - points, points - hi[nodes]), 0)
        return np.sum(gap * gap, axis=1)

    def _visit_leaves(self, points, ids, pt, leaf, allowed, best, index, nearest):
        """Test every triangle of each (point, leaf) pair and keep the best per point."""
        first = leaf * LEAF
        count = np.minimum(first + LEAF, len(self.order)) - first
        pt = np.repeat(pt, count)
        offset = np.arange(len(pt)) - np.repeat(np.cumsum(count) - count, count)
        tri = self.order[np.repeat(first, count) + offset]
        if allowed is not None:
            keep = allowed(ids[pt], tri)
            pt, tri = pt[keep], tri[keep]
        for start in range(0, len(pt), MAX_PAIRS_AT_ONCE):
            p, t = pt[start:start + MAX_PAIRS_AT_ONCE], tri[start:start + MAX_PAIRS_AT_ONCE]
            corners = self.triangles[t]
            q, d = point_triangle(points[p], corners[:, 0], corners[:, 1], corners[:, 2])
            order = np.lexsort((t, d, p))                     # per point: nearest, then lowest index
            lead = order[np.r_[True, p[order][1:] != p[order][:-1]]]
            who = p[lead]
            better = (d[lead] < best[who]) | ((d[lead] == best[who]) & (t[lead] < index[who]))
            who, lead = who[better], lead[better]
            best[who], index[who], nearest[who] = d[lead], t[lead], q[lead]

    def _query(self, points, ids, allowed, limit2):
        count = len(points)
        best = np.full(count, np.inf)
        index = np.full(count, np.iinfo(np.int64).max)
        nearest = np.zeros((count, 3))
        every = np.arange(count)
        # Greedy descent to one leaf gives each point a tight starting bound.
        node = np.zeros(count, int)
        for level in range(len(self.levels) - 2, -1, -1):
            left = node * 2
            right = np.minimum(left + 1, len(self.levels[level][0]) - 1)
            node = np.where(self._box2(level, right, points) < self._box2(level, left, points), right, left)
        self._visit_leaves(points, ids, every, node, allowed, best, index, nearest)
        pt, node = every, np.zeros(count, int)
        for level in range(len(self.levels) - 1, -1, -1):
            if level < len(self.levels) - 1:
                size = len(self.levels[level][0])
                pt = np.repeat(pt, 2)
                node = np.repeat(node * 2, 2) + np.tile([0, 1], len(node))
                real = node < size
                pt, node = pt[real], node[real]
            bound = np.minimum(best, limit2)[pt]
            keep = self._box2(level, node, points[pt]) <= bound * (1 + 1e-12) + 1e-24
            pt, node = pt[keep], node[keep]
        self._visit_leaves(points, ids, pt, node, allowed, best, index, nearest)
        missing = ~((best <= limit2) & np.isfinite(best))      # nothing eligible stays at infinity
        index[missing] = -1
        nearest[missing] = np.nan
        return nearest, index

    def nearest(self, points, *, radius=None, allowed=None):
        """Closest surface point and triangle index per point; index -1 if none.

        `allowed(point_ids, triangle_ids)` filters candidate pairs; `radius`
        discards anything farther, which also bounds the search.
        """
        points = np.asarray(points, float)
        limit2 = np.inf if radius is None else float(radius) ** 2
        q = np.full((len(points), 3), np.nan)
        index = np.full(len(points), -1)
        for start in range(0, len(points), CHUNK):
            ids = np.arange(start, min(start + CHUNK, len(points)))
            q[ids], index[ids] = self._query(points[ids], ids, allowed, limit2)
        return q, index
