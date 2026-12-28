"""Path B steps 5 and 6: the scene inventory and the metric W1/W2 rebuild.

Every element records what backs it. ``observed`` needs calibrated views that
reproject within :data:`~world_engine.place_solve.REPROJ_GATE_PX` *and* a
metric scale that was stated rather than guessed. Everything else is
``inferred`` or ``authored``. Openings and props come only from marks in the job:
a hole in a sparse point cloud is not evidence of a door.
"""
from __future__ import annotations

import hashlib
import math

import numpy as np

from fabrication_engine.contracts import fields, identifier, number, require, vector

from . import place_solve as P
from . import place_visibility as V
from .architecture import CLEARANCE, compile_shell
from .kits_and_assembly import validate_kit_asset

INVENTORY_SCHEMA = 'scene-inventory/v1'
MAX_WALLS = 16
MIN_WALL_POINTS = 12
MIN_BACKED = 8
MIN_WALL_HEIGHT = 0.6
MIN_WALL_LENGTH = 0.6
RUN_GAP = 1.0                  # a longer hole along a line means two different walls
SAME_WALL_COS = math.cos(math.radians(8))   # planes closer in heading than this may be one noisy wall
CORNER_REACH = 0.75            # walls ending this close to their intersection share a corner
WALL_THICKNESS = 0.2
CEILING_FROM = 1.9
KIT_REVEAL = 0.005             # keeps sockets of adjacent bays from meeting at right angles
PLANE_REACH = 0.02             # a stamped vertex sits on its measured plane
FRAME_CELLS = 2                # auto-detected holes need this thick a border of evidence...
FRAME_FILL = 0.9               # ...this well filled, or a thin scan would read as doors


def _seed(text):
    return int.from_bytes(hashlib.sha256(text.encode()).digest()[:8], 'big')


def tolerance(points):
    """Planarity tolerance in metres, matched to :func:`place_solve.align`."""
    span = float(np.ptp(np.quantile(points, [0.01, 0.99], axis=0), axis=0).max())
    return max(0.03, 0.006 * span)


def support_radius(points):
    return max(0.25, 5 * tolerance(points))


def _round(values, digits=4):
    return [round(float(v), digits) + 0.0 for v in values]


# ---- plane finding ------------------------------------------------------------
def _largest_run(index, along):
    order = np.argsort(along, kind='stable')
    cuts = np.nonzero(np.diff(along[order]) > RUN_GAP)[0] + 1
    return index[max(np.split(order, cuts), key=len)]


def _members(xy, z, candidates, normal, offset, tol):
    hit = candidates[np.abs(xy[candidates] @ normal - offset) <= tol]
    if len(hit) < MIN_WALL_POINTS:
        return None
    along = np.array([normal[1], -normal[0]])
    hit = _largest_run(hit, xy[hit] @ along)
    if len(hit) < MIN_WALL_POINTS or np.ptp(z[hit]) < MIN_WALL_HEIGHT or np.ptp(xy[hit] @ along) < MIN_WALL_LENGTH:
        return None
    return hit


def _fit_line(xy):
    mean = xy.mean(0)
    normal = np.linalg.svd(xy - mean, full_matrices=False)[2][1]
    return normal, float(normal @ mean)


def find_walls(points, tol, seed):
    """Deterministic RANSAC for vertical planes. Returns ``[(normal_xy, offset, indices)]``."""
    xy, z = points[:, :2], points[:, 2]
    rng = np.random.default_rng(seed)
    remaining = np.nonzero(z > 2 * tol)[0]
    found = []
    while len(remaining) >= MIN_WALL_POINTS and len(found) < MAX_WALLS:
        i, j = rng.integers(0, len(remaining), (2, 1500))
        delta = xy[remaining[j]] - xy[remaining[i]]
        length = np.linalg.norm(delta, axis=1)
        keep = length > MIN_WALL_LENGTH / 2
        if not keep.any():
            break
        normals = np.c_[-delta[keep, 1], delta[keep, 0]] / length[keep, None]
        offsets = np.sum(normals * xy[remaining[i[keep]]], axis=1)
        counts = np.concatenate([(np.abs(xy[remaining] @ normals[s:s + 200].T - offsets[s:s + 200]) <= tol).sum(0)
                                 for s in range(0, len(normals), 200)])
        best = None
        for c in np.argsort(-counts, kind='stable')[:60]:
            members = _members(xy, z, remaining, normals[c], offsets[c], tol)
            if members is None:
                continue
            normal, offset = _fit_line(xy[members])
            refit = _members(xy, z, remaining, normal, offset, tol)
            best = (normal, offset, refit) if refit is not None else (normals[c], float(offsets[c]), members)
            break
        if best is None:
            break
        found.append(best)
        remaining = np.setdiff1d(remaining, best[2])
    return _merge_coplanar(xy, found, tol)


def _interval(xy, members, normal):
    s = xy[members] @ np.array([normal[1], -normal[0]])
    return float(s.min()), float(s.max())


def _merge_coplanar(xy, found, tol):
    """Rejoin fragments of one wall.

    Solve noise over several metres exceeds the planarity tolerance of a single
    RANSAC pass, which then reports the same wall two or three times.
    """
    found = sorted(found, key=lambda w: -len(w[2]))
    merged = True
    while merged:
        merged = False
        for i, (normal, offset, members) in enumerate(found):
            for j in range(i + 1, len(found)):
                other_normal, _, others = found[j]
                if abs(normal @ other_normal) < SAME_WALL_COS:
                    continue
                if np.median(np.abs(xy[others] @ normal - offset)) > 3 * tol:
                    continue
                a, b = _interval(xy, members, normal), _interval(xy, others, normal)
                if max(a[0], b[0]) - min(a[1], b[1]) > RUN_GAP:
                    continue                             # two walls on one line, far apart
                union = np.union1d(members, others)
                fitted, fitted_offset = _fit_line(xy[union])
                if fitted @ normal < 0:
                    fitted, fitted_offset = -fitted, -fitted_offset
                found[i] = (fitted, fitted_offset, union)
                del found[j]
                merged = True
                break
            if merged:
                break
    return found


