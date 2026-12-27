"""Pure-NumPy packing of independent triangle charts. Runs without Blender.

Each chart is the triangle's true 3D shape at one global texel scale, so charts
have no stretch and texel density is uniform. Charts alternate upright/flipped
along shelves and slide together until any two points less than `pad` texels
apart vertically are at least `pad` texels apart horizontally.

Coordinates are texel indices: index (x, y) samples uv ((x+.5)/R, 1-(y+.5)/R).
"""
import math

import numpy as np

PAD = 4
MIN_BASE = 3.0
MIN_HEIGHT = 2.0
ITERATIONS = 12


def _shapes(vertices, faces):
    """(first corner of the longest edge, its length, apex offset, height) per face."""
    tri = np.asarray(vertices, float)[np.asarray(faces, int)]
    lengths = np.linalg.norm(np.roll(tri, -1, axis=1) - tri, axis=2)
    first = lengths.argmax(axis=1)
    rows = np.arange(len(tri))
    p, q, r = (tri[rows, (first + k) % 3] for k in range(3))
    base = lengths[rows, first]
    if not np.all(base > 0):
        raise ValueError('Degenerate triangle cannot be charted')
    along = ((r - p) * (q - p)).sum(axis=1) / base
    height = np.linalg.norm(np.cross(q - p, r - p), axis=1) / base
    return first, base, along, height


def _span(edges, y, rightmost):
    """Extreme x of a triangle, given as three edges, on the horizontal line y."""
    best = None
    for x0, y0, x1, y1, low, high in edges:
        if low <= y <= high:
            if high - low < 1e-8:
                x = max(x0, x1) if rightmost else min(x0, x1)
            else:
                t = (y - y0) / (y1 - y0)
                x = x0 + (0.0 if t < 0 else 1.0 if t > 1 else t) * (x1 - x0)
            if best is None or (x > best if rightmost else x < best):
                best = x
    return best


def _prepare(points):
    """(edges, lowest y, highest y, y of the rightmost vertex) of one chart."""
    (ax, ay), (bx, by), (cx, cy) = points
    edges = tuple((x0, y0, x1, y1, min(y0, y1) - 1e-9, max(y0, y1) + 1e-9)
                  for x0, y0, x1, y1 in ((ax, ay, bx, by), (bx, by, cx, cy), (cx, cy, ax, ay)))
    peak = max(points, key=lambda p: p[0])[1]
    return edges, min(ay, by, cy), max(ay, by, cy), peak


def _offset(left, right, pad):
    """Smallest x shift of `right` that clears the placed triangle `left`.

    For height y of `right`, the obstacle is the furthest reach of `left` within
    y +/- pad. That reach is at its rightmost vertex when the window holds it.
    The difference to `right`'s left side is concave and piecewise linear, so
    its maximum is at one of the few breakpoints tried here.
    """
    edges_a, low_a, high_a, peak = left
    edges_b, low_b, high_b, _ = right
    start, stop = max(low_b, low_a - pad), min(high_b, high_a + pad)
    best = -math.inf
    if start > stop:
        return best
    heights = [start, stop]
    for edge in edges_a:
        heights += (edge[1] - pad, edge[1] + pad)
    heights += (edge[1] for edge in edges_b)
    for y in heights:
        if start <= y <= stop:
            near = min(high_a, max(low_a, min(y + pad, max(y - pad, peak))))
            value = _span(edges_a, near, True) + pad - _span(edges_b, y, False)
            if value > best:
                best = value
    return best


