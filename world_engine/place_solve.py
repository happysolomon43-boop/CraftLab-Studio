"""Path B steps 1-4: intake, camera solve, gravity and scale lock, sparse gate.

Everything here works in OpenCV camera convention (x right, y down, z forward).
A :class:`Solve` lives in an arbitrary "solve frame" until :func:`align` moves
it into the metric, right-handed, Z-up world.

The ObservationSet validator is owned by ``reference_engine`` (a lower layer
this package may not import), so callers above both pass it in. The fields this
module consumes are checked here either way.
"""
from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass, field, replace
from pathlib import Path

import numpy as np

from fabrication_engine.contracts import fields, identifier, integer, number, require, vector
from visual_asset_engine.reconstruct import MASK_ENCODING, validate_mask4

from .video_reconstruction import reconstruct_images

JOB_SCHEMA = 'place-reconstruction/v1'
OBSERVATION_SCHEMA = 'observation-set/v1'
SOLVERS = ('auto', 'tracks', 'local_sfm', 'colmap')
MAX_VIEWS = 12
MAX_TRACKS = 20_000
REPROJ_GATE_PX = 2.0            # a point backs an "observed" claim only inside this
TRIANGULATE_GATE_PX = 4.0       # looser: kept as an estimate, never as an observation
MIN_PARALLAX_DEG = 1.0
MIN_INLIERS = 35
MIN_DENSITY_PER_M2 = 0.5
CALIBRATED_METHODS = ('solve_pnp_ransac', 'multiview_essential', 'vanishing_lines', 'supplied_focal')
JOB_OPTIONAL = ('solver', 'focal_px', 'dynamic_actors', 'keep_unknown', 'gravity', 'annotations', 'blockout',
                'kits', 'kit_walls', 'wall_thickness_m', 'holdout_deg', 'light_hints', 'auto_segment')
_SFM_UNSOLVABLE = ('Insufficient static visual features', 'No supported multi-view solution',
                   'Too few supported points', 'Feature support is too localized', 'Degenerate measured span')


@dataclass
class Camera:
    K: np.ndarray
    R: np.ndarray                 # solve/world -> camera
    t: np.ndarray
    size: tuple                   # (width, height)
    method: str
    dist: np.ndarray = field(default_factory=lambda: np.zeros(5))

    @property
    def centre(self):
        return -self.R.T @ self.t

    @property
    def calibrated(self):
        return self.method in CALIBRATED_METHODS

    def project(self, points):
        """``(pixels, depth)``. Points behind the camera get ``nan`` pixels."""
        import cv2
        points = np.asarray(points, float).reshape(-1, 3)
        depth = points @ self.R[2] + self.t[2]
        pixels = np.full((len(points), 2), np.nan)
        front = depth > 1e-6
        if front.any():
            rvec, _ = cv2.Rodrigues(self.R)
            out, _ = cv2.projectPoints(points[front], rvec, self.t, self.K, self.dist)
            pixels[front] = out.reshape(-1, 2)
        return pixels, depth

    def rays(self, pixels):
        """Unit ray directions in the solve/world frame."""
        import cv2
        pixels = np.asarray(pixels, float).reshape(-1, 1, 2)
        norm = cv2.undistortPoints(pixels, self.K, self.dist).reshape(-1, 2)
        d = np.c_[norm, np.ones(len(norm))] @ self.R
        return d / np.linalg.norm(d, axis=1, keepdims=True)


@dataclass
class View:
    frame_idx: int
    image: np.ndarray | None      # BGR
    usable: np.ndarray | None     # False over dynamic actors and ambiguous boundaries
    sha256: str
    camera_id: str | None = None

    @property
    def excluded_fraction(self):
        return 0.0 if self.usable is None else float(1.0 - self.usable.mean())

    def allows(self, pixel):
        if self.usable is None:
            return True
        x, y = int(round(pixel[0])), int(round(pixel[1]))
        h, w = self.usable.shape
        return 0 <= x < w and 0 <= y < h and bool(self.usable[y, x])


