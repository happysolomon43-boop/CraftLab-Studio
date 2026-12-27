"""Path B step 8: overlay verification.

The rebuild is redrawn over every solved photograph and from two held-out
oblique angles, and every ``observed`` stamp is audited again from scratch. The
audit is the gate: one ``observed`` vertex without calibrated support fails the
reconstruction. Everything else is measured and reported, never gated.

Silhouette IoU is only computed against outlines the job author marked in the
photographs. Without a reference it is ``None``: comparing the model with shapes
derived from the model would prove nothing.
"""
from __future__ import annotations

import hashlib
import math
from dataclasses import replace
from pathlib import Path

import numpy as np

from fabrication_engine.contracts import fields, identifier, number, require, vector

from . import place_scene as S
from . import place_solve as P
from . import place_visibility as V

REPORT_SCHEMA = 'place-verification/v1'
TAG_BGR = {'observed': (70, 190, 60), 'stated': (200, 140, 40), 'inferred': (30, 160, 245),
           'authored': (190, 70, 190)}
EVIDENCE_BGR = {'on_surface': (90, 230, 90), 'behind_surface': (160, 160, 160), 'in_front': (40, 40, 255)}
MAX_RENDER_PX = 1280
DEFAULT_HOLDOUT_DEG = 35.0
EVIDENCE_TOLERANCE_M = 0.05
SURFACE_WARN_M = 0.1
MIN_OPENING_IOU = 0.75
MIN_SILHOUETTE_IOU = 0.7
SILHOUETTE_KINDS = ('wall', 'floor', 'ceiling', 'structure')


def object_tags(shell, inventory_record):
    """``{object id: epistemic tag}`` as drawn: the element's tag, else the shell's default."""
    built = S.built_elements(inventory_record)
    default = 'authored' if inventory_record['mode'] == 'points_only' else 'inferred'
    return {obj['id']: built[obj['id']]['tag'] if obj['id'] in built else default for obj in shell['objects']}


# ---- the gate ------------------------------------------------------------------
def audit_observed(shell, stamps, inventory_record, solved, views, soup):
    """Re-derive, independently of :func:`place_scene.stamp`, what may be called observed."""
    built = S.built_elements(inventory_record)
    backed = solved.backed() if solved is not None and len(solved.points) else np.zeros(0, bool)
    total, reasons = 0, {}

    def reject(reason, count):
        if count:
            reasons[reason] = reasons.get(reason, 0) + int(count)

    unknown = set(stamps) - {obj['id'] for obj in shell['objects']}
    require(not unknown, 'Stamps name objects the shell does not have: ' + ', '.join(sorted(unknown)))
    for obj in shell['objects']:
        claimed = stamps.get(obj['id'], {}).get('observed', [])
        if not claimed:
            continue
        require(len(set(claimed)) == len(claimed) and 0 <= min(claimed) <= max(claimed) < len(obj['vertices']),
                f"{obj['id']}: observed indices are not vertices of this object")
        total += len(claimed)
        row = built.get(obj['id'])
        if row is None or row['tag'] != 'observed' or solved is None:
            reject('element_not_observed', len(claimed))
            continue
        vertices = np.asarray(obj['vertices'], float)[claimed]
        plane = row['plane']
        good = np.abs(vertices @ np.asarray(plane['normal']) - plane['offset_m']) <= S.PLANE_REACH
        reject('off_measured_plane', (~good).sum())
        support = solved.points[[i for i in row['point_index'] if backed[i]]]
        near = np.array([len(support) > 0 and np.linalg.norm(support - v, axis=1).min()
                         <= inventory_record['support_radius_m'] for v in vertices], bool)
        reject('no_backed_point_nearby', (good & ~near).sum())
        good &= near
        seen = V.views_seeing(solved, views, vertices, soup, S.plane_facing(row)) >= 2
        reject('not_seen_by_two_calibrated_views', (good & ~seen).sum())
    return {'observed_vertices': total, 'uncalibrated_observed_verts': sum(reasons.values()), 'reasons': reasons}


