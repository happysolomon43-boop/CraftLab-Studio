"""Lofted hair, garments and footwear for the classic six-part body.

Every piece is a continuous surface swept from cross-sections: hair follows the
skull and hangs or twists from it, garments wrap the body with a real wall
thickness, and shoes are lasted.  Coordinates are the attached part's own space
(X right, Y up, -Z forward).  Head radius is 0.6, the torso is 2 x 2 x 1 and each
limb 1 x 2 x 1.  Pure Python, so identities build without Blender.
"""
import math

TAU = math.tau
ARMS = ('Left Arm', 'Right Arm')
LEGS = ('Left Leg', 'Right Leg')
HAIR = frozenset({'short', 'bob', 'long', 'ponytail', 'braids', 'afro', 'curly', 'bun', 'side_swept'})
CLOTH = frozenset({'jacket', 'hoodie', 'coat', 'uniform', 'apron', 'armour', 'dress', 'skirt',
                   'traditional', 'scarf', 'shoes', 'boots'})


def _sub(a, b): return (a[0] - b[0], a[1] - b[1], a[2] - b[2])
def _add(a, b): return (a[0] + b[0], a[1] + b[1], a[2] + b[2])
def _mul(a, s): return (a[0] * s, a[1] * s, a[2] * s)
def _dot(a, b): return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]
def _cross(a, b): return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _unit(a):
    length = math.sqrt(_dot(a, a))
    return _mul(a, 1 / length) if length > 1e-12 else (0.0, 1.0, 0.0)


def _smooth(a, b, x):
    t = min(1.0, max(0.0, (x - a) / (b - a)))
    return t * t * (3 - 2 * t)


class Surface:
    """Triangle soup with UVs, turned into a creased, smooth-shaded mesh on export."""

    def __init__(self):
        self.triangles = []

    def quad(self, p, uv):
        for i, j, k in ((0, 1, 2), (0, 2, 3)):
            self.triangle((p[i], p[j], p[k]), (uv[i], uv[j], uv[k]))

    def triangle(self, p, uv):
        normal = _cross(_sub(p[1], p[0]), _sub(p[2], p[0]))
        if _dot(normal, normal) > 1e-16:  # poles collapse an edge; drop those slivers
            self.triangles.append((tuple(p), tuple(uv)))

    def sweep(self, loops, *, closed_path=False, caps=None):
        """Join successive closed cross-sections.

        caps: 'fan' closes convex ends about their centre; 'strip' closes a C-shaped
        double-wall section by pairing its outer half with its inner half.
        """
        count = len(loops[0])
        start = len(self.triangles)
        rows = len(loops) if closed_path else len(loops) - 1
        for k in range(rows):
            a, b = loops[k], loops[(k + 1) % len(loops)]
            v0, v1 = k / rows, (k + 1) / rows
            for i in range(count):
                j = (i + 1) % count
                u0, u1 = i / count, (i + 1) / count
                self.quad((a[i], a[j], b[j], b[i]), ((u0, v0), (u1, v0), (u1, v1), (u0, v1)))
        if not closed_path and caps is not None:
            for loop, first in ((loops[0], True), (loops[-1], False)):
                if caps == 'fan':
                    centre = tuple(sum(p[k] for p in loop) / count for k in range(3))
                    for i in range(count):
                        u0, u1 = i / count, (i + 1) / count
                        a, b = loop[i], loop[(i + 1) % count]
                        # A cap walks its ring opposite to the neighbouring wall.
                        p, uv = ((centre, b, a), ((.5, .5), (u1, 0.0), (u0, 0.0))) if first else \
                                ((centre, a, b), ((.5, .5), (u0, 1.0), (u1, 1.0)))
                        self.triangle(p, uv)
                else:
                    half = count // 2
                    for i in range(half - 1):
                        p = (loop[i + 1], loop[i], loop[count - 1 - i], loop[count - 2 - i])
                        uv = (((i + 1) / half, 0.0), (i / half, 0.0), (i / half, 1.0), ((i + 1) / half, 1.0))
                        if not first:
                            p, uv = (p[1], p[0], p[3], p[2]), (uv[1], uv[0], uv[3], uv[2])
                        self.quad(p, uv)
        self.orient(start, solid=closed_path or caps is not None)

    def orient(self, start=0, *, solid=True):
        """Make the triangles added since `start` face outward (open sleeves: away from the limb axis)."""
        added = self.triangles[start:]
        if solid:
            score = sum(_dot(a, _cross(b, c)) for (a, b, c), _ in added)
        else:
            score = 0.0
            for (a, b, c), _ in added:
                normal = _cross(_sub(b, a), _sub(c, a))
                score += a[0] * normal[0] + a[2] * normal[2]
        if score < 0:
            self.triangles[start:] = [(p[::-1], uv[::-1]) for p, uv in added]

    def json(self, crease_degrees=62):
        threshold = math.cos(math.radians(crease_degrees))
        faces, around = [], {}
        for p, _ in self.triangles:
            raw = _cross(_sub(p[1], p[0]), _sub(p[2], p[0]))
            faces.append((raw, _unit(raw)))
            for corner in p:
                around.setdefault(tuple(round(x, 6) for x in corner), []).append(len(faces) - 1)
        verts, normals, uvs, out, index = [], [], [], [], {}
        for number, (p, uv) in enumerate(self.triangles):
            face = []
            for corner, coord in zip(p, uv):
                total = (0.0, 0.0, 0.0)
                for other in around[tuple(round(x, 6) for x in corner)]:
                    if _dot(faces[number][1], faces[other][1]) >= threshold:
                        total = _add(total, faces[other][0])
                normal = _unit(total)
                key = (tuple(round(x, 6) for x in corner), tuple(round(x, 5) for x in coord),
                       tuple(round(x, 4) for x in normal))
                if key not in index:
                    index[key] = len(verts)
                    verts.append(list(corner))
                    normals.append(list(normal))
                    uvs.append(list(coord))
                face.append(index[key])
            if len(set(face)) == 3:
                out.append(face)
        return {'verts': verts, 'normals': normals, 'uvs': uvs, 'faces': out}