def _buildable(walls, xy, thickness, notes):
    """Keep the best-supported wall wherever two parallel planes would occupy the same solid."""
    kept = []
    for wall in sorted(walls, key=lambda w: -len(w['members'])):
        clash = None
        for other in kept:
            if abs(wall['normal'] @ other['normal']) < SAME_WALL_COS:
                continue
            gap = float(abs(np.mean(xy[wall['members']] @ other['normal']) - other['offset']))
            a, b = _interval(xy, wall['members'], other['normal']), _interval(xy, other['members'], other['normal'])
            if gap < thickness and min(a[1], b[1]) - max(a[0], b[0]) > 0:
                clash = gap
                break
        if clash is None:
            kept.append(wall)
        else:
            notes.append(f"A {len(wall['members'])}-point plane {clash:.2f} m from a stronger parallel wall was not "
                         'built; if it is a real step or panel, author it separately.')
    return kept


def _wall_records(points, solved, tol, seed, thickness, notes):
    centres = np.array([c.centre[:2] for c in solved.cameras.values()])
    walls = []
    for normal, offset, members in find_walls(points, tol, seed):
        if np.median(centres @ normal - offset) < 0:      # the normal points at the cameras
            normal, offset = -normal, -offset
        along = np.array([normal[1], -normal[0]])
        s = points[members, :2] @ along
        walls.append({'normal': normal, 'u': along, 'offset': float(offset), 's': [float(s.min()), float(s.max())],
                      'top': float(points[members, 2].max()), 'members': members, 'corner': [False, False]})
    planes = list(walls)
    walls = _buildable(walls, points[:, :2], thickness, notes)
    # Stable ids: by the direction each wall faces, then by where it stands.
    walls.sort(key=lambda w: (round(math.atan2(w['normal'][1], w['normal'][0]), 2), round(w['offset'], 2)))
    used = {id(w) for w in walls}
    return walls, [w['members'] for w in planes if id(w) not in used]


def join_corners(walls, thickness, tol):
    """Snap near-meeting walls to their intersection and record a butt joint.

    ``s`` stays the visible face; ``trim`` is how far the built solid runs past
    (or stops short of) each end so corners close without coplanar faces.
    """
    trims = [[0.0, 0.0] for _ in walls]
    for i, a in enumerate(walls):
        for j in range(i + 1, len(walls)):
            b = walls[j]
            matrix = np.array([a['normal'], b['normal']])
            if abs(np.linalg.det(matrix)) < 0.3:
                continue
            point = np.linalg.solve(matrix, [a['offset'], b['offset']])
            ends = []
            for wall in (a, b):
                s = float(point @ wall['u'])
                end = int(abs(s - wall['s'][1]) < abs(s - wall['s'][0]))
                near = abs(s - wall['s'][end]) <= CORNER_REACH
                through = wall['s'][0] - tol <= s <= wall['s'][1] + tol
                ends.append((s, end, near, through))
            (sa, ea, na, ta), (sb, eb, nb, tb) = ends
            if not ((na or ta) and (nb or tb) and (na or nb)):
                continue
            for wall, s, end, near in ((a, sa, ea, na), (b, sb, eb, nb)):
                if near:
                    wall['s'][end] = s
                    wall['corner'][end] = True
            if na and nb:
                into_a = a['u'] * (1 if ea == 0 else -1)
                if b['normal'] @ into_a > 0:      # room corner: A fills the outer square
                    trims[i][ea] = thickness
                else:                             # building corner: B stops behind A
                    trims[j][eb] = -thickness
    for wall, (start, end) in zip(walls, trims):
        wall['trim'] = [start, end]
    return walls


def _horizontal(points, used, solved, tol):
    """Table tops, ledges and the ceiling: well-populated height bands off the walls."""
    rest = np.setdiff1d(np.nonzero(points[:, 2] > max(0.2, 3 * tol))[0], used)
    order = rest[np.argsort(points[rest, 2], kind='stable')]
    z = points[order, 2]
    camera_top = max(c.centre[2] for c in solved.cameras.values())
    surfaces, ceiling, start = [], None, 0
    while start < len(order):
        stop = int(np.searchsorted(z, z[start] + 2 * tol, side='right'))
        if stop - start >= MIN_WALL_POINTS:
            band = order[start:stop]
            height = float(np.median(points[band, 2]))
            if _area(points[band, :2]) >= 0.1:
                if height >= CEILING_FROM and height > camera_top + 0.1:
                    ceiling = (height, band)
                else:
                    surfaces.append((height, band))
            start = stop
        else:
            start += 1
    return surfaces, ceiling


# ---- element records -----------------------------------------------------------
def _area(xy):
    from shapely.geometry import MultiPoint
    return float(MultiPoint(np.asarray(xy, float)).convex_hull.area)


def _region(points2d, lift):
    """Hull of the backed points on a plane: the part that was really seen."""
    from shapely.geometry import MultiPoint, Polygon
    if len(points2d) < 3:
        return [], 0.0
    hull = MultiPoint(np.asarray(points2d, float)).convex_hull
    if not isinstance(hull, Polygon):
        return [], 0.0
    return [_round(lift(x, y)) for x, y in list(hull.exterior.coords)[:-1]], round(float(hull.area), 4)