@dataclass
class Solve:
    solver: str
    cameras: dict                 # frame_idx -> Camera
    points: np.ndarray            # (N, 3)
    pixels: list                  # per point: {frame_idx: (u, v)}
    notes: list = field(default_factory=list)
    rejected: dict = field(default_factory=dict)

    def errors(self):
        """Per point, reprojection error in pixels for each observing view."""
        out = [dict() for _ in self.pixels]
        for frame, camera in self.cameras.items():
            index = [i for i, obs in enumerate(self.pixels) if frame in obs]
            if not index:
                continue
            projected, depth = camera.project(self.points[index])
            for row, i in enumerate(index):
                error = float(np.linalg.norm(projected[row] - self.pixels[i][frame])) if depth[row] > 0 else math.inf
                out[i][frame] = error
        return out

    def backed(self, gate=REPROJ_GATE_PX):
        """True where at least two calibrated views reproject within ``gate`` pixels."""
        result = np.zeros(len(self.points), bool)
        for i, errors in enumerate(self.errors()):
            good = [f for f, e in errors.items() if e <= gate and self.cameras[f].calibrated]
            result[i] = len(good) >= 2 and all(e <= gate for e in errors.values())
        return result


# ---- step 1: intake ------------------------------------------------------------
def validate_job(job):
    fields(job, ('schema', 'place_id', 'views', 'scale'), JOB_OPTIONAL, 'place job')
    require(job['schema'] == JOB_SCHEMA, f'Expected schema {JOB_SCHEMA}')
    identifier(job['place_id'])
    require(job.get('solver', 'auto') in SOLVERS, 'solver is one of ' + ', '.join(SOLVERS))
    require(isinstance(job['views'], list) and 2 <= len(job['views']) <= MAX_VIEWS, f'Use 2-{MAX_VIEWS} views')
    seen = set()
    for row in job['views']:
        fields(row, ('frame_idx',), ('camera_id',), 'view')
        integer(row['frame_idx'], 0, 10_000_000, 'frame_idx')
        require(row['frame_idx'] not in seen, 'Duplicate view frame_idx')
        seen.add(row['frame_idx'])
    require(isinstance(job.get('auto_segment', False), bool), 'auto_segment is true or false')
    if 'focal_px' in job:
        number(job['focal_px'], 16, 100_000, 'focal_px')
    return job


def _resolve(root, relative, sha, label):
    require(isinstance(relative, str) and relative and isinstance(sha, str) and len(sha) == 64,
            f'{label}: needs a path and a sha256')
    for base in (root, root / 'intake'):
        path = (base / relative).resolve()
        require(path.is_relative_to(root), f'{label}: path escapes the project folder')
        if path.is_file():
            require(hashlib.sha256(path.read_bytes()).hexdigest() == sha, f'{label}: file changed since intake')
            return path
    raise ValueError(f'{label}: missing file {relative}')


def _usable_mask(root, rows, actors, keep_unknown, shape):
    """Combine every dynamic subject's 4-value mask for one frame, with a safety margin."""
    import cv2
    exclude = None
    for row in rows:
        if actors is not None and row.get('subject_id') not in actors:
            continue
        require(row.get('encoding') == MASK_ENCODING, f'Mask encoding must be {MASK_ENCODING}')
        path = _resolve(root, row.get('path'), row.get('sha256'), 'mask')
        mask = validate_mask4(path)
        require(mask.shape == shape, 'Mask and frame sizes differ; masks must be at source resolution')
        # 0 is the only value that asserts static background. 64 may be kept when asked.
        bad = mask != 0
        if keep_unknown:
            bad &= mask != 64
        exclude = bad if exclude is None else exclude | bad
    if exclude is None:
        return None
    margin = max(2, round(6 * max(1.0, max(shape) / 1600)))    # keeps descriptor windows off the actor
    grown = cv2.dilate(exclude.astype(np.uint8), np.ones((2 * margin + 1,) * 2, np.uint8))
    return grown == 0


