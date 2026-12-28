"""Grooming shapes: scalp and brow patches, hair roots, guide strands, locks and cards.

Head space, as in ``face_geometry``: metres, facing ``-Y``, ``+Z`` up. Pure
NumPy and seeded, so a groom is the same on every machine and testable without
Blender; ``character_craft`` turns these arrays into curves and meshes.
"""
from __future__ import annotations

import math

import numpy as np

from . import face_geometry as F

GROOM_SCHEMA = 'groom-spec/v1'
KINDS = ('curves', 'locks', 'cards')
REGIONS = ('scalp', 'brow_L', 'brow_R')

_HAIR = {'length_m': 0.085, 'guide_count': 420, 'density_per_m2': 450_000.0, 'segments': 9, 'clump': 0.55,
         'frizz_m': 0.0022, 'root_radius_m': 0.00006, 'tip_radius_m': 0.00001, 'lift': 0.55, 'gravity': 0.22}
_BROW = {'length_m': 0.0085, 'guide_count': 90, 'density_per_m2': 2_600_000.0, 'segments': 5, 'clump': 0.15,
         'frizz_m': 0.0003, 'root_radius_m': 0.00005, 'tip_radius_m': 0.000008, 'lift': 0.25, 'gravity': 0.05}
_COMMON = {'melanin': 0.72, 'redness': 0.35, 'roughness': 0.32, 'seed': 0}
_RANGES = {'length_m': (0.003, 0.6), 'guide_count': (8, 4000), 'density_per_m2': (1e3, 4e6), 'segments': (3, 32),
           'clump': (0.0, 1.0), 'frizz_m': (0.0, 0.02), 'root_radius_m': (1e-6, 0.001),
           'tip_radius_m': (0.0, 0.001), 'lift': (0.0, 1.0), 'gravity': (0.0, 1.0), 'melanin': (0.0, 1.0),
           'redness': (0.0, 1.0), 'roughness': (0.0, 1.0), 'seed': (0, 2**31 - 1)}
_WHOLE = ('guide_count', 'segments', 'seed')


def validate_groom_spec(spec):
    """A complete ``groom-spec/v1``; defaults follow the region, unknown fields are refused."""
    if not isinstance(spec, dict):
        raise ValueError('A groom spec is an object')
    region = spec.get('region', 'scalp')
    if region not in REGIONS:
        raise ValueError('groom region is one of ' + ', '.join(REGIONS))
    defaults = {'schema': GROOM_SCHEMA, 'groom_id': region, 'kind': 'curves', 'region': region,
                **(_HAIR if region == 'scalp' else _BROW), **_COMMON}
    unknown = sorted(set(spec) - set(defaults))
    if unknown:
        raise ValueError('unknown groom field(s): ' + ', '.join(unknown))
    out = {**defaults, **spec}
    if out['schema'] != GROOM_SCHEMA:
        raise ValueError(f'Expected schema {GROOM_SCHEMA}')
    if out['kind'] not in KINDS:
        raise ValueError('groom kind is curves, locks or cards')
    if not isinstance(out['groom_id'], str) or not out['groom_id'].strip():
        raise ValueError('groom_id must be a non-empty string')
    for key, (lo, hi) in _RANGES.items():
        value = out[key]
        kinds = (int,) if key in _WHOLE else (int, float)
        if type(value) not in kinds or not math.isfinite(value) or not lo <= value <= hi:
            raise ValueError(f'groom {key} must be in [{lo}, {hi}]')
    if out['tip_radius_m'] > out['root_radius_m']:
        raise ValueError('A strand cannot be thicker at the tip than at the root')
    return out


# ---- where hair grows ----------------------------------------------------------------
def hairline_z(p, x, y):
    """Lowest height of scalp hair at each point's bearing round the head (0 is straight ahead)."""
    bearing = np.abs(np.arctan2(x, -np.asarray(y, float)))
    z = np.interp(bearing, (0.0, 0.6, 1.15, 1.6, 2.2, math.pi), (0.068, 0.062, 0.040, 0.026, -0.026, -0.040))
    return z * p.height / F.DEFAULT.height


def brow_height(p, x):
    """Middle of each eyebrow: rises from the inner end and drops past the arch."""
    along = (np.abs(x) - p.eye_x) / 0.019
    return p.eye_z + 0.0205 + 0.0026 * (1 - (along - 0.25) ** 2) - 0.0016


