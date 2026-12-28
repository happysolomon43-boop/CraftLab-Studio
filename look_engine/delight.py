"""Separate paint from light by comparing rectified photographs of one surface.

For a matte surface the paint looks the same from every camera, while exposure
and highlights do not. So: match each view's exposure to the others, take the
per-texel median (highlights and passers-by drop out), then remove the smooth
brightness gradient that the room's light left behind and, when a probe states
the light's temperature, its colour cast.

Nothing is invented: texels no view saw stay transparent. Results are written
beside the observations, never over them, and keep both URIs.
"""
from __future__ import annotations

import hashlib
from pathlib import Path

from studio_core.types import need

from . import color as C

SCHEMA = 'delit-surface/v1'
MIN_OVERLAP_TEXELS = 64
GAIN_LIMIT = 2.0                 # views more than one stop apart are clamped, not trusted
SHADING_SIGMA = 0.22             # of the longer texture side
MAX_SHADING = 1.8


def _read(path, mask=None):
    import numpy as np
    from PIL import Image

    with Image.open(path) as image:
        rgba = np.asarray(image.convert('RGBA'), dtype=np.float32) / 255.0
    seen = rgba[..., 3] > 0.5
    if mask is not None:
        with Image.open(mask) as image:
            need(image.size == (rgba.shape[1], rgba.shape[0]), f'{mask}: mask size differs from its view')
            seen &= np.asarray(image.convert('L')) > 127
    return C.srgb_to_linear(rgba[..., :3]).astype(np.float32), seen


def _exposure_gains(stack, seen):
    """One gain per view that brings its luminance onto the consensus of the others."""
    import numpy as np

    luma = stack @ np.array(C.LUMA_709, np.float32)
    gains = np.ones(len(stack), np.float32)
    for _ in range(3):
        level = np.where(seen, luma * gains[:, None, None], np.nan)
        shared = seen.sum(0) >= 2
        if shared.sum() < MIN_OVERLAP_TEXELS:
            break
        consensus = np.nanmedian(level[:, shared], axis=0)
        for index in range(len(stack)):
            both = seen[index][shared] & (consensus > 1e-4)
            if both.sum() >= MIN_OVERLAP_TEXELS:
                ratio = np.median(consensus[both] / np.maximum(level[index][shared][both], 1e-4))
                gains[index] = np.clip(gains[index] * ratio, 1 / GAIN_LIMIT, GAIN_LIMIT)
        gains /= np.median(gains)
    return gains


def _shading(albedo, covered):
    """The smooth illumination left in the median, from texels that share the surface's main hue."""
    import cv2
    import numpy as np

    luma = np.maximum(albedo @ np.array(C.LUMA_709, np.float32), 1e-4)
    chroma = albedo / np.maximum(albedo.sum(-1, keepdims=True), 1e-4)
    typical = np.median(chroma[covered], axis=0)
    # a painted stripe or poster has another hue: it must not be mistaken for a shadow
    plain = covered & (np.abs(chroma - typical).sum(-1) < 0.06)
    if plain.sum() < MIN_OVERLAP_TEXELS:
        return np.ones_like(luma)
    weight = plain.astype(np.float32)
    sigma = SHADING_SIGMA * max(luma.shape)
    blur = lambda a: cv2.GaussianBlur(a, (0, 0), sigma, borderType=cv2.BORDER_REPLICATE)
    total = blur(weight)
    smooth = np.exp(blur((np.log(luma) * weight).astype(np.float32)) / np.maximum(total, 1e-6))
    smooth[total < 1e-3] = np.median(luma[plain])
    return np.clip(smooth / np.median(smooth[plain]), 1 / MAX_SHADING, MAX_SHADING)


