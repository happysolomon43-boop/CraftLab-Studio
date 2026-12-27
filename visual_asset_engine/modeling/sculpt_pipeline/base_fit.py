"""P05.3: fit an approved base mesh to target proportions without touching its topology.

Each body chain (torso, head, arms, hands, legs, feet) gets one continuous,
fold-free map. The same map moves vertices, shape keys and bone joints, so UVs,
weights, ARKit shapes and part seams survive. Pure NumPy; no Blender.
"""
import numpy as np

from visual_asset_engine.construction.contracts import require

SCHEMA = 'studio-base-fit/v1'

# Owner-approved bases. The hash is the gate: any other file is refused.
APPROVED_BASES = {
    'female_r1': {
        'sha256': '4a25a3e26ce7cf59e37912bd49f7997d47ff2b739528f27327e74f157a87c408',
        'file': 'roblox_female_base_rigged.blend',
        'height_m': 1.0,
        'approved_by': 'owner', 'approved_on': '2026-12-27',
        'source': 'owner Drive: Female_Base_Body (see FEMALE_BASE_SPEC.md)',
    },
}
# mesh name -> (chain, side joint prefix)
PARTS = {
    'Head': ('head', ''), 'Face': ('head', ''), 'Neck': ('neck', ''), 'Torso': ('torso', ''),
    'Arm_L': ('arm', 'left'), 'Arm_R': ('arm', 'right'),
    'Hand_L': ('hand', 'left'), 'Hand_R': ('hand', 'right'),
    'Leg_L': ('leg', 'left'), 'Leg_R': ('leg', 'right'),
    'Foot_L': ('foot', 'left'), 'Foot_R': ('foot', 'right'),
}
REQUIRED_JOINTS = ('hips_joint', 'spine_3_joint', 'spine_5_joint', 'neck_1_joint', 'head_joint') + tuple(
    f'{side}_{name}_joint' for side in ('left', 'right')
    for name in ('arm', 'forearm', 'hand', 'upLeg', 'leg', 'foot'))
SEAMS = (('Neck', 'Torso'), ('Neck', 'Head'), ('Arm_L', 'Torso'), ('Arm_R', 'Torso'),
         ('Arm_L', 'Hand_L'), ('Arm_R', 'Hand_R'), ('Leg_L', 'Torso'), ('Leg_R', 'Torso'),
         ('Leg_L', 'Foot_L'), ('Leg_R', 'Foot_R'))

PARAMETERS = ('head', 'torso_length', 'leg_length', 'arm_length', 'arm_girth', 'leg_girth',
              'hand', 'foot', 'shoulder_width', 'chest_width', 'waist_width', 'hip_width', 'depth')
LIMITS = (0.75, 1.35)
# measurement -> the parameter that controls it
MEASURES = {'head_height_m': 'head', 'hip_height_m': 'leg_length', 'torso_length_m': 'torso_length',
            'arm_length_m': 'arm_length', 'shoulder_span_m': 'shoulder_width',
            'chest_width_m': 'chest_width', 'waist_width_m': 'waist_width', 'hip_width_m': 'hip_width'}
TOLERANCE_M = 0.002


def validate_spec(data):
    require(isinstance(data, dict) and data.get('schema') == SCHEMA
            and set(data) <= {'schema', 'base_id', 'height_m', 'ratios', 'measurements'},
            'Expected studio-base-fit/v1')
    require(data.get('base_id') in APPROVED_BASES, 'Unknown or unapproved base_id')
    height = data.get('height_m')
    require(type(height) in (int, float) and 0.05 <= height <= 100, 'height_m is 0.05..100 metres')
    ratios, measures = data.get('ratios', {}), data.get('measurements', {})
    require(isinstance(ratios, dict) and set(ratios) <= set(PARAMETERS), 'Unknown ratio name')
    require(all(type(v) in (int, float) and LIMITS[0] <= v <= LIMITS[1] for v in ratios.values()),
            f'Ratios are {LIMITS[0]}..{LIMITS[1]}')
    require(isinstance(measures, dict) and set(measures) <= set(MEASURES), 'Unknown measurement name')
    require(all(type(v) in (int, float) and 0 < v <= height for v in measures.values()),
            'Measurements are positive metres, no larger than height_m')
    clash = sorted(k for k in measures if MEASURES[k] in ratios)
    require(not clash, 'Give a measurement or its ratio, not both: ' + ', '.join(clash))
    return data