# ---- cameras and images --------------------------------------------------------
def orbit(camera, focus, degrees):
    """The same camera swung about the world's vertical axis through ``focus``."""
    angle = math.radians(degrees)
    turn = np.array([[math.cos(angle), -math.sin(angle), 0.0], [math.sin(angle), math.cos(angle), 0.0],
                     [0.0, 0.0, 1.0]])
    centre = focus + turn @ (camera.centre - focus)
    rotation = camera.R @ turn.T
    return replace(camera, R=rotation, t=-rotation @ centre, method='virtual_holdout', dist=np.zeros(5))


def render_frame(camera, max_px=MAX_RENDER_PX):
    """``(K, (width, height))`` for drawing an undistorted image of this camera."""
    width, height = camera.size
    factor = min(1.0, max_px / max(width, height))
    size = (max(1, round(width * factor)), max(1, round(height * factor)))
    K = np.array(camera.K, float)
    K[0] *= size[0] / width
    K[1] *= size[1] / height
    return K, size


def undistorted_pixels(camera, pixels, K):
    """Source-image pixels moved into the undistorted render frame described by ``K``."""
    import cv2
    pixels = np.asarray(pixels, float).reshape(-1, 1, 2)
    return cv2.undistortPoints(pixels, camera.K, camera.dist, P=K).reshape(-1, 2)


def _photo(view, camera, K, size):
    import cv2
    image = view.image
    if np.any(camera.dist):
        image = cv2.undistort(image, camera.K, camera.dist)
    return image if image.shape[1::-1] == size else cv2.resize(image, size, interpolation=cv2.INTER_AREA)


def _project(K, camera, points):
    """Pinhole pixels and depth in a render frame."""
    local = np.asarray(points, float).reshape(-1, 3) @ camera.R.T + camera.t
    z = local[:, 2]
    safe = np.where(z > V.NEAR_M, z, np.nan)
    return np.c_[K[0, 0] * local[:, 0] / safe + K[0, 2], K[1, 1] * local[:, 1] / safe + K[1, 2]], z


def _normals(depth, K):
    """Per-pixel surface normals from a depth image, zero over the sky."""
    height, width = depth.shape
    z = np.where(np.isfinite(depth), depth, np.nan)
    gx, gy = np.meshgrid(np.arange(width), np.arange(height))
    cloud = np.dstack([(gx - K[0, 2]) / K[0, 0] * z, (gy - K[1, 2]) / K[1, 1] * z, z])
    across = np.gradient(cloud, axis=1)
    down = np.gradient(cloud, axis=0)
    normal = np.cross(across, down)
    length = np.linalg.norm(normal, axis=2, keepdims=True)
    return np.nan_to_num(normal / np.where(length > 0, length, 1.0))


def _edges(ids, normals):
    """Object boundaries and sharp creases: what a silhouette and its corners look like."""
    edge = np.zeros(ids.shape, bool)
    for axis in (0, 1):
        here = [slice(None), slice(None)]
        there = [slice(None), slice(None)]
        here[axis], there[axis] = slice(1, None), slice(None, -1)
        here, there = tuple(here), tuple(there)
        differs = ids[here] != ids[there]
        crease = (ids[here] >= 0) & (np.sum(normals[here] * normals[there], axis=2) < 0.8) \
            & (np.linalg.norm(normals[here], axis=2) > 0) & (np.linalg.norm(normals[there], axis=2) > 0)
        edge[here] |= differs | crease
    return edge


def _colour_table(soup, tags):
    return np.array([TAG_BGR[tags.get(name, 'inferred')] for name in soup.names] or [(0, 0, 0)], np.uint8)


def _label(image, lines):
    import cv2
    for row, (text, colour) in enumerate(lines):
        origin = (8, 20 + 20 * row)
        cv2.putText(image, text, origin, cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 0, 0), 3, cv2.LINE_AA)
        cv2.putText(image, text, origin, cv2.FONT_HERSHEY_SIMPLEX, 0.5, colour, 1, cv2.LINE_AA)


def _legend(title):
    return [(title, (255, 255, 255))] + [(tag, colour) for tag, colour in TAG_BGR.items()]