# ---------------------------------------------------------------- primitive paths

def tube(surface, path, radii, *, sides=12, flatten=1.0, ripple=0.0, phase=0.0, ring=False):
    """Tapered strand along a polyline (capped), or a closed ring when `ring` is set."""
    last = len(path) - 1
    tangents = [_unit(_sub(path[(i + 1) % len(path) if ring else min(i + 1, last)],
                           path[i - 1 if ring else max(i - 1, 0)])) for i in range(len(path))]
    side = _unit(_cross(tangents[0], (1.0, 0.0, 0.0) if abs(tangents[0][0]) < .9 else (0.0, 0.0, 1.0)))
    loops = []
    for i, (point, tangent, radius) in enumerate(zip(path, tangents, radii)):
        side = _unit(_sub(side, _mul(tangent, _dot(side, tangent))))
        other = _cross(tangent, side)
        loop = []
        for j in range(sides):
            angle = TAU * j / sides
            r = radius * (1 + ripple * math.sin(3 * angle + phase + i * .55))
            loop.append(_add(point, _add(_mul(side, r * math.cos(angle)), _mul(other, r * flatten * math.sin(angle)))))
        loops.append(loop)
    surface.sweep(loops, closed_path=ring, caps=None if ring else 'fan')


def bezier(p0, p1, p2, p3, count):
    out = []
    for i in range(count):
        t = i / (count - 1)
        s = 1 - t
        out.append(tuple(s ** 3 * p0[k] + 3 * s * s * t * p1[k] + 3 * s * t * t * p2[k] + t ** 3 * p3[k]
                         for k in range(3)))
    return out


# ---------------------------------------------------------------- hair

# Skull meridian (radius, height) from under the jaw to the crown.
SKULL = ((.414, -.60), (.511, -.50), (.599, -.30), (.599, .30), (.576, .45), (.505, .525), (.415, .575),
         (.30, .601), (.15, .601), (.0, .601))


def skull_point(height, t):
    """Point t in [0, 1] of the way from `height` up to the crown, as (radius, y, nr, ny)."""
    points = [p for p in SKULL if p[1] > height + 1e-9]
    below = [p for p in SKULL if p[1] <= height + 1e-9]
    if below and points:
        (r0, y0), (r1, y1) = below[-1], points[0]
        start = (r0 + (r1 - r0) * (height - y0) / (y1 - y0), height)
    else:
        start = SKULL[0]
    line = [start, *points]
    lengths = [math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(line, line[1:])]
    want = t * sum(lengths)
    for (a, b), length in zip(zip(line, line[1:]), lengths):
        if want <= length or (a, b) == (line[-2], line[-1]):
            f = min(1.0, want / length) if length else 0.0
            nr, ny = (b[1] - a[1]) / length, (a[0] - b[0]) / length
            r, y = a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f
            # Normals turn smoothly over the brow and crown instead of per segment.
            blend = _smooth(.38, .601, y)
            nr, ny = nr * (1 - blend) + (r / .62) * blend, ny * (1 - blend) + blend
            size = math.hypot(nr, ny)
            return r, y, nr / size, ny / size
        want -= length
    raise AssertionError('unreachable skull parameter')