def _colour(views, solved, index):
    """Median captured colour (still lit, not delit) of the pixels behind these points."""
    by_frame = {v.frame_idx: v for v in views}
    samples = []
    for i in index:
        for frame, pixel in solved.pixels[i].items():
            view = by_frame.get(frame)
            if view is None or view.image is None or not view.allows(pixel):
                continue
            x, y = int(round(pixel[0])), int(round(pixel[1]))
            if 0 <= y < view.image.shape[0] and 0 <= x < view.image.shape[1]:
                samples.append(view.image[y, x])
    if not samples:
        return None
    b, g, r = np.median(np.asarray(samples, float), axis=0)
    return '#%02x%02x%02x' % (round(r), round(g), round(b))


def _element(kind, name, index, backed, frame, views, solved, extra):
    index = [int(i) for i in index]
    count = int(backed[index].sum()) if index else 0
    observed = count >= MIN_BACKED and count >= 0.5 * len(index) and frame['scale_tag'] != 'inferred'
    return {'id': name, 'kind': kind, 'tag': 'observed' if observed else 'inferred', 'support': len(index),
            'backed': count, 'point_index': index, 'colour': _colour(views, solved, index), **extra}


def _plane_extra(points, index, backed, normal, offset, to2d, lift):
    index = np.asarray(index, int)
    seen = index[backed[index]] if len(index) else index
    region, area = _region(to2d(points[seen]), lift) if len(seen) else ([], 0.0)
    rms = float(np.sqrt(np.mean((points[index] @ normal - offset) ** 2))) if len(index) else 0.0
    return {'plane': {'normal': _round(normal, 6), 'offset_m': round(float(offset), 5)},
            'rms_m': round(rms, 5), 'observed_region': region, 'observed_area_m2': area}


# ---- marks from the job --------------------------------------------------------
def annotations(job):
    row = job.get('annotations', {})
    fields(row, (), ('openings', 'props', 'silhouettes'), 'annotations')
    return row


def _marks(value, count, label):
    require(isinstance(value, dict) and value, f'{label}: mark it in at least one view')
    out = {}
    for key, rows in value.items():
        require(str(key).isdigit(), f'{label}: views are keyed by frame index')
        require(isinstance(rows, list) and len(rows) == count, f'{label}: needs {count} pixel points per view')
        out[int(key)] = [vector(p, 2, -100, 1_000_000, label) for p in rows]
    return out


def _triangulated(cameras, marks):
    """Points seen by two or more views, and whether every ray passes the observed gate."""
    frames = [f for f in marks if f in cameras]
    if len(frames) < 2:
        return None, False
    points, strict = [], True
    for k in range(len(marks[frames[0]])):
        hit = P.triangulate(cameras, {f: tuple(marks[f][k]) for f in frames})
        if hit is None:
            return None, False
        point, kept = hit
        points.append(point)
        for f, pixel in kept.items():
            error = np.linalg.norm(cameras[f].project(point)[0][0] - pixel)
            strict &= bool(error <= P.REPROJ_GATE_PX and cameras[f].calibrated)
    return np.array(points), strict


def _ray_plane(camera, pixels, normal, offset):
    rays = camera.rays(pixels)
    denom = rays @ normal
    if np.any(np.abs(denom) < 1e-6):
        return None
    t = (offset - camera.centre @ normal) / denom
    return None if np.any(t <= 0) else camera.centre + rays * t[:, None]


def _wall_of(walls, points, reach=0.35):
    """The wall these 3D points lie on, or ``None``."""
    best, best_error = None, reach
    for k, wall in enumerate(walls):
        normal = np.array([*wall['normal'], 0.0])
        error = float(np.abs(points @ normal - wall['offset']).max())
        s = points[:, :2] @ wall['u']
        if error < best_error and s.min() >= wall['s'][0] - 0.3 and s.max() <= wall['s'][1] + 0.3:
            best, best_error = k, error
    return best


def _lift_opening(solved, marks, walls):
    points, strict = _triangulated(solved.cameras, marks)
    if points is not None:
        return points, strict, _wall_of(walls, points)
    for frame, pixels in marks.items():                 # one view: cast onto the nearest wall in front
        camera = solved.cameras.get(frame)
        if camera is None:
            continue
        hits = []
        for k, wall in enumerate(walls):
            cast = _ray_plane(camera, pixels, np.array([*wall['normal'], 0.0]), wall['offset'])
            if cast is not None and _wall_of([wall], cast, 0.01) == 0:
                hits.append((float(np.linalg.norm(cast - camera.centre, axis=1).mean()), k, cast))
        if hits:
            _, k, cast = min(hits, key=lambda h: h[0])
            return cast, False, k
    return None, False, None


def _openings(job, solved, walls, frame, notes):
    out, seen = [], set()
    for row in annotations(job).get('openings', []):
        fields(row, ('id', 'kind', 'views'), label='opening mark')
        name = identifier(row['id'])
        require(name not in seen, 'Duplicate opening mark ' + name)
        seen.add(name)
        require(row['kind'] in ('door', 'window', 'passage'), 'Opening kind is door, window or passage')
        points, strict, k = _lift_opening(solved, _marks(row['views'], 4, name), walls)
        if k is None:
            notes.append(f'Opening {name}: the marks do not land on a reconstructed wall; not cut.')
            continue
        wall = walls[k]
        s = points[:, :2] @ wall['u'] - (wall['s'][0] - wall['trim'][0])      # from the built wall's start
        tag = 'observed' if strict and frame['scale_tag'] != 'inferred' else 'inferred'
        out.append({'id': name, 'kind': row['kind'], 'wall': f'wall_{k}', 'tag': tag,
                    'center_m': float((s.min() + s.max()) / 2), 'width_m': float(s.max() - s.min()),
                    'bottom_m': float(points[:, 2].min()), 'height_m': float(np.ptp(points[:, 2]))})
    return out