def _draw_prop_boxes(image, K, camera, props):
    import cv2
    for _, corners in V.prop_boxes(props):
        pixels, depth = _project(K, camera, corners)
        if np.any(depth <= V.NEAR_M):
            continue
        points = np.rint(pixels).astype(int)
        for a, b in ((0, 1), (1, 2), (2, 3), (3, 0), (4, 5), (5, 6), (6, 7), (7, 4), (0, 4), (1, 5), (2, 6), (3, 7)):
            cv2.line(image, tuple(map(int, points[a])), tuple(map(int, points[b])), (240, 240, 240), 1, cv2.LINE_AA)


# ---- measurements --------------------------------------------------------------
def structure_points(inventory_record, solved):
    """``{object id: backed point indices}`` for the measured elements."""
    if solved is None or not len(solved.points):
        return {}
    backed = solved.backed()
    return {name: [i for i in row['point_index'] if backed[i]]
            for name, row in S.built_elements(inventory_record).items()}


def opening_frames(spec, inventory_record):
    """Yield ``(wall id, opening, face origin, unit along, (s0, s1, z0, z1))`` for every built opening."""
    normals = {w['id']: np.array(w['plane']['normal'][:2]) for w in inventory_record['walls']}
    for wall in spec['walls']:
        if wall['id'] not in normals:
            continue
        start, end = np.array(wall['start_m']), np.array(wall['end_m'])
        u = (end - start) / np.linalg.norm(end - start)
        face = start + normals[wall['id']] * wall['thickness_m'] / 2
        for row in wall.get('openings', []):
            s0, z0 = row['center_m'] - row['width_m'] / 2, row['bottom_m']
            yield wall['id'], row, face, u, (s0, s0 + row['width_m'], z0, z0 + row['height_m'])


def split_openings(spec, inventory_record, solved, owned):
    """Set aside wall evidence that falls inside a cut opening.

    Such points are usually a door leaf or glazing that is not built yet, so they
    are counted on their own instead of being reported as a badly placed wall.
    """
    if not owned:
        return owned, []
    inside = set()
    for name, _, face, u, (s0, s1, z0, z1) in opening_frames(spec, inventory_record):
        for i in owned.get(name, []):
            point = solved.points[i]
            s = float((point[:2] - face) @ u)
            if s0 - 0.01 <= s <= s1 + 0.01 and z0 - 0.01 <= point[2] <= z1 + 0.01:
                inside.add(i)
    return {name: [i for i in index if i not in inside] for name, index in owned.items()}, sorted(inside)


def evidence_distance(spec, shell, inventory_record, solved):
    """How far the backed points of each element sit from the geometry built for it."""
    objects = {obj['id']: obj for obj in shell['objects']}
    owned, holes = split_openings(spec, inventory_record, solved, structure_points(inventory_record, solved))
    gaps = []
    for name, index in owned.items():
        if name in objects and index:
            obj = objects[name]
            triangles = np.asarray(obj['vertices'], float)[np.asarray(obj['triangles'], int)]
            gaps.extend(V.point_triangle_distance(solved.points[index], triangles))
    total = int(solved.backed().sum()) if solved is not None and len(solved.points) else 0
    used = len({i for index in owned.values() for i in index})
    result = {'points': len(gaps), 'inside_openings': len(holes), 'unbuilt_backed_points': total - used - len(holes),
              'p50': None, 'p95': None, 'max': None}
    if gaps:
        result.update(p50=round(float(np.median(gaps)), 5), p95=round(float(np.quantile(gaps, 0.95)), 5),
                      max=round(float(max(gaps)), 5))
    return result


def classify_evidence(K, camera, depth, points, gaps, tolerance=EVIDENCE_TOLERANCE_M):
    """For each point in this frame: on the model, hidden behind it, or floating in front.

    ``gaps`` are the points' true 3D distances to the model. They decide
    ``on_surface``, so a wall seen edge-on cannot raise a false alarm; the depth
    image only says which side an off-model point falls on.
    """
    pixels, z = _project(K, camera, points)
    height, width = depth.shape
    out = []
    for (x, y), own, gap in zip(pixels, z, gaps):
        if not (math.isfinite(x) and 0 <= x <= width - 1 and 0 <= y <= height - 1):
            out.append(None)
        elif gap <= tolerance:
            out.append('on_surface')
        else:
            out.append('behind_surface' if own > depth[int(round(y)), int(round(x))] else 'in_front')
    return pixels, out


