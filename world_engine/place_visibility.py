"""Line of sight and a small z-buffer for Path B.

Plain numpy, so the honesty checks run anywhere and repeat exactly: whether a
vertex may be called ``observed`` must not depend on a GPU or on Blender being
installed. Cameras follow :class:`world_engine.place_solve.Camera` (OpenCV axes).
Images are treated as undistorted here; callers handle lens distortion.
"""
from __future__ import annotations

import math

import numpy as np

from fabrication_engine.contracts import require

from . import assembly_plan

NEAR_M = 0.05
MAX_RENDER_PX = 1280
SURFACE_TOLERANCE_M = 0.005     # a hit this close to either end of a sight line is the end itself
_PAIRS = 2_000_000              # points x triangles evaluated per block
_BOX = ((0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4),
        (1, 2, 6), (1, 6, 5), (2, 3, 7), (2, 7, 6), (3, 0, 4), (3, 4, 7))


def box_corners(base, width, depth, height):
    """Eight corners of an axis-aligned box standing on ``base``."""
    x, y, z = (float(v) for v in base)
    w, d = width / 2, depth / 2
    return np.array([(x - w, y - d, z), (x + w, y - d, z), (x + w, y + d, z), (x - w, y + d, z),
                     (x - w, y - d, z + height), (x + w, y - d, z + height),
                     (x + w, y + d, z + height), (x - w, y + d, z + height)])


def prop_boxes(props):
    """Occupancy boxes for marked props. Depth is unseen, so it is taken as the width."""
    return [(p['id'], box_corners(p['pos_m'], max(0.02, p['width_m']), max(0.02, p['width_m']),
                                  max(0.02, p['height_m']))) for p in props]


class Soup:
    """Every triangle that can block a sight line, each owned by a named object."""

    def __init__(self):
        self.names, self._triangles, self._owner = [], [], []

    def add(self, name, vertices, triangles):
        vertices = np.asarray(vertices, float)
        faces = np.asarray(triangles, int).reshape(-1, 3)
        if not len(faces):
            return
        self._triangles.append(vertices[faces])
        self._owner.append(np.full(len(faces), len(self.names), np.int32))
        self.names.append(name)

    @property
    def triangles(self):
        return np.concatenate(self._triangles) if self._triangles else np.zeros((0, 3, 3))

    @property
    def owner(self):
        return np.concatenate(self._owner) if self._owner else np.zeros(0, np.int32)


def scene_soup(shell, kits=None, kit_meshes=None, props=()):
    """Shell objects, placed kit pieces and prop boxes as one :class:`Soup`."""
    soup = Soup()
    for obj in shell.get('objects', ()):
        soup.add(obj['id'], obj['vertices'], obj['triangles'])
    for bay in shell.get('kit_bays', ()):
        kit_id = bay['kit_asset_id']
        require(kits and kit_id in kits and kit_meshes and kit_id in kit_meshes,
                f"Kit bay {bay['id']}: missing record or mesh for {kit_id}")
        mesh = kit_meshes[kit_id]
        local = np.asarray(mesh['vertices'], float)
        for index, transform in enumerate(assembly_plan._kit_instances(bay, kits[kit_id])):
            soup.add(f"{bay['id']}.{index:03d}", local @ transform[:3, :3].T + transform[:3, 3], mesh['triangles'])
    for name, corners in prop_boxes(props):
        soup.add('prop:' + name, corners, _BOX)
    return soup