def region_mask(p, region, centres):
    """Which face centroids ``(N, 3)`` belong to a hair region."""
    x, y, z = centres[:, 0], centres[:, 1], centres[:, 2]
    if region == 'scalp':
        return z > hairline_z(p, x, y)
    side = F.SIDES[region[-1]]
    along = (side * x - p.eye_x) / 0.019
    half = 0.0034 * np.sqrt(np.clip(1 - along ** 2, 0.0, 1.0)) * np.clip(1.15 - 0.55 * along, 0.5, 1.25)
    return (y < -0.04) & (side * x > 0) & (np.abs(along) <= 1) & (np.abs(z - brow_height(p, x)) <= half)


def triangulate(faces):
    return [(f[0], f[i], f[i + 1]) for f in faces for i in range(1, len(f) - 1)]


def patch(head, region):
    """``(vertex indices into the skin, triangles, uvs)`` for one hair region of a head.

    The patch is triangulated and has one UV island without overlaps, which
    surface attachment needs; the head's own UVs wrap and fold inside the mouth.
    """
    skin, p = head.skin, head.proportions
    faces = [f for f, label in zip(skin.faces, skin.regions) if label in ('skin', 'orbit')]
    centres = np.array([skin.vertices[list(f)].mean(axis=0) for f in faces])
    chosen = [f for f, keep in zip(faces, region_mask(p, region, centres)) if keep]
    if not chosen:
        raise ValueError(f'The head surface has no faces in region {region}')
    used = sorted({i for f in chosen for i in f})
    renumber = {old: new for new, old in enumerate(used)}
    triangles = [tuple(renumber[i] for i in f) for f in triangulate(chosen)]
    return used, triangles, patch_uvs(p, region, skin.vertices[used])


def patch_uvs(p, region, points):
    if region == 'scalp':                               # azimuthal about the crown: no seam, no overlap
        q = points / np.array([p.width, p.depth, p.height])
        q /= np.linalg.norm(q, axis=1)[:, None]
        theta = np.arccos(np.clip(q[:, 2], -1, 1)) / math.pi
        bearing = np.arctan2(q[:, 0], -q[:, 1])
        return np.c_[0.5 + 0.49 * theta * np.sin(bearing), 0.5 + 0.49 * theta * np.cos(bearing)]
    side = F.SIDES[region[-1]]
    return np.c_[0.5 + (side * points[:, 0] - p.eye_x) / 0.05, 0.5 + (points[:, 2] - p.eye_z - 0.021) / 0.03]


def vertex_normals(points, triangles):
    points, t = np.asarray(points, float), np.asarray(triangles)
    normal = np.cross(points[t[:, 1]] - points[t[:, 0]], points[t[:, 2]] - points[t[:, 0]])
    out = np.zeros_like(points)
    for corner in range(3):
        np.add.at(out, t[:, corner], normal)
    return out / np.maximum(np.linalg.norm(out, axis=1), 1e-12)[:, None]


def sample_roots(points, triangles, count, rng):
    """Evenly spread roots by area: ``(roots, triangle index, barycentric weights)``."""
    points, t = np.asarray(points, float), np.asarray(triangles)
    a, b, c = points[t[:, 0]], points[t[:, 1]], points[t[:, 2]]
    area = np.linalg.norm(np.cross(b - a, c - a), axis=1)
    pool = max(count * 6, 64)
    owner = rng.choice(len(t), size=pool, p=area / area.sum())
    r1, r2 = np.sqrt(rng.random(pool)), rng.random(pool)
    bary = np.c_[1 - r1, r1 * (1 - r2), r1 * r2]
    candidates = a[owner] * bary[:, :1] + b[owner] * bary[:, 1:2] + c[owner] * bary[:, 2:]
    # farthest-point thinning leaves no clumps or bald patches among the guides
    chosen = [0]
    distance = np.linalg.norm(candidates - candidates[0], axis=1)
    for _ in range(count - 1):
        chosen.append(int(np.argmax(distance)))
        distance = np.minimum(distance, np.linalg.norm(candidates - candidates[chosen[-1]], axis=1))
    return candidates[chosen], owner[chosen], bary[chosen]


