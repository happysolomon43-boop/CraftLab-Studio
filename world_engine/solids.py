"""Deterministic watertight solids for metric world construction. Right-handed, Z up.

Pure Python: no Blender, numpy or GEOS, so geometry hashes replay on any host.
A solid is ``{'vertices': [[x,y,z]], 'triangles': [[a,b,c]]}`` with outward winding.
"""
import math
from collections import Counter

from fabrication_engine.contracts import require

SNAP = 6  # decimal places: one micrometre


class _Weld:
    def __init__(self):
        self.vertices, self.index, self.triangles = [], {}, []

    def point(self, p):
        key = tuple(round(float(v), SNAP) + 0.0 for v in p)
        if key not in self.index:
            self.index[key] = len(self.vertices)
            self.vertices.append(list(key))
        return self.index[key]

    def triangle(self, a, b, c):
        ids = [self.point(a), self.point(b), self.point(c)]
        if len(set(ids)) == 3 and _area2(*(self.vertices[i] for i in ids)) > 1e-18:
            self.triangles.append(ids)

    def quad(self, a, b, c, d):
        self.triangle(a, b, c)
        self.triangle(a, c, d)

    def solid(self):
        return {'vertices': self.vertices, 'triangles': self.triangles}


def _area2(a, b, c):
    u = [b[i] - a[i] for i in range(3)]
    w = [c[i] - a[i] for i in range(3)]
    n = (u[1] * w[2] - u[2] * w[1], u[2] * w[0] - u[0] * w[2], u[0] * w[1] - u[1] * w[0])
    return sum(x * x for x in n)


def volume(solid):
    v = solid['vertices']
    total = 0.0
    for a, b, c in solid['triangles']:
        (ax, ay, az), (bx, by, bz), (cx, cy, cz) = v[a], v[b], v[c]
        total += ax * (by * cz - bz * cy) - ay * (bx * cz - bz * cx) + az * (bx * cy - by * cx)
    return total / 6.0


def check_closed(solid, label):
    """Every directed edge is used once and its reverse exists; volume is positive."""
    directed = Counter()
    for t in solid['triangles']:
        for i in range(3):
            directed[t[i], t[(i + 1) % 3]] += 1
    require(bool(directed) and all(n == 1 and directed.get((b, a)) == 1 for (a, b), n in directed.items()),
            'Solid is not a closed manifold: ' + label)
    require(volume(solid) > 1e-9, 'Solid has inward or empty volume: ' + label)
    return solid


def bounds(solid):
    v = solid['vertices']
    return [[min(p[i] for p in v) for i in range(3)], [max(p[i] for p in v) for i in range(3)]]


def box(center, size, yaw_deg=0.0):
    """A closed box, optionally rotated about its vertical axis."""
    c, s = math.cos(math.radians(yaw_deg)), math.sin(math.radians(yaw_deg))
    a, b, h = (v / 2 for v in size)

    def p(x, y, z):
        return (center[0] + c * x - s * y, center[1] + s * x + c * y, center[2] + z)

    k = [p(x, y, z) for x, y, z in ((-a, -b, -h), (a, -b, -h), (a, b, -h), (-a, b, -h),
                                      (-a, -b, h), (a, -b, h), (a, b, h), (-a, b, h))]
    w = _Weld()
    for f in ((3, 2, 1, 0), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)):
        w.quad(*(k[i] for i in f))
    return w.solid()


def inside_polygon(point, polygon):
    x, y = point
    hit = False
    for (ax, ay), (bx, by) in zip(polygon, polygon[1:] + polygon[:1]):
        if (ay > y) != (by > y) and x < ax + (y - ay) * (bx - ax) / (by - ay):
            hit = not hit
    return hit


