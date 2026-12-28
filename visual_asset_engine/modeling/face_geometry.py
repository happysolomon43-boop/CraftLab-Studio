"""Anatomical head geometry: orbits with thick lids, a welded hollow mouth, eyes, teeth and tongue.

Metres. The character faces ``-Y``, ``+Z`` is up and ``+X`` is the character's
left; the head is centred on the origin. Pure NumPy, so watertightness,
clearances and lid closure are testable without Blender; ``character_craft``
turns these records into objects.

The eyes and mouth are cut into a *surface*: the analytic head built from
:class:`Proportions`, or a closed head mesh supplied by the caller
(:meth:`Surface.from_mesh`). Each cut is stitched to even loops, so the lids and
lips have the same ordered topology whatever the surface underneath.

Lids lie on spheres around the eye centre and close by rotating each vertex
about the eye's horizontal axis, so they cannot dip into the cornea. Upper and
lower loops share columns, so the two margins reach the same points at a full
blink.
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field, fields

import numpy as np

SIDES = {'L': 1.0, 'R': -1.0}
SIDE_NAMES = {'L': 'Left', 'R': 'Right'}

EYE_RADIUS = 0.012
EYE_RADIUS_RANGE = (0.008, 0.0125)
CORNEA_APEX = 1.05          # cornea apex, in eye radii, along the gaze
LID_CLEARANCE = 0.0006      # radial gap between cornea apex and inner lid
LID_THICKNESS = 0.0016      # inner mucosa to outer skin at the margin
BLINK_MEET = 0.3            # where the lids meet, from the lower margin
BLINK_OVERLAP = 0.0001      # upper margin passes the lower by this much, so no light leaks
JAW_HINGE = (0.0, -0.010, -0.010)

RING = 64                   # vertices on every lid and lip loop; a multiple of four
LIP_OVERLAP = 0.00007       # each closed lip margin passes the seam by this much, so teeth never show
CAVITY_WALL = 0.004         # least tissue between the mouth cavity and the outer skin
STITCH_RINGS = 3            # rings of host surface relaxed around each cut
LID_FADE = 0.2              # share of the lid sphere's radius over which lids blend into the skin
LID_LOOPS, LIP_LOOPS, SOCKET_LOOPS = 16, 14, 6


@dataclass(frozen=True)
class Proportions:
    """The measurements that make one head differ from another. Metres."""
    width: float = 0.072            # half width of the skull
    depth: float = 0.092            # half depth
    height: float = 0.112           # half height
    jaw_taper: float = 0.22
    eye_x: float = 0.032
    eye_z: float = 0.012
    eye_depth: float = 0.0138       # eye centre behind the skin surface
    eye_half_width: float = 0.0115
    lid_up: float = 0.0052
    lid_down: float = 0.0042
    mouth_z: float = -0.045
    mouth_half_width: float = 0.022
    lip_fullness: float = 1.0
    nose_length: float = 0.020
    nose_width: float = 1.0
    brow: float = 0.0055
    orbit_hollow: float = 0.0032
    chin: float = 0.006

    RANGES = {
        'width': (0.060, 0.090), 'depth': (0.075, 0.110), 'height': (0.095, 0.135), 'jaw_taper': (0.05, 0.38),
        'eye_x': (0.027, 0.038), 'eye_z': (0.004, 0.022), 'eye_depth': (0.0125, 0.0160),
        'eye_half_width': (0.0095, 0.0130), 'lid_up': (0.0038, 0.0064), 'lid_down': (0.0030, 0.0052),
        'mouth_z': (-0.056, -0.038), 'mouth_half_width': (0.017, 0.028), 'lip_fullness': (0.4, 1.7),
        'nose_length': (0.010, 0.032), 'nose_width': (0.7, 1.5), 'brow': (0.0, 0.009),
        'orbit_hollow': (0.0, 0.005), 'chin': (0.0, 0.012),
    }

    def __post_init__(self):
        for row in fields(self):
            value = getattr(self, row.name)
            lo, hi = self.RANGES[row.name]
            if type(value) not in (int, float) or not math.isfinite(value) or not lo <= value <= hi:
                raise ValueError(f'proportion {row.name} must be a number in [{lo}, {hi}]')

    @classmethod
    def from_dict(cls, data):
        data = dict(data or {})
        unknown = sorted(set(data) - set(cls.RANGES))
        if unknown:
            raise ValueError('unknown proportion(s): ' + ', '.join(unknown))
        return cls(**data)

    def to_dict(self):
        return asdict(self)


DEFAULT = Proportions()
MOUTH_Z, MOUTH_HALF_WIDTH = DEFAULT.mouth_z, DEFAULT.mouth_half_width


def smooth(x):
    x = np.clip(x, 0.0, 1.0)
    return x * x * (3 - 2 * x)


def _gauss(value, sigma):
    return np.exp(-(value / sigma) ** 2)


def _soft_min(a, b, k):
    """A rounded minimum that never exceeds either argument."""
    h = np.maximum(k - np.abs(a - b), 0.0) / k
    return np.minimum(a, b) - h * h * k * 0.25


@dataclass
class Mesh:
    name: str
    vertices: np.ndarray
    faces: list
    regions: list = field(default_factory=list)          # one label per face
    groups: dict = field(default_factory=dict)           # name -> {vertex: weight}
    shapes: dict = field(default_factory=dict)           # ARKit name -> (N, 3) offsets
    uvs: np.ndarray | None = None                        # per vertex

    def weigh(self, group, index, weight):
        if weight > 1e-4:
            self.groups.setdefault(group, {})[int(index)] = float(min(1.0, weight))

    def weights(self, group):
        out = np.zeros(len(self.vertices))
        for index, weight in self.groups.get(group, {}).items():
            out[index] = weight
        return out


@dataclass
class Head:
    skin: Mesh
    eyes: dict                  # side -> {'globe': Mesh, 'cornea': Mesh, 'tear': Mesh}
    teeth_upper: Mesh
    teeth_lower: Mesh
    tongue: Mesh
    eye_centres: dict
    eye_radius: float
    rims: dict                  # side -> vertex indices of the orbital rim on the skin
    margins: dict               # (side, 'upper'|'lower') -> lid margin indices (inner edge), ordered in x
    outer_margins: dict         # the same columns on the outer edge of the lid
    orbit_rings: dict           # side -> list of loops, outermost first
    mouth_rim: list             # vertex indices of the lip margin loop
    landmarks: dict
    proportions: Proportions = DEFAULT

    def meshes(self):
        out = [self.skin, self.teeth_upper, self.teeth_lower, self.tongue]
        for side in SIDES:
            out += [self.eyes[side][part] for part in ('globe', 'cornea', 'tear')]
        return out


# ---- surfaces the features are cut into ---------------------------------------------
def _taper(p, z):
    return 1.0 - p.jaw_taper * smooth(-z / p.height)


def _relief(p, x, z):
    """Forward bumps and hollows of the face, in metres toward -Y."""
    x, z = np.asarray(x, float), np.asarray(z, float)
    ax = np.abs(x)
    nose_tip = p.mouth_z + 0.031
    wide = p.nose_width
    return (p.nose_length * _gauss(x, 0.0078 * wide) * _gauss(z - nose_tip, 0.0105)        # tip
            + 0.0085 * _gauss(x, 0.0058 * wide) * _gauss(z - (p.eye_z - 0.006), 0.022)     # bridge
            + 0.0070 * _gauss(ax - 0.0108 * wide, 0.0046) * _gauss(z - (nose_tip - 0.003), 0.0055)   # wings
            - 0.0035 * _gauss(ax - 0.0052 * wide, 0.0028) * _gauss(z - (nose_tip - 0.0095), 0.0028)  # nostrils
            + p.brow * _gauss(z - (p.eye_z + 0.021), 0.0085) * np.exp(-(x / 0.055) ** 4)   # brow ridge
            - p.orbit_hollow * _gauss(ax - p.eye_x, 0.0155) * _gauss(z - p.eye_z, 0.0125)  # orbits
            + 0.0026 * _gauss(ax - 0.040, 0.016) * _gauss(z - (p.eye_z - 0.022), 0.012)    # cheekbones
            - 0.0012 * _gauss(x, 0.0022) * _gauss(z - (p.mouth_z + 0.014), 0.007)          # philtrum
            - 0.0018 * _gauss(x, 0.015) * _gauss(z - (p.mouth_z - 0.019), 0.0055)          # under the lip
            + p.chin * _gauss(x, 0.019) * _gauss(z - (p.mouth_z - 0.036), 0.012))


def _analytic_y(p, x, z):
    """Front surface of the analytic face at ``(x, z)``."""
    x, z = np.asarray(x, float), np.asarray(z, float)
    xe = x / _taper(p, z)
    under = np.maximum(0.0, 1.0 - (xe / p.width) ** 2 - (z / p.height) ** 2)
    front = -p.depth * np.sqrt(under)
    return front - _relief(p, x, z) * smooth(-front / (0.5 * p.depth))


def skin_y(x, z, proportions=DEFAULT):
    return _analytic_y(proportions, x, z)


def _skull(p, segments, rings):
    """A closed head, with vertices gathered toward the face where detail is needed."""
    vertices = [(0.0, 0.0, p.height)]
    for i in range(1, rings):
        v = i / rings
        theta = math.pi * v + 0.17 * math.sin(2 * math.pi * v)
        z = p.height * math.cos(theta)
        for j in range(segments):
            u = (j + 0.5) / segments
            phi = -0.5 * math.pi + 2 * math.pi * u - 0.5 * math.sin(2 * math.pi * u)
            x = p.width * math.sin(theta) * math.cos(phi) * float(_taper(p, z))
            y = p.depth * math.sin(theta) * math.sin(phi)
            y -= float(_relief(p, x, z) * smooth(-y / (0.5 * p.depth)))
            vertices.append((x, y, z))
    vertices.append((0.0, 0.0, -p.height))
    at = lambda i, j: 1 + (i - 1) * segments + j % segments
    faces = [(0, at(1, j), at(1, j + 1)) for j in range(segments)]
    for i in range(1, rings - 1):
        faces += [(at(i, j), at(i + 1, j), at(i + 1, j + 1), at(i, j + 1)) for j in range(segments)]
    last = len(vertices) - 1
    faces += [(at(rings - 1, j), last, at(rings - 1, j + 1)) for j in range(segments)]
    return vertices, faces


class Surface:
    """A closed head to cut features into, with its front height field."""

    def __init__(self, vertices, faces, front_y, source):
        self.vertices, self.faces, self.front_y, self.source = vertices, faces, front_y, source

    @classmethod
    def analytic(cls, proportions=DEFAULT, *, segments=128, rings=96):
        vertices, faces = _skull(proportions, segments, rings)
        return cls(vertices, faces, lambda x, z: _analytic_y(proportions, x, z), 'analytic')

    @classmethod
    def from_mesh(cls, vertices, faces):
        """A sculpted head: closed, outward-facing, centred on the origin and looking along -Y."""
        v = np.asarray(vertices, float)
        faces = [tuple(int(i) for i in f) for f in faces]
        if v.ndim != 2 or v.shape[1] != 3 or len(v) < 100 or not np.isfinite(v).all():
            raise ValueError('A head surface needs at least 100 finite XYZ vertices')
        if not faces or any(len(f) < 3 or min(f) < 0 or max(f) >= len(v) for f in faces):
            raise ValueError('Invalid head surface faces')
        probe = Mesh('surface', v, faces)
        if open_edges(probe):
            raise ValueError('The head surface must be closed and consistently wound')
        if volume(probe) <= 0:
            raise ValueError('The head surface normals must point outward')
        tris = np.array([(f[0], f[i], f[i + 1]) for f in faces for i in range(1, len(f) - 1)])
        a, b, c = v[tris[:, 0]], v[tris[:, 1]], v[tris[:, 2]]
        front = (a[:, 1] < 0) | (b[:, 1] < 0) | (c[:, 1] < 0)
        a, b, c = a[front], b[front], c[front]

        def front_y(x, z):
            x, z = np.broadcast_arrays(np.asarray(x, float), np.asarray(z, float))
            query = np.c_[x.ravel(), z.ravel()]
            out = np.full(len(query), np.inf)
            lo = np.minimum(np.minimum(a, b), c)[:, [0, 2]]
            hi = np.maximum(np.maximum(a, b), c)[:, [0, 2]]
            near = np.all((hi >= query.min(0) - 1e-9) & (lo <= query.max(0) + 1e-9), axis=1)
            ta, tb, tc = a[near], b[near], c[near]
            if not len(ta):
                raise ValueError('A feature lies outside the supplied head')
            area = ((tb[:, 0] - ta[:, 0]) * (tc[:, 2] - ta[:, 2])
                    - (tc[:, 0] - ta[:, 0]) * (tb[:, 2] - ta[:, 2]))
            usable = np.abs(area) > 1e-14
            ta, tb, tc, area = ta[usable], tb[usable], tc[usable], area[usable]
            for start in range(0, len(query), 256):
                q = query[start:start + 256]
                qx, qz = q[:, 0][:, None], q[:, 1][:, None]
                w0 = ((tb[:, 0] - qx) * (tc[:, 2] - qz) - (tc[:, 0] - qx) * (tb[:, 2] - qz)) / area
                w1 = ((tc[:, 0] - qx) * (ta[:, 2] - qz) - (ta[:, 0] - qx) * (tc[:, 2] - qz)) / area
                w2 = 1 - w0 - w1
                hit = (w0 >= -1e-9) & (w1 >= -1e-9) & (w2 >= -1e-9)
                y = w0 * ta[:, 1] + w1 * tb[:, 1] + w2 * tc[:, 1]
                out[start:start + 256] = np.where(hit, y, np.inf).min(axis=1)
            if not np.isfinite(out).all():
                raise ValueError('A feature lies outside the supplied head')
            return out.reshape(x.shape)

        return cls([tuple(row) for row in v.tolist()], faces, front_y, 'mesh')


# ---- cutting and stitching ----------------------------------------------------------
def _cut(vertices, faces, regions, inside):
    """Remove faces whose centre satisfies ``inside`` and return the hole's directed boundary loop."""
    kept, labels = [], []
    for face, label in zip(faces, regions):
        centre = np.mean([vertices[i] for i in face], axis=0)
        if not inside(centre):
            kept.append(face)
            labels.append(label)
    if len(kept) == len(faces):
        raise ValueError('Aperture cut removed nothing; the head surface is too coarse here')
    edges = {(face[i], face[(i + 1) % len(face)]) for face in kept for i in range(len(face))}
    open_edges_ = {}
    for a, b in edges:
        if (b, a) not in edges:
            if a in open_edges_:
                raise ValueError('Aperture boundary pinches; change the cut size')
            open_edges_[a] = b
    loops = []
    while open_edges_:
        start = next(iter(open_edges_))
        loop = [start]
        while True:
            following = open_edges_.pop(loop[-1])
            if following == start:
                break
            loop.append(following)
        loops.append(loop)
    if len(loops) != 1:
        raise ValueError('A feature cut must leave exactly one hole')
    faces[:], regions[:] = kept, labels
    return loops[0]