def _around(angle):
    """Weights for front, side and back at azimuth angle (0 = front, -Z).

    The front holds flat across the whole face before the hairline drops to the sides.
    """
    turn = abs((angle + math.pi) % TAU - math.pi)
    front = 1 - _smooth(.52, 1.22, turn)
    back = _smooth(math.pi - 1.25, math.pi - .45, turn)
    return front, 1 - front - back, back


def scalp(surface, *, front, side, back, thickness, segments=56, rows=18,
          part_lift=0.0, ridges=.006, curl=0.0, fringe_slope=0.0, clearance=.014):
    """One closed shell over the skull, ending at a style-specific hairline."""
    profiles = []
    for i in range(segments):
        angle = TAU * i / segments
        direction = (math.sin(angle), -math.cos(angle))
        f, s, b = _around(angle)
        hairline = front * f + side * s + back * b - fringe_slope * math.sin(angle) * f
        outer, inner = [], []
        for row in range(rows):
            t = row / (rows - 1)  # 0 at the hairline, 1 at the crown
            r, y, nr, ny = skull_point(hairline, t)
            edge = _smooth(0.0, .22, t)
            grain = ridges * math.sin(angle * 23 + 5 * t) * edge * (1 - _smooth(.85, 1.0, t))
            depth = clearance + thickness * (.30 + .70 * edge) + part_lift * _smooth(.45, 1.0, t) + grain
            if curl:
                lump = (math.sin(11 * angle + 9 * t) * math.sin(13 * t * math.pi)
                        + .55 * math.sin(17 * angle - 21 * t + 1.3))
                depth += curl * .62 * lump * _smooth(.05, .3, t) * (1 - _smooth(.9, 1.0, t))
            for offset, target in ((depth, outer), (clearance, inner)):
                radius = max(0.0, r + nr * offset) if t < 1 else 0.0
                target.append((direction[0] * radius, y + ny * offset, direction[1] * radius))
        profiles.append(outer[::-1] + inner)
    count = len(profiles[0])
    start = len(surface.triangles)
    for i in range(segments):
        a, b = profiles[i], profiles[(i + 1) % segments]
        u0, u1 = i / segments, (i + 1) / segments
        for j in range(count - 1):
            v0, v1 = j / (count - 1), (j + 1) / (count - 1)
            surface.quad((a[j], a[j + 1], b[j + 1], b[j]), ((u0, v0), (u0, v1), (u1, v1), (u1, v0)))
    surface.orient(start)


def curtain(surface, *, top, bottom, wall=.08, segments=40, rows=24, wave=.022):
    """Hair falling from the skull down the back as one closed, gently waved sheet.

    The section starts wrapped around the head and settles into a shallow arc that
    stays behind the torso and any garment on it.
    """
    loops = []
    for k in range(rows):
        t = k / (rows - 1)
        y = top + (bottom - top) * t
        settle = _smooth(.05, .50, t)
        thin = 1 - .75 * _smooth(.75, 1.0, t)
        loop = []
        for inner in (False, True):
            for i in (range(segments - 1, -1, -1) if inner else range(segments)):
                s = 2 * i / (segments - 1) - 1  # -1 .. 1 across the back
                ripple = wave * math.sin(s * 17 + t * 7) * (.4 + .6 * settle)
                angle = 1.45 * s
                around = (.695 * math.sin(angle), .695 * math.cos(angle))
                fallen = (.54 * s * (1 - .18 * _smooth(.6, 1.0, t)), .755 - .035 * s * s)
                x = around[0] + (fallen[0] - around[0]) * settle
                z = around[1] + (fallen[1] - around[1]) * settle + ripple
                if inner:
                    depth = wall * thin
                    x -= depth * math.sin(angle) * (1 - settle)
                    z -= depth * (math.cos(angle) * (1 - settle) + settle)
                loop.append((x, y - .045 * (1 + math.sin(s * 13)) * _smooth(.82, 1.0, t), z))
        loops.append(loop)
    surface.sweep(loops, caps='strip')