def _polygon_mask(points, size):
    import cv2
    mask = np.zeros((size[1], size[0]), np.uint8)
    cv2.fillPoly(mask, [np.rint(points).astype(np.int32)], 1)
    return mask.astype(bool)


def _iou(a, b):
    union = np.logical_or(a, b).sum()
    return round(float(np.logical_and(a, b).sum() / union), 4) if union else 0.0


def silhouette_marks(job):
    rows, seen = [], set()
    for row in S.annotations(job).get('silhouettes', []):
        fields(row, ('id', 'views'), ('element',), 'silhouette mark')
        name = identifier(row['id'])
        require(name not in seen, 'Duplicate silhouette mark ' + name)
        seen.add(name)
        kind = row.get('element', 'structure')
        require(kind in SILHOUETTE_KINDS, 'silhouette element is one of ' + ', '.join(SILHOUETTE_KINDS))
        require(isinstance(row['views'], dict) and row['views'], f'{name}: mark it in at least one view')
        views = {}
        for key, points in row['views'].items():
            require(str(key).isdigit(), f'{name}: views are keyed by frame index')
            require(isinstance(points, list) and 3 <= len(points) <= 256, f'{name}: outline needs 3-256 points')
            views[int(key)] = [vector(p, 2, -100, 1_000_000, name) for p in points]
        rows.append({'id': name, 'element': kind, 'views': views})
    return rows


def _kind_of(name):
    return 'floor' if name == 'floor_ground' else 'ceiling' if name == 'roof' else \
        'wall' if name.startswith('wall_') else 'structure'


def silhouette_score(mark_mask, ids, names, kind, usable):
    """IoU between an author's outline and the matching model surface in that view."""
    structure = [i for i, name in enumerate(names) if not name.startswith('prop:')]
    if kind != 'structure':
        candidates = [i for i in structure if _kind_of(names[i]) == kind]
        inside = ids[mark_mask & usable]
        votes = {i: int((inside == i).sum()) for i in candidates}
        best = max(votes, key=votes.get) if votes else None
        model = ids == best if best is not None and votes[best] else np.zeros(ids.shape, bool)
        target = names[best] if best is not None and votes[best] else None
    else:
        model, target = np.isin(ids, structure), 'structure'
    return _iou(mark_mask & usable, model & usable), target


def opening_checks(job, spec, inventory_record, solved):
    """Reproject each built opening onto the marks it came from: a consistency check."""
    import cv2
    marks = {row['id']: row['views'] for row in S.annotations(job).get('openings', [])}
    out = []
    for _, opening, face, u, (s0, s1, z0, z1) in opening_frames(spec, inventory_record):
        corners = np.array([(*(face + u * s), z) for s, z in ((s0, z0), (s1, z0), (s1, z1), (s0, z1))])
        for key, rows in marks.get(opening['id'], {}).items():
            camera = solved.cameras.get(int(key))
            if camera is None:
                continue
            built, depth = camera.project(corners)
            if np.any(depth <= V.NEAR_M):
                continue
            marked = np.asarray(rows, float)
            a = cv2.convexHull(built.astype(np.float32))
            b = cv2.convexHull(marked.astype(np.float32))
            overlap = cv2.intersectConvexConvex(a, b)[0]
            union = cv2.contourArea(a) + cv2.contourArea(b) - overlap
            error = [float(np.linalg.norm(built - point, axis=1).min()) for point in marked]
            out.append({'id': opening['id'], 'view': int(key),
                        'outline_iou': round(float(overlap / union), 4) if union > 0 else 0.0,
                        'corner_rms_px': round(float(np.sqrt(np.mean(np.square(error)))), 3)})
    return out