def _check_inputs(parts, joints):
    require(set(parts) == set(PARTS), 'Base needs exactly these meshes: ' + ', '.join(sorted(PARTS)))
    missing = sorted(set(REQUIRED_JOINTS) - set(joints))
    require(not missing, 'Base rig lacks joints: ' + ', '.join(missing))


class Landmarks:
    """Levels and axes measured once from the unmodified base."""

    def __init__(self, parts, joints):
        _check_inputs(parts, joints)
        self.joints = {k: np.asarray(v, float) for k, v in joints.items()}
        j = self.joints
        self.top = float(parts['Head'][:, 2].max())
        self.ankle = float((j['left_foot_joint'][2] + j['right_foot_joint'][2]) / 2)
        self.hip = float(j['hips_joint'][2])
        self.waist = float(j['spine_3_joint'][2])
        self.chest = float(j['spine_5_joint'][2])
        self.shoulder = float((j['left_arm_joint'][2] + j['right_arm_joint'][2]) / 2)
        self.neck = float(j['neck_1_joint'][2])
        self.head = float(j['head_joint'][2])
        levels = (0.0, self.ankle, self.hip, self.waist, self.chest, self.neck, self.head, self.top)
        require(all(a < b for a, b in zip(levels, levels[1:])), 'Base landmarks are out of vertical order')
        require(self.waist < self.shoulder, 'Shoulders sit below the waist')
        self.torso = parts['Torso']
        self.half_width = {name: self.width_at(self.torso, getattr(self, name)) / 2
                           for name in ('hip', 'waist', 'chest', 'shoulder')}
        self.arm_radius = {}
        for side, tag in (('left', 'L'), ('right', 'R')):
            arm, shoulder = parts['Arm_' + tag], self.joints[side + '_arm_joint']
            wrist = self.joints[side + '_hand_joint']
            cap = arm[arm[:, 2] >= shoulder[2] - 0.25 * (shoulder[2] - wrist[2])]
            inner = abs(shoulder[0]) - np.abs(cap[:, 0]).min() if len(cap) else 0.0
            self.arm_radius[side] = float(max(inner, 0.0))
        self.depth_centre = float((self.torso[:, 1].min() + self.torso[:, 1].max()) / 2)

    def width_at(self, torso, level):
        """Torso breadth in a thin band; the band widens until it holds enough vertices."""
        height = self.neck - self.hip
        for band in (0.03, 0.06, 0.12, 0.25, 1.0):
            near = torso[np.abs(torso[:, 2] - level) <= band * height]
            if len(near) >= 4:
                break
        return float(np.ptp(near[:, 0]))


def _smooth_interp(z, knots, values):
    """Piecewise smoothstep through the knots: no creases at landmark levels."""
    z = np.asarray(z, float)
    i = np.clip(np.searchsorted(knots, z, side='right') - 1, 0, len(knots) - 2)
    t = np.clip((z - knots[i]) / (knots[i + 1] - knots[i]), 0, 1)
    t = t * t * (3 - 2 * t)
    return values[i] + (values[i + 1] - values[i]) * t