def braid(surface, x, *, top=.12, bottom=-1.30):
    """Three strands woven around a shared centre line, tied off with a tuft."""
    count = 44
    for strand in range(3):
        path, radii = [], []
        for i in range(count):
            t = i / (count - 1)
            y = top + (bottom - top) * t
            phase = TAU * (3.6 * t + strand / 3)
            taper = 1 - .42 * t
            centre_z = .50 + .21 * _smooth(0.0, .25, t)
            path.append((x + .085 * taper * math.sin(phase), y, centre_z + .045 * taper * math.sin(2 * phase)))
            radii.append(.072 * taper)
        tube(surface, path, radii, sides=10, flatten=.82)
    tube(surface, bezier((x, bottom + .02, .71), (x, bottom - .08, .72), (x, bottom - .16, .72),
                         (x, bottom - .27, .70), 10),
         [.062, .085, .092, .09, .082, .07, .056, .04, .024, .008], sides=14, ripple=.14)


def hair(kind, surface):
    cuts = {
        'short': dict(front=.40, side=.10, back=-.22, thickness=.055, part_lift=.035),
        'side_swept': dict(front=.41, side=.08, back=-.22, thickness=.075, part_lift=.055, fringe_slope=.085),
        'bob': dict(front=.40, side=-.44, back=-.50, thickness=.11, part_lift=.025, ridges=.008),
        'long': dict(front=.41, side=-.34, back=-.42, thickness=.085, part_lift=.03, ridges=.008),
        'ponytail': dict(front=.43, side=.06, back=-.27, thickness=.05, part_lift=.02),
        'braids': dict(front=.41, side=-.02, back=-.36, thickness=.06, part_lift=.025),
        'bun': dict(front=.43, side=.06, back=-.27, thickness=.048, part_lift=.012),
        'curly': dict(front=.47, side=.02, back=-.30, thickness=.17, part_lift=.04, curl=.085, ridges=0.0),
        'afro': dict(front=.49, side=.04, back=-.24, thickness=.30, part_lift=.07, curl=.075, ridges=0.0),
    }
    detail = dict(segments=96, rows=30) if kind in ('curly', 'afro') else {}
    scalp(surface, **cuts[kind], **detail)
    if kind == 'long':
        curtain(surface, top=.22, bottom=-1.55)
    elif kind == 'ponytail':
        path = bezier((0, .34, .60), (0, .62, 1.02), (0, -.10, 1.02), (0, -1.05, .78), 26)
        radii = [.095 + .19 * math.sin(math.pi * min(1.0, i / 25 * 1.12)) ** .7 * (1 - .42 * i / 25)
                 for i in range(26)]
        radii[-1] = .012
        tube(surface, path, radii, sides=22, flatten=1.3, ripple=.07)
        tie = [(.105 * math.cos(TAU * i / 24), .36 + .10 * math.sin(TAU * i / 24), .68) for i in range(24)]
        tube(surface, tie, [.035] * 24, sides=8, ring=True)
    elif kind == 'braids':
        braid(surface, -.34)
        braid(surface, .34)
    elif kind == 'bun':
        centre = (0.0, .66, .34)
        loops = []
        for k in range(17):
            latitude = -math.pi / 2 + math.pi * k / 16
            loop = []
            for i in range(32):
                angle = TAU * i / 32
                swirl = 1 + .07 * math.sin(3 * angle + 4 * latitude) * math.cos(latitude)
                r = .27 * math.cos(latitude) * swirl
                loop.append((centre[0] + r * math.cos(angle), centre[1] + .22 * math.sin(latitude),
                             centre[2] + r * math.sin(angle)))
            loops.append(loop)
        surface.sweep(loops)


# ---------------------------------------------------------------- garments

def section(a, b, angle, power):
    """Superellipse cross-section point; angle 0 faces forward (-Z)."""
    s, c = math.sin(angle), -math.cos(angle)
    return (a * math.copysign(abs(s) ** (2 / power), s), b * math.copysign(abs(c) ** (2 / power), c))


