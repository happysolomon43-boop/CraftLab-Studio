"""Path B step 7: the ``delight()`` handoff.

Each measured surface is rectified into a flat texture, once per photograph that
really sees it, so ``look_engine.materials.delight`` (P08) can separate paint
from light by comparing views. Nothing here removes lighting: every crop is
tagged ``captured_lit``. Texels no view saw stay transparent; they are never
filled, mirrored or inpainted.
"""
from __future__ import annotations

import hashlib
import math
from pathlib import Path

import numpy as np

from fabrication_engine.contracts import fields, identifier, integer, number, require, vector

from . import place_scene as S
from . import place_visibility as V

SCHEMA = 'delight-handoff/v1'
MIN_PX_PER_M = 16.0
MAX_PX_PER_M = 1024.0
MAX_TEXTURE_PX = 2048
MIN_INCIDENCE_COS = 0.2         # past about 78 degrees a photograph only smears a surface
MIN_COVERAGE = 0.01
LIGHT_KINDS = ('sun', 'window', 'lamp')
_BAND = 256                     # texture rows composed at a time, to bound memory
_UP = np.array([0.0, 0.0, 1.0])


# ---- the flat frame of a surface -----------------------------------------------
def surface_frame(obj, row):
    """``(origin, u, v, width_m, height_m, normal)``: image right is ``u``, image up is ``v``.

    Each frame is as a person facing the surface sees it, so no texture is mirrored.
    """
    vertices = np.asarray(obj['vertices'], float)
    normal = S.plane_facing(row)
    normal = normal / np.linalg.norm(normal)
    if row['kind'] == 'wall':
        u = np.cross(-normal, _UP)
        u /= np.linalg.norm(u)
        v = _UP
    else:
        u = np.array([1.0, 0.0, 0.0])
        v = np.array([0.0, 1.0 if row['kind'] == 'floor' else -1.0, 0.0])   # a ceiling is read looking up
    offset = float(row['plane']['offset_m']) * (1.0 if row['kind'] == 'wall' else 0.0)
    if row['kind'] == 'wall':
        ends = np.array([(*row['start_m'], 0.0), (*row['end_m'], 0.0)], float)
        along = ends @ u
        low_u, high_u = float(along.min()), float(along.max())
        low_v, high_v = 0.0, float(vertices[:, 2].max())
        anchor = normal * offset
    else:
        low_u, high_u = float((vertices @ u).min()), float((vertices @ u).max())
        low_v, high_v = float((vertices @ v).min()), float((vertices @ v).max())
        anchor = np.array([0.0, 0.0, 0.0 if row['kind'] == 'floor' else float(row['plane']['offset_m'])])
    origin = anchor + u * low_u + v * low_v
    return origin, u, v, high_u - low_u, high_v - low_v, normal


def _texels(origin, u, v, width_m, height_m, size, rows):
    """World points of the texel centres in image ``rows``, row 0 at the top."""
    columns = (np.arange(size[0]) + 0.5) * (width_m / size[0])
    heights = height_m - (rows + 0.5) * (height_m / size[1])
    return origin + columns[None, :, None] * u + heights[:, None, None] * v


def _density(frame, cameras):
    """Source pixels per metre of the sharpest view of this surface."""
    origin, u, v, width_m, height_m, normal = frame
    steps = np.linspace(0.05, 0.95, 7)
    samples = np.array([origin + u * (a * width_m) + v * (b * height_m) for a in steps for b in steps])
    best = 0.0
    for camera in cameras:
        pixels, depth = camera.project(samples)
        width, height = camera.size
        seen = (depth > V.NEAR_M) & (pixels[:, 0] >= 0) & (pixels[:, 0] < width) \
            & (pixels[:, 1] >= 0) & (pixels[:, 1] < height)
        if not seen.any():
            continue
        rays = camera.centre - samples[seen]
        cos = (rays @ normal) / np.linalg.norm(rays, axis=1)
        usable = cos > MIN_INCIDENCE_COS
        if usable.any():
            scale = camera.K[0, 0] * np.sqrt(cos[usable]) / depth[seen][usable]
            best = max(best, float(np.quantile(scale, 0.9)))
    return best