class _Hole:
    """A cut boundary in the elliptical coordinates of its feature, ready to stitch to even loops."""

    def __init__(self, surface, vertices, faces, regions, centre_xz, semi, *, max_edge):
        cx, cz = centre_xz
        a, b = semi

        def inside(c):
            return c[1] < 0 and ((c[0] - cx) / a) ** 2 + ((c[2] - cz) / b) ** 2 < 1

        self.loop = _cut(vertices, faces, regions, inside)
        points = np.array([vertices[i] for i in self.loop])
        xz = points[:, [0, 2]]
        steps = np.linalg.norm(np.roll(xz, -1, axis=0) - xz, axis=1)
        if steps.max() > max_edge:
            raise ValueError(f'The head surface is too coarse around a feature: {steps.max() * 1000:.1f} mm edges, '
                             f'{max_edge * 1000:.1f} mm allowed')
        # round off the staircase left by the cut, keeping every vertex on the surface
        for _ in range(4):
            xz = 0.5 * xz + 0.25 * (np.roll(xz, 1, axis=0) + np.roll(xz, -1, axis=0))
        ys = surface.front_y(xz[:, 0], xz[:, 1])
        for index, (x, z), y in zip(self.loop, xz, ys):
            vertices[index] = (float(x), float(y), float(z))
        self.centre, self.semi = np.array([cx, cz]), np.array([a, b])
        angle = np.arctan2((xz[:, 1] - cz) / b, (xz[:, 0] - cx) / a)
        turned = np.angle(np.exp(1j * np.diff(np.append(angle, angle[0])))).sum()
        self.turn = 1.0 if turned > 0 else -1.0
        self.angle = self.turn * angle
        # the largest ellipse of this shape that stays inside the boundary polygon
        samples = np.concatenate([xz + (np.roll(xz, -1, axis=0) - xz) * f for f in (0.0, 0.25, 0.5, 0.75)])
        self.inner_scale = float(np.sqrt((((samples - self.centre) / self.semi) ** 2).sum(axis=1)).min()) * 0.93
        self.theta = self.turn * 2 * math.pi * np.arange(RING) / RING
        cos, sin = np.cos(self.theta), np.sin(self.theta)
        cos[np.abs(cos) < 1e-12], sin[np.abs(sin) < 1e-12] = 0.0, 0.0
        self.cos, self.sin = cos, sin
        self.start = self.centre + self.inner_scale * self.semi * np.c_[cos, sin]

    def stitch(self, faces, regions, ring, region):
        """Triangles from the irregular boundary to the first even loop, matched by angle."""
        first = int(np.argmin(np.abs(np.angle(np.exp(1j * self.angle)))))
        outer = self.loop[first:] + self.loop[:first]
        angle = np.concatenate([self.angle[first:], self.angle[:first]])
        start = float(np.angle(np.exp(1j * angle[0])))
        angle = start + np.concatenate([[0.0], np.cumsum(np.angle(np.exp(1j * np.diff(angle))))])
        angle = np.minimum(np.maximum.accumulate(angle), start + 2 * math.pi - 1e-6)
        n, m = len(outer), len(ring)
        ua = list(angle / (2 * math.pi)) + [start / (2 * math.pi) + 1.0]
        i = j = 0
        while i < n or j < m:
            if j >= m or (i < n and ua[i + 1] <= (j + 1) / m):
                faces.append((outer[(i + 1) % n], outer[i % n], ring[j % m]))
                i += 1
            else:
                faces.append((outer[i % n], ring[j % m], ring[(j + 1) % m]))
                j += 1
            regions.append(region)


