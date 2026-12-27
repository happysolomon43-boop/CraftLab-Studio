"""Textured photographs of the surveyed corner, for exercising local structure from motion."""
import numpy as np

from tests.worlds_look import place_fixtures as F

SIZE = (640, 480)
FOCAL = 540.0
K = np.array([[FOCAL, 0, (SIZE[0] - 1) / 2], [0, FOCAL, (SIZE[1] - 1) / 2], [0, 0, 1.0]])
CENTRES = ((-0.9, -0.6, 1.55), (-0.2, -0.75, 1.62), (0.45, -0.65, 1.5), (1.0, -0.4, 1.58))
POSES = [F.look_at(c, (-0.9, 3.2, 0.8)) for c in CENTRES]
# (axis held constant, its value, the two free axes, their extents)
PLANES = ((2, 0.0, (0, 1), ((-3.0, 3.0), (-2.0, 4.0))),      # floor
          (1, 4.0, (0, 2), ((-3.0, 3.0), (0.0, 2.6))),       # back wall
          (0, -3.0, (1, 2), ((-2.0, 4.0), (0.0, 2.6))))      # left wall
CELL_M = 0.07


def _textures():
    rng = np.random.default_rng(17)
    return [rng.integers(20, 236, (128, 128), np.uint8) for _ in PLANES]


def render(pose):
    """Ray-cast one view. Every surface carries its own non-repeating block pattern."""
    R, t = pose
    centre = -R.T @ t
    gx, gy = np.meshgrid(np.arange(SIZE[0]), np.arange(SIZE[1]))
    rays = np.stack([(gx - K[0, 2]) / FOCAL, (gy - K[1, 2]) / FOCAL, np.ones(gx.shape)], -1) @ R
    image = np.full(gx.shape, 60, np.uint8)
    nearest = np.full(gx.shape, np.inf)
    for (axis, value, free, extent), texture in zip(PLANES, _textures()):
        with np.errstate(divide='ignore', invalid='ignore'):
            step = (value - centre[axis]) / rays[..., axis]
        hit = centre + rays * step[..., None]
        inside = (step > 0) & (step < nearest)
        for k, (low, high) in zip(free, extent):
            inside &= (hit[..., k] >= low) & (hit[..., k] <= high)
        cells = [((hit[..., k][inside] - low) / CELL_M).astype(int) % 128 for k, (low, _) in zip(free, extent)]
        image[inside] = texture[cells[1], cells[0]]
        nearest[inside] = step[inside]
    return np.dstack([image] * 3)


def observation_set(root):
    """Frames only: no cameras, no tracks. The pipeline must solve them itself."""
    import cv2
    import hashlib

    (root / 'intake/frames').mkdir(parents=True, exist_ok=True)
    frames = []
    for i, pose in enumerate(POSES):
        path = root / f'intake/frames/{i:06d}.png'
        cv2.imwrite(str(path), cv2.GaussianBlur(render(pose), (3, 3), 0.6))
        frames.append({'frame_idx': i, 'path': f'intake/frames/{i:06d}.png',
                       'sha256': hashlib.sha256(path.read_bytes()).hexdigest(), 'reason': 'keyframe'})
    return {'schema': 'observation-set/v1', 'frames': frames, 'cameras': [], 'tracks': [], 'masks': []}


def job(**extra):
    base = {'schema': 'place-reconstruction/v1', 'place_id': 'textured_corner', 'focal_px': FOCAL,
            'views': [{'frame_idx': i} for i in range(len(POSES))],
            'gravity': {'kind': 'imu', 'frame_idx': 0,
                        'up_camera': [round(float(v), 8) for v in POSES[0][0] @ (0, 0, 1.0)]},
            'scale': {'kind': 'known_baseline', 'frames': [0, 3],
                      'baseline_m': float(np.linalg.norm(np.subtract(CENTRES[3], CENTRES[0])))}}
    base.update(extra)
    return base
