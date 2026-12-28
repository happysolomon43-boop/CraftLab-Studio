"""Integrity-bound local articulated pose envelopes for native framing and overlap checks.

A report names its framing focus in one of two ways, so any body plan validates:

* ``head`` in every sample (characters with a head), or
* ``primary_root`` (a bone) with a ``primary`` point in every sample, plus optional
  ``extremities`` (bones) with matching per-sample points.
"""
import bisect
import math

from studio_core.types import parse_fps


def _point(p, label='rig envelope coordinate'):
    if not isinstance(p, list) or len(p) != 3 or any(
            type(x) not in (int, float) or not math.isfinite(x) or abs(x) > 10000 for x in p):
        raise ValueError('Invalid ' + label)
    return p


def focus(sample):
    """The point cameras should look at: the head, else the primary root."""
    return sample['head'] if 'head' in sample else sample['primary']


def validate(report, asset, files, duration):
    if not isinstance(report, dict) or report.get('schema') != 'articulated-bounds/v1' \
            or report.get('asset') != asset or report.get('files') != files:
        raise ValueError('Rig bounds do not match registered model/action')
    samples = report['samples']
    try:
        fps = float(parse_fps(report['fps']).as_fraction())
    except (TypeError, ValueError) as exc:
        raise ValueError('Invalid rig bounds clock') from exc
    if fps > 120 or not isinstance(samples, list) or not 2 <= len(samples) <= 20000:
        raise ValueError('Invalid rig bounds clock')
    primary = report.get('primary_root')
    extremities = report.get('extremities', [])
    if primary is not None and (not isinstance(primary, str) or not primary):
        raise ValueError('Invalid rig bounds primary root')
    if not isinstance(extremities, list) or len(extremities) > 64 or len(set(map(str, extremities))) != len(extremities) \
            or any(not isinstance(n, str) or not n for n in extremities) or extremities and primary is None:
        raise ValueError('Invalid rig bounds extremity list')
    headed = isinstance(samples[0], dict) and 'head' in samples[0]
    last = -1
    for s in samples:
        t = s['time']
        if type(t) not in (int, float) or not math.isfinite(t) or t <= last or t < 0 \
                or last >= 0 and t - last > 1 / fps + 1e-7:
            raise ValueError('Invalid rig bounds sampling interval')
        lo, hi = _point(s['min']), _point(s['max'])
        # Planar puppets may be flat on one axis, never on two.
        if any(a > b for a, b in zip(lo, hi)) or sum(a < b for a, b in zip(lo, hi)) < 2:
            raise ValueError('Rig bounds must be a nondegenerate envelope')
        if ('head' in s) != headed or ('primary' in s) != (primary is not None) or not (headed or primary):
            raise ValueError('Every rig bounds sample needs a head or primary-root point')
        points = s.get('extremities', {})
        if not isinstance(points, dict) or set(points) != set(extremities):
            raise ValueError('Incomplete rig extremity samples')
        inside = [s[k] for k in ('head', 'primary') if k in s] + list(points.values())
        for p in inside:
            _point(p)
            if any(not a - 1e-6 <= c <= b + 1e-6 for a, b, c in zip(lo, hi, p)):
                raise ValueError('Head, root and extremities must lie inside rig bounds')
        last = t
    if samples[0]['time'] != 0 or last + 1e-8 < duration:
        raise ValueError('Rig bounds must cover full beat')
    from .anchors import validate as validate_anchors
    validate_anchors(report)
    return samples


def lowest(samples, t):
    """Interpolate measured local minimum Z on the rig's own sample clock."""
    i = bisect.bisect_left(samples, t, key=lambda s: s['time'])
    if i == 0:
        return samples[0]['min'][2]
    if i == len(samples):
        return samples[-1]['min'][2]
    a, b = samples[i - 1], samples[i]
    q = (t - a['time']) / (b['time'] - a['time'])
    return a['min'][2] + q * (b['min'][2] - a['min'][2])


def world(samples, t, location, yaw, scale):
    """Union adjacent sampled boxes; an exact sample uses its own bounds. Points are interpolated.

    ``head`` in the result is always the framing focus, so camera code needs no
    special case for headless rigs.
    """
    # bisect using key avoids allocating a clock for each native camera query.
    i = bisect.bisect_left(samples, t, key=lambda s: s['time'])
    if i == 0:
        a = b = samples[0]
    elif i == len(samples):
        a = b = samples[-1]
    elif abs(samples[i]['time'] - t) < 1e-8:
        a = b = samples[i]
    else:
        a, b = samples[i - 1], samples[i]
    q = (t - a['time']) / (b['time'] - a['time']) if a is not b else 0.
    lo = [min(x, y) for x, y in zip(a['min'], b['min'])]
    hi = [max(x, y) for x, y in zip(a['max'], b['max'])]
    c, s = math.cos(yaw), math.sin(yaw)
    x, y, z = location

    def transform(p):
        return (x + scale * (c * p[0] - s * p[1]), y + scale * (s * p[0] + c * p[1]), z + scale * p[2])

    def lerp(p, r):
        return transform([u + (v - u) * q for u, v in zip(p, r)])

    pts = [transform((i, j, k)) for i in (lo[0], hi[0]) for j in (lo[1], hi[1]) for k in (lo[2], hi[2])]
    mn = tuple(min(p[i] for p in pts) for i in range(3))
    mx = tuple(max(p[i] for p in pts) for i in range(3))
    out = {'min': mn, 'max': mx, 'head': lerp(focus(a), focus(b)), 'top': mx[2]}
    if 'primary' in a:
        out['primary'] = lerp(a['primary'], b['primary'])
    if a.get('extremities'):
        out['extremities'] = {n: lerp(p, b['extremities'][n]) for n, p in a['extremities'].items()}
    return out