def _relax(surface, vertices, faces, loop, fixed, *, rings=STITCH_RINGS, passes=30):
    """Even out the stitched seam across the surface so no triangle is folded or slivered.

    The cut boundary and a few rings of host surface around it slide over the
    front height field. ``fixed`` (the first even loop) and everything further
    out than ``rings`` stay where they are.
    """
    near = {}
    for face in faces:
        for i, a in enumerate(face):
            b = face[(i + 1) % len(face)]
            near.setdefault(a, set()).add(b)
            near.setdefault(b, set()).add(a)
    region, edge = set(loop), set(loop)
    for _ in range(rings):
        edge = {j for i in edge for j in near[i]} - region - fixed
        region |= edge
    moving = sorted(i for i in region - fixed if vertices[i][1] < 0)
    for _ in range(passes):
        xz = np.array([np.mean([(vertices[j][0], vertices[j][2]) for j in near[i]], axis=0) for i in moving])
        now = np.array([(vertices[i][0], vertices[i][2]) for i in moving])
        xz = now + 0.6 * (xz - now)
        ys = surface.front_y(xz[:, 0], xz[:, 1])
        for i, (x, z), y in zip(moving, xz, ys):
            vertices[i] = (float(x), float(y), float(z))


def _loop_faces(faces, regions, previous, current, region):
    n = len(previous)
    for i in range(n):
        faces.append((previous[(i + 1) % n], previous[i], current[i], current[(i + 1) % n]))
        regions.append(region)


def _close(faces, regions, loop, pole, region):
    n = len(loop)
    for i in range(n):
        faces.append((loop[(i + 1) % n], loop[i], pole))
        regions.append(region)


def _append(vertices, point):
    vertices.append((float(point[0]), float(point[1]), float(point[2])))
    return len(vertices) - 1


# ---- lids ---------------------------------------------------------------------------
def outer_radius(radius):
    return radius * CORNEA_APEX + LID_CLEARANCE + LID_THICKNESS


def inner_radius(radius):
    return radius * CORNEA_APEX + LID_CLEARANCE


def eye_angle(points, centre):
    """Angle of each point about the eye's left-right axis; 0 is straight ahead, positive is up."""
    q = np.atleast_2d(points) - centre
    return np.arctan2(q[:, 2], -q[:, 1])


def rotate_about_eye(point, centre, angle):
    """Rotate about the eye's left-right axis; positive angles lift the front of the lid."""
    q = np.asarray(point, float) - centre
    radius = math.hypot(q[1], q[2])
    phi = math.atan2(q[2], -q[1]) + angle
    return centre + np.array([q[0], -radius * math.cos(phi), radius * math.sin(phi)])


def _slerp(a, b, t):
    cos = float(np.clip(a @ b, -1, 1))
    angle = math.acos(cos)
    if angle < 1e-6:
        return a
    return (math.sin((1 - t) * angle) * a + math.sin(t * angle) * b) / math.sin(angle)