def intake(job, observations, root, *, validator=None):
    """Step 1. Returns the views, with hash-checked frames and dynamic-actor exclusion."""
    import cv2
    validate_job(job)
    if validator is not None:
        validator(observations)
    require(isinstance(observations, dict) and observations.get('schema') == OBSERVATION_SCHEMA,
            f'Expected an {OBSERVATION_SCHEMA} bundle')
    root = Path(root).resolve()
    frames = {row['frame_idx']: row for row in observations.get('frames', [])}
    masks = {}
    for row in observations.get('masks', []):
        masks.setdefault(row.get('frame_idx'), []).append(row)
    actors = job.get('dynamic_actors')
    if actors is not None:
        require(isinstance(actors, list) and all(isinstance(a, str) for a in actors), 'dynamic_actors is a list')
        unknown = sorted(set(actors) - {m.get('subject_id') for m in observations.get('masks', [])})
        require(not unknown, 'No masks for dynamic actors: ' + ', '.join(unknown))

    views = []
    for row in job['views']:
        index = row['frame_idx']
        require(index in frames, f'Frame {index} is not in the ObservationSet')
        path = _resolve(root, frames[index].get('path'), frames[index].get('sha256'), f'frame {index}')
        image = cv2.imread(str(path), cv2.IMREAD_COLOR)
        require(image is not None, f'frame {index}: cannot decode image')
        usable = _usable_mask(root, masks.get(index, []), actors, bool(job.get('keep_unknown')), image.shape[:2])
        views.append(View(index, image, usable, frames[index]['sha256'], row.get('camera_id')))
    return views


# ---- step 3: camera solve -----------------------------------------------------
def _observed_cameras(views, observations):
    """Posed diagnostic cameras named by the job, converted to world->camera."""
    rows = {c.get('id'): c for c in observations.get('cameras', [])}
    cameras = {}
    for view in views:
        if view.camera_id is None:
            continue
        require(view.camera_id in rows, f'Unknown camera {view.camera_id}')
        row = rows[view.camera_id]
        k = row['intrinsics']
        height, width = view.image.shape[:2]
        require((int(k['width']), int(k['height'])) == (width, height),
                f'{view.camera_id}: intrinsics are for a different frame size')
        c2w = np.asarray(row['extrinsics_c2w'], float)
        require(c2w.shape == (4, 4) and np.isfinite(c2w).all(), f'{view.camera_id}: bad extrinsics')
        rotation = c2w[:3, :3].T
        require(np.allclose(rotation @ rotation.T, np.eye(3), atol=1e-4) and np.linalg.det(rotation) > 0,
                f'{view.camera_id}: extrinsics rotation is not rigid')
        K = np.array([[k['fx'], 0, k['cx']], [0, k['fy'], k['cy']], [0, 0, 1.0]], float)
        cameras[view.frame_idx] = Camera(K, rotation, -rotation @ c2w[:3, 3], (width, height),
                                         str(row.get('calibration_method')),
                                         np.asarray(k.get('dist_coeffs', [0] * 5), float))
    return cameras


def _read_tracks(observations, views):
    by_frame = {v.frame_idx: v for v in views}
    rows = observations.get('tracks', [])
    require(len(rows) <= MAX_TRACKS, 'Too many tracks')
    tracks, masked = [], 0
    for row in rows:
        if not isinstance(row, dict) or 'points' not in row:
            continue                              # other consumers store other track kinds
        seen = {}
        for point in row['points']:
            frame = point.get('frame_idx')
            if frame not in by_frame:
                continue
            xy = vector(point.get('xy'), 2, -100, 1_000_000, 'track xy')
            if by_frame[frame].allows(xy):
                seen[frame] = (float(xy[0]), float(xy[1]))
            else:
                masked += 1
        tracks.append(seen)
    return tracks, masked


def _dlt(cameras, seen):
    import cv2
    rows = []
    for frame, pixel in seen.items():
        camera = cameras[frame]
        x, y = cv2.undistortPoints(np.float64([[pixel]]), camera.K, camera.dist).reshape(2)
        P = np.c_[camera.R, camera.t]
        rows += [x * P[2] - P[0], y * P[2] - P[1]]
    h = np.linalg.svd(np.asarray(rows))[2][-1]
    return None if abs(h[3]) < 1e-12 else h[:3] / h[3]