def wrap(surface, profile, *, wall=.05, gap=0.0, segments=64, pleats=0, pleat_depth=0.0):
    """Double-walled garment from (y, half_width, half_depth, power) rings, open in front by `gap` x-units."""
    loops = []
    for y, a, b, power, *flare in profile:
        fold = flare[0] if flare else 0.0
        # Azimuth whose superellipse x equals the requested half opening.
        opening = math.asin(min(1.0, (max(gap, 1e-4) / a) ** (power / 2)))
        loop = []
        for inner in (False, True):
            order = range(segments + 1) if not inner else range(segments, -1, -1)
            for i in order:
                angle = opening + (TAU - 2 * opening) * i / segments
                ripple = 1 + pleat_depth * fold * math.sin(pleats * angle) if pleats else 1.0
                x, z = section(a * ripple - (wall if inner else 0), b * ripple - (wall if inner else 0), angle, power)
                loop.append((x, y, z))
        loops.append(loop)
    surface.sweep(loops, caps='strip')


def _torso_rings(hem=-.99):
    return [(hem, 1.085, .605, 9), (hem + .12, 1.075, .598, 10), (-.45, 1.066, .590, 11),
            (.10, 1.07, .595, 11), (.62, 1.085, .605, 10), (.93, 1.08, .60, 9),
            (1.035, .93, .575, 6), (1.085, .60, .44, 3.2)]


def panel(surface, *, x0, x1, y0, y1, depth, wall=.05, bow=.0, columns=14, rows=8, power=6):
    """Curved, rounded-corner plate on the front of the torso."""
    loops = []
    for k in range(rows + 1):
        t = k / rows
        y = y0 + (y1 - y0) * t
        squeeze = (1 - abs(2 * t - 1) ** power) ** (1 / power) if 0 < t < 1 else .72
        centre, half = (x0 + x1) / 2, (x1 - x0) / 2 * max(.72, squeeze)
        front = [(centre - half + 2 * half * i / columns, y, -(depth + wall)
                  + bow * ((centre - half + 2 * half * i / columns) ** 2)) for i in range(columns + 1)]
        loops.append(front + [(x, yy, z + wall) for x, yy, z in reversed(front)])
    surface.sweep(loops, caps='strip')


def sleeve(surface, *, cuff=True, segments=48, rows=30):
    """Single-walled sleeve with elbow creases, a turned cuff and a rounded shoulder."""
    rings = []
    for k in range(rows + 1):
        t = k / rows
        y = -.91 + 1.88 * t
        swell = .016 if cuff and t < .075 else 0.0
        crease = .006 * math.sin(y * 34) * math.exp(-((y + .08) / .17) ** 2)
        rings.append((y, .566 + swell + crease + .008 * _smooth(.75, 1.0, t), 10))
    rings += [(1.008, .560, 9), (1.033, .520, 7), (1.050, .40, 5), (1.058, .20, 3), (1.060, 0.0, 2)]
    surface.sweep([[(x, y, z) for x, z in (section(size, size, TAU * i / segments, power) for i in range(segments))]
                   for y, size, power in rings])


def scarf(surface):
    path = [(x, .985 + .035 * math.sin(2 * TAU * i / 48), z) for i, (x, z) in
            enumerate(section(.66, .50, TAU * i / 48, 2.6) for i in range(48))]
    tube(surface, path, [.135 + .012 * math.sin(5 * TAU * i / 48) for i in range(48)], sides=16, flatten=.8,
         ring=True)
    panel(surface, x0=.13, x1=.52, y0=-.05, y1=.90, depth=.615, wall=.055, rows=14, power=14)
    panel(surface, x0=.20, x1=.56, y0=.24, y1=.88, depth=.665, wall=.045, rows=10, power=14)


def footwear(surface, *, boot):
    """Lasted shoe: rounded sole-to-vamp sections from heel to toe, plus a boot shaft."""
    stations = [(.60, .48, -.74), (.52, .565, -.62), (.25, .575, -.585), (-.05, .57, -.58),
                (-.32, .575, -.60), (-.52, .572, -.63), (-.66, .53, -.70), (-.74, .40, -.80), (-.775, .22, -.88)]
    loops = []
    for z, half, top in stations:
        floor = -1.045
        middle, height = (top + floor) / 2, (top - floor) / 2
        loops.append([(half * math.copysign(abs(math.cos(a)) ** (2 / 7), math.cos(a)),
                       middle + height * math.copysign(abs(math.sin(a)) ** (2 / 7), math.sin(a)), z)
                      for a in (TAU * i / 40 for i in range(40))])
    surface.sweep(loops, caps='fan')
    if boot:
        wrap(surface, [(-.80, .582, .575, 9), (-.55, .575, .568, 10), (-.20, .566, .562, 10),
                       (-.085, .585, .582, 10), (-.045, .575, .57, 10)], wall=.035, segments=48)