class Fit:
    def __init__(self, marks, ratios, scale=1.0):
        self.m, self.r, self.scale = marks, {**dict.fromkeys(PARAMETERS, 1.0), **ratios}, float(scale)
        m, r = marks, self.r
        self.z_old = np.array([0.0, m.ankle, m.hip, m.neck, m.head, m.top])
        steps = np.diff(self.z_old) * [r['foot'], r['leg_length'], r['torso_length'], r['torso_length'], r['head']]
        self.z_new = np.r_[0.0, np.cumsum(steps)]
        self.knots = np.array([m.hip, m.waist, m.chest, m.shoulder, m.neck])
        order = np.argsort(self.knots)
        self.knots = self.knots[order]
        widths = np.array([r['hip_width'], r['waist_width'], r['chest_width'], r['shoulder_width'], 1.0])
        self.widths = widths[order]

    def z(self, z):
        """Monotone vertical map; extends linearly past both ends."""
        out = np.interp(z, self.z_old, self.z_new)
        out = np.where(z < 0, z * self.r['foot'], out)
        return np.where(z > self.z_old[-1], self.z_new[-1] + (z - self.z_old[-1]) * self.r['head'], out)

    def torso(self, p):
        q = p.copy()
        q[:, 0] = p[:, 0] * _smooth_interp(p[:, 2], self.knots, self.widths)
        q[:, 1] = self.m.depth_centre + (p[:, 1] - self.m.depth_centre) * self.r['depth']
        q[:, 2] = self.z(p[:, 2])
        return q

    def head(self, p):
        pivot = self.m.joints['head_joint']
        moved = np.array([pivot[0], pivot[1], self.z(pivot[2])])
        return moved + self.r['head'] * (p - pivot)

    def neck(self, p):
        axis = self.m.joints['neck_1_joint']
        t = np.clip((p[:, 2] - self.m.neck) / (self.m.head - self.m.neck), 0, 1)[:, None]
        girth = 1 + (np.sqrt(self.r['head']) - 1) * t
        q = p.copy()
        q[:, :2] = axis[:2] + (p[:, :2] - axis[:2]) * girth
        q[:, 2] = self.z(p[:, 2])
        return q

    def _arm_frame(self, side):
        """Shoulder anchor, its new position, the arm's linear map and its clearance rotation."""
        m, r = self.m, self.r
        shoulder, wrist = m.joints[side + '_arm_joint'], m.joints[side + '_hand_joint']
        sign = np.sign(shoulder[0]) or 1.0
        # Move by what the torso beside the arm gained, less what a thinner arm lost: seam unchanged.
        push = ((r['shoulder_width'] - 1) * m.half_width['shoulder']
                + (r['arm_girth'] - 1) * m.arm_radius[side])
        moved = np.array([shoulder[0] + sign * push,
                          m.depth_centre + (shoulder[1] - m.depth_centre) * r['depth'], self.z(shoulder[2])])
        length = np.linalg.norm(wrist - shoulder)
        axis = (wrist - shoulder) / length
        # A torso that grew lower down is cleared by opening the arm, not by sliding off the shoulder.
        grown = max((r[name + '_width'] - 1) * m.half_width[name] for name in ('hip', 'waist', 'chest'))
        angle = np.arcsin(np.clip((grown - max(push, 0.0)) / (length * r['arm_length']), 0.0, 0.5))
        c, t = np.cos(angle), sign * np.sin(angle)
        turn = np.array([[c, 0.0, -t], [0.0, 1.0, 0.0], [t, 0.0, c]])
        return shoulder, moved, axis, length, turn

    def arm(self, p, side):
        anchor, moved, axis, length, turn = self._arm_frame(side)
        along = (p - anchor) @ axis
        radial = p - anchor - along[:, None] * axis
        # Girth eases to the hand's scale at the wrist so that seam stays closed.
        t = np.clip((along / length - 0.75) / 0.25, 0, 1)[:, None]
        girth = self.r['arm_girth'] + (self.r['hand'] - self.r['arm_girth']) * t * t * (3 - 2 * t)
        return moved + (radial * girth + along[:, None] * axis * self.r['arm_length']) @ turn.T

    def hand(self, p, side):
        wrist = self.m.joints[side + '_hand_joint']
        turn = self._arm_frame(side)[4]
        return self.arm(wrist[None], side)[0] + self.r['hand'] * ((p - wrist) @ turn.T)

    def _leg_axis(self, z, side):
        j = self.m.joints
        chain = np.array([j[f'{side}_{n}_joint'] for n in ('foot', 'leg', 'upLeg')])
        return np.stack([np.interp(z, chain[:, 2], chain[:, i]) for i in (0, 1)], axis=1)

    def _hip_shift(self, side):
        return (self.r['hip_width'] - 1) * self.m.joints[side + '_upLeg_joint'][0]

    def leg(self, p, side):
        axis = self._leg_axis(p[:, 2], side)
        # Girth eases back to the foot's scale at the ankle so the seam stays closed.
        t = np.clip((p[:, 2] - self.m.ankle) / (0.25 * (self.m.hip - self.m.ankle)), 0, 1)[:, None]
        girth = self.r['foot'] + (self.r['leg_girth'] - self.r['foot']) * t * t * (3 - 2 * t)
        q = p.copy()
        q[:, :2] = axis + (p[:, :2] - axis) * girth
        q[:, 0] += self._hip_shift(side)
        q[:, 2] = self.z(p[:, 2])
        return q

    def foot(self, p, side):
        ankle = self.m.joints[side + '_foot_joint']
        q = p.copy()
        q[:, :2] = ankle[:2] + (p[:, :2] - ankle[:2]) * self.r['foot']
        q[:, 0] += self._hip_shift(side)
        q[:, 2] = p[:, 2] * self.r['foot']
        # The ankle may sit off the map's average ankle level; blend up to the leg's height map.
        t = np.clip(p[:, 2] / self.m.ankle, 0, 1)
        q[:, 2] += t * t * (self.z(p[:, 2]) - q[:, 2])
        return q

    def apply(self, chain, side, points):
        points = np.asarray(points, float)
        function = getattr(self, chain)
        moved = function(points, side) if side else function(points)
        return moved * self.scale

    def mesh(self, name, points):
        return self.apply(*PARTS[name], points)