def texture_size(width_m, height_m, density):
    """``((width_px, height_px), px_per_m)`` capped so the longer side fits ``MAX_TEXTURE_PX``."""
    px_per_m = min(max(density, MIN_PX_PER_M), MAX_PX_PER_M, MAX_TEXTURE_PX / max(width_m, height_m))
    size = tuple(max(1, min(MAX_TEXTURE_PX, math.ceil(metres * px_per_m - 1e-6))) for metres in (width_m, height_m))
    return size, px_per_m


# ---- one view of one surface ----------------------------------------------------
class _Shot:
    """A photograph prepared once: undistorted, masked and depth-rendered."""

    def __init__(self, view, camera, soup):
        self.view, self.camera = view, camera
        self.K, self.size = V.render_frame(camera, max(camera.size))
        self.photo = V.undistorted_photo(view, camera, self.K, self.size)
        self.usable = V.undistorted_usable(view, camera, self.K, self.size)
        self.depth, _ = V.rasterize(self.K, camera.R, camera.t, self.size, soup)


def rectify(shot, frame, size):
    """``(bgra crop, mean incidence in degrees or None)`` of one surface from one photograph."""
    import cv2
    origin, u, v, width_m, height_m, normal = frame
    points = _texels(origin, u, v, width_m, height_m, size, np.arange(size[1])).reshape(-1, 3)
    pixels, depth = V.project_pinhole(shot.K, shot.camera, points)
    width, height = shot.size
    rays = shot.camera.centre - points
    cos = (rays @ normal) / np.maximum(np.linalg.norm(rays, axis=1), 1e-9)
    with np.errstate(invalid='ignore'):
        valid = (depth > V.NEAR_M) & (cos >= MIN_INCIDENCE_COS) & (pixels[:, 0] >= 0) \
            & (pixels[:, 0] <= width - 1) & (pixels[:, 1] >= 0) & (pixels[:, 1] <= height - 1)
    index = np.nonzero(valid)[0]
    x, y = np.rint(pixels[index]).astype(int).T
    # Depth slope across one pixel grows with the grazing angle; allow exactly that much.
    slope = np.sqrt(np.maximum(1.0 - cos[index] ** 2, 0.0)) / cos[index]
    allowed = 0.02 + 1.5 * depth[index] / shot.K[0, 0] * slope
    keep = shot.usable[y, x] & (np.abs(shot.depth[y, x] - depth[index]) <= allowed)
    valid[index] = keep
    valid = valid.reshape(size[1], size[0])
    maps = np.where(valid[..., None], pixels.reshape(size[1], size[0], 2), -1.0).astype(np.float32)
    colour = cv2.remap(shot.photo, maps[..., 0], maps[..., 1], cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    # One texel of erosion keeps interpolation from bleeding an occluder or the sky into the surface.
    valid = cv2.erode(valid.astype(np.uint8), np.ones((3, 3), np.uint8), borderType=cv2.BORDER_REPLICATE).astype(bool)
    crop = np.zeros((size[1], size[0], 4), np.uint8)
    crop[..., :3] = np.where(valid[..., None], colour, 0)
    crop[..., 3] = np.where(valid, 255, 0)
    incidence = None
    if valid.any():
        incidence = float(np.degrees(np.arccos(np.clip(cos.reshape(valid.shape)[valid], -1, 1))).mean())
    return crop, incidence


def composite(crops):
    """Per-texel median of the views that saw it: highlights and passers-by drop out."""
    height, width = crops[0].shape[:2]
    out = np.zeros((height, width, 4), np.uint8)
    for start in range(0, height, _BAND):
        stack = np.stack([c[start:start + _BAND] for c in crops]).astype(np.int16)
        seen = stack[..., 3] > 0
        count = seen.sum(0)
        ordered = np.sort(np.where(seen[..., None], stack[..., :3], 1000), axis=0)
        low = np.take_along_axis(ordered, np.maximum((count - 1) // 2, 0)[None, ..., None], axis=0)[0]
        high = np.take_along_axis(ordered, (count // 2)[None, ..., None].clip(0, len(crops) - 1), axis=0)[0]
        band = out[start:start + _BAND]
        band[..., :3] = np.where(count[..., None] > 0, (low + high + 1) // 2, 0)
        band[..., 3] = np.where(count > 0, 255, 0)
    return out


# ---- light probes ---------------------------------------------------------------
def light_hints(job, solved):
    """Validate ``job.light_hints``. Directions point from the scene towards the light, in world axes."""
    rows = job.get('light_hints', [])
    require(isinstance(rows, list) and len(rows) <= 32, 'light_hints is a list of at most 32 rows')
    out, seen = [], set()
    for raw in rows:
        fields(raw, ('id', 'kind'), ('direction_world', 'direction_camera', 'frame_idx', 'kelvin'), 'light hint')
        name = identifier(raw['id'])
        require(name not in seen, 'Duplicate light hint ' + name)
        seen.add(name)
        require(raw['kind'] in LIGHT_KINDS, 'light hint kind is one of ' + ', '.join(LIGHT_KINDS))
        require(('direction_world' in raw) != ('direction_camera' in raw),
                f'{name}: give direction_world or direction_camera, not both')
        if 'direction_world' in raw:
            require('frame_idx' not in raw, f'{name}: frame_idx belongs to direction_camera')
            direction = np.array(vector(raw['direction_world'], 3, -100, 100, name), float)
        else:
            frame = integer(raw.get('frame_idx'), 0, 10_000_000, f'{name}.frame_idx')
            if solved is not None and not solved.cameras:
                continue                    # nothing was solved, so the hint has no world direction
            camera = None if solved is None else solved.cameras.get(frame)
            require(camera is not None, f'{name}: frame {frame} has no solved camera')
            direction = camera.R.T @ np.array(vector(raw['direction_camera'], 3, -100, 100, name), float)
        length = float(np.linalg.norm(direction))
        require(length > 1e-9, f'{name}: direction is zero')
        row = {'id': name, 'kind': raw['kind'], 'tag': 'stated', 'basis': 'job_hint',
               'direction_world': [round(float(x), 6) + 0.0 for x in direction / length]}
        if 'kelvin' in raw:
            row['kelvin'] = float(number(raw['kelvin'], 1000, 20000, f'{name}.kelvin'))
        out.append(row)
    return out


def window_probes(spec, inventory_record):
    """A cut window is a likely light source: an inferred direction from the room towards it."""
    normals = {w['id']: np.array(w['plane']['normal'][:2], float) for w in inventory_record['walls']}
    ends = [p for w in spec['walls'] for p in (w['start_m'], w['end_m'])]
    if not ends:
        return []
    centre = np.array([*np.mean(ends, axis=0), 1.2])
    out = []
    for wall in spec['walls']:
        start, end = np.array(wall['start_m'], float), np.array(wall['end_m'], float)
        u = (end - start) / np.linalg.norm(end - start)
        for opening in wall.get('openings', []):
            if opening['kind'] != 'window' or wall['id'] not in normals:
                continue
            face = start + normals[wall['id']] * wall['thickness_m'] / 2 + u * opening['center_m']
            target = np.array([*face, opening['bottom_m'] + opening['height_m'] / 2])
            direction = (target - centre) / np.linalg.norm(target - centre)
            out.append({'id': f"window_{opening['id']}", 'kind': 'window', 'tag': 'inferred',
                        'basis': 'window_opening', 'position_m': [round(float(x), 4) for x in target],
                        'direction_world': [round(float(x), 6) + 0.0 for x in direction]})
    return out


# ---- step 7 ---------------------------------------------------------------------
def _save(out_dir, relative, image):
    import cv2
    path = out_dir / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    ok, encoded = cv2.imencode('.png', image)
    require(ok, f'Could not encode {relative}')
    data = encoded.tobytes()
    path.write_bytes(data)
    return {'path': relative, 'sha256': hashlib.sha256(data).hexdigest()}


def handoff(job, spec, shell, inventory_record, solved, views, soup, out_dir):
    """Write rectified crops under ``out_dir/delight/`` and return the ``delight-handoff/v1`` record."""
    out_dir = Path(out_dir)
    elements = S.built_elements(inventory_record)
    objects = {obj['id']: obj for obj in shell['objects']}
    probes = light_hints(job, solved)
    record = {'schema': SCHEMA, 'place_id': job['place_id'], 'consumer': 'look_engine.materials.delight',
              'colour_space': 'sRGB', 'lighting_state': 'captured_lit', 'surfaces': [], 'light_probes': probes,
              'skipped': []}
    by_frame = {v.frame_idx: v for v in views}
    cameras = {} if solved is None else {f: c for f, c in solved.cameras.items()
                                         if c.calibrated and by_frame.get(f) is not None
                                         and by_frame[f].image is not None}
    for row in inventory_record['surfaces']:
        record['skipped'].append({'id': row['id'], 'reason': 'not_built_in_shell'})
    if not elements:
        record['skipped'].append({'id': None, 'reason': 'no_measured_surfaces'})
        return record
    probes.extend(window_probes(spec, inventory_record))
    shots = {f: _Shot(by_frame[f], c, soup) for f, c in sorted(cameras.items())}

    for name, row in elements.items():
        if name not in objects:
            record['skipped'].append({'id': name, 'reason': 'not_built_in_shell'})
            continue
        frame = surface_frame(objects[name], row)
        origin, u, v, width_m, height_m, normal = frame
        density = _density(frame, cameras.values())
        if density <= 0 or width_m <= 0 or height_m <= 0:
            record['skipped'].append({'id': name, 'reason': 'no_calibrated_view'})
            continue
        size, px_per_m = texture_size(width_m, height_m, density)
        crops, rows = [], []
        for index, shot in shots.items():
            crop, incidence = rectify(shot, frame, size)
            covered = float((crop[..., 3] > 0).mean())
            if covered < MIN_COVERAGE:
                continue
            crops.append(crop)
            rows.append({'frame_idx': index, 'coverage': round(covered, 4), 'incidence_deg': round(incidence, 2),
                         'camera_centre_m': [round(float(x), 4) for x in shot.camera.centre],
                         'source_sha256': shot.view.sha256,
                         'image': _save(out_dir, f'delight/{name}/view_{index:06d}.png', crop)})
        if not crops:
            record['skipped'].append({'id': name, 'reason': 'never_visible'})
            continue
        merged = composite(crops)
        record['surfaces'].append({
            'id': name, 'kind': row['kind'], 'element_tag': row['tag'],
            'pixels_tag': 'observed' if row['tag'] == 'observed' else 'inferred',
            'frame': {'origin_m': [round(float(x), 5) + 0.0 for x in origin],
                      'u_axis': [round(float(x), 6) + 0.0 for x in u],
                      'v_axis': [round(float(x), 6) + 0.0 for x in v],
                      'normal': [round(float(x), 6) + 0.0 for x in normal],
                      'size_m': [round(float(width_m), 5), round(float(height_m), 5)]},
            'size_px': list(size), 'px_per_m': round(float(px_per_m), 3), 'views': rows,
            'composite': _save(out_dir, f'delight/{name}/composite.png', merged),
            'covered_fraction': round(float((merged[..., 3] > 0).mean()), 4)})
    return record
