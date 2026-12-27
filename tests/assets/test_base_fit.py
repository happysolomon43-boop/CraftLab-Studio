"""P05.3 base fitting on a synthetic 12-part humanoid. No Blender needed."""
import unittest

import numpy as np

from visual_asset_engine.modeling.sculpt_pipeline import base_fit as bf


def tube(x, y, z0, z1, rx, ry, rings=24, sides=16):
    a = np.linspace(0, 2 * np.pi, sides, endpoint=False)
    z = np.linspace(z0, z1, rings)
    pts = np.array([[x + rx * np.cos(t), y + ry * np.sin(t), h] for h in z for t in a])
    tris = []
    for r in range(rings - 1):
        for s in range(sides):
            p, q = r * sides + s, r * sides + (s + 1) % sides
            tris += [[p, q, q + sides], [p, q + sides, p + sides]]
    return pts, np.array(tris)


def body():
    shapes = {'Head': tube(0, 0, .74, 1.0, .09, .09), 'Face': tube(0, -.08, .80, .92, .03, .01),
              'Neck': tube(0, 0, .70, .74, .03, .03), 'Torso': tube(0, 0, .42, .70, .10, .06)}
    joints = {'hips_joint': (0, 0, .43), 'spine_3_joint': (0, 0, .50), 'spine_5_joint': (0, 0, .60),
              'neck_1_joint': (0, 0, .70), 'head_joint': (0, 0, .74)}
    for side, tag, s in (('left', 'L', 1), ('right', 'R', -1)):
        shapes['Arm_' + tag] = tube(s * .13, 0, .44, .68, .028, .028)
        shapes['Hand_' + tag] = tube(s * .13, 0, .37, .44, .025, .02)
        shapes['Leg_' + tag] = tube(s * .05, 0, .05, .43, .038, .038)
        shapes['Foot_' + tag] = tube(s * .05, 0, 0.0, .05, .04, .05)
        joints.update({side + '_arm_joint': (s * .13, 0, .66), side + '_forearm_joint': (s * .13, 0, .55),
                       side + '_hand_joint': (s * .13, 0, .44), side + '_upLeg_joint': (s * .05, 0, .42),
                       side + '_leg_joint': (s * .05, 0, .24), side + '_foot_joint': (s * .05, 0, .05)})
    return ({k: v[0] for k, v in shapes.items()}, {k: v[1] for k, v in shapes.items()},
            {k: np.array(v, float) for k, v in joints.items()})


def spec(**extra):
    return {'schema': bf.SCHEMA, 'base_id': 'female_r1', 'height_m': 1.0, **extra}


def run(data):
    parts, tris, joints = body()
    fit, report = bf.solve(data, parts, joints)
    fitted = {k: fit.mesh(k, v) for k, v in parts.items()}
    return parts, fitted, tris, fit, report, bf.verify(fit, parts, fitted, tris, data['height_m'])


class BaseFit(unittest.TestCase):
    def test_identity_spec_changes_nothing(self):
        parts, fitted, *_, verdict = run(spec())
        for name in parts:
            np.testing.assert_allclose(fitted[name], parts[name], atol=1e-9)
        self.assertTrue(verdict['passed'], verdict)

    def test_height_is_a_uniform_scale(self):
        parts, fitted, *_ = run(spec(height_m=1.6))
        np.testing.assert_allclose(fitted['Torso'], parts['Torso'] * 1.6, atol=1e-9)

    def test_extreme_ratios_stay_fold_free_grounded_and_closed(self):
        for name in bf.PARAMETERS:
            for value in bf.LIMITS:
                *_, verdict = run(spec(height_m=1.7, ratios={name: value}))
                self.assertTrue(verdict['passed'], (name, value, verdict['failures']))

    def test_measurement_targets_are_met(self):
        parts, _, joints = body()
        base = bf.measure(bf.Fit(bf.Landmarks(parts, joints), {}), parts, joints)
        wanted = {'hip_height_m': base['hip_height_m'] * 1.08, 'waist_width_m': base['waist_width_m'] * 0.9,
                  'shoulder_span_m': base['shoulder_span_m'] * 1.1}
        *_, report, verdict = run(spec(measurements=wanted))
        for key, value in wanted.items():
            self.assertAlmostEqual(report['measurements'][key], value, delta=bf.TOLERANCE_M)
        self.assertAlmostEqual(report['measurements']['height_m'], 1.0, places=6)
        self.assertTrue(verdict['passed'], verdict)

    def test_left_right_stay_mirrored(self):
        _, fitted, *_ = run(spec(ratios={'hip_width': 1.2, 'arm_length': 0.85, 'foot': 1.2}))
        for part in ('Arm', 'Hand', 'Leg', 'Foot'):
            left, right = fitted[part + '_L'], fitted[part + '_R'] * [-1, 1, 1]
            np.testing.assert_allclose(sorted(map(tuple, left.round(7))), sorted(map(tuple, right.round(7))),
                                       atol=1e-6)

    def test_joined_bones_stay_joined(self):
        parts, _, joints = body()
        fit, _ = bf.solve(spec(ratios={'arm_length': 1.2}), parts, joints)
        bones = {'left_arm_joint': (joints['left_arm_joint'], joints['left_forearm_joint']),
                 'left_forearm_joint': (joints['left_forearm_joint'], joints['left_hand_joint'])}
        out = bf.fit_bones(fit, bones)
        np.testing.assert_allclose(out['left_arm_joint'][1], out['left_forearm_joint'][0])

    def test_refusals(self):
        for bad in (spec(base_id='other'), spec(ratios={'head': 2.0}), spec(ratios={'nose': 1.0}),
                    spec(ratios={'leg_length': 1.1}, measurements={'hip_height_m': .5})):
            with self.assertRaises(Exception):
                bf.validate_spec(bad)
        with self.assertRaises(Exception):
            run(spec(measurements={'waist_width_m': 0.9}))

    def test_a_folded_result_is_rejected(self):
        parts, tris, joints = body()
        fit, _ = bf.solve(spec(), parts, joints)
        fitted = dict(parts, Torso=parts['Torso'] * [-1, 1, 1])
        self.assertFalse(bf.verify(fit, parts, fitted, tris, 1.0)['passed'])

    def test_a_detached_shoulder_or_neck_is_rejected(self):
        parts, tris, joints = body()
        fit, _ = bf.solve(spec(), parts, joints)
        for name, offset in (('Arm_L', [0.03, 0, 0]), ('Head', [0, 0, 0.02])):
            fitted = dict(parts, **{name: parts[name] + offset})
            verdict = bf.verify(fit, parts, fitted, tris, 1.0)
            self.assertTrue(any('gap opened' in f for f in verdict['failures']), (name, verdict))

    def test_pinned_hashes_are_well_formed(self):
        for base in bf.APPROVED_BASES.values():
            self.assertRegex(base['sha256'], r'^[0-9a-f]{64}$')


if __name__ == '__main__':
    unittest.main()