def unobstructed(origin, points, triangles, tolerance_m=SURFACE_TOLERANCE_M):
    """True where the segment ``origin`` to each point crosses no triangle on the way."""
    origin = np.asarray(origin, float)
    points = np.asarray(points, float).reshape(-1, 3)
    triangles = np.asarray(triangles, float).reshape(-1, 3, 3)
    clear = np.ones(len(points), bool)
    if not len(points) or not len(triangles):
        return clear
    v0 = triangles[:, 0]
    e1, e2 = triangles[:, 1] - v0, triangles[:, 2] - v0
    from_origin = origin - v0
    # Moller-Trumbore written as scalar triple products, so each term is one matrix product.
    q = np.cross(from_origin, e1)
    det_axis, u_axis = np.cross(e2, e1), np.cross(e2, from_origin)
    t_numerator = np.einsum('ij,ij->i', e2, q)
    block = max(1, _PAIRS // len(triangles))
    for start in range(0, len(points), block):
        rays = points[start:start + block] - origin
        length = np.maximum(np.linalg.norm(rays, axis=1), 1e-12)
        det = rays @ det_axis.T
        usable = np.abs(det) > 1e-12
        inverse = np.divide(1.0, det, out=np.zeros_like(det), where=usable)
        u = (rays @ u_axis.T) * inverse
        v = (rays @ q.T) * inverse
        t = t_numerator[None, :] * inverse
        margin = (tolerance_m / length)[:, None]
        hit = usable & (u >= -1e-9) & (v >= -1e-9) & (u + v <= 1 + 1e-9) & (t > margin) & (t < 1 - margin)
        clear[start:start + block] = ~hit.any(axis=1)
    return clear


def views_seeing(solved, views, points, soup, facing=None):
    """How many calibrated views really see each point.

    A view counts when the point is in frame, not behind the camera, not under a
    dynamic-actor mask, on the front side of its surface, and nothing stands in
    between.
    """
    points = np.asarray(points, float).reshape(-1, 3)
    count = np.zeros(len(points), int)
    if not len(points):
        return count
    by_frame = {v.frame_idx: v for v in views}
    triangles = soup.triangles
    for frame, camera in solved.cameras.items():
        if not camera.calibrated:
            continue
        pixels, depth = camera.project(points)
        width, height = camera.size
        ok = (depth > NEAR_M) & (pixels[:, 0] >= 0) & (pixels[:, 0] <= width - 1) \
            & (pixels[:, 1] >= 0) & (pixels[:, 1] <= height - 1)
        if facing is not None:
            ok &= (camera.centre - points) @ np.asarray(facing, float) > 1e-3
        view = by_frame.get(frame)
        if view is not None and view.usable is not None and ok.any():
            index = np.nonzero(ok)[0]
            xy = np.rint(pixels[index]).astype(int)
            ok[index] = view.usable[xy[:, 1], xy[:, 0]]
        if ok.any():
            index = np.nonzero(ok)[0]
            ok[index] = unobstructed(camera.centre, points[index], triangles)
        count += ok
    return count


def point_triangle_distance(points, triangles):
    """Distance from each point to the nearest triangle."""
    points = np.asarray(points, float).reshape(-1, 3)
    triangles = np.asarray(triangles, float).reshape(-1, 3, 3)
    best = np.full(len(points), math.inf)
    if not len(points) or not len(triangles):
        return best
    a, b, c = triangles[:, 0], triangles[:, 1], triangles[:, 2]
    normal = np.cross(b - a, c - a)
    area = np.linalg.norm(normal, axis=1)
    solid = area > 1e-12
    normal[solid] /= area[solid, None]
    block = max(1, 200_000 // len(triangles))
    for start in range(0, len(points), block):
        p = points[start:start + block][:, None, :]
        height = np.einsum('pti,ti->pt', p - a, normal)
        foot = p - height[:, :, None] * normal
        inside = np.broadcast_to(solid, height.shape).copy()
        edges = np.full(height.shape, math.inf)
        for start_corner, end_corner in ((a, b), (b, c), (c, a)):
            edge = end_corner - start_corner
            inside &= np.einsum('pti,ti->pt', np.cross(edge, foot - start_corner), normal) >= 0
            squared = np.maximum(np.einsum('ti,ti->t', edge, edge), 1e-18)
            along = np.clip(np.einsum('pti,ti->pt', p - start_corner, edge) / squared, 0, 1)
            gap = p - (start_corner + along[:, :, None] * edge)
            edges = np.minimum(edges, np.linalg.norm(gap, axis=2))
        best[start:start + block] = np.where(inside, np.abs(height), edges).min(axis=1)
    return best


def _clip_near(corners):
    """Sutherland-Hodgman against the near plane, in camera space."""
    out = []
    for i, current in enumerate(corners):
        previous = corners[i - 1]
        inside, was_inside = current[2] >= NEAR_M, previous[2] >= NEAR_M
        if inside != was_inside:
            t = (NEAR_M - previous[2]) / (current[2] - previous[2])
            out.append(previous + t * (current - previous))
        if inside:
            out.append(current)
    return out


def rasterize(K, R, t, size, soup):
    """``(depth, ids)`` images. ``depth`` is camera z (inf for sky), ``ids`` the owner (-1 for sky)."""
    width, height = size
    depth = np.full((height, width), math.inf)
    ids = np.full((height, width), -1, np.int32)
    camera = soup.triangles @ np.asarray(R, float).T + np.asarray(t, float)
    fx, fy, cx, cy = K[0][0], K[1][1], K[0][2], K[1][2]
    for triangle, owner in zip(camera, soup.owner):
        if triangle[:, 2].max() < NEAR_M:
            continue
        polygon = _clip_near(list(triangle)) if triangle[:, 2].min() < NEAR_M else list(triangle)
        for k in range(1, len(polygon) - 1):
            corners = np.array([polygon[0], polygon[k], polygon[k + 1]])
            x = fx * corners[:, 0] / corners[:, 2] + cx
            y = fy * corners[:, 1] / corners[:, 2] + cy
            x0, x1 = max(0, math.ceil(x.min())), min(width - 1, math.floor(x.max()))
            y0, y1 = max(0, math.ceil(y.min())), min(height - 1, math.floor(y.max()))
            if x0 > x1 or y0 > y1:
                continue
            area = (x[1] - x[0]) * (y[2] - y[0]) - (x[2] - x[0]) * (y[1] - y[0])
            if abs(area) < 1e-9:
                continue
            gx, gy = np.meshgrid(np.arange(x0, x1 + 1), np.arange(y0, y1 + 1))
            w1 = ((gx - x[0]) * (y[2] - y[0]) - (x[2] - x[0]) * (gy - y[0])) / area
            w2 = ((x[1] - x[0]) * (gy - y[0]) - (gx - x[0]) * (y[1] - y[0])) / area
            w0 = 1.0 - w1 - w2
            inside = (w0 >= -1e-7) & (w1 >= -1e-7) & (w2 >= -1e-7)
            if not inside.any():
                continue
            inverse = w0 / corners[0, 2] + w1 / corners[1, 2] + w2 / corners[2, 2]    # perspective correct
            z = np.divide(1.0, inverse, out=np.full_like(inverse, math.inf), where=inverse > 0)
            window = depth[y0:y1 + 1, x0:x1 + 1]
            closer = inside & (z < window)
            window[closer] = z[closer]
            ids[y0:y1 + 1, x0:x1 + 1][closer] = owner
    return depth, ids


# ---- the undistorted pinhole frame every Path B image is drawn in ---------------
def render_frame(camera, max_px=MAX_RENDER_PX):
    """``(K, (width, height))`` for an undistorted image of this camera, at most ``max_px`` wide or tall."""
    width, height = camera.size
    factor = min(1.0, max_px / max(width, height))
    size = (max(1, round(width * factor)), max(1, round(height * factor)))
    K = np.array(camera.K, float)
    K[0] *= size[0] / width
    K[1] *= size[1] / height
    return K, size


def project_pinhole(K, camera, points):
    """``(pixels, depth)`` in a render frame. Points behind the near plane get ``nan`` pixels."""
    local = np.asarray(points, float).reshape(-1, 3) @ camera.R.T + camera.t
    depth = local[:, 2]
    safe = np.where(depth > NEAR_M, depth, np.nan)
    return np.c_[K[0, 0] * local[:, 0] / safe + K[0, 2], K[1, 1] * local[:, 1] / safe + K[1, 2]], depth


def undistorted_photo(view, camera, K, size):
    """The photograph, lens distortion removed, resampled into the render frame ``(K, size)``."""
    import cv2
    image = view.image
    if np.any(camera.dist):
        image = cv2.undistort(image, camera.K, camera.dist)
    return image if image.shape[1::-1] == size else cv2.resize(image, size, interpolation=cv2.INTER_AREA)


def undistorted_usable(view, camera, K, size):
    """The static-pixel mask in the same frame as :func:`undistorted_photo`."""
    import cv2
    if view.usable is None:
        return np.ones((size[1], size[0]), bool)
    mask = view.usable.astype(np.uint8)
    if np.any(camera.dist):
        mask = cv2.undistort(mask, camera.K, camera.dist)
    if mask.shape[::-1] != size:
        mask = cv2.resize(mask, size, interpolation=cv2.INTER_NEAREST)
    return mask.astype(bool)