# ---- strands -------------------------------------------------------------------------
def outside_head(p, points, clearance):
    """Push points out of the ellipsoid around the skull. Returns a new array."""
    radii = np.array([p.width, p.depth, p.height]) + clearance
    q = points / radii
    length = np.linalg.norm(q, axis=1)
    inside = length < 1.0
    out = points.copy()
    out[inside] = points[inside] / np.maximum(length[inside], 1e-9)[:, None]
    return out


def grow_hair(p, roots, normals, spec, rng):
    """Guide strands ``(count, segments, 3)`` that lift from the scalp, sweep back off the face and fall."""
    count, segments = len(roots), spec['segments']
    step = spec['length_m'] / (segments - 1)
    side = np.where(roots[:, 0] >= 0, 1.0, -1.0)
    flow = np.c_[side * 0.45, np.full(count, 0.75), np.full(count, -0.35)]
    direction = normals * spec['lift'] + flow * (1.0 - 0.6 * spec['lift'])
    direction /= np.linalg.norm(direction, axis=1)[:, None]
    length = rng.uniform(0.82, 1.0, count)
    strands = np.empty((count, segments, 3))
    strands[:, 0] = roots
    point = roots.copy()
    for i in range(1, segments):
        direction = direction + np.array([0.0, 0.0, -spec['gravity'] * 1.6])
        direction /= np.linalg.norm(direction, axis=1)[:, None]
        ahead = point + direction * (step * length)[:, None]
        # keep the face clear: strands that reach it are turned to the side and back
        face = (ahead[:, 1] < -0.3 * p.depth) & (ahead[:, 2] < hairline_z(p, ahead[:, 0], ahead[:, 1]))
        ahead[face, 0] += side[face] * step * 0.9
        ahead[face, 1] += step * 0.6
        ahead = outside_head(p, ahead, 0.0015 + 0.004 * i / segments)
        direction = ahead - point
        direction /= np.maximum(np.linalg.norm(direction, axis=1), 1e-12)[:, None]
        point = point + direction * (step * length)[:, None]
        point = outside_head(p, point, 0.0012 + 0.003 * i / segments)
        strands[:, i] = point
    return strands


def grow_brows(p, roots, spec, surface_y, rng):
    """Short strands lying along the brow: up at the inner end, outward and slightly down past the arch."""
    count, segments = len(roots), spec['segments']
    step = spec['length_m'] / (segments - 1)
    side = np.where(roots[:, 0] >= 0, 1.0, -1.0)
    along = np.clip((np.abs(roots[:, 0]) - p.eye_x) / 0.019, -1, 1)
    angle = np.interp(along, (-1.0, -0.6, 0.0, 0.5, 1.0), (1.25, 0.75, 0.25, -0.05, -0.35))
    direction = np.c_[side * np.cos(angle), np.zeros(count), np.sin(angle)]
    strands = np.empty((count, segments, 3))
    strands[:, 0] = roots
    length = rng.uniform(0.7, 1.0, count)
    for i in range(1, segments):
        u = i / (segments - 1)
        point = strands[:, i - 1] + direction * (step * length)[:, None]
        point[:, 1] = surface_y(point[:, 0], point[:, 2]) - 0.0002 - spec['lift'] * 0.004 * math.sin(math.pi * u * 0.7)
        point[:, 2] -= spec['gravity'] * step * u
        strands[:, i] = point
    return strands


# ---- locks and cards -----------------------------------------------------------------
def bezier(control, count):
    """``count`` points along a cubic Bezier given four control points."""
    p0, p1, p2, p3 = (np.asarray(v, float) for v in control)
    t = np.linspace(0.0, 1.0, count)[:, None]
    u = 1 - t
    return u ** 3 * p0 + 3 * u * u * t * p1 + 3 * u * t * t * p2 + t ** 3 * p3


def _frames(path):
    """Across and out vectors along a path, carried forward so a ribbon never flips."""
    tangent = np.gradient(path, axis=0)
    tangent /= np.maximum(np.linalg.norm(tangent, axis=1), 1e-12)[:, None]
    outward = path[0] / max(np.linalg.norm(path[0]), 1e-9)
    across = np.cross(tangent[0], outward)
    if np.linalg.norm(across) < 1e-6:
        across = np.cross(tangent[0], (1.0, 0.0, 0.0))
    frames = []
    for t in tangent:
        across = across - t * float(across @ t)
        across /= max(np.linalg.norm(across), 1e-12)
        frames.append((across.copy(), np.cross(across, t)))
    return frames