def _orbit(surface, p, vertices, faces, regions, side, centre, radius):
    """Cut an orbit and build its loops: skin funnel, lid, margin thickness and the socket behind the eye."""
    hole = _Hole(surface, vertices, faces, regions, (centre[0], centre[2]),
                 (p.eye_half_width + 0.0095, p.lid_up + 0.0118), max_edge=0.0085)
    cos, sin = hole.cos, hole.sin
    aperture = np.c_[centre[0] + p.eye_half_width * cos,
                     centre[2] + np.where(sin >= 0, p.lid_up, p.lid_down) * np.sign(sin) * np.abs(sin) ** 1.15]
    outer, inner = outer_radius(radius), inner_radius(radius)
    upper = sin >= 0
    rings = []
    for k in range(1, LID_LOOPS + 1):
        t = k / LID_LOOPS
        along = 0.5 * t + 0.5 * float(smooth(t))
        xz = hole.start + (aperture - hole.start) * along
        front = surface.front_y(xz[:, 0], xz[:, 1])
        q2 = (xz[:, 0] - centre[0]) ** 2 + (xz[:, 1] - centre[2]) ** 2
        over = outer ** 2 - q2
        # fade to the skin before the lid sphere turns away, or vertices near its silhouette dive inward
        hold = smooth((outer - np.sqrt(q2)) / (LID_FADE * outer))
        sphere = front + (centre[1] - np.sqrt(np.maximum(over, 0)) - front) * np.where(over > 0, hold, 0.0)
        y = front + (sphere - front) * float(smooth((t - 0.15) / 0.75))
        y = y + np.where(upper, 0.0014, 0.0006) * _gauss(t - 0.45, 0.10)          # the lid crease
        floor = (inner + 0.0007) ** 2 - q2                                        # never inside the eye
        y = np.where(floor > 0, _soft_min(y, centre[1] - np.sqrt(np.maximum(floor, 0)), 0.0008), y)
        if k == LID_LOOPS:
            y = sphere
        ring = [_append(vertices, (xz[n, 0], y[n], xz[n, 1])) for n in range(RING)]
        if not rings:
            hole.stitch(faces, regions, ring, 'orbit')
            _relax(surface, vertices, faces, hole.loop, set(ring))
        else:
            _loop_faces(faces, regions, rings[-1], ring, 'orbit' if t < 0.6 else 'lid')
        rings.append(ring)
    margin_outer = rings[-1]
    directions = np.array([np.array(vertices[i]) - centre for i in margin_outer])
    directions /= np.linalg.norm(directions, axis=1)[:, None]
    margin_inner = [_append(vertices, centre + inner * directions[n]) for n in range(RING)]
    _loop_faces(faces, regions, margin_outer, margin_inner, 'margin')
    back = np.array([0.0, 1.0, 0.0])
    socket, previous = [], margin_inner
    for j in range(1, SOCKET_LOOPS + 1):
        ring = [_append(vertices, centre + inner * _slerp(directions[n], back, j / (SOCKET_LOOPS + 1)))
                for n in range(RING)]
        _loop_faces(faces, regions, previous, ring, 'socket')
        socket.append(ring)
        previous = ring
    pole = _append(vertices, centre + inner * back)
    _close(faces, regions, previous, pole, 'socket')

    # How far each vertex travels with its margin: all the way at the margin, not at all past the fold.
    table = np.array([[vertices[i] for i in ring] for ring in rings])            # loops x RING x 3
    angles = np.arctan2(table[:, :, 2] - centre[2], -(table[:, :, 1] - centre[1]))
    fold = angles[LID_LOOPS // 5]
    span = fold - angles[-1]
    span = np.where(np.abs(span) < 1e-6, 1e-6, span)
    share = np.clip((fold[None, :] - angles) / span[None, :], 0.0, 1.0)
    share = np.maximum.accumulate(share, axis=0)
    # Toward the corners a column's own travel shrinks to nothing and the ratio above turns noisy,
    # so those columns borrow the profile of the columns across the middle of the same lid.
    own = smooth(np.abs(sin) / 0.7)
    for half in (upper, ~upper):
        profile = np.median(share[:, half & (np.abs(sin) > 0.7)], axis=1)[:, None]
        share[:, half] = own[half] * share[:, half] + (1 - own[half]) * profile
    share[:LID_LOOPS // 5 + 1] = 0.0
    share = 0.6 * share + 0.4 * smooth(share)
    corner = np.abs(sin) < 1e-9
    records = []                                        # (index, column, upper, share)
    for k, ring in enumerate(rings):
        records += [(ring[n], n, bool(upper[n]), 0.0 if corner[n] else float(share[k, n])) for n in range(RING)]
    records += [(margin_inner[n], n, bool(upper[n]), 0.0 if corner[n] else 1.0) for n in range(RING)]
    for j, ring in enumerate(socket, 1):
        fade = float(1 - smooth(j / 3.5))
        records += [(ring[n], n, bool(upper[n]), 0.0 if corner[n] else fade) for n in range(RING)]
    records.append((pole, 0, True, 0.0))

    order = lambda mask, ring: [ring[n] for n in sorted((n for n in range(RING) if mask[n]),
                                                         key=lambda n: (round(float(aperture[n, 0]), 9)))]
    masks = {'upper': sin >= -1e-9, 'lower': sin <= 1e-9}
    return {'rim': list(hole.loop), 'records': records, 'rings': rings + [margin_inner] + socket,
            'margin_inner': margin_inner, 'sin': sin, 'cos': cos,
            'margins': {name: order(mask, margin_inner) for name, mask in masks.items()},
            'outer_margins': {name: order(mask, margin_outer) for name, mask in masks.items()}}


def lid_shifts(points, centre, orbit, radius):
    """Radians each column's margin turns for a full blink: ``(RING,)``, negative moves down."""
    angle = eye_angle(points[orbit['margin_inner']], centre)
    mirrored = angle[(-np.arange(RING)) % RING]                  # column n mirrors column RING - n
    is_upper = orbit['sin'] >= 0
    up = np.where(is_upper, angle, mirrored)
    low = np.where(is_upper, mirrored, angle)
    meet = low + BLINK_MEET * (up - low)
    shift = meet - angle
    overlap = BLINK_OVERLAP / inner_radius(radius) * np.abs(orbit['sin']) ** 0.25
    return np.where(orbit['sin'] > 1e-9, shift - overlap, shift)


# ---- mouth ---------------------------------------------------------------------------
def seam_z(p, x):
    """Height of the closed lip line: a soft cupid's bow with corners a touch high."""
    x = np.asarray(x, float)
    u = x / p.mouth_half_width
    return (p.mouth_z - 0.0007 * _gauss(x, 0.0042) + 0.0004 * _gauss(np.abs(x) - 0.0082, 0.0052)
            + 0.0006 * u ** 2)


def _mouth(surface, p, vertices, faces, regions):
    w = p.mouth_half_width
    hole = _Hole(surface, vertices, faces, regions, (0.0, p.mouth_z), (w + 0.0078, 0.0138), max_edge=0.0085)
    cos, sin = hole.cos, hole.sin
    # the upper lip closes a hair over the lower one
    aperture = np.c_[w * cos, seam_z(p, w * cos) - LIP_OVERLAP * np.sign(sin) * np.abs(sin) ** 0.5]
    taper = np.sqrt(np.maximum(0.0, 1 - np.clip(np.abs(aperture[:, 0]) / w, 0, 1) ** 2))
    upper = sin >= 0
    records = []                                            # (index, sin, t, label)

    def add(point, n, t, label):
        index = _append(vertices, point)
        records.append((index, float(sin[n]), t, label))
        return index

    previous = None
    for k in range(1, LIP_LOOPS + 1):
        t = k / LIP_LOOPS
        along = 0.5 * t + 0.5 * float(smooth(t))
        xz = hole.start + (aperture - hole.start) * along
        x = xz[:, 0]
        bow = (0.0016 * (_gauss(x - 0.0068, 0.0046) + _gauss(x + 0.0068, 0.0046)) - 0.0004 * _gauss(x, 0.0034))
        window = float(_gauss(t - 0.5, 0.18) * (1 - smooth((t - 0.75) / 0.25)))
        z = xz[:, 1] + np.where(sin > 0, bow * window * p.lip_fullness, 0.0)
        front = surface.front_y(x, z)
        bulge = np.where(upper, 0.0030 * _gauss(t - 0.76, 0.20), 0.0040 * _gauss(t - 0.73, 0.22))
        y = front - (bulge + 0.0010 * float(smooth((t - 0.8) / 0.2))) * taper * p.lip_fullness
        y = y + np.where(sin < 0, 0.0004 * float(smooth((t - 0.75) / 0.25)), 0.0)       # lower lip tucks behind
        label = 'lip' if t > 0.45 else 'skin'
        ring = [add((x[n], y[n], z[n]), n, t, label) for n in range(RING)]
        if previous is None:
            hole.stitch(faces, regions, ring, 'skin')
            _relax(surface, vertices, faces, hole.loop, set(ring))
        else:
            _loop_faces(faces, regions, previous, ring, label)
        previous = ring
    margin = previous
    front = float(surface.front_y(0.0, p.mouth_z))
    inner = [add((vertices[margin[n]][0] * 0.985, vertices[margin[n]][1] + 0.0038,
                  vertices[margin[n]][2] + 0.00025 * np.sign(sin[n])), n, 1.0, 'lip_inner') for n in range(RING)]
    _loop_faces(faces, regions, previous, inner, 'lip_inner')
    previous = inner
    # the vestibule, then the dome of the cavity
    for y, half_width, half_height in ((front + 0.0050, w + 0.0042, 0.0130), (front + 0.020, w + 0.0076, 0.0188),
                                       (front + 0.033, w + 0.0040, 0.0172), (front + 0.043, w - 0.0040, 0.0122),
                                       (front + 0.049, 0.0080, 0.0056)):
        x, z = half_width * cos, p.mouth_z - 0.001 + half_height * sin
        depth = np.maximum(y, surface.front_y(x, z) + CAVITY_WALL)        # the cavity never breaks the skin
        ring = [add((x[n], depth[n], z[n]), n, 1.0, 'mouth') for n in range(RING)]
        _loop_faces(faces, regions, previous, ring, 'mouth')
        previous = ring
    pole = _append(vertices, (0.0, front + 0.051, p.mouth_z - 0.001))
    records.append((pole, 0.0, 1.0, 'mouth'))
    _close(faces, regions, previous, pole, 'mouth')
    return {'margin': margin, 'records': records, 'side': [float(np.sign(v)) for v in sin]}


def _jaw_weights(p, points, lips, lid_indices):
    """Chin and lower lip swing with the jaw; upper lip, lids and the back of the head stay."""
    y, z = points[:, 1], points[:, 2]
    jaw = smooth((p.mouth_z + 0.008 - z) / 0.022) * smooth((0.030 - y) / 0.065)
    for index, sin, t, _ in lips:
        # corners go half way and the sides follow an ellipse, so an open mouth is not a rectangle
        lip = 0.5 - 0.5 * math.copysign(abs(sin) ** 0.6, sin)
        blend = float(smooth(t / 0.8))
        jaw[index] = jaw[index] * (1 - blend) + lip * blend
    jaw[list(lid_indices)] = 0.0
    return np.clip(jaw, 0.0, 1.0)


# ---- expression shapes --------------------------------------------------------------
def _expressions(skin, p, orbits, lips, centres, radius):
    points = skin.vertices
    x, y, z = points[:, 0], points[:, 1], points[:, 2]
    n = len(points)
    mz, mw = p.mouth_z, p.mouth_half_width
    face = smooth(-(y + 0.02) / 0.03)
    # lids are moved by the eye shapes only; everything else fades out over them
    lid_share = np.zeros(n)
    for orbit in orbits.values():
        for index, _, _, share in orbit['records']:
            lid_share[index] = share
    free = 1.0 - lid_share

    lip_side = np.zeros(n)                  # +1 upper lip, -1 lower lip, faded toward the corners
    lip_weight = np.zeros(n)
    for index, sin, t, label in lips:
        lip_side[index] = np.sign(sin)
        lip_weight[index] = smooth((t - 0.3) / 0.5) * min(1.0, abs(sin) * 2.5) * (0.35 if label == 'mouth' else 1)
    upper = np.where((lip_side > 0), lip_weight, 0.0)
    lower = np.where((lip_side < 0), lip_weight, 0.0)
    # skin beyond the lip loops follows its lip, fading with distance
    near = _gauss(x, 0.028) * face
    upper = np.maximum(upper, near * _gauss(z - (mz + 0.008), 0.006) * (z > mz))
    lower = np.maximum(lower, near * _gauss(z - (mz - 0.008), 0.007) * (z < mz))
    mouth = face * _gauss(x, mw + 0.006) * _gauss(z - mz, 0.014)

    def move(shape, weight, vector):
        offsets = skin.shapes.setdefault(shape, np.zeros((n, 3)))
        offsets += (weight * free)[:, None] * np.asarray(vector, float)

    def spot(cx, cz, sx, sz):
        return face * _gauss(x - cx, sx) * _gauss(z - cz, sz)

    brow_z = p.eye_z + 0.021
    move('browInnerUp', spot(0.012, brow_z, 0.012, 0.010) + spot(-0.012, brow_z, 0.012, 0.010), (0, -0.0005, 0.0052))
    for side, s in SIDES.items():
        name = SIDE_NAMES[side]
        half = smooth((s * x + 0.004) / 0.008)            # this side of the face
        corner = spot(s * mw, mz, 0.011, 0.010)
        move(f'browOuterUp{name}', spot(s * 0.045, brow_z - 0.001, 0.015, 0.010), (0, 0, 0.0055))
        move(f'browDown{name}', spot(s * 0.026, brow_z - 0.001, 0.020, 0.010), (-s * 0.0012, 0.0006, -0.0045))
        move(f'cheekSquint{name}', spot(s * 0.034, p.eye_z - 0.020, 0.016, 0.011), (0, -0.0012, 0.0042))
        move(f'noseSneer{name}', spot(s * 0.011, mz + 0.028, 0.008, 0.010), (s * 0.0007, -0.0004, 0.0038))
        move(f'mouthSmile{name}', corner, (s * 0.0045, 0.0022, 0.0052))
        move(f'mouthFrown{name}', corner, (s * 0.0006, 0.0008, -0.0052))
        move(f'mouthDimple{name}', corner, (s * 0.0032, 0.0030, 0.0))
        move(f'mouthStretch{name}', corner, (s * 0.0062, 0.0018, -0.0012))
        move(f'mouthUpperUp{name}', upper * half, (0, -0.0004, 0.0042))
        move(f'mouthLowerDown{name}', lower * half, (0, -0.0004, -0.0042))
        move(f'mouthPress{name}', upper * half, (0, 0.0014, -0.0007))
        move(f'mouthPress{name}', lower * half, (0, 0.0014, 0.0007))
    inward = np.zeros((n, 3))
    inward[:, 0] = -x * 0.34 * mouth
    skin.shapes['mouthPucker'] = inward + mouth[:, None] * np.array([0.0, -0.0055, 0.0])
    skin.shapes['mouthFunnel'] = inward * 0.6 + mouth[:, None] * np.array([0.0, -0.006, 0.0])
    move('mouthFunnel', upper, (0, 0, 0.0028))
    move('mouthFunnel', lower, (0, 0, -0.0028))
    move('mouthRollUpper', upper, (0, 0.0030, -0.0010))
    move('mouthRollLower', lower, (0, 0.0030, 0.0010))
    move('mouthShrugUpper', upper, (0, -0.0022, 0.003))
    move('mouthShrugLower', np.maximum(lower, spot(0, mz - 0.027, 0.018, 0.016)), (0, -0.0012, 0.0045))
    move('tongueOut', lower, (0, -0.0003, -0.0012))       # the lower lip gives way to the tongue
    move('mouthClose', lower, (0, 0, 0.0014))
    move('mouthClose', upper, (0, 0, -0.0004))
    puff = (spot(0.038, mz + 0.010, 0.018, 0.02) + spot(-0.038, mz + 0.010, 0.018, 0.02)) * free
    skin.shapes['cheekPuff'] = np.c_[np.sign(x) * 0.005 * puff, -0.007 * puff, np.zeros(n)]
    move('corr_smile_cheek', spot(0.03, p.eye_z - 0.028, 0.014, 0.012) + spot(-0.03, p.eye_z - 0.028, 0.014, 0.012),
         (0, -0.0022, 0.0006))
    move('corr_brow_lips', spot(0, brow_z - 0.007, 0.012, 0.008), (0, 0.0012, -0.0006))
    move('corr_jaw_stretch', lower, (0, 0.0016, 0.0006))
    move('corr_jaw_drop_stretch', lower, (0, 0.0010, 0.0004))

    # nothing but the eyes themselves may push skin toward a cornea
    floor = inner_radius(radius)
    for centre in centres.values():
        rest = np.linalg.norm(points - centre, axis=1)
        near_eye = rest < outer_radius(radius) + 0.008
        for offsets in skin.shapes.values():
            moved = points[near_eye] + offsets[near_eye] - centre
            distance = np.linalg.norm(moved, axis=1)
            limit = np.minimum(rest[near_eye], floor)
            short = distance < limit
            if short.any():
                fixed = centre + moved[short] * (limit[short] / distance[short])[:, None]
                index = np.flatnonzero(near_eye)[short]
                offsets[index] = fixed - points[index]

    # the lids
    for side in SIDES:
        name, centre, orbit = SIDE_NAMES[side], centres[side], orbits[side]
        blink = lid_shifts(points, centre, orbit, radius)
        aperture_x = points[orbit['margin_inner'], 0] - centre[0]
        reach = np.sqrt(np.maximum(0.0, 1 - (aperture_x / (np.abs(aperture_x).max() or 1.0)) ** 2))
        is_upper = orbit['sin'] >= 0
        columns = {f'eyeBlink{name}': blink,
                   f'eyeWide{name}': np.where(is_upper, 0.16, -0.07) * reach,
                   f'eyeSquint{name}': np.where(is_upper, -0.14, 0.16) * reach}
        for shape, shift in columns.items():
            offsets = np.zeros((n, 3))
            for index, column, _, share in orbit['records']:
                if share > 1e-4:
                    offsets[index] = rotate_about_eye(points[index], centre, shift[column] * share) - points[index]
            skin.shapes[shape] = offsets


# ---- eyes, teeth, tongue -----------------------------------------------------------
def _lathe(name, centre, profile, segments, labels):
    """Revolve ``(radial, forward)`` pairs about the gaze axis; radial 0 ends become poles."""
    vertices, rows = [], []
    for radial, forward in profile:
        if radial < 1e-9:
            rows.append([len(vertices)])
            vertices.append(centre + np.array([0.0, -forward, 0.0]))
            continue
        row = []
        for j in range(segments):
            a = 2 * math.pi * j / segments
            row.append(len(vertices))
            vertices.append(centre + np.array([radial * math.cos(a), -forward, radial * math.sin(a)]))
        rows.append(row)
    faces, regions = [], []
    for k in range(len(rows) - 1):
        a, b = rows[k], rows[k + 1]
        for j in range(segments):
            k1 = (j + 1) % segments
            if len(a) == 1:
                faces.append((a[0], b[j], b[k1]))
            elif len(b) == 1:
                faces.append((a[j], b[0], a[k1]))
            else:
                faces.append((a[j], b[j], b[k1], a[k1]))
            regions.append(labels[k])
    mesh = Mesh(name, np.array(vertices), faces, regions)
    _orient_outward(mesh)
    return mesh


def volume(mesh):
    """Signed volume of a closed mesh; positive when normals point out."""
    total = 0.0
    for face in mesh.faces:
        a = mesh.vertices[face[0]]
        for i in range(1, len(face) - 1):
            total += float(a @ np.cross(mesh.vertices[face[i]], mesh.vertices[face[i + 1]]))
    return total / 6.0


def _orient_outward(mesh):
    if volume(mesh) < 0:
        mesh.faces = [tuple(reversed(f)) for f in mesh.faces]


def _eye(side, centre, radius):
    limbus = math.radians(28)
    rho_l, z_l = radius * math.sin(limbus), radius * math.cos(limbus)
    rho_p, bowl = 0.17 * radius, 0.12 * radius
    profile, labels = [(0.0, -radius)], []
    for i in range(1, 17):
        psi = math.pi - (math.pi - limbus) * i / 16
        profile.append((radius * math.sin(psi), radius * math.cos(psi)))
        labels.append('sclera')
    for i in range(1, 9):
        rho = rho_l - (rho_l - rho_p) * i / 8
        profile.append((rho, z_l - bowl * (1 - ((rho - rho_p) / (rho_l - rho_p)) ** 2)))
        labels.append('iris')
    profile.append((0.0, z_l - bowl))
    labels.append('pupil')
    globe = _lathe(f'EYE_globe.{side}', centre, profile, 48, labels)
    # UVs for the iris stroma: angle around the gaze, then distance from pupil to limbus
    rel = globe.vertices - centre
    radial = np.hypot(rel[:, 0], rel[:, 2])
    globe.uvs = np.c_[np.arctan2(rel[:, 2], rel[:, 0]) / (2 * math.pi) + 0.5, (radial - rho_p) / (rho_l - rho_p)]

    apex = CORNEA_APEX * radius
    c = (apex ** 2 - rho_l ** 2 - z_l ** 2) / (2 * (apex - z_l))
    r_c = apex - c
    edge = math.asin(min(1.0, rho_l / r_c))
    outer = [(r_c * math.sin(edge * i / 10), c + r_c * math.cos(edge * i / 10)) for i in range(11)]
    thickness = 0.0004
    inner = [(rho, max(z_l, forward - thickness * (1 - (rho / rho_l) ** 4))) for rho, forward in reversed(outer[:-1])]
    cornea = _lathe(f'EYE_cornea.{side}', centre, outer + inner, 48, ['cornea'] * 20)
    for mesh in (globe, cornea):
        for i in range(len(mesh.vertices)):
            mesh.weigh(f'DEF_eye.{side}', i, 1.0)
    return globe, cornea


def _tube(name, path, radii, segments=10, label='tube'):
    """A closed tube along ``path`` with per-point ``(across, up)`` radii."""
    vertices, faces = [], []
    for k, point in enumerate(path):
        ahead = path[min(k + 1, len(path) - 1)] - path[max(k - 1, 0)]
        ahead = ahead / np.linalg.norm(ahead)
        across = np.cross(ahead, (0.0, 0.0, 1.0))
        across /= np.linalg.norm(across)
        up = np.cross(across, ahead)
        a, b = radii[k]
        for j in range(segments):
            angle = 2 * math.pi * j / segments
            vertices.append(point + across * a * math.cos(angle) + up * b * math.sin(angle))
    for k in range(len(path) - 1):
        for j in range(segments):
            p, q = k * segments + j, k * segments + (j + 1) % segments
            faces.append((p, p + segments, q + segments, q))
    first, last = len(vertices), len(vertices) + 1
    vertices += [path[0], path[-1]]
    for j in range(segments):
        faces.append((first, j, (j + 1) % segments))
        base = (len(path) - 1) * segments
        faces.append((last, base + (j + 1) % segments, base + j))
    mesh = Mesh(name, np.array(vertices), faces, [label] * len(faces))
    _orient_outward(mesh)
    return mesh


def _merge(name, parts):
    vertices, faces, regions = [], [], []
    for part in parts:
        base = len(vertices)
        vertices += list(part.vertices)
        faces += [tuple(base + i for i in face) for face in part.faces]
        regions += part.regions
    return Mesh(name, np.array(vertices), faces, regions)


# (width along the arch, depth, squareness, pointedness), midline outward
_TEETH = (('central_incisor', 8.6, 0.72, 0.38, 0.0), ('lateral_incisor', 6.6, 0.70, 0.40, 0.0),
          ('canine', 7.4, 0.90, 0.60, 0.45), ('first_premolar', 7.0, 1.05, 0.50, 0.15),
          ('second_premolar', 7.0, 1.10, 0.48, 0.10), ('first_molar', 10.0, 1.25, 0.40, 0.0),
          ('second_molar', 9.2, 1.20, 0.40, 0.0))


def _tooth(centre, along, half_width, half_depth, half_height, *, square, point, upper):
    """A closed rounded crown; ``point`` narrows the biting edge toward a cusp."""
    across = np.cross(along, (0.0, 0.0, 1.0))
    across /= np.linalg.norm(across)
    shape = lambda v: math.copysign(abs(v) ** square, v)
    bite = -1.0 if upper else 1.0                       # which way the biting edge faces
    segments, rings = 12, 8

    def place(u, v, w):
        toward_edge = max(0.0, w * bite)
        narrow = 1.0 - point * toward_edge
        return (centre + along * half_width * u * narrow + across * half_depth * v * (1 - 0.35 * toward_edge)
                + np.array([0, 0, half_height * w]))

    vertices = [place(0.0, 0.0, 1.0)]
    for i in range(1, rings):
        t = math.pi * i / rings
        for j in range(segments):
            a = 2 * math.pi * j / segments
            vertices.append(place(shape(math.sin(t) * math.cos(a)), shape(math.sin(t) * math.sin(a)),
                                  shape(math.cos(t))))
    vertices.append(place(0.0, 0.0, -1.0))
    at = lambda i, j: 1 + (i - 1) * segments + j % segments
    faces = [(0, at(1, j), at(1, j + 1)) for j in range(segments)]
    for i in range(1, rings - 1):
        faces += [(at(i, j), at(i + 1, j), at(i + 1, j + 1), at(i, j + 1)) for j in range(segments)]
    faces += [(at(rings - 1, j), len(vertices) - 1, at(rings - 1, j + 1)) for j in range(segments)]
    mesh = Mesh('tooth', np.array(vertices), faces, ['tooth'] * len(faces))
    _orient_outward(mesh)
    return mesh


def _arch(name, p, upper, front_y):
    z = p.mouth_z + (0.0028 if upper else -0.0049)
    w = p.mouth_half_width - 0.0005
    point = lambda s: np.array([w * s, front_y + 0.019 * s * s + (0.0 if upper else 0.0022), z])
    s = np.linspace(-1, 1, 400)
    length = np.concatenate([[0], np.cumsum([np.linalg.norm(point(b) - point(a)) for a, b in zip(s, s[1:])])])
    widths = np.array([row[1] for row in _TEETH], float)
    widths *= length[-1] / 2 / widths.sum()
    parts = []
    middle = length[-1] / 2
    for direction in (-1.0, 1.0):
        walked = 0.0
        for (_, _, depth, square, pointed), span in zip(_TEETH, widths):
            at = float(np.interp(middle + direction * (walked + span / 2), length, s))
            walked += span
            along = point(min(1, at + 0.01)) - point(max(-1, at - 0.01))
            along /= np.linalg.norm(along)
            tall = 0.0040 if upper else 0.0035
            parts.append(_tooth(point(at), along, span * 0.47, 0.00165 * depth, tall * (1.0 if pointed else 0.96),
                                square=square, point=pointed, upper=upper))
    lift = np.array([0.0, 0.0009, 0.0048 if upper else -0.0044])
    path = np.array([point(v) + lift for v in np.linspace(-1.02, 1.02, 41)])
    gum = _tube('gingiva', path, [(0.0024, 0.0021)] * len(path), 12, 'gingiva')
    return _merge(name, [gum, *parts])


def _tongue(p, front_y):
    steps = 20
    ys = np.linspace(front_y + 0.034, front_y + 0.0045, steps)
    path = []
    for i, y in enumerate(ys):
        u = i / (steps - 1)
        root = max(0.0, 1 - u / 0.3)
        path.append((0.0, y, p.mouth_z - 0.0078 + 0.0022 * math.sin(math.pi * u) - 0.0045 * root ** 2))
    path = np.array(path)
    width = p.mouth_half_width - 0.0062
    radii = []
    for i in range(steps):
        u = i / (steps - 1)
        end = math.sqrt(max(0.04, 1 - max(0.0, (u - 0.72) / 0.28) ** 2))
        radii.append(((width - 0.0042 * u) * end, (0.0048 - 0.0022 * u) * end))
    mesh = _tube('TONGUE', path, radii, 24, 'tongue')
    for i, vertex in enumerate(mesh.vertices):
        u = float(np.clip((front_y + 0.034 - vertex[1]) / 0.030, 0, 1))       # 0 at the root, 1 at the tip
        a = 1 - smooth((u - 0.2) / 0.3)
        c = smooth((u - 0.55) / 0.3)
        mesh.weigh('DEF_tongue_01', i, float(a))
        mesh.weigh('DEF_tongue_02', i, float(max(0.0, 1 - a - c)))
        mesh.weigh('DEF_tongue_03', i, float(c))
    reach = np.clip((front_y + 0.034 - mesh.vertices[:, 1]) / 0.030, 0, 1) ** 1.5
    # out and up, so it rides over the lower teeth and lip instead of through them
    mesh.shapes['tongueOut'] = np.c_[np.zeros(len(reach)), -0.020 * reach, 0.0035 * np.minimum(1.0, 1.6 * reach)]
    return mesh


# ---- the assembled head --------------------------------------------------------------
def eye_centres_for(surface, p):
    y = float(surface.front_y(p.eye_x, p.eye_z)) + p.eye_depth
    return {side: np.array([s * p.eye_x, y, p.eye_z]) for side, s in SIDES.items()}


def build_head(eye_radius=EYE_RADIUS, *, proportions=None, surface=None, segments=128, rings=96):
    """A complete, watertight anatomical head with its eyes, teeth, tongue and shapes."""
    lo, hi = EYE_RADIUS_RANGE
    if type(eye_radius) not in (int, float) or not lo <= eye_radius <= hi:
        raise ValueError('eye_radius is 8..12.5 mm for a human-scale head')
    p = proportions if isinstance(proportions, Proportions) else Proportions.from_dict(proportions)
    surface = surface or Surface.analytic(p, segments=segments, rings=rings)
    vertices, faces = list(surface.vertices), list(surface.faces)
    regions = ['skin'] * len(faces)
    centres = eye_centres_for(surface, p)
    orbits = {side: _orbit(surface, p, vertices, faces, regions, side, centres[side], eye_radius) for side in SIDES}
    mouth = _mouth(surface, p, vertices, faces, regions)

    # drop vertices the cuts left unused and renumber everything once
    used = sorted({i for face in faces for i in face})
    renumber = np.full(len(vertices), -1)
    renumber[used] = np.arange(len(used))
    points = np.array([vertices[i] for i in used])
    faces = [tuple(int(renumber[i]) for i in face) for face in faces]
    index = lambda seq: [int(renumber[i]) for i in seq]
    for orbit in orbits.values():
        orbit['records'] = [(int(renumber[i]), column, upper, share) for i, column, upper, share in orbit['records']]
        orbit['margin_inner'] = index(orbit['margin_inner'])
        orbit['rim'] = [int(renumber[i]) for i in orbit['rim'] if renumber[i] >= 0]
        orbit['rings'] = [index(ring) for ring in orbit['rings']]
        for key in ('margins', 'outer_margins'):
            orbit[key] = {name: index(loop) for name, loop in orbit[key].items()}
    lips = [(int(renumber[i]), *rest) for i, *rest in mouth['records']]
    skin = Mesh('HEAD', points, faces, regions)
    u = np.arctan2(points[:, 0], -points[:, 1]) / (2 * math.pi) + 0.5
    skin.uvs = np.c_[u, (points[:, 2] + p.height) / (2 * p.height)]

    lid_indices = [i for orbit in orbits.values() for i, *_ in orbit['records']]
    for i, weight in enumerate(_jaw_weights(p, points, lips, lid_indices)):
        skin.weigh('DEF_jaw', i, float(weight))
        skin.weigh('DEF_head', i, float(1 - weight))
    # lid bones carry the lid's small follow of the gaze; the head keeps the rest
    for side, orbit in orbits.items():
        for i, _, upper, share in orbit['records']:
            if share > 1e-4:
                skin.weigh(f'DEF_eyelid_{"upper" if upper else "lower"}.{side}', i, share)
                skin.groups['DEF_head'].pop(i, None)
                skin.weigh('DEF_head', i, 1 - share)
    _expressions(skin, p, orbits, lips, centres, eye_radius)

    margins = {(side, name): orbits[side]['margins'][name] for side in SIDES for name in ('upper', 'lower')}
    outer = {(side, name): orbits[side]['outer_margins'][name] for side in SIDES for name in ('upper', 'lower')}
    eyes = {}
    for side in SIDES:
        globe, cornea = _eye(side, centres[side], eye_radius)
        lower = margins[side, 'lower']
        directions = points[lower] - centres[side]
        directions /= np.linalg.norm(directions, axis=1)[:, None]
        path = centres[side] + directions * (inner_radius(eye_radius) - 0.0003)
        tear = _tube(f'EYE_tear.{side}', path, [(0.0003, 0.0003)] * len(path), 8, 'tear')
        # the meniscus rides the lower lid through every lid shape
        name = SIDE_NAMES[side]
        for shape in (f'eyeBlink{name}', f'eyeWide{name}', f'eyeSquint{name}'):
            shift = skin.shapes[shape][lower]
            tear.shapes[shape] = np.vstack([np.repeat(shift, 8, axis=0), shift[:1], shift[-1:]])
        for i in range(len(tear.vertices)):
            tear.weigh('DEF_head', i, 1.0)
        eyes[side] = {'globe': globe, 'cornea': cornea, 'tear': tear}

    front = float(surface.front_y(0.0, p.mouth_z)) + 0.0085
    teeth_upper = _arch('TEETH_Upper', p, True, front)
    teeth_lower = _arch('TEETH_Lower', p, False, front)
    for i in range(len(teeth_upper.vertices)):
        teeth_upper.weigh('DEF_head', i, 1.0)
    for i in range(len(teeth_lower.vertices)):
        teeth_lower.weigh('DEF_jaw', i, 1.0)
    tongue = _tongue(p, front)
    landmarks = {'front_of_teeth_y': front, 'jaw_hinge': JAW_HINGE, 'mouth_z': p.mouth_z,
                 'tongue_joints': [(0.0, front + y, p.mouth_z - 0.0074) for y in (0.032, 0.022, 0.012, 0.0045)],
                 'lip_side': mouth['side'],                  # per rim column: +1 upper, -1 lower, 0 corner
                 'surface': surface.source}
    return Head(skin, eyes, teeth_upper, teeth_lower, tongue, centres, eye_radius,
                {side: orbits[side]['rim'] for side in SIDES}, margins, outer,
                {side: orbits[side]['rings'] for side in SIDES},
                [int(renumber[i]) for i in mouth['margin']], landmarks, p)


def open_edges(mesh):
    """Edges that are not shared by exactly two oppositely wound faces."""
    seen = {}
    for face in mesh.faces:
        for i in range(len(face)):
            key = face[i], face[(i + 1) % len(face)]
            seen[key] = seen.get(key, 0) + 1
    return [(a, b) for (a, b), n in seen.items() if n != 1 or seen.get((b, a), 0) != 1]


def mouth_cap(head):
    """The outer envelope of the head: the skin without the cavity, with the lips sealed."""
    skin = head.skin
    faces = [face for face, label in zip(skin.faces, skin.regions) if label not in ('mouth', 'lip_inner')]
    rim = head.mouth_rim
    order = sorted(range(len(rim)), key=lambda n: skin.vertices[rim[n]][0])
    edges = {(f[i], f[(i + 1) % len(f)]) for f in faces for i in range(len(f))}
    loop = {a: b for a, b in edges if (b, a) not in edges}
    start = rim[order[0]]
    chain = [start]
    while loop.get(chain[-1]) is not None and loop[chain[-1]] != start:
        chain.append(loop[chain[-1]])
    # a strip across the lips, zipping the two halves of the loop from corner to corner
    far = max(range(len(chain)), key=lambda i: skin.vertices[chain[i]][0])
    first, second = chain[:far + 1], [chain[0]] + chain[far:][::-1]
    i = j = 0
    while i < len(first) - 1 or j < len(second) - 1:
        if j >= len(second) - 1 or (i < len(first) - 1 and
                                    skin.vertices[first[i + 1]][0] <= skin.vertices[second[j + 1]][0]):
            faces.append((first[i + 1], first[i], second[j]))
            i += 1
        else:
            faces.append((first[i], second[j], second[j + 1]))
            j += 1
    return [f for f in faces if len(set(f)) == len(f)]


def loop_uvs(mesh):
    """Per-face-corner UVs, with the wrap at the back of the head unstitched."""
    out = []
    for face in mesh.faces:
        uv = mesh.uvs[list(face)].copy()
        if np.ptp(uv[:, 0]) > 0.5:
            uv[uv[:, 0] < 0.5, 0] += 1.0
        out.append(uv)
    return out