# ---- drawing -------------------------------------------------------------------
def _matched_image(view, camera, K, size, soup, tags, ids, depth, solved, props):
    import cv2
    photo = _photo(view, camera, K, size).astype(float)
    table = _colour_table(soup, tags)
    covered = ids >= 0
    out = photo * 0.85
    out[covered] = out[covered] * 0.65 + table[ids[covered]] * 0.35
    edge = _edges(ids, _normals(depth, K))
    out[edge] = (255, 255, 255)
    if view.usable is not None:
        usable = cv2.resize(view.usable.astype(np.uint8), size, interpolation=cv2.INTER_NEAREST).astype(bool)
        out[~usable] = out[~usable] * 0.35
    out = np.clip(out, 0, 255).astype(np.uint8)
    _draw_prop_boxes(out, K, camera, props)
    # Observed pixel (dot) against the solved point reprojected (line end): the residual, drawn.
    index = [i for i, seen in enumerate(solved.pixels) if view.frame_idx in seen]
    if index:
        seen = undistorted_pixels(camera, [solved.pixels[i][view.frame_idx] for i in index], K)
        again, z = _project(K, camera, solved.points[index])
        for a, b, d in zip(seen, again, z):
            if d > V.NEAR_M:
                cv2.circle(out, (int(round(a[0])), int(round(a[1]))), 2, (0, 255, 255), -1, cv2.LINE_AA)
                cv2.line(out, (int(round(a[0])), int(round(a[1]))), (int(round(b[0])), int(round(b[1]))),
                         (0, 0, 255), 1, cv2.LINE_AA)
    _label(out, _legend(f'matched view {view.frame_idx}'))
    return out


def _oblique_image(K, camera, soup, tags, ids, depth, points, gaps, angle, props):
    import cv2
    table = _colour_table(soup, tags).astype(float)
    covered = ids >= 0
    normals = _normals(depth, K)
    light = np.array([-0.4, -0.7, -0.6]) / np.linalg.norm([0.4, 0.7, 0.6])
    shade = 0.45 + 0.55 * np.abs(normals @ light)
    out = np.full((*ids.shape, 3), 28.0)
    out[covered] = table[ids[covered]] * shade[covered, None]
    out[_edges(ids, normals)] = (235, 235, 235)
    out = np.clip(out, 0, 255).astype(np.uint8)
    _draw_prop_boxes(out, K, camera, props)
    counts = {name: 0 for name in EVIDENCE_BGR}
    if len(points):
        pixels, classes = classify_evidence(K, camera, depth, points, gaps)
        for (x, y), kind in zip(pixels, classes):
            if kind is None:
                continue
            counts[kind] += 1
            cv2.circle(out, (int(round(x)), int(round(y))), 2, EVIDENCE_BGR[kind], -1, cv2.LINE_AA)
    _label(out, _legend(f'held-out oblique {angle:+.0f} deg (virtual)'))
    return out, counts


def _save(path, image):
    import cv2
    ok, encoded = cv2.imencode('.png', image)
    require(ok, f'Could not encode {path.name}')
    data = encoded.tobytes()
    path.write_bytes(data)
    return {'path': f'{path.parent.name}/{path.name}', 'sha256': hashlib.sha256(data).hexdigest()}