def _props(job, solved, frame, notes):
    """Hero and set props: position and size only. Their meshes are a later asset job."""
    out, seen = [], set()
    for row in annotations(job).get('props', []):
        fields(row, ('id', 'views'), ('label', 'hero'), 'prop mark')
        name = identifier(row['id'])
        require(name not in seen, 'Duplicate prop mark ' + name)
        seen.add(name)
        boxes = _marks(row['views'], 2, name)          # two corners of the image bounding box
        ends = {f: [[(a[0] + b[0]) / 2, max(a[1], b[1])], [(a[0] + b[0]) / 2, min(a[1], b[1])]]
                for f, (a, b) in boxes.items()}
        points, strict = _triangulated(solved.cameras, ends)
        source = next((f for f in ends if f in solved.cameras), None)
        if source is None:
            notes.append(f'Prop {name}: no marked view was solved.')
            continue
        camera = solved.cameras[source]
        if points is None:                             # one view: stand it on the floor
            base = _ray_plane(camera, ends[source][:1], np.array([0.0, 0.0, 1.0]), 0.0)
            if base is None:
                notes.append(f'Prop {name}: its base does not meet the floor.')
                continue
            depth = float((camera.R @ base[0] + camera.t)[2])
            height = abs(ends[source][0][1] - ends[source][1][1]) * depth / camera.K[1, 1]
            position = base[0]
        else:
            position, height = points[0], abs(float(points[1][2] - points[0][2]))
            depth = float((camera.R @ position + camera.t)[2])
        width = abs(boxes[source][0][0] - boxes[source][1][0]) * depth / camera.K[0, 0]
        tag = 'observed' if points is not None and strict and frame['scale_tag'] != 'inferred' else 'inferred'
        out.append({'id': name, 'label': str(row.get('label', name))[:120], 'hero': bool(row.get('hero', False)),
                    'tag': tag, 'pos_m': _round(position), 'width_m': round(float(width), 3),
                    'height_m': round(float(height), 3)})
    return out


def segment_openings_and_props(points, walls, used_indices, tol=0.05, *,
                               cell_m=0.15, prop_cell_m=0.25, min_wall_points=40, min_prop_points=10):
    """Detect candidate openings (doors/windows) in dense walls and foreground prop clusters.

    All returned items are strictly tagged ``'inferred'`` with ``source='auto_segment'``.
    They never earn ``'observed'`` without calibrated manual/multi-view verification.
    """
    from collections import deque

    openings, props = [], []
    pts = np.asarray(points, float)
    if len(pts) == 0:
        return openings, props

    # 1. Detect rectangular voids inside dense wall planes.
    for k, wall in enumerate(walls):
        members = np.asarray(wall['members'], int)
        if len(members) < min_wall_points:
            continue
        u = np.asarray(wall['u'], float)
        wpts = pts[members]
        s_vals = wpts[:, :2] @ u
        z_vals = wpts[:, 2]
        s0, s1 = float(wall['s'][0]), float(wall['s'][1])
        z0, z1 = 0.0, float(wall['top'])
        ns = int(math.floor((s1 - s0) / cell_m))
        nz = int(math.floor((z1 - z0) / cell_m))
        if ns < 6 or nz < 6:
            continue
        occ = np.zeros((nz, ns), dtype=bool)
        si = np.clip(((s_vals - s0) / cell_m).astype(int), 0, ns - 1)
        zi = np.clip(((z_vals - z0) / cell_m).astype(int), 0, nz - 1)
        occ[zi, si] = True
        empty = ~occ
        visited = np.zeros_like(empty)
        oid = 0
        for rz in range(nz):
            for rs in range(ns):
                if not empty[rz, rs] or visited[rz, rs]:
                    continue
                q = deque([(rz, rs)])
                visited[rz, rs] = True
                comp = []
                while q:
                    cz, cs = q.popleft()
                    comp.append((cz, cs))
                    for dz, ds in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                        nz_i, ns_i = cz + dz, cs + ds
                        if 0 <= nz_i < nz and 0 <= ns_i < ns and empty[nz_i, ns_i] and not visited[nz_i, ns_i]:
                            visited[nz_i, ns_i] = True
                            q.append((nz_i, ns_i))
                zs = [c[0] for c in comp]
                ss = [c[1] for c in comp]
                z_lo, z_hi = min(zs), max(zs)
                s_lo, s_hi = min(ss), max(ss)
                # Require solid wall framing on left, right, and top.
                if s_lo == 0 or s_hi == ns - 1 or z_hi == nz - 1:
                    continue
                width = (s_hi - s_lo + 1) * cell_m
                height = (z_hi - z_lo + 1) * cell_m
                bottom = z0 + z_lo * cell_m
                # Openings are measured from the built wall's start, which a corner trim moves past ``s0``.
                center = (s_lo + s_hi + 1) * 0.5 * cell_m + float(wall.get('trim', (0.0, 0.0))[0])
                fill_ratio = len(comp) / float((z_hi - z_lo + 1) * (s_hi - s_lo + 1))
                if fill_ratio < 0.7:
                    continue
                # Sides, top and (under a window) sill; nothing is required below a door.
                top, left = max(0, z_lo - FRAME_CELLS), max(0, s_lo - FRAME_CELLS)
                frame = occ[top:z_hi + FRAME_CELLS + 1, left:s_hi + FRAME_CELLS + 1].copy()
                border = np.ones_like(frame)
                border[z_lo - top:z_hi - top + 1, s_lo - left:s_hi - left + 1] = False
                if frame[border].mean() < FRAME_FILL:
                    continue
                if bottom <= 0.15 + 1e-6 and 0.6 <= width <= 2.4 and 1.7 <= height <= 2.6:
                    kind = 'door'
                    bottom = 0.0
                elif bottom >= 0.45 and 0.4 <= width <= 3.5 and 0.4 <= height <= 2.4:
                    kind = 'window'
                else:
                    continue
                openings.append({
                    'id': f'auto_wall_{k}_{kind}_{oid}',
                    'wall': f'wall_{k}',
                    'kind': kind,
                    'tag': 'inferred',
                    'source': 'auto_segment',
                    'center_m': round(float(center), 4),
                    'width_m': round(float(width), 4),
                    'bottom_m': round(float(bottom), 4),
                    'height_m': round(float(height), 4),
                    'confidence': round(float(fill_ratio), 3),
                })
                oid += 1

    # 2. Cluster remaining off-plane points into candidate prop boxes.
    mask = np.ones(len(pts), dtype=bool)
    if len(used_indices):
        mask[np.asarray(used_indices, int)] = False
    rem = pts[mask]
    rem = rem[rem[:, 2] > max(2.0 * tol, 0.05)]
    if len(rem) >= min_prop_points:
        keys = np.floor(rem / prop_cell_m).astype(int)
        buckets = {}
        for idx, k in enumerate(map(tuple, keys)):
            buckets.setdefault(k, []).append(idx)
        seen = set()
        pid = 0
        for key in sorted(buckets):
            if key in seen:
                continue
            q = deque([key])
            seen.add(key)
            members = []
            while q:
                cur = q.popleft()
                members.extend(buckets[cur])
                cx, cy, cz = cur
                for dx in (-1, 0, 1):
                    for dy in (-1, 0, 1):
                        for dz in (-1, 0, 1):
                            nk = (cx + dx, cy + dy, cz + dz)
                            if nk in buckets and nk not in seen:
                                seen.add(nk)
                                q.append(nk)
            if len(members) < min_prop_points:
                continue
            cpts = rem[members]
            lo, hi = cpts.min(axis=0), cpts.max(axis=0)
            span = hi - lo
            if float(max(span[0], span[1])) < 0.1 or float(span[2]) < 0.1:
                continue
            center = np.array([(lo[0] + hi[0]) * 0.5, (lo[1] + hi[1]) * 0.5, lo[2]])
            props.append({
                'id': f'auto_prop_{pid}',
                'label': f'auto_prop_{pid}',
                'hero': False,
                'tag': 'inferred',
                'source': 'auto_segment',
                'pos_m': _round(center),
                'width_m': round(float(max(span[0], span[1])), 3),
                'height_m': round(float(span[2]), 3),
                'point_count': len(members),
            })
            pid += 1
    return openings, props