def triangulate(cameras, seen, gate=TRIANGULATE_GATE_PX):
    """``(point, kept observations)`` or ``None``. One bad view out of three or more is dropped."""
    seen = {f: p for f, p in seen.items() if f in cameras}
    while len(seen) >= 2:
        point = _dlt(cameras, seen)
        if point is None:
            return None
        errors = {}
        for frame, pixel in seen.items():
            projected, depth = cameras[frame].project(point)
            errors[frame] = float(np.linalg.norm(projected[0] - pixel)) if depth[0] > 0 else math.inf
        worst = max(errors, key=errors.get)
        if errors[worst] <= gate:
            rays = [point - cameras[f].centre for f in seen]
            rays = [r / np.linalg.norm(r) for r in rays]
            spread = max(math.degrees(math.acos(float(np.clip(a @ b, -1, 1))))
                         for i, a in enumerate(rays) for b in rays[i + 1:])
            return (point, seen) if spread >= MIN_PARALLAX_DEG else None
        if len(seen) == 2:
            return None
        del seen[worst]
    return None


def solve_tracks(job, views, observations):
    cameras = _observed_cameras(views, observations)
    require(len(cameras) >= 2, 'The tracks solver needs posed cameras (camera_id) for at least two views')
    centres = np.array([c.centre for c in cameras.values()])
    require(np.ptp(centres, axis=0).max() > 1e-6,
            'All named cameras share one position (single-frame calibrations carry no pose)')
    tracks, masked = _read_tracks(observations, views)
    points, pixels, dropped = [], [], 0
    for seen in tracks:
        hit = triangulate(cameras, seen)
        if hit is None:
            dropped += 1
            continue
        points.append(hit[0])
        pixels.append(hit[1])
    return Solve('tracks', cameras, np.asarray(points, float).reshape(-1, 3), pixels,
                 rejected={'masked_observations': masked, 'untriangulated_tracks': dropped})


def solve_local_sfm(job, views):
    require(len(views) >= 3, 'Local structure from motion needs at least three views')
    images = [v.image for v in views]
    usable = None
    if any(v.usable is not None for v in views):
        usable = [np.ones(v.image.shape[:2], bool) if v.usable is None else v.usable for v in views]
    try:
        report = reconstruct_images(images, focal_px=job.get('focal_px'), span_m=1.0, usable=usable,
                                    source='place ' + job['place_id'])
    except ValueError as exc:
        if not str(exc).startswith(_SFM_UNSOLVABLE):
            raise
        return Solve('local_sfm', {}, np.zeros((0, 3)), [], notes=[f'No multi-view solution: {exc}'])
    local = report['local_coordinates']
    axis = np.asarray(local['axis_from_camera_space'], float)
    centre = np.asarray(local['origin_camera_space'], float)
    points = np.array([p['local_m'] for p in report['points']], float) / local['scale_per_baseline_unit']
    points = points @ axis + centre
    K = np.asarray(report['intrinsics']['matrix'], float)
    method = 'supplied_focal' if report['intrinsics']['origin'] == 'supplied_focal' else 'focal_search'
    size = tuple(report['image_size'])
    cameras = {views[int(j)].frame_idx: Camera(K, np.asarray(row['rotation_camera_space'], float),
                                                np.asarray(row['translation_camera_space'], float), size, method)
               for j, row in report['cameras'].items()}
    pixels = [{views[int(j)].frame_idx: tuple(xy) for j, xy in p['pixels'].items()} for p in report['points']]
    notes = [] if method == 'supplied_focal' else \
        ['Focal length was searched, not measured: no geometry from this solve is stamped observed.']
    return bundle_adjust(Solve('local_sfm', cameras, points, pixels, notes=notes))


