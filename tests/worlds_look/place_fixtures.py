"""A surveyed room corner with exact ground truth, for Path B tests.

World truth is metric and Z-up: floor at z=0, back wall at y=4, left wall at x=-3.
The ObservationSet stores cameras in an arbitrary "solve frame" (first camera,
OpenCV axes, half scale) so alignment and scale recovery are really exercised.
"""
import hashlib
from pathlib import Path

import cv2
import numpy as np

SIZE = (960, 720)
F = 800.0
K = np.array([[F, 0, 479.5], [0, F, 359.5], [0, 0, 1.0]])
CENTRES = ((-0.6, -1.0, 1.6), (0.2, -1.1, 1.6), (1.0, -0.9, 1.6))
SOLVE_UNIT = 0.5


def look_at(centre, target):
    forward = np.subtract(target, centre).astype(float)
    forward /= np.linalg.norm(forward)
    right = np.cross(forward, (0.0, 0.0, 1.0))
    right /= np.linalg.norm(right)
    R = np.stack([right, np.cross(forward, right), forward])
    return R, -R @ np.asarray(centre, float)


POSES = [look_at(c, (-0.5, 3.0, 0.9)) for c in CENTRES]


def surface_points():
    floor = [(x, y, 0.0) for x in np.linspace(-2.9, 2.0, 9) for y in np.linspace(1.2, 3.9, 6)]
    back = [(x, 4.0, z) for x in np.linspace(-3.0, 2.0, 10) for z in np.linspace(0.15, 2.4, 6)]
    left = [(-3.0, y, z) for y in np.linspace(1.6, 4.0, 6) for z in np.linspace(0.15, 2.4, 5)]
    return np.array(floor + back + left)


def project(pose, points):
    R, t = pose
    camera = np.asarray(points, float) @ R.T + t
    pixels = camera @ K.T
    return pixels[:, :2] / pixels[:, 2:3], camera[:, 2]


def pixel(view, point):
    return [round(float(v), 4) for v in project(POSES[view], [point])[0][0]]


def inside(xy):
    return 2 < xy[0] < SIZE[0] - 3 and 2 < xy[1] < SIZE[1] - 3


def _sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def observation_set(root, *, points=None, masks=None, method='solve_pnp_ransac', noise_px=0.2, seed=5):
    """Write frames (and optional masks) under ``root`` and return the bundle."""
    root = Path(root)
    (root / 'intake/frames').mkdir(parents=True, exist_ok=True)
    points = surface_points() if points is None else np.asarray(points, float)
    rng = np.random.default_rng(seed)
    projected = [project(p, points)[0] for p in POSES]
    frames, cameras = [], []
    R0, t0 = POSES[0]
    for i, (R, t) in enumerate(POSES):
        image = np.full((SIZE[1], SIZE[0], 3), 120, np.uint8)
        for j, xy in enumerate(projected[i]):
            if inside(xy):
                cv2.circle(image, (int(round(xy[0])), int(round(xy[1]))), 3,
                           (40 + j % 180, 90, 200 - j % 150), -1)
        path = root / f'intake/frames/{i:06d}.png'
        cv2.imwrite(str(path), image)
        frames.append({'frame_idx': i, 'path': f'intake/frames/{i:06d}.png', 'sha256': _sha(path),
                       'reason': 'keyframe'})
        rotation = R @ R0.T
        translation = SOLVE_UNIT * (t - rotation @ t0)
        c2w = np.eye(4)
        c2w[:3, :3], c2w[:3, 3] = rotation.T, -rotation.T @ translation
        cameras.append({'id': f'CAM_DIAG_{i:02d}', 'kind': 'diagnostic', 'locked': True,
                        'calibration_method': method, 'epistemic_tag': 'inferred',
                        'intrinsics': {'fx': F, 'fy': F, 'cx': 479.5, 'cy': 359.5, 'width': SIZE[0],
                                       'height': SIZE[1], 'dist_coeffs': [0, 0, 0, 0, 0]},
                        'extrinsics_c2w': c2w.tolist()})
    tracks = []
    for j in range(len(points)):
        seen = [{'frame_idx': i, 'xy': [round(float(v), 4) for v in projected[i][j] + rng.normal(0, noise_px, 2)]}
                for i in range(len(POSES)) if inside(projected[i][j])]
        if len(seen) >= 2:
            tracks.append({'id': f't{j:04d}', 'points': seen})
    mask_rows = []
    for frame, subject, mask in masks or ():
        (root / 'intake/masks').mkdir(parents=True, exist_ok=True)
        name = f'intake/masks/{frame:06d}_{subject}.png'
        cv2.imwrite(str(root / name), mask)
        mask_rows.append({'frame_idx': frame, 'subject_id': subject, 'path': name, 'sha256': _sha(root / name),
                          'encoding': 'mask_0_64_128_255', 'epistemic_tag': 'inferred'})
    return {'schema': 'observation-set/v1', 'frames': frames, 'cameras': cameras, 'tracks': tracks,
            'masks': mask_rows}


def job(**extra):
    base = {'schema': 'place-reconstruction/v1', 'place_id': 'corner',
            'views': [{'frame_idx': i, 'camera_id': f'CAM_DIAG_{i:02d}'} for i in range(3)],
            'gravity': {'kind': 'imu', 'frame_idx': 0,
                        'up_camera': [round(float(v), 8) for v in POSES[0][0] @ (0, 0, 1.0)]},
            'scale': {'kind': 'known_baseline', 'frames': [0, 2],
                      'baseline_m': float(np.linalg.norm(np.subtract(CENTRES[2], CENTRES[0])))}}
    base.update(extra)
    return base
