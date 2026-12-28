"""Measured articulated anchors and native prop attachments.

Two anchor kinds share one report:

* point anchors ``{bone, point}``: a bone endpoint; props follow position and
  actor yaw only;
* socket anchors ``{bone, matrix_4x4}``: a full 6-DOF frame in the bone's local
  space (the ``rig-profile/v1`` ``sockets{}`` form); props follow position and
  orientation through ``actor @ socket @ prop_offset``.

Matrices are row-major lists of 16 numbers.
"""
import bisect
import copy
import math

from reference_engine.common import identifier
from studio_core.types import quaternion, quat_axis_angle, quat_dot, quat_matrix, quat_mul, quat_slerp

IDENTITY16 = [1., 0., 0., 0., 0., 1., 0., 0., 0., 0., 1., 0., 0., 0., 0., 1.]


def _number(v, limit):
    return type(v) in (int, float) and math.isfinite(v) and abs(v) <= limit


def _rigid(m):
    """True for a finite, orthonormal, right-handed row-major 4x4."""
    if not isinstance(m, list) or len(m) != 16 or not all(_number(v, 10000) for v in m):
        return False
    rows = [m[i:i + 3] for i in (0, 4, 8)]
    for i in range(3):
        for j in range(3):
            if abs(sum(a * b for a, b in zip(rows[i], rows[j])) - (i == j)) > 1e-4:
                return False
    (a, b, c), (d, e, f), (g, h, k) = rows
    det = a * (e * k - f * h) - b * (d * k - f * g) + c * (d * h - e * g)
    return abs(det - 1) < 1e-4 and [m[12], m[13], m[14], m[15]] == [0, 0, 0, 1]


def matrix16(q, p):
    """Rigid row-major 4x4 from quaternion ``[w, x, y, z]`` and translation."""
    R = quat_matrix(q)
    return [R[0][0], R[0][1], R[0][2], p[0], R[1][0], R[1][1], R[1][2], p[1],
            R[2][0], R[2][1], R[2][2], p[2], 0., 0., 0., 1.]


def split(m):
    """``(quaternion, translation)`` of a rigid row-major 4x4."""
    return quaternion([m[0:3], m[4:7], m[8:11]]), [m[3], m[7], m[11]]


def compose(*matrices):
    """Left-to-right chain ``parent_world @ socket_local @ prop_offset``."""
    out = list(IDENTITY16)
    for m in matrices:
        out = [sum(out[r * 4 + k] * m[k * 4 + c] for k in range(4)) for r in range(4) for c in range(4)]
    return out


def mapping(specs):
    """CLI ``NAME:BONE:head|tail`` or ``NAME:BONE:socket[:m1,...,m16]``.

    The anatomical mapping is explicitly authored.
    """
    result = {}
    for s in specs:
        parts = s.split(':')
        if len(parts) < 3:
            raise ValueError('Use anchor NAME:BONE:head, NAME:BONE:tail or NAME:BONE:socket[:16 numbers]')
        name, kind = parts[0], parts[2]
        identifier(name)
        # Bone names may not contain ':' in this CLI form.
        bone = parts[1]
        if name in result or not bone:
            raise ValueError('Invalid or duplicate measured anchor')
        if kind in ('head', 'tail') and len(parts) == 3:
            result[name] = {'bone': bone, 'point': kind}
        elif kind == 'socket' and len(parts) in (3, 4):
            try:
                m = [float(v) for v in parts[3].split(',')] if len(parts) == 4 else list(IDENTITY16)
            except ValueError as exc:
                raise ValueError('Invalid anchor socket matrix') from exc
            if not _rigid(m):
                raise ValueError('Anchor socket matrix must be rigid 4x4')
            result[name] = {'bone': bone, 'matrix_4x4': m}
        else:
            raise ValueError('Invalid or duplicate measured anchor')
    if len(result) > 32:
        raise ValueError('At most 32 articulated anchors')
    return result


def from_profile(profile, sockets=None):
    """Socket anchors for a ``rig-profile/v1``, using the built armature's bone names."""
    from rigging_engine.profiles import blender_names

    names = blender_names(profile)
    table = profile.get('sockets', {})
    wanted = list(table) if sockets is None else sockets
    missing = [n for n in wanted if n not in table]
    if missing:
        raise ValueError('Rig profile has no socket ' + ', '.join(missing))
    return {n: {'bone': names[table[n]['bone']], 'matrix_4x4': [float(v) for v in table[n]['matrix_4x4']]}
            for n in wanted}


def validate(report):
    defs = report.get('anchors', {})
    samples = report['samples']
    if not isinstance(defs, dict) or len(defs) > 32:
        raise ValueError('Invalid anchor map')
    for name, spec in defs.items():
        identifier(name)
        ok = isinstance(spec, dict) and isinstance(spec.get('bone'), str) and spec['bone'] and (
            set(spec) == {'bone', 'point'} and spec['point'] in ('head', 'tail')
            or set(spec) == {'bone', 'matrix_4x4'} and _rigid(spec['matrix_4x4']))
        if not ok:
            raise ValueError('Invalid anchor definition')
    for sample in samples:
        values = sample.get('anchors', {})
        if not isinstance(values, dict) or set(values) != set(defs) or any(
                not (_rigid(v) if 'matrix_4x4' in defs[n] else
                     isinstance(v, list) and len(v) == 3 and all(_number(x, 10000) for x in v))
                for n, v in values.items()):
            raise ValueError('Incomplete or invalid articulated anchor samples')
    return defs