# ---- step 5 ---------------------------------------------------------------------
def inventory(job, views, solved, frame, coverage):
    """Segment an aligned solve into floor, walls, surfaces, ceiling, openings and props."""
    notes = []
    base = {'schema': INVENTORY_SCHEMA, 'mode': 'points_only', 'floor': None, 'walls': [], 'surfaces': [],
            'ceiling': None, 'openings': [], 'props': [], 'notes': notes, 'support_radius_m': 0.25}
    if not coverage['sufficient']:
        notes.append(f"Sparse evidence ({coverage['inliers']} inliers, {coverage['density_per_m2']}/m²): "
                     'no surface is claimed as observed; the shell is a blockout.')
        return base
    points, backed = solved.points, solved.backed()
    tol = tolerance(points)
    up = np.array([0.0, 0.0, 1.0])
    seed = _seed(job['place_id'])
    thickness = float(number(job.get('wall_thickness_m', WALL_THICKNESS), 0.02, 2.0, 'wall_thickness_m'))
    walls, unbuilt = _wall_records(points, solved, tol, seed, thickness, notes)
    join_corners(walls, thickness, tol)

    floor_index = np.nonzero(np.abs(points[:, 2]) <= 2 * tol)[0]
    base['floor'] = _element('floor', 'floor', floor_index, backed, frame, views, solved, _plane_extra(
        points, floor_index, backed, up, 0.0, lambda p: p[:, :2], lambda x, y: (x, y, 0.0)))
    if not frame['ground_observed']:
        base['floor']['tag'] = 'inferred'

    used = [floor_index, *unbuilt]     # an unbuilt wall plane is not a table top either
    for k, wall in enumerate(walls):
        normal, u, offset = np.array([*wall['normal'], 0.0]), wall['u'], wall['offset']
        flat = np.array([*u, 0.0])

        def lift(s, z, n=wall['normal'], u=u, offset=offset):
            return (n[0] * offset + u[0] * s, n[1] * offset + u[1] * s, z)

        extra = _plane_extra(points, wall['members'], backed, normal, offset,
                             lambda p, flat=flat: np.c_[p @ flat, p[:, 2]], lift)
        extra.update(start_m=_round(lift(wall['s'][0], 0)[:2]), end_m=_round(lift(wall['s'][1], 0)[:2]),
                     top_m=round(wall['top'], 4), corner=list(wall['corner']),
                     trim_m=_round(wall['trim']))
        base['walls'].append(_element('wall', f'wall_{k}', wall['members'], backed, frame, views, solved, extra))
        used.append(wall['members'])

    surfaces, ceiling = _horizontal(points, np.concatenate(used), solved, tol)
    for k, (height, index) in enumerate(surfaces):
        base['surfaces'].append(_element('surface', f'surface_{k}', index, backed, frame, views, solved, _plane_extra(
            points, index, backed, up, height, lambda p: p[:, :2], lambda x, y, h=height: (x, y, h))))
    if ceiling is not None:
        height, index = ceiling
        base['ceiling'] = _element('ceiling', 'ceiling', index, backed, frame, views, solved, _plane_extra(
            points, index, backed, up, height, lambda p: p[:, :2], lambda x, y: (x, y, height)))

    base['openings'] = _openings(job, solved, walls, frame, notes)
    base['props'] = _props(job, solved, frame, notes)
    if job.get('auto_segment', False):
        used_idx = np.concatenate(used)
        auto_open, auto_props = segment_openings_and_props(points, walls, used_idx, tol)
        marked_open, marked_props = list(base['openings']), list(base['props'])

        def repeats(o):
            return any(m['wall'] == o['wall'] and abs(m['center_m'] - o['center_m'])
                       < (m['width_m'] + o['width_m']) / 2 + CLEARANCE for m in marked_open)

        auto_open = [o for o in auto_open if not repeats(o)]
        auto_props = [p for p in auto_props if not any(
            math.dist(p['pos_m'][:2], m['pos_m'][:2]) < (p['width_m'] + m['width_m']) / 2 for m in marked_props)]
        base['openings'].extend(auto_open)
        if auto_open or auto_props:
            notes.append(f'Auto-segmented {len(auto_open)} candidate opening(s) and {len(auto_props)} prop cluster(s) as inferred.')
        base['props'].extend(auto_props)
    base['mode'] = 'measured'
    base['support_radius_m'] = round(support_radius(points), 4)
    if not base['walls']:
        notes.append('No vertical plane had enough support; only the floor was rebuilt.')
    if frame['scale_tag'] == 'inferred':
        notes.append('Metric scale is estimated, so every dimension and element is tagged inferred.')
    return base