def _layout(order, base, along, height, scale, resolution, pad):
    """Place every chart at `scale`, or return None when they do not fit."""
    charts = [None] * len(order)
    limit = resolution - 1 - pad
    top, shelf, active, previous = float(pad), 0.0, [], float(pad)
    flipped = False
    for index in order:
        width = max(base[index] * scale, MIN_BASE)
        tall = max(height[index] * scale, MIN_HEIGHT)
        apex = min(width, max(0.0, along[index] * width / base[index]))
        if width > limit - pad:
            return None
        if not shelf:
            shelf = tall
        for new_shelf in (False, True):
            if new_shelf:
                top += shelf + pad
                shelf, active, previous, flipped = tall, [], float(pad), False
            if flipped:      # base on the shelf ceiling, apex pointing down
                local = ((width, 0.0), (0.0, 0.0), (width - apex, tall))
            else:            # base on the shelf floor, apex pointing up
                local = ((0.0, shelf), (width, shelf), (apex, shelf - tall))
            shape = _prepare(local)
            x = previous
            for other, _ in active:
                x = max(x, _offset(other, shape, pad))
            if x + width <= limit:
                break
        else:
            return None
        if top + shelf > limit:
            return None
        placed = tuple((px + x, py) for px, py in local)
        charts[index] = [(px, py + top) for px, py in placed]
        # Charts entirely left of the current position can no longer collide.
        active = [(t, reach) for t, reach in active if reach + pad > x]
        active.append((_prepare(placed), x + width))
        previous, flipped = x, not flipped
    return charts


def pack_triangles(vertices, faces, resolution, *, pad=PAD):
    """Return (F, 3, 2) texel coordinates in each face's own corner order."""
    if type(resolution) is not int or resolution < 16 or pad < 2:
        raise ValueError('Invalid atlas resolution or padding')
    first, base, along, height = _shapes(vertices, faces)
    order = [int(i) for i in np.argsort(-height, kind='stable')]
    base, along, height = base.tolist(), along.tolist(), height.tolist()
    area = sum(b * h for b, h in zip(base, height)) / 2
    best = _layout(order, base, along, height, 0.0, resolution, pad)
    if best is None:
        raise ValueError('Insufficient atlas resolution for triangle count')
    low = 0.0
    high = min(resolution / math.sqrt(max(area, 1e-30)), (resolution - 1 - 2 * pad) / max(base))
    for _ in range(ITERATIONS):
        middle = (low + high) / 2
        layout = _layout(order, base, along, height, middle, resolution, pad)
        if layout is None:
            high = middle
        else:
            low, best = middle, layout
    charts = np.empty((len(order), 3, 2))
    for index, local in enumerate(best):
        for k in range(3):
            charts[index, (int(first[index]) + k) % 3] = local[k]
    return charts


def texel_uvs(charts, resolution):
    """Per-corner UVs, shape (F, 3, 2), with v pointing up."""
    uv = (np.asarray(charts, float) + 0.5) / resolution
    uv[..., 1] = 1.0 - uv[..., 1]
    return uv


def chart_texels(chart, resolution, bleed=1.0):
    """Texels of one chart: (xs, ys, barycentrics, inside).

    Texels within `bleed` outside the triangle are included, with barycentrics of
    the nearest surface point, so bilinear filtering never samples empty space.
    """
    tri = np.asarray(chart, float)
    lo = np.maximum(np.floor(tri.min(axis=0) - bleed).astype(int), 0)
    hi = np.minimum(np.ceil(tri.max(axis=0) + bleed).astype(int), resolution - 1)
    xs, ys = np.meshgrid(np.arange(lo[0], hi[0] + 1), np.arange(lo[1], hi[1] + 1))
    xs, ys = xs.ravel(), ys.ravel()
    points = np.stack([xs, ys], axis=1).astype(float)
    matrix = np.stack([tri[1] - tri[0], tri[2] - tri[0]], axis=1)
    st = np.linalg.solve(matrix, (points - tri[0]).T).T
    bary = np.column_stack([1.0 - st.sum(axis=1), st])
    inside = bary.min(axis=1) >= -1e-7
    distance = np.where(inside, 0.0, np.inf)
    outside = np.flatnonzero(~inside)
    nearest = bary.copy()
    for a, b in ((0, 1), (1, 2), (2, 0)):
        edge = tri[b] - tri[a]
        t = np.clip((points[outside] - tri[a]) @ edge / (edge @ edge), 0.0, 1.0)
        d = np.linalg.norm(points[outside] - (tri[a] + t[:, None] * edge), axis=1)
        closer = d < distance[outside]
        rows = outside[closer]
        distance[rows] = d[closer]
        nearest[rows] = 0.0
        nearest[rows, a] = 1.0 - t[closer]
        nearest[rows, b] = t[closer]
    keep = distance <= bleed + 1e-9
    nearest = np.clip(nearest[keep], 0.0, 1.0)
    return xs[keep], ys[keep], nearest / nearest.sum(axis=1, keepdims=True), inside[keep]