def bundle_adjust(solved, *, max_evaluations=60):
    """Refine all poses and points together against the observed pixels.

    The local solver chains two-view geometry and resections, so small pose errors
    survive even when each point reprojects well; over a room they grow into
    decimetres of depth. The first camera stays fixed (the gauge), intrinsics are
    never touched, and the result is kept only if it actually fits better. Surveyed
    cameras (the tracks solver) are never moved.
    """
    from scipy.optimize import least_squares
    from scipy.sparse import coo_matrix
    from scipy.spatial.transform import Rotation

    frames = sorted(solved.cameras)
    if len(frames) < 2 or len(solved.points) < 8:
        return solved
    order = {frame: i for i, frame in enumerate(frames)}
    rows = [(order[f], j, uv) for j, seen in enumerate(solved.pixels) for f, uv in sorted(seen.items()) if f in order]
    view = np.array([r[0] for r in rows])
    point = np.array([r[1] for r in rows])
    observed = np.array([r[2] for r in rows], float)
    K = np.array([solved.cameras[f].K for f in frames])
    start = np.array([[*Rotation.from_matrix(solved.cameras[f].R).as_rotvec(), *solved.cameras[f].t] for f in frames])
    poses, count = len(frames) - 1, len(solved.points)

    def unpack(x):
        moved = np.vstack([start[:1], x[:6 * poses].reshape(poses, 6)])
        return moved, x[6 * poses:].reshape(count, 3)

    def residual(x):
        moved, points = unpack(x)
        rotations = Rotation.from_rotvec(moved[:, :3]).as_matrix()
        local = np.einsum('nij,nj->ni', rotations[view], points[point]) + moved[view, 3:]
        depth = np.maximum(local[:, 2], 1e-6)
        intrinsics = K[view]
        projected = np.c_[intrinsics[:, 0, 0] * local[:, 0] / depth + intrinsics[:, 0, 2],
                          intrinsics[:, 1, 1] * local[:, 1] / depth + intrinsics[:, 1, 2]]
        return (projected - observed).ravel()

    # Each observation depends on one pose (unless fixed) and one point.
    n = np.arange(len(rows))
    free = n[view > 0]
    columns = ((6 * (view[free] - 1))[:, None] + np.arange(6)).ravel()
    pose_rows = np.repeat(free, 6)
    point_columns = (6 * poses + 3 * point[:, None] + np.arange(3)).ravel()
    point_rows = np.repeat(n, 3)
    r = np.concatenate([pose_rows, point_rows])
    c = np.concatenate([columns, point_columns])
    sparsity = coo_matrix((np.ones(2 * len(r)), (np.concatenate([2 * r, 2 * r + 1]), np.tile(c, 2))),
                          shape=(2 * len(rows), 6 * poses + 3 * count))

    x0 = np.concatenate([start[1:].ravel(), solved.points.ravel()])
    before = residual(x0)
    result = least_squares(residual, x0, jac_sparsity=sparsity, method='trf', loss='soft_l1', f_scale=1.0,
                           x_scale='jac', max_nfev=max_evaluations)
    if np.median(np.abs(result.fun)) >= np.median(np.abs(before)):
        return solved
    moved, points = unpack(result.x)
    cameras = {f: replace(solved.cameras[f], R=Rotation.from_rotvec(moved[i, :3]).as_matrix(), t=moved[i, 3:].copy())
               for i, f in enumerate(frames)}
    refined = replace(solved, cameras=cameras, points=points.copy())
    keep = [i for i, errors in enumerate(refined.errors()) if errors and max(errors.values()) <= TRIANGULATE_GATE_PX]
    return replace(refined, points=refined.points[keep], pixels=[solved.pixels[i] for i in keep],
                   rejected={**solved.rejected, 'bundle_outliers': count - len(keep)})


def _try_pycolmap(job, views):
    """Run optional PyCOLMAP sparse SfM if installed; return (Solve|None, note|None)."""
    try:
        import pycolmap  # type: ignore
    except ImportError:
        return None, 'pycolmap is not installed on this host; used the local solvers instead.'
    import tempfile
    from pathlib import Path as _Path
    try:
        with tempfile.TemporaryDirectory(prefix='rrs_colmap_') as tmp:
            root = _Path(tmp)
            img_dir = root / 'images'
            img_dir.mkdir()
            db_path = root / 'database.db'
            import cv2
            name_to_idx = {}
            for view in views:
                fname = f'frame_{view.frame_idx:06d}.png'
                cv2.imwrite(str(img_dir / fname), view.image)
                name_to_idx[fname] = view.frame_idx
            pycolmap.extract_features(str(db_path), str(img_dir))
            pycolmap.match_exhaustive(str(db_path))
            maps = pycolmap.incremental_mapping(str(db_path), str(img_dir), str(root / 'sparse'))
            if not maps:
                return None, 'pycolmap produced no reconstruction; used the local solvers instead.'
            best = max(maps.values(), key=lambda r: r.num_reg_images())
            cameras = {}
            for img in best.images.values():
                fidx = name_to_idx.get(img.name)
                if fidx is None:
                    continue
                cam = best.cameras[img.camera_id]
                fx = float(cam.focal_length_x if hasattr(cam, 'focal_length_x') else cam.params[0])
                fy = float(cam.focal_length_y if hasattr(cam, 'focal_length_y') else cam.params[0])
                cx = float(cam.principal_point_x)
                cy = float(cam.principal_point_y)
                K = np.array([[fx, 0.0, cx], [0.0, fy, cy], [0.0, 0.0, 1.0]], float)
                pose = img.cam_from_world()
                R = np.asarray(pose.rotation.matrix(), float)
                t = np.asarray(pose.translation, float)
                cameras[fidx] = Camera(K, R, t, (int(cam.width), int(cam.height)), method='colmap', calibrated=True)
            pts, pixels = [], []
            for pt in best.points3D.values():
                seen = {}
                for el in pt.track.elements:
                    im = best.images[el.image_id]
                    fidx = name_to_idx.get(im.name)
                    if fidx is not None:
                        xy = im.points2D[el.point2D_idx].xy
                        seen[fidx] = (float(xy[0]), float(xy[1]))
                if len(seen) >= 2:
                    pts.append(np.asarray(pt.xyz, float))
                    pixels.append(seen)
            if len(cameras) < 2 or not pts:
                return None, 'pycolmap reconstruction had insufficient cameras/points; used local solvers instead.'
            return bundle_adjust(Solve('colmap', cameras, np.asarray(pts, float), pixels,
                                       notes=['Solved with pycolmap incremental mapping.'])), None
    except Exception as exc:
        return None, f'pycolmap execution failed ({exc}); used the local solvers instead.'