def region(outer, holes=()):
    """Triangulate ``outer`` minus the union of ``holes`` as counter-clockwise 2D triangles.

    Vertical strips between all vertex abscissae make this robust for holes that touch
    the outline, share edges with each other, or are rotated. The result is conforming
    (no T-junctions), so extruding it gives a closed solid.
    """
    loops = [[(round(float(x), SNAP), round(float(y), SNAP)) for x, y in loop] for loop in (outer, *holes)]
    edges = [(a, b) for loop in loops for a, b in zip(loop, loop[1:] + loop[:1])]
    xs = {p[0] for loop in loops for p in loop}
    # Crossing edges need a strip boundary too, or their order would swap inside a strip.
    for i, (a, b) in enumerate(edges):
        for c, d in edges[i + 1:]:
            den = (b[0] - a[0]) * (d[1] - c[1]) - (b[1] - a[1]) * (d[0] - c[0])
            if abs(den) < 1e-12:
                continue
            t = ((c[0] - a[0]) * (d[1] - c[1]) - (c[1] - a[1]) * (d[0] - c[0])) / den
            u = ((c[0] - a[0]) * (b[1] - a[1]) - (c[1] - a[1]) * (b[0] - a[0])) / den
            if 1e-9 < t < 1 - 1e-9 and -1e-9 <= u <= 1 + 1e-9:
                xs.add(round(a[0] + t * (b[0] - a[0]), SNAP))
    xs = sorted(xs)

    def at(edge, x):
        (ax, ay), (bx, by) = edge
        return round(ay + (x - ax) * (by - ay) / (bx - ax), SNAP)

    cells = []
    lines = {x: {p[1] for loop in loops for p in loop if p[0] == x} for x in xs}
    for left, right in zip(xs, xs[1:]):
        mid = (left + right) / 2
        cross = sorted((e for e in edges if min(e[0][0], e[1][0]) <= left and max(e[0][0], e[1][0]) >= right),
                       key=lambda e: (at(e, mid), at(e, left), at(e, right)))
        for low, high in zip(cross, cross[1:]):
            y = (at(low, mid) + at(high, mid)) / 2
            if at(high, mid) - at(low, mid) <= 1e-7:
                continue
            if not inside_polygon((mid, y), loops[0]) or any(inside_polygon((mid, y), h) for h in loops[1:]):
                continue
            cell = (left, right, at(low, left), at(low, right), at(high, right), at(high, left))
            cells.append(cell)
            lines[left].update((cell[2], cell[5]))
            lines[right].update((cell[3], cell[4]))
    triangles = []
    for left, right, bl, br, tr, tl in cells:
        ring = [(left, bl), (right, br)]
        ring += [(right, y) for y in sorted(lines[right]) if br < y < tr]
        ring += [(right, tr), (left, tl)]
        ring += [(left, y) for y in sorted(lines[left], reverse=True) if bl < y < tl]
        ring = [p for i, p in enumerate(ring) if p != ring[i - 1]]
        if len(ring) < 3:
            continue
        if len(ring) == 3:
            triangles.append(tuple(ring))
            continue
        centre = (sum(p[0] for p in ring) / len(ring), sum(p[1] for p in ring) / len(ring))
        triangles.extend((centre, a, b) for a, b in zip(ring, ring[1:] + ring[:1]))
    require(triangles, 'Outline has no area left after cutouts')
    return triangles


def thicken(surface, thickness, label='surface'):
    """Give an upward-facing height-field surface a vertical thickness, upwards.

    ``surface`` is a list of 3D triangles, counter-clockwise seen from above.
    """
    flat = _Weld()
    for tri in surface:
        ids = [flat.point(p) for p in tri]
        if len(set(ids)) == 3:
            flat.triangles.append(ids)
    directed = {(t[i], t[(i + 1) % 3]) for t in flat.triangles for i in range(3)}
    w = _Weld()
    up = lambda p: (p[0], p[1], p[2] + thickness)
    for t in flat.triangles:
        a, b, c = (flat.vertices[i] for i in t)
        w.triangle(up(a), up(b), up(c))
        w.triangle(c, b, a)
    for i, j in sorted(directed):
        if (j, i) not in directed:  # boundary: the surface is to the left of i -> j
            a, b = flat.vertices[i], flat.vertices[j]
            w.quad(a, b, up(b), up(a))
    return check_closed(w.solid(), label)