def joint_chain(name):
    side = name.split('_')[0] if name.startswith(('left_', 'right_')) else ''
    if any(k in name for k in ('thumb', 'fingers', 'grip', '_hand_')):
        return 'hand', side
    if any(k in name for k in ('forearm', '_arm_')):
        return 'arm', side
    if any(k in name for k in ('upLeg', '_leg_')):
        return 'leg', side
    if any(k in name for k in ('_foot_', 'toes')):
        return 'foot', side
    if name.startswith('neck'):
        return 'neck', ''
    if name.startswith('head'):
        return 'head', ''
    return 'torso', ''


def fit_bones(fit, bones):
    """{name: (head, tail)} -> the same, keeping joined joints joined."""
    heads = {n: fit.apply(*joint_chain(n), np.asarray(h, float)[None])[0] for n, (h, _) in bones.items()}
    out = {}
    for name, (head, tail) in bones.items():
        tail = np.asarray(tail, float)
        joined = next((n for n, (h, _) in sorted(bones.items())
                       if n != name and np.linalg.norm(np.asarray(h, float) - tail) < 1e-5), None)
        new_tail = heads[joined] if joined else fit.apply(*joint_chain(name), tail[None])[0]
        if name == 'root':
            out[name] = (np.asarray(head, float) * fit.scale, np.asarray(tail, float) * fit.scale)
        else:
            out[name] = (heads[name], new_tail)
    return out


def measure(fit, parts, joints):
    """The measurements of the base as deformed by `fit`."""
    m = fit.m
    z = lambda level: float(fit.z(level)) * fit.scale
    joint = lambda n: fit.apply(*joint_chain(n), m.joints[n][None])[0]
    torso = fit.mesh('Torso', parts['Torso'])
    levels = lambda level: float(np.ptp(torso[_band(m, parts['Torso'], level), 0]))
    return {
        'height_m': float(max(fit.mesh('Head', parts['Head'])[:, 2].max(), 0)),
        'head_height_m': z(m.top) - z(m.head),
        'hip_height_m': z(m.hip),
        'torso_length_m': z(m.neck) - z(m.hip),
        'arm_length_m': float(np.linalg.norm(joint('left_hand_joint') - joint('left_arm_joint'))),
        'shoulder_span_m': float(abs(joint('left_arm_joint')[0] - joint('right_arm_joint')[0])),
        'chest_width_m': levels(m.chest), 'waist_width_m': levels(m.waist), 'hip_width_m': levels(m.hip),
    }


def _band(marks, torso, level):
    height = marks.neck - marks.hip
    for band in (0.03, 0.06, 0.12, 0.25, 1.0):
        near = np.abs(torso[:, 2] - level) <= band * height
        if near.sum() >= 4:
            break
    return near