def solve(job, views, observations):
    """Step 3. ``colmap`` invokes optional pycolmap and falls back to the local solvers with a note."""
    wanted, notes = job.get('solver', 'auto'), []
    if wanted == 'colmap':
        colmap_result, note = _try_pycolmap(job, views)
        if colmap_result is not None:
            return colmap_result
        if note:
            notes.append(note)
        wanted = 'auto'
    if wanted == 'auto':
        cameras = _observed_cameras(views, observations)
        posed = len(cameras) >= 2 and np.ptp([c.centre for c in cameras.values()], axis=0).max() > 1e-6
        wanted = 'tracks' if posed and observations.get('tracks') else 'local_sfm'
    result = solve_tracks(job, views, observations) if wanted == 'tracks' else solve_local_sfm(job, views)
    result.notes[:0] = notes
    return result


# ---- step 2: gravity, horizon and metric scale --------------------------------
def _camera_up(cameras):
    up = np.sum([c.R.T @ (0.0, -1.0, 0.0) for c in cameras.values()], axis=0)
    return up / np.linalg.norm(up)


def _vertical_from_lines(views, cameras, *, seed=0):
    """A vertical direction agreed on by line segments from every view, or ``None``.

    Each image segment and its camera centre span a plane; a world-vertical
    edge lies in that plane, so the vertical direction is normal to all of them.
    """
    import cv2
    prior = _camera_up(cameras)
    normals, weights = [], []
    detector = cv2.createLineSegmentDetector(cv2.LSD_REFINE_STD)
    for view in views:
        camera = cameras.get(view.frame_idx)
        if camera is None:
            continue
        gray = cv2.cvtColor(view.image, cv2.COLOR_BGR2GRAY)
        found = detector.detect(gray)[0]
        if found is None:
            continue
        minimum = 0.05 * max(gray.shape)
        for x0, y0, x1, y1 in found.reshape(-1, 4):
            length = math.hypot(x1 - x0, y1 - y0)
            if length < minimum or not (view.allows((x0, y0)) and view.allows((x1, y1))):
                continue
            a, b = camera.rays([(x0, y0), (x1, y1)])
            n = np.cross(a, b)
            size = np.linalg.norm(n)
            if size < 1e-9:
                continue
            n /= size
            if abs(float(n @ prior)) < math.sin(math.radians(25)):    # roughly upright in the world
                normals.append(n)
                weights.append(length)
    if len(normals) < 6:
        return None
    normals, weights = np.asarray(normals), np.asarray(weights)
    rng = np.random.default_rng(seed)
    best, score = None, 0.0
    tolerance = math.sin(math.radians(1.5))
    for _ in range(300):
        i, j = rng.choice(len(normals), 2, replace=False)
        d = np.cross(normals[i], normals[j])
        size = np.linalg.norm(d)
        if size < 0.02:
            continue
        d /= size
        d *= 1.0 if d @ prior >= 0 else -1.0
        if d @ prior < math.cos(math.radians(35)):
            continue
        inliers = np.abs(normals @ d) <= tolerance
        total = float(weights[inliers].sum())
        if inliers.sum() >= 6 and total > score:
            best, score = inliers, total
    if best is None:
        return None
    d = np.linalg.svd(normals[best] * weights[best, None])[2][-1]
    return d if d @ prior >= 0 else -d