def slab(outline, holes, z_top, thickness, label='slab'):
    bottom = z_top - thickness
    surface = [[(x, y, bottom) for x, y in tri] for tri in region(outline, holes)]
    return thicken(surface, thickness, label)


def extrude(profile, holes, to_world, depth, label='profile'):
    """Extrude a 2D profile through ``depth``. ``to_world(u, v, w)`` must be right-handed."""
    flat = slab(profile, holes, depth, depth, label)
    out = {'vertices': [[round(c, SNAP) + 0.0 for c in to_world(u, v, w)] for u, v, w in flat['vertices']],
           'triangles': flat['triangles']}
    return check_closed(out, label)


def perforated_wall(length, z0, z1, thickness, holes, to_world, label='wall'):
    """A wall with rectangular openings as one closed mesh.

    ``holes`` are ``(x0, x1, zlo, zhi)`` along the wall; ``to_world(x, n, z)`` maps wall
    coordinates (along, across, up) into the world.
    """
    xs = sorted({0.0, round(length, SNAP), *(round(v, SNAP) for h in holes for v in h[:2])})
    zs = sorted({round(z0, SNAP), round(z1, SNAP), *(round(v, SNAP) for h in holes for v in h[2:])})

    def solid_cell(i, j):
        if not (0 <= i < len(xs) - 1 and 0 <= j < len(zs) - 1):
            return False
        x, z = (xs[i] + xs[i + 1]) / 2, (zs[j] + zs[j + 1]) / 2
        return not any(h[0] < x < h[1] and h[2] < z < h[3] for h in holes)

    w = _Weld()
    near, far = -thickness / 2, thickness / 2

    def quad(*corners):
        w.quad(*(to_world(*c) for c in corners))

    for i in range(len(xs) - 1):
        for j in range(len(zs) - 1):
            if not solid_cell(i, j):
                continue
            a, b, c, d = xs[i], xs[i + 1], zs[j], zs[j + 1]
            quad((a, near, c), (b, near, c), (b, near, d), (a, near, d))
            quad((b, far, c), (a, far, c), (a, far, d), (b, far, d))
            if not solid_cell(i - 1, j):
                quad((a, far, c), (a, near, c), (a, near, d), (a, far, d))
            if not solid_cell(i + 1, j):
                quad((b, near, c), (b, far, c), (b, far, d), (b, near, d))
            if not solid_cell(i, j - 1):
                quad((a, far, c), (b, far, c), (b, near, c), (a, near, c))
            if not solid_cell(i, j + 1):
                quad((a, near, d), (b, near, d), (b, far, d), (a, far, d))
    return check_closed(w.solid(), label)


def box_uvs(solid, tile, origin=(0.0, 0.0, 0.0), yaw_deg=0.0):
    """World-metric UVs per triangle corner, projected on the dominant axis of a local frame."""
    c, s = math.cos(math.radians(yaw_deg)), math.sin(math.radians(yaw_deg))
    tw, th = tile
    local = []
    for x, y, z in solid['vertices']:
        dx, dy = x - origin[0], y - origin[1]
        local.append((c * dx + s * dy, -s * dx + c * dy, z - origin[2]))
    result = []
    for t in solid['triangles']:
        a, b, d = (local[i] for i in t)
        u = [b[i] - a[i] for i in range(3)]
        w = [d[i] - a[i] for i in range(3)]
        n = (abs(u[1] * w[2] - u[2] * w[1]), abs(u[2] * w[0] - u[0] * w[2]), abs(u[0] * w[1] - u[1] * w[0]))
        axis = 2 if n[2] >= max(n[0], n[1]) else 0 if n[0] >= n[1] else 1
        i, j = {2: (0, 1), 0: (1, 2), 1: (0, 2)}[axis]
        result.append([[round(local[k][i] / tw, SNAP), round(local[k][j] / th, SNAP)] for k in t])
    return result