# ---- step 8 --------------------------------------------------------------------
def verify(job, spec, shell, inventory_record, stamps, solved, views, soup, out_dir):
    """Draw the overlays, measure the fit and apply the one hard gate."""
    import cv2
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    holdout = float(number(job.get('holdout_deg', DEFAULT_HOLDOUT_DEG), 5, 60, 'holdout_deg'))
    audit = audit_observed(shell, stamps, inventory_record, solved, views, soup)
    tags = object_tags(shell, inventory_record)
    marks = silhouette_marks(job)
    by_frame = {v.frame_idx: v for v in views}
    cameras = {} if solved is None else solved.cameras
    props = inventory_record['props']
    overlays, matched, silhouettes = [], [], []

    for frame in sorted(cameras):
        view, camera = by_frame.get(frame), cameras[frame]
        if view is None or view.image is None:
            continue
        K, size = render_frame(camera)
        depth, ids = V.rasterize(K, camera.R, camera.t, size, soup)
        overlays.append(_save(out_dir / f'matched_{frame:06d}.png', _matched_image(
            view, camera, K, size, soup, tags, ids, depth, solved, props)))
        errors = [e[frame] for e in solved.errors() if frame in e and e[frame] <= P.REPROJ_GATE_PX]
        matched.append({'view': frame, 'model_coverage': round(float((ids >= 0).mean()), 4),
                        'rms_reproj_px': round(float(np.sqrt(np.mean(np.square(errors)))), 4) if errors else None})
        usable = np.ones(ids.shape, bool)
        if view.usable is not None:
            usable = cv2.resize(view.usable.astype(np.uint8), size, interpolation=cv2.INTER_NEAREST).astype(bool)
        for mark in marks:
            if frame in mark['views']:
                outline = _polygon_mask(undistorted_pixels(camera, mark['views'][frame], K), size)
                score, target = silhouette_score(outline, ids, soup.names, mark['element'], usable)
                silhouettes.append({'id': mark['id'], 'view': frame, 'target': target, 'iou': score})

    oblique = []
    owned, _ = split_openings(spec, inventory_record, solved, structure_points(inventory_record, solved))
    evidence = sorted({i for index in owned.values() for i in index})
    points = solved.points[evidence] if evidence else np.zeros((0, 3))
    gaps = V.point_triangle_distance(points, soup.triangles)
    if cameras:
        centre_frame = sorted(cameras)[len(cameras) // 2]
        base = cameras[centre_frame]
        if len(points):
            focus = np.median(points, axis=0)
        else:
            x0, y0, x1, y1 = spec['bounds_m']
            focus = np.array([(x0 + x1) / 2, (y0 + y1) / 2, 1.0])
        for angle in (holdout, -holdout):
            camera = orbit(base, focus, angle)
            K, size = render_frame(camera)
            depth, ids = V.rasterize(K, camera.R, camera.t, size, soup)
            image, counts = _oblique_image(K, camera, soup, tags, ids, depth, points, gaps, angle, props)
            overlays.append(_save(out_dir / f"oblique_{'plus' if angle > 0 else 'minus'}.png", image))
            visible = sum(counts.values())
            oblique.append({'angle_deg': angle, 'from_view': centre_frame,
                            'model_coverage': round(float((ids >= 0).mean()), 4), 'evidence_points': counts,
                            'in_front_fraction': round(counts['in_front'] / visible, 4) if visible else None})

    openings = opening_checks(job, spec, inventory_record, solved) if cameras else []
    distance = evidence_distance(spec, shell, inventory_record, solved)
    coverage = P.coverage(solved) if solved is not None else None
    iou = round(float(np.mean([s['iou'] for s in silhouettes])), 4) if silhouettes else None

    warnings = []
    if not marks:
        warnings.append('No silhouette outlines were marked, so silhouette IoU was not measured.')
    for row in silhouettes:
        if row['iou'] < MIN_SILHOUETTE_IOU:
            warnings.append(f"Silhouette {row['id']} in view {row['view']}: IoU {row['iou']}")
    for row in openings:
        if row['outline_iou'] < MIN_OPENING_IOU:
            warnings.append(f"Opening {row['id']} in view {row['view']}: outline IoU {row['outline_iou']}")
    if distance['p95'] is not None and distance['p95'] > SURFACE_WARN_M:
        warnings.append(f"Backed points sit up to {distance['p95']} m (p95) from the built surfaces.")
    for row in oblique:
        if row['in_front_fraction'] is not None and row['in_front_fraction'] > 0.05:
            warnings.append(f"Oblique {row['angle_deg']:+.0f}: {row['in_front_fraction']:.0%} of evidence floats "
                            'in front of the model.')
    if not cameras:
        warnings.append('No camera was solved, so no overlay could be drawn.')

    return {'schema': REPORT_SCHEMA, 'place_id': job['place_id'],
            'passed': audit['uncalibrated_observed_verts'] == 0, **audit,
            'rms_reproj_px': None if coverage is None else coverage['rms_reproj_px'],
            'silhouette_iou': iou, 'silhouettes': silhouettes, 'openings': openings,
            'evidence_distance_m': distance, 'matched': matched, 'oblique': oblique, 'holdout_deg': holdout,
            'overlays': overlays, 'warnings': warnings}