def gravity(job, views, solved):
    """``(up vector in the solve frame, epistemic tag, method)``."""
    cameras = solved.cameras
    row = job.get('gravity', {'kind': 'auto'})
    require(isinstance(row, dict) and row.get('kind') in ('auto', 'imu', 'vertical_vanishing_point'),
            'gravity.kind is auto, imu or vertical_vanishing_point')
    if row['kind'] == 'auto':
        fields(row, ('kind',), label='gravity')
        up = _vertical_from_lines(views, cameras)
        if up is not None:
            return up, 'inferred', 'vertical_lines'
        solved.notes.append('No agreeing vertical edges; assumed the cameras were held level.')
        return _camera_up(cameras), 'inferred', 'camera_up_assumed'
    key = 'up_camera' if row['kind'] == 'imu' else 'vp_px'
    fields(row, ('kind', 'frame_idx', key), label='gravity')
    require(row['frame_idx'] in cameras, 'gravity.frame_idx has no solved camera')
    camera = cameras[row['frame_idx']]
    if row['kind'] == 'imu':
        direction = np.asarray(vector(row[key], 3, -100, 100, key), float)
    else:
        u, v = vector(row[key], 2, -1e9, 1e9, key)
        direction = np.linalg.solve(camera.K, (u, v, 1.0))
        direction *= 1.0 if direction[1] < 0 else -1.0       # image "up" is negative y
    require(np.linalg.norm(direction) > 1e-9, 'gravity direction is zero')
    up = camera.R.T @ (direction / np.linalg.norm(direction))
    return up, 'stated', row['kind']


def _level_rotation(up, forward):
    """Rotation taking ``up`` to +Z and the horizontal part of ``forward`` to +Y."""
    z = up / np.linalg.norm(up)
    y = forward - z * (forward @ z)
    if np.linalg.norm(y) < 1e-6:                              # looking straight along gravity
        y = np.cross(z, (1.0, 0.0, 0.0))
    y /= np.linalg.norm(y)
    return np.stack([np.cross(y, z), y, z])


def ground_level(z, tolerance):
    """Height of the lowest well-supported horizontal layer of ``z`` values, else ``None``."""
    z = np.sort(np.asarray(z, float))
    need = max(8, int(0.05 * len(z)))
    right = np.searchsorted(z, z + 2 * tolerance, side='right')
    for i, j in enumerate(right):
        if j - i >= need:
            k = i + int(np.argmax(right[i:j] - np.arange(i, j)))    # the densest window nearby
            return float(np.median(z[k:right[k]]))
    return None