def lock_mesh(control, width, thickness, *, rows=20, sides=10):
    """A closed, flattened, tapering lock: ``(vertices, faces, root vertex indices)``."""
    path = bezier(control, rows)
    vertices, faces = [], []
    for k, (point, (across, out)) in enumerate(zip(path, _frames(path))):
        u = k / (rows - 1)
        swell = (0.75 + 0.25 * math.sin(math.pi * min(1.0, u * 1.6))) * (1.0 - 0.88 * u ** 2)
        for j in range(sides):
            angle = 2 * math.pi * j / sides
            groove = 1.0 + 0.12 * math.cos(3 * angle)
            vertices.append(point + across * 0.5 * width * swell * math.cos(angle)
                            + out * 0.5 * thickness * swell * groove * math.sin(angle))
    for k in range(rows - 1):
        for j in range(sides):
            a, b = k * sides + j, k * sides + (j + 1) % sides
            faces.append((a, a + sides, b + sides, b))
    first, last = len(vertices), len(vertices) + 1
    vertices += [path[0], path[-1]]
    for j in range(sides):
        faces.append((first, j, (j + 1) % sides))
        base = (rows - 1) * sides
        faces.append((last, base + (j + 1) % sides, base + j))
    mesh = F.Mesh('LOCK', np.array(vertices), faces, ['hair'] * len(faces))
    if F.volume(mesh) < 0:
        mesh.faces = [tuple(reversed(f)) for f in mesh.faces]
    return mesh.vertices, mesh.faces, [*range(sides), first]


def card_mesh(control, width, *, rows=12, columns=5, bow=0.25):
    """A curved open ribbon: ``(vertices, faces, uvs, root vertex indices)``; ``v`` runs root to tip."""
    path = bezier(control, rows)
    vertices, uvs = [], []
    for k, (point, (across, out)) in enumerate(zip(path, _frames(path))):
        v = k / (rows - 1)
        spread = width * (1.0 - 0.35 * v ** 2)
        for j in range(columns):
            u = j / (columns - 1)
            lift = bow * spread * (1 - (2 * u - 1) ** 2)
            vertices.append(point + across * spread * (u - 0.5) + out * lift)
            uvs.append((u, v))
    faces = [(k * columns + j, k * columns + j + 1, (k + 1) * columns + j + 1, (k + 1) * columns + j)
             for k in range(rows - 1) for j in range(columns - 1)]
    return np.array(vertices), faces, np.array(uvs), list(range(columns))


def card_alpha(width=256, height=512, *, strands=90, seed=0):
    """Opacity for a hair card: separate strands, solid at the root and thinning to wisps."""
    rng = np.random.default_rng(seed)
    x = np.linspace(0.0, 1.0, width)[None, :]
    v = np.linspace(0.0, 1.0, height)[:, None]
    alpha = np.zeros((height, width))
    for _ in range(strands):
        centre = rng.uniform(0.03, 0.97) + rng.uniform(-0.05, 0.05) * v ** 2
        half = rng.uniform(1.0, 2.6) / width * (1 - 0.6 * v)
        length = rng.uniform(0.65, 1.0)
        alpha = np.maximum(alpha, np.clip(1.5 - np.abs(x - centre) / half, 0, 1) * (v <= length))
    alpha = np.maximum(alpha, np.clip((0.14 - v) / 0.14, 0, 1))
    edge = np.clip(np.minimum(x, 1 - x) / 0.04, 0, 1)
    return alpha * edge


def styled_paths(head, count, *, length, seed, lift=0.6, gravity=0.3):
    """Four Bezier control points per lock or card, grown the same way as strand guides."""
    used, triangles, _ = patch(head, 'scalp')
    points = head.skin.vertices[used]
    rng = np.random.default_rng(seed)
    roots, owner, bary = sample_roots(points, triangles, count, rng)
    normals = vertex_normals(points, triangles)[np.asarray(triangles)[owner]]
    normals = (normals * bary[:, :, None]).sum(axis=1)
    spec = {'segments': 13, 'length_m': length, 'lift': lift, 'gravity': gravity}
    strands = grow_hair(head.proportions, roots, normals, spec, rng)
    return [strand[[0, 4, 8, 12]] for strand in strands]