def lowered_hood(surface, *, rows=22, columns=28):
    """A hood lying on the back: a soft, seamed bag that tapers to a point."""
    loops = []
    for k in range(rows + 1):
        t = k / rows
        y = 1.085 - .86 * t
        half = .72 * (1 - t ** 2.4) + .07
        bulge = .07 + .25 * math.sin(math.pi * min(1.0, .12 + .88 * t)) ** .8
        outer = []
        for i in range(columns + 1):
            s = 2 * i / columns - 1
            seam = 1 - .16 * math.exp(-(s / .09) ** 2)
            fold = 1 + .07 * math.sin(9 * abs(s) + 4 * t)
            outer.append((half * s, y - .05 * (1 - s * s) * (1 - t),
                          .595 + bulge * math.sqrt(max(0.0, 1 - s ** 4)) * seam * fold))
        loops.append(outer + [(x, yy, .56) for x, yy, _ in reversed(outer)])
    surface.sweep(loops, caps='strip')


def garment(kind, make):
    """make(part, name) returns a fresh Surface registered for that part."""
    if kind in ('shoes', 'boots'):
        for part in LEGS:
            footwear(make(part, kind), boot=kind == 'boots')
        return
    torso = make('Torso', kind)
    if kind == 'skirt':
        wrap(torso, [(-1.80, 1.46, .82, 3.2, 1.0), (-1.50, 1.33, .76, 4, .75), (-1.20, 1.19, .68, 6, .4),
                     (-.99, 1.10, .625, 9, .08), (-.90, 1.095, .62, 10)], wall=.035, pleats=18,
             pleat_depth=.035, segments=144)
    elif kind == 'apron':
        panel(torso, x0=-.60, x1=.60, y0=-.30, y1=.66, depth=.60, bow=.02)
        panel(torso, x0=-.82, x1=.82, y0=-1.34, y1=-.24, depth=.625, bow=.03, rows=12)
        wrap(torso, [(-.31, 1.10, .625, 10), (-.19, 1.10, .625, 10)], wall=.03)
        for x in (-.50, .50):
            tube(torso, [(x, .60, -.655), (x * .93, .90, -.645), (x * .80, 1.08, -.40), (x * .72, 1.10, .10),
                         (x * .62, .98, .63)], [.045] * 5, sides=8, flatten=.45)
    elif kind == 'scarf':
        scarf(torso)
    else:
        long = kind in ('coat', 'dress', 'traditional')
        gap = {'jacket': .085, 'coat': .07, 'hoodie': .045, 'uniform': .025, 'armour': .02,
               'dress': .012, 'traditional': .06}[kind]
        rings = _torso_rings()
        if long:
            rings = [(-1.62, 1.38, .80, 3.4, 1.0), (-1.38, 1.27, .73, 4.5, .7),
                     (-1.14, 1.16, .655, 7, .35)] + [(*r, 0.0) for r in rings]
        wrap(torso, rings, wall=.085 if kind == 'armour' else .045, gap=gap, pleats=16 if long else 0,
             pleat_depth=.03, segments=128 if long else 64)
        if kind in ('jacket', 'coat', 'traditional'):
            for sign in (-1, 1):  # turned lapels lying on the chest
                tube(torso, [(sign * .36, 1.075, -.44), (sign * .26, .82, -.615), (sign * .17, .46, -.625),
                             (sign * .10, .16, -.615)], [.07, .10, .075, .022], sides=10, flatten=.32)
        if kind == 'hoodie':
            lowered_hood(torso)
            panel(torso, x0=-.50, x1=.50, y0=-.70, y1=-.24, depth=.60, wall=.04)
        if kind in ('uniform', 'armour'):
            for x in (-.53, .53):
                panel(torso, x0=x - .19, x1=x + .19, y0=.33, y1=.64,
                      depth=.62 if kind == 'armour' else .595, wall=.07 if kind == 'armour' else .035, rows=6)
        if kind not in ('dress', 'traditional'):
            for part in ARMS:
                sleeve(make(part, kind + '_sleeve'))


def build(kind):
    """[(body_part, name, mesh)] for one hair style or garment."""
    pieces = []

    def make(part, name):
        surface = Surface()
        pieces.append((part, name, surface))
        return surface

    if kind in HAIR:
        hair(kind, make('Head', kind))
    elif kind in CLOTH:
        garment(kind, make)
    else:
        raise ValueError(f'Unknown wearable: {kind}')
    return [(part, name, surface.json()) for part, name, surface in pieces]