def metric_scale(job, solved, rotation):
    """``(metres per solve unit, epistemic tag)``."""
    row = job['scale']
    require(isinstance(row, dict) and 'kind' in row, 'scale needs a kind')
    kind, cameras = row['kind'], solved.cameras
    if kind == 'metric_cameras':
        fields(row, ('kind',), label='scale')
        require(solved.solver == 'tracks', 'metric_cameras applies to supplied, surveyed camera poses')
        return 1.0, 'stated'
    if kind == 'known_baseline':
        fields(row, ('kind', 'frames', 'baseline_m'), label='scale')
        require(isinstance(row['frames'], list) and len(row['frames']) == 2
                and all(f in cameras for f in row['frames']), 'known_baseline needs two solved frames')
        distance = float(np.linalg.norm(cameras[row['frames'][0]].centre - cameras[row['frames'][1]].centre))
        require(distance > 1e-9, 'The baseline frames share one position')
        return number(row['baseline_m'], 0.01, 1000, 'baseline_m') / distance, 'stated'
    if kind == 'known_distance':
        fields(row, ('kind', 'a', 'b', 'distance_m'), label='scale')
        ends = []
        for name in ('a', 'b'):
            require(isinstance(row[name], dict) and len(row[name]) >= 2, f'scale.{name}: mark it in two views')
            seen = {int(f): tuple(vector(p, 2, -100, 1_000_000, name)) for f, p in row[name].items()}
            hit = triangulate(cameras, seen)
            require(hit is not None, f'scale.{name}: the marked pixels do not triangulate')
            ends.append(hit[0])
        distance = float(np.linalg.norm(ends[0] - ends[1]))
        require(distance > 1e-9, 'The measured points coincide')
        return number(row['distance_m'], 0.01, 1000, 'distance_m') / distance, 'stated'
    levelled = solved.points @ rotation.T
    extent = float(np.ptp(np.quantile(levelled, [0.01, 0.99], axis=0), axis=0).max())
    require(extent > 1e-9, 'Degenerate point cloud')
    if kind == 'camera_height':
        fields(row, ('kind', 'frame_idx', 'height_m'), label='scale')
        require(row['frame_idx'] in cameras, 'camera_height frame has no solved camera')
        ground = ground_level(levelled[:, 2], 0.01 * extent)
        require(ground is not None, 'No ground layer found; use a baseline or a measured distance')
        height = float((rotation @ cameras[row['frame_idx']].centre)[2]) - ground
        require(height > 0.02 * extent, 'The camera is not above the detected ground')
        return number(row['height_m'], 0.05, 100, 'height_m') / height, 'stated'
    require(kind == 'estimated_span', 'Unknown scale kind')
    fields(row, ('kind', 'span_m'), label='scale')
    return number(row['span_m'], 0.15, 500, 'span_m') / extent, 'inferred'


def align(job, views, solved):
    """Step 2. Moves a solve into the metric Z-up world with the ground at ``z = 0``."""
    require(solved.cameras and len(solved.points), 'Nothing to align')
    up, gravity_tag, method = gravity(job, views, solved)
    first = min(solved.cameras)
    rotation = _level_rotation(up, solved.cameras[first].R[2])
    scale, scale_tag = metric_scale(job, solved, rotation)
    points = solved.points @ rotation.T * scale
    centres = np.array([rotation @ c.centre * scale for c in solved.cameras.values()])
    span = float(np.ptp(np.quantile(points, [0.01, 0.99], axis=0), axis=0).max())
    ground = ground_level(points[:, 2], max(0.03, 0.006 * span))
    ground_found = ground is not None and ground < centres[:, 2].min()
    if not ground_found:
        ground = float(np.quantile(points[:, 2], 0.02))
        solved.notes.append('No ground layer observed; z = 0 is an estimate from the lowest points.')
    offset = -np.array([*np.median(points[:, :2], axis=0), ground])
    cameras = {}
    for frame, camera in solved.cameras.items():
        R = camera.R @ rotation.T
        cameras[frame] = replace(camera, R=R, t=scale * camera.t - R @ offset)
    aligned = replace(solved, cameras=cameras, points=points + offset)
    frame = {'up_method': method, 'up_tag': gravity_tag, 'scale_tag': scale_tag, 'ground_observed': bool(ground_found),
             'metres_per_solve_unit': round(float(scale), 9), 'units': 'metres', 'up': 'Z'}
    return aligned, frame


# ---- step 4: is there enough to claim anything? --------------------------------
def coverage(solved):
    """Inlier count and floor-plan density used by the ``points_only`` gate."""
    errors = solved.errors()
    inliers = np.array([len(e) >= 2 and max(e.values()) <= REPROJ_GATE_PX for e in errors], bool)
    count = int(inliers.sum())
    if count:
        spread = np.ptp(np.quantile(solved.points[inliers, :2], [0.01, 0.99], axis=0), axis=0)
        area = max(1.0, float(spread[0] * spread[1]))
    else:
        area = 1.0
    density = count / area
    used = [v for i, e in enumerate(errors) if inliers[i] for v in e.values()]
    return {'inliers': count, 'points': len(solved.points), 'area_m2': round(area, 3),
            'density_per_m2': round(density, 3),
            'rms_reproj_px': round(float(np.sqrt(np.mean(np.square(used)))), 4) if used else None,
            'sufficient': count >= MIN_INLIERS and density >= MIN_DENSITY_PER_M2}