def local_at(samples, name, t):
    """Anchor value at ``t``: a point, or a matrix (lerped position, slerped rotation)."""
    i = bisect.bisect_left(samples, t, key=lambda s: s['time'])
    if i == 0:
        return samples[0]['anchors'][name]
    if i == len(samples):
        return samples[-1]['anchors'][name]
    a, b = samples[i - 1], samples[i]
    u = (t - a['time']) / (b['time'] - a['time'])
    va, vb = a['anchors'][name], b['anchors'][name]
    if len(va) == 3:
        return [x + (y - x) * u for x, y in zip(va, vb)]
    qa, pa = split(va)
    qb, pb = split(vb)
    return matrix16(quat_slerp(qa, qb, u), [x + (y - x) * u for x, y in zip(pa, pb)])


def attachments(raw, defs):
    if not isinstance(raw, list) or len(raw) > 32:
        raise ValueError('Invalid articulated prop attachment list')
    result = []
    seen = set()
    for s in raw:
        if not isinstance(s, dict) or set(s) - {'prop', 'anchor', 'offset', 'yaw', 'rotation_deg'} \
                or s.get('anchor') not in defs:
            raise ValueError('Unknown measured prop anchor')
        prop = identifier(s['prop'])
        offset = s.get('offset', [0, 0, 0])
        yaw = s.get('yaw', 0.)
        socket = 'matrix_4x4' in defs[s['anchor']]
        rotation = s.get('rotation_deg', [0, 0, 0])
        if prop in seen or not isinstance(offset, list) or len(offset) != 3 \
                or not all(_number(v, 100) for v in offset) or not _number(yaw, 360) \
                or not isinstance(rotation, list) or len(rotation) != 3 or not all(_number(v, 360) for v in rotation) \
                or 'rotation_deg' in s and not socket or socket and yaw:
            raise ValueError('Invalid or duplicate articulated attachment')
        seen.add(prop)
        row = {'prop': prop, 'anchor': s['anchor'], 'offset': offset, 'yaw': yaw}
        if socket:
            row['rotation_deg'] = rotation
        result.append(row)
    return result


def offset_matrix(offset, rotation_deg):
    """Prop offset in the socket frame: translation in metres, then XYZ Euler rotation."""
    q = [1., 0., 0., 0.]
    for axis, degrees in zip(((1, 0, 0), (0, 1, 0), (0, 0, 1)), rotation_deg):
        q = quat_mul(quat_axis_angle(axis, math.radians(degrees)), q)
    return matrix16(q, offset)


def attachment_matrix(local, location, yaw, scale, offset=(0, 0, 0), rotation_deg=(0, 0, 0)):
    """World frame of a socket-held prop: ``actor @ socket @ prop_offset``.

    ``local`` is the measured socket frame in the rig's unscaled space. Actor
    scale moves the socket but never stretches the prop or its metric offset.
    """
    q, p = split(local)
    actor = matrix16(quat_axis_angle((0, 0, 1), yaw), list(location))
    return compose(actor, matrix16(q, [c * scale for c in p]), offset_matrix(list(offset), rotation_deg))


def bake(scene, props, frames, fps):
    from physics_engine.assets import supports

    props = copy.deepcopy(props)
    actors = {a.name: a for a in scene.actors}
    by_name = {}
    used = set()
    for p in props:
        by_name.setdefault(p.get('name'), []).append(p)
    records = []
    for role, specs in scene.articulated_attachments.items():
        actor = actors[role]
        for spec in specs:
            name = spec['prop']
            matches = by_name.get(name, [])
            if name in used or len(matches) != 1 or not supports(matches[0], 'attachment') \
                    or matches[0].get('path') or matches[0].get('orientation_path'):
                raise ValueError('Articulated attachment requires unique unanimated named library prop')
            used.add(name)
            p = matches[0]
            path = []
            turns = []
            for i, frame in enumerate(frames):
                state = frame['actors'][role]
                if not state['vis']:
                    raise ValueError('Whole-beat articulated attachment requires visible actor')
                t = i / fps
                local = local_at(actor.articulated_bounds, spec['anchor'], t)
                if len(local) == 16:
                    world = attachment_matrix(local, state['loc'], state['yaw'], actor.articulated_scale,
                                              spec['offset'], spec.get('rotation_deg', (0, 0, 0)))
                    q, (x, y, z) = split(world)
                    if turns and quat_dot(q, turns[-1][1:]) < 0:  # keep keys on one hemisphere
                        q = [-c for c in q]
                    turns.append([t, *q])
                    path.append([t, x, y, math.degrees(math.atan2(world[4], world[0])), z, 0, p.get('scale', 1.)])
                else:
                    local = [v * actor.articulated_scale + off for v, off in zip(local, spec['offset'])]
                    x, y, z = state['loc']
                    angle = state['yaw']
                    c, s = math.cos(angle), math.sin(angle)
                    path.append([t, x + c * local[0] - s * local[1], y + s * local[0] + c * local[1],
                                 math.degrees(angle) + spec['yaw'], z + local[2], 0, p.get('scale', 1.)])
            p['path'] = path
            if turns:
                p['orientation_path'] = turns
            records.append({'actor': role, 'prop': name, 'anchor': spec['anchor'], 'samples': len(path),
                            'dof': 6 if turns else 4})
    return props, {'attachments': records, 'limits': 'Sampled anchor frame plus actor-root transform. Point anchors '
                   'follow position and actor yaw; socket anchors follow full orientation. No grasp geometry, timed '
                   'release or mesh collision.'}