# ---- step 6 ---------------------------------------------------------------------
def _blockout(job, solved):
    """A plain room for the points-only case. Returns ``(x0, y0, x1, y1, height, tag, basis)``."""
    row = job.get('blockout')
    if row is not None:
        fields(row, ('size_m', 'height_m'), ('centre_m',), 'blockout')
        w, d = vector(row['size_m'], 2, 1.0, 500, 'blockout.size_m')
        cx, cy = vector(row.get('centre_m', [0, 0]), 2, -900, 900, 'blockout.centre_m')
        height = number(row['height_m'], 1.8, 30, 'blockout.height_m')
        return cx - w / 2, cy - d / 2, cx + w / 2, cy + d / 2, float(height), 'authored', 'job_blockout'
    if solved is not None and solved.cameras:
        cloud = np.array([c.centre for c in solved.cameras.values()])
        if len(solved.points):
            cloud = np.vstack([cloud, np.quantile(solved.points, [0.02, 0.98], axis=0)])
        lo, hi = cloud.min(0), cloud.max(0)
        if np.all(hi[:2] - lo[:2] < 400):
            height = float(np.clip(hi[2] + 0.2, 2.4, 30))
            return lo[0] - 0.6, lo[1] - 0.6, hi[0] + 0.6, hi[1] + 0.6, height, 'inferred', 'camera_and_point_extent'
    return -2.0, -2.5, 2.0, 2.5, 2.7, 'authored', 'studio_default_no_geometric_evidence'


def _blocked_spans(wall, normal, others):
    """``(s0, s1, top)`` along ``wall`` where another wall stands against its visible face."""
    start, end = np.array(wall['start_m']), np.array(wall['end_m'])
    u = (end - start) / np.linalg.norm(end - start)
    face = start + normal * wall['thickness_m'] / 2
    spans = []
    for other, top in others:
        if other is wall:
            continue
        a, b = np.array(other['start_m']), np.array(other['end_m'])
        along = (b - a) / np.linalg.norm(b - a)
        side = np.array([-along[1], along[0]]) * other['thickness_m'] / 2
        corners = np.array([a + side, a - side, b + side, b - side])
        depth, s = (corners - face) @ normal, (corners - face) @ u
        if depth.max() > 0.01 and depth.min() <= 0.05:
            spans.append((float(s.min()), float(s.max()), top))
    return spans


def _fit_openings(rows, wall_id, length, height, notes, blocked=()):
    """Clamp marked openings into the wall; drop (and say so) any that would need a real change."""
    placed, out = [], []
    for row in sorted((r for r in rows if r['wall'] == wall_id), key=lambda r: r['center_m']):
        x0, x1 = row['center_m'] - row['width_m'] / 2, row['center_m'] + row['width_m'] / 2
        z0, z1 = row['bottom_m'], row['bottom_m'] + row['height_m']
        if row['kind'] == 'window':
            z0 = max(z0, CLEARANCE)
        elif z0 > 0.25:
            notes.append(f"Opening {row['id']}: a {row['kind']} starting {z0:.2f} m up does not reach the floor.")
            continue
        else:
            z0 = 0.0
        low, high = CLEARANCE, length - CLEARANCE
        for b0, b1, top in blocked:                        # pull in from a wall meeting this face
            if top <= z0 or b1 <= x0 - CLEARANCE or b0 >= x1 + CLEARANCE:
                continue
            if (b0 + b1) / 2 < row['center_m']:
                low = max(low, b1 + CLEARANCE)
            else:
                high = min(high, b0 - CLEARANCE)
        fit = (max(x0, low), min(x1, high), z0, min(z1, height - CLEARANCE))
        lost = max(fit[0] - x0, x1 - fit[1], z1 - fit[3])
        if lost > 0.1 or fit[1] - fit[0] < 0.2 or fit[3] - fit[2] < 0.2:
            notes.append(f"Opening {row['id']}: does not fit {wall_id}; not cut.")
            continue
        if any(not (fit[0] >= p[1] + CLEARANCE or fit[1] <= p[0] - CLEARANCE
                    or fit[2] >= p[3] + CLEARANCE or fit[3] <= p[2] - CLEARANCE) for p in placed):
            notes.append(f"Opening {row['id']}: overlaps another opening; not cut.")
            continue
        placed.append(fit)
        fit = [round(v, 4) for v in fit]
        out.append({'id': row['id'], 'kind': row['kind'], 'center_m': round((fit[0] + fit[1]) / 2, 5),
                    'width_m': round(fit[1] - fit[0], 4), 'bottom_m': fit[2], 'height_m': round(fit[3] - fit[2], 4)})
    return out