def _cast(light_probes, normal):
    """The colour cast of the probed lights that face this surface, or neutral."""
    import numpy as np

    total, weight = np.zeros(3), 0.0
    for probe in light_probes:
        if 'kelvin' not in probe:
            continue
        facing = 1.0 if normal is None else max(0.0, float(np.dot(normal, probe['direction_world'])))
        total += facing * np.array(C.kelvin_to_linear_rgb(probe['kelvin']))
        weight += facing
    if weight <= 0:
        return np.ones(3, np.float32)
    cast = total / weight
    return (cast / max(float(cast @ np.array(C.LUMA_709)), 1e-4)).astype(np.float32)


def delight(views, masks, light_probes, out_dir, *, name='surface', normal=None):
    """Delight one surface from its rectified ``views`` (RGBA image paths) and return its record.

    ``masks`` is ``None`` or one mask path (or ``None``) per view.
    """
    import numpy as np
    from PIL import Image

    views = [Path(v) for v in views]
    need(views, 'delight() needs at least one view')
    masks = list(masks) if masks is not None else [None] * len(views)
    need(len(masks) == len(views), 'Give one mask (or None) per view')
    target = Path(out_dir) / f'{name}.delit.png'
    if target.exists():
        raise FileExistsError(f'{target} exists; delight never overwrites a texture')
    loaded = [_read(view, mask) for view, mask in zip(views, masks)]
    need(len({rgb.shape for rgb, _ in loaded}) == 1, 'All views of a surface must share one size')
    stack = np.stack([rgb for rgb, _ in loaded])
    seen = np.stack([mask for _, mask in loaded])
    covered = seen.any(0)
    need(covered.any(), 'No view saw any of this surface')
    gains = _exposure_gains(stack, seen)
    lit = np.where(seen[..., None], stack * gains[:, None, None, None], np.nan)
    albedo = np.zeros(stack.shape[1:], np.float32)
    albedo[covered] = np.nanmedian(lit[:, covered], axis=0)
    shading = _shading(albedo, covered)
    cast = _cast(light_probes or [], normal)
    albedo = np.clip(albedo / shading[..., None] / cast, 0.0, 1.0)
    pixels = np.zeros((*covered.shape, 4), np.uint8)
    pixels[..., :3] = np.round(C.linear_to_srgb(albedo) * 255).astype(np.uint8) * covered[..., None]
    pixels[..., 3] = covered * 255
    target.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(pixels, 'RGBA').save(target)
    steps = ['exposure_match', 'median_of_views'] if len(views) > 1 else ['single_view']
    steps.append('chroma_guarded_shading_removal')
    if not np.allclose(cast, 1.0):
        steps.append('probe_white_balance')
    return {'schema': SCHEMA, 'name': name, 'colour_space': 'sRGB', 'lighting_state': 'delit_estimate',
            'views': len(views), 'view_gains': [round(float(g), 4) for g in gains],
            'covered_fraction': round(float(covered.mean()), 4), 'sha256': hashlib.sha256(target.read_bytes()).hexdigest(),
            'provenance': {'observed_uri': [v.as_posix() for v in views], 'delit_uri': target.as_posix(),
                           'method': '+'.join(steps)}}


def delight_handoff(handoff, base_dir, out_dir):
    """Delight every surface of a ``delight-handoff/v1`` record written by ``world_engine.place_delight``."""
    need(handoff.get('schema') == 'delight-handoff/v1', 'Expected a delight-handoff/v1 record')
    base = Path(base_dir)
    records = []
    for surface in handoff['surfaces']:
        paths = []
        for row in surface['views']:
            path = base / row['image']['path']
            need(hashlib.sha256(path.read_bytes()).hexdigest() == row['image']['sha256'],
                 f'{path}: the observed crop changed since the handoff was written')
            paths.append(path)
        record = delight(paths, None, handoff.get('light_probes', []), out_dir, name=surface['id'],
                         normal=surface['frame']['normal'])
        records.append({**record, 'surface_id': surface['id'], 'pixels_tag': surface['pixels_tag']})
    return records