def solve(spec, parts, joints, iterations=40):
    """Find the ratios and global scale that meet the spec; fail if a target is unreachable."""
    validate_spec(spec)
    parts = {k: np.asarray(v, float) for k, v in parts.items()}
    marks = Landmarks(parts, joints)
    ratios = {**dict.fromkeys(PARAMETERS, 1.0), **spec.get('ratios', {})}
    targets = spec.get('measurements', {})
    height = float(spec['height_m'])
    scale = height / marks.top
    for _ in range(iterations):
        fit = Fit(marks, ratios, 1.0)
        scale = height / float(fit.mesh('Head', parts['Head'])[:, 2].max())
        fit = Fit(marks, ratios, scale)
        now = measure(fit, parts, joints)
        errors = {k: now[k] - v for k, v in targets.items()}
        if all(abs(e) <= TOLERANCE_M / 4 for e in errors.values()):
            break
        for key, target in targets.items():
            name = MEASURES[key]
            ratios[name] = float(np.clip(ratios[name] * target / max(now[key], 1e-9), *LIMITS))
    fit = Fit(marks, ratios, scale)
    now = measure(fit, parts, joints)
    missed = [f'{k}: wanted {v:.3f}, reached {now[k]:.3f}' for k, v in targets.items()
              if abs(now[k] - v) > TOLERANCE_M]
    require(not missed, 'Targets outside this base\'s safe range: ' + '; '.join(missed))
    return fit, {'ratios': ratios, 'global_scale': scale, 'measurements': now}


def _normals(points, triangles):
    a, b, c = (points[triangles[:, i]] for i in range(3))
    n = np.cross(b - a, c - a)
    return n, np.linalg.norm(n, axis=1)


def _gap(points_a, points_b, triangles_b):
    from rigging_engine.surface_index import TriangleIndex
    nearest, _ = TriangleIndex(points_b[triangles_b]).nearest(points_a)
    return float(np.linalg.norm(points_a - nearest, axis=1).min())


def _vertical_gap(a, b):
    return float(max(max(a[:, 2].min(), b[:, 2].min()) - min(a[:, 2].max(), b[:, 2].max()), 0.0))


def verify(fit, parts, fitted, triangles, height_m):
    """Judge the result from the geometry itself. `fitted` may come straight from the .blend."""
    failures, seams = [], {}
    for name in sorted(PARTS):
        before, after = np.asarray(parts[name], float), np.asarray(fitted[name], float)
        if before.shape != after.shape or not np.isfinite(after).all():
            failures.append(f'{name}: vertex count changed or positions are not finite')
            continue
        tris = np.asarray(triangles[name], int)
        n0, a0 = _normals(before, tris)
        n1, a1 = _normals(after, tris)
        live = a0 > 1e-12
        cosine = np.einsum('ij,ij->i', n0[live], n1[live]) / (a0[live] * np.maximum(a1[live], 1e-30))
        flipped = int((cosine < 0.2).sum())
        if flipped:
            failures.append(f'{name}: {flipped} triangles folded or flipped')
    if not failures:
        top = max(np.asarray(v)[:, 2].max() for v in fitted.values())
        floor = min(np.asarray(v)[:, 2].min() for v in fitted.values())
        if abs(floor) > 0.001 * height_m:
            failures.append(f'feet are not grounded: min z {floor:.5f} m')
        if abs(top - height_m) > 0.005 * height_m:
            failures.append(f'height is {top:.4f} m, not {height_m:.4f} m')
        for a, b in SEAMS:
            old = [np.asarray(parts[n], float) for n in (a, b)]
            new = [np.asarray(fitted[n], float) for n in (a, b)]
            if a.startswith('Arm') and b == 'Torso':
                # Side by side: surface gap at the shoulder cap, so a hand-height touch cannot hide it.
                keep = old[0][:, 2] >= old[0][:, 2].max() - 0.25 * np.ptp(old[0][:, 2])
                tris = np.asarray(triangles[b], int)
                before, after = _gap(old[0][keep], old[1], tris), _gap(new[0][keep], new[1], tris)
            else:
                # Stacked: the vertical gap between the two parts (0 when they overlap).
                before, after = _vertical_gap(*old), _vertical_gap(*new)
            seams[f'{a}|{b}'] = {'before_m': before, 'after_m': after}
            if before > 0.01 * height_m / fit.scale:
                continue  # these parts never met on the base, so there is no seam to keep
            opened = after - before * fit.scale
            if opened > 0.003 * height_m:
                failures.append(f'{a}|{b}: a {opened:.4f} m gap opened')
    return {'passed': not failures, 'failures': failures, 'seams': seams,
            'scope': 'topology, triangle orientation, grounding, height, stacked-joint gaps and shoulder surface gap'}