def _kit_bays(job, walls):
    """W2: snap job kits along named walls. Returns ``(bays, validated kit records)``."""
    kits = {name: validate_kit_asset(record) for name, record in job.get('kits', {}).items()}
    bays, taken = [], set()
    for row in job.get('kit_walls', []):
        fields(row, ('kit_id',), ('wall', 'near_m'), 'kit wall')
        kit = kits.get(row['kit_id'])
        require(kit is not None, f"kit_walls names unknown kit {row['kit_id']}")
        require(('wall' in row) != ('near_m' in row), 'kit_walls entries name a wall or a near_m point')
        require(walls, 'Kits need reconstructed walls')
        if 'wall' in row:
            wall = next((w for w in walls if w['id'] == row['wall']), None)
            require(wall is not None, f"Unknown wall {row['wall']}; walls are " + ', '.join(w['id'] for w in walls))
        else:
            near = np.array(vector(row['near_m'], 2, -2000, 2000, 'near_m'))
            wall = min(walls, key=lambda w: np.linalg.norm((np.add(w['start_m'], w['end_m'])) / 2 - near))
        require(wall['id'] not in taken, f"{wall['id']} already carries a kit")
        taken.add(wall['id'])
        by_dir = {s['cardinal_dir']: s for s in kit['sockets']}
        require('-X' in by_dir and '+X' in by_dir, f"Kit {kit['kit_id']}: wall kits run along local X")
        a, b = by_dir['-X'], by_dir['+X']
        start, end = np.array(wall['start_m']), np.array(wall['end_m'])
        u = (end - start) / np.linalg.norm(end - start)
        span = float(np.linalg.norm(end - start)) - 2 * KIT_REVEAL
        pitch = kit['grid_pitch_m']
        count = max(1, round(span / pitch))
        stretch = span / (count * pitch)
        require(1 / 1.15 <= stretch <= 1.15,
                f"{wall['id']} is {span:.2f} m: not a whole number of {pitch} m bays within 1.15x stretch")
        rotation = np.array([[u[0], -u[1], 0.0], [u[1], u[0], 0.0], [0.0, 0.0, 1.0]])   # local +Y faces the room
        local = np.array(a['local_pos_m'], float) * (stretch, 1.0, 1.0)
        origin = np.array([*(start + u * KIT_REVEAL), 0.0]) - rotation @ np.array([local[0], 0.0, 0.0])
        transform = np.eye(4)
        transform[:3, :3], transform[:3, 3] = rotation, origin
        bays.append({'id': f"bay_{wall['id']}", 'kit_asset_id': row['kit_id'], 'socket_a': a['id'],
                     'socket_b': b['id'], 'span_m': round(span, 5), 'level_id': 'ground',
                     'transform_4x4': [_round(r, 8) for r in transform]})
    return bays, kits


def _outline(points):
    from shapely.geometry import MultiPoint
    hull = MultiPoint(np.asarray(points, float)).convex_hull.buffer(0.05, join_style=2).simplify(0.02)
    return [_round(p) for p in list(hull.exterior.coords)[:-1]]


def _material(colour, preset):
    return {'preset_or_shader_graph': preset, 'tile_size_m': [1.0, 1.0], 'color': colour}


def rebuild(job, inventory_record, solved):
    """Step 6. Returns ``(world-shell/v2 spec, kit records, wall faces, notes)``."""
    notes = []
    thickness = float(number(job.get('wall_thickness_m', WALL_THICKNESS), 0.02, 2.0, 'wall_thickness_m'))
    materials, walls, faces = {}, [], []
    ceiling = inventory_record['ceiling']
    if inventory_record['mode'] == 'points_only':
        x0, y0, x1, y1, height, tag, basis = _blockout(job, solved)
        notes.append(f'Blockout shell ({tag}, {basis}).')
        corners = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]       # anticlockwise: left normal faces inwards
        names = ('south', 'east', 'north', 'west')
        for k, name in enumerate(names):
            a, b = np.array(corners[k]), np.array(corners[(k + 1) % 4])
            u = (b - a) / np.linalg.norm(b - a)
            n = np.array([-u[1], u[0]])
            faces.append({'id': f'wall_{name}', 'start_m': _round(a), 'end_m': _round(b), 'tag': tag})
            # South and north run through the corners; east and west butt against them.
            ext = thickness if name in ('south', 'north') else 0.0
            walls.append({'id': f'wall_{name}', 'level_id': 'ground', 'material': 'blockout',
                          'start_m': _round(a - u * ext - n * thickness / 2),
                          'end_m': _round(b + u * ext - n * thickness / 2), 'thickness_m': thickness})
        materials['blockout'] = _material('#8a8a8a', 'blockout_clay')
        outline = _outline(corners + [(x0 - thickness, y0 - thickness), (x1 + thickness, y1 + thickness),
                                      (x1 + thickness, y0 - thickness), (x0 - thickness, y1 + thickness)])
        level_height, floor_material = height, 'blockout'
    else:
        tops = [w['top_m'] for w in inventory_record['walls']]
        if ceiling is not None:
            level_height = float(np.clip(ceiling['plane']['offset_m'], 1.8, 30))
        else:
            level_height = float(np.clip(max(tops, default=2.4), 1.8, 30))
        footprint, built = [], []
        for row in inventory_record['walls']:
            face_a, face_b = np.array(row['start_m']), np.array(row['end_m'])
            n = np.array(row['plane']['normal'][:2])
            u = (face_b - face_a) / np.linalg.norm(face_b - face_a)
            a, b = face_a - u * row['trim_m'][0], face_b + u * row['trim_m'][1]
            name = row['id']
            wall = {'id': name, 'level_id': 'ground', 'start_m': _round(a - n * thickness / 2),
                    'end_m': _round(b - n * thickness / 2), 'thickness_m': thickness, 'material': name}
            height = level_height if ceiling is not None or level_height - row['top_m'] < 0.15 \
                else max(0.6, row['top_m'])
            if height < level_height:
                wall['height_m'] = round(height, 4)
            walls.append(wall)
            built.append((wall, height, n, float(np.linalg.norm(b - a))))
            faces.append({'id': name, 'start_m': row['start_m'], 'end_m': row['end_m'], 'tag': row['tag']})
            materials[name] = _material(row['colour'] or '#9a9a9a', 'observed_surface')
            footprint += [a, b, a - n * thickness, b - n * thickness]
        others = [(wall, height) for wall, height, _, _ in built]
        for wall, height, n, length in built:              # openings need every wall in place first
            openings = _fit_openings(inventory_record['openings'], wall['id'], length, height, notes,
                                     _blocked_spans(wall, n, others))
            if openings:
                wall['openings'] = openings
        floor = inventory_record['floor']
        ground = solved.points[floor['point_index'], :2] if floor['point_index'] else np.zeros((0, 2))
        cameras = np.array([c.centre[:2] for c in solved.cameras.values()])
        outline = _outline(np.vstack([ground, cameras, np.asarray(footprint).reshape(-1, 2)]))
        materials['floor'] = _material(floor['colour'] or '#777777', 'observed_surface')
        floor_material = 'floor'

    xs = [p[0] for p in outline] + [p[0] for w in walls for p in (w['start_m'], w['end_m'])]
    ys = [p[1] for p in outline] + [p[1] for w in walls for p in (w['start_m'], w['end_m'])]
    spec = {'schema': 'world-shell/v2', 'name': identifier(job['place_id']),
            'bounds_m': _round([min(xs) - 0.5, min(ys) - 0.5, max(xs) + 0.5, max(ys) + 0.5]),
            'materials': materials,
            'levels': [{'id': 'ground', 'z_base_m': 0.0, 'clear_height_m': round(level_height, 4),
                        'slab_thickness_m': 0.15, 'material': floor_material, 'outline_m': outline}],
            'walls': walls}
    if ceiling is not None and inventory_record['mode'] == 'measured':   # never invent a lid
        materials['ceiling'] = _material(ceiling['colour'] or '#bbbbbb', 'observed_surface')
        spec['roof'] = {'kind': 'flat', 'soffit_thickness_m': 0.1, 'material': 'ceiling'}
    bays, kits = _kit_bays(job, faces)
    if bays:
        spec['kit_bays'] = bays
    compile_shell(spec, kits)                                    # fail here, not at publication
    return spec, kits, faces, notes


# ---- vertex stamps ---------------------------------------------------------------
def plane_facing(row):
    """The side a measured element must be viewed from."""
    if row['kind'] == 'wall':
        return np.array(row['plane']['normal'], float)
    return np.array([0.0, 0.0, -1.0 if row['kind'] == 'ceiling' else 1.0])


def built_elements(inventory_record):
    """``{shell object id: inventory element}`` for the surfaces the rebuild actually measured."""
    planes = {}
    if inventory_record['mode'] == 'measured':
        planes['floor_ground'] = inventory_record['floor']
        planes.update({w['id']: w for w in inventory_record['walls']})
        if inventory_record['ceiling'] is not None:
            planes['roof'] = inventory_record['ceiling']
    return planes


def stamp(shell, inventory_record, solved, views, occluders=None):
    """``{object id: {'tags': default, 'observed': [vertex indices]}}`` for a compiled shell.

    A vertex is observed only if it lies on a measured plane, has a backed point
    of that plane within the support radius, and two calibrated views really see
    it: in frame, unmasked, from the front, with nothing in the way.
    """
    planes = built_elements(inventory_record)
    backed = solved.backed() if solved is not None and len(solved.points) else np.zeros(0, bool)
    radius = inventory_record['support_radius_m']
    if occluders is None:
        occluders = V.scene_soup({'objects': shell['objects']}, props=inventory_record['props'])
    out = {}
    for obj in shell['objects']:
        row = planes.get(obj['id'])
        observed = []
        if row is not None and row['tag'] == 'observed':
            normal = np.array(row['plane']['normal'])
            offset = row['plane']['offset_m']
            support = solved.points[[i for i in row['point_index'] if backed[i]]]
            vertices = np.asarray(obj['vertices'], float)
            near = [k for k in np.nonzero(np.abs(vertices @ normal - offset) <= PLANE_REACH)[0]
                    if len(support) and np.linalg.norm(support - vertices[k], axis=1).min() <= radius]
            if near:
                seen = V.views_seeing(solved, views, vertices[near], occluders, plane_facing(row))
                observed = [int(k) for k, count in zip(near, seen) if count >= 2]
        out[obj['id']] = {'default': 'authored' if inventory_record['mode'] == 'points_only' else 'inferred',
                          'vertex_count': len(obj['vertices']), 'observed': observed}
    return out
