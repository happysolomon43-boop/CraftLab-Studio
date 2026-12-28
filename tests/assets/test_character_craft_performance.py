"""P08.1 facial performance: the control set, coarticulation, eyes, vocals and routing."""
import copy
import math
import unittest

import numpy as np

from rigging_engine import facial as F

ARKIT = sorted({shape for _, shapes in F.CONTROLS.values() for stem in shapes
                for shape in F._shape_names(stem, None)})
PLAN_AUS = ('01 02 04 05 06 07 09 10 12 13 14 15 16 17 18 20 22 23 24 25 26 27 28 34 43 45').split()


def performance(duration=2.0, **extra):
    return {'schema': F.PERFORMANCE_SCHEMA, 'duration': duration, 'blinks': {'mode': 'none'},
            'saccades': False, **extra}


def value(curves, control, at):
    keys = np.array(curves['controls'].get(control, [[0, 0]]))
    return float(np.interp(at, keys[:, 0], keys[:, 1]))


def angle(curves, group, axis, at):
    keys = np.array(curves[group][axis])
    return float(np.interp(at, keys[:, 0], keys[:, 1]))


def speech(*rows):
    return [{'start': a, 'end': b, 'viseme': v} for a, b, v in rows]


class Catalogue(unittest.TestCase):
    def test_the_twenty_six_facs_controls_each_move_something(self):
        self.assertEqual(sorted(F.FACS), sorted('AU' + n for n in PLAN_AUS))
        for name in F.FACS:
            routed = F.route({name: [[0, 1]]}, ARKIT)
            self.assertTrue(routed['shapes'], name)

    def test_sides(self):
        routed = F.route({'AU12_L': [[0, 1]]}, ARKIT)
        self.assertEqual(sorted(routed['shapes']), ['mouthSmileLeft'])
        for bad in ('AU26_L', 'AU99', 'smile'):
            with self.assertRaises(ValueError):
                F.split_control(bad)

    def test_a_bone_channel_replaces_its_shape_so_nothing_is_applied_twice(self):
        shapes_only = F.route({'AU27': [[0, 1]]}, ARKIT)
        self.assertEqual((sorted(shapes_only['shapes']), shapes_only['bones']), (['jawOpen'], {}))
        boned = F.route({'AU27': [[0, 1]]}, ARKIT, ('jaw',))
        self.assertEqual(boned['shapes'], {})
        self.assertEqual(boned['bones']['DEF_jaw']['x'].tolist(), [24.0])
        lids = F.route({'AU45_R': [[0, 0.5]]}, ARKIT, ('lids',))
        self.assertEqual(sorted(lids['bones']), ['DEF_eyelid_lower.R', 'DEF_eyelid_upper.R'])
        self.assertEqual(lids['shapes'], {})

    def test_a_mesh_that_cannot_perform_a_control_is_an_error_not_a_silent_no_op(self):
        with self.assertRaisesRegex(ValueError, 'AU09'):
            F.route({'AU09': [[0, 1]]}, ['jawOpen'])
        self.assertEqual(F.route({'AU09': [[0, 1]]}, ['jawOpen'], strict=False)['skipped'], ['AU09'])

    def test_correctives_follow_the_weaker_partner_and_only_where_authored(self):
        controls = {'AU12': [[0, 0.8]], 'AU06': [[0, 0.3]]}
        self.assertNotIn('corr_smile_cheek', F.route(controls, ARKIT)['shapes'])
        got = F.route(controls, ARKIT + ['corr_smile_cheek'])['shapes']['corr_smile_cheek']
        self.assertAlmostEqual(float(got[0]), 0.3)


class Speech(unittest.TestCase):
    def test_bilabials_close_fully_between_open_vowels(self):
        curves = F.perform(performance(phonemes=speech((0.2, 0.5, 'a'), (0.5, 0.58, 'm'), (0.58, 0.9, 'a'))))
        for at in (0.50, 0.54, 0.58):
            self.assertLess(value(curves, 'AU26', at), 0.01, at)
            self.assertGreater(value(curves, 'AU24', at), 0.74)
        self.assertGreater(value(curves, 'AU26', 0.35), 0.9)
        self.assertLess(value(curves, 'AU24', 0.35), 0.01)

    def test_mouth_shapes_anticipate_their_phoneme(self):
        curves = F.perform(performance(phonemes=speech((0.5, 0.8, 'u')), anticipation=0.05))
        self.assertGreater(value(curves, 'AU18', 0.475), 0.2)
        self.assertLess(value(curves, 'AU18', 0.44), 0.01)
        with self.assertRaisesRegex(ValueError, 'anticipation'):
            F.perform(performance(phonemes=speech((0.5, 0.8, 'u')), anticipation=0.2))

    def test_an_expression_cannot_open_a_bilabial(self):
        curves = F.perform(performance(phonemes=speech((0.6, 0.7, 'm')),
                                       expressions=[{'start': 0.1, 'end': 1.5, 'controls': {'AU26': 0.8}}]))
        self.assertLess(value(curves, 'AU26', 0.65), 0.01)
        self.assertGreater(value(curves, 'AU26', 0.3), 0.7)

    def test_pressed_lips_do_not_cross(self):
        curves = F.perform(performance(expressions=[{'start': 0.3, 'end': 1.2,
                                                     'controls': {'AU24': 1, 'AU10': 1, 'AU28': 1}}]))
        self.assertLess(value(curves, 'AU10', 0.8), 0.01)
        self.assertLessEqual(value(curves, 'AU28', 0.8), 0.51)


class Eyes(unittest.TestCase):
    def test_blink_is_asymmetric_in_time_and_between_eyes(self):
        curves = F.perform(performance(blinks={'mode': 'authored', 'times': [0.5], 'offset_s': 0.03}))
        self.assertAlmostEqual(value(curves, 'AU45_L', 0.555), 1.0, delta=0.02)    # shut after 55 ms
        self.assertAlmostEqual(value(curves, 'AU45_L', 0.578), 1.0, delta=0.02)    # held
        self.assertLess(value(curves, 'AU45_L', 0.5 + 0.212), 0.02)                # open 130 ms later
        self.assertGreater(value(curves, 'AU45_L', 0.63), 0.4)                     # opening is the slow half
        self.assertLess(value(curves, 'AU45_R', 0.53), 0.1)                        # right eye lags 30 ms
        self.assertAlmostEqual(value(curves, 'AU45_R', 0.59), 1.0, delta=0.02)
        with self.assertRaisesRegex(ValueError, 'offset'):
            F.perform(performance(blinks={'mode': 'authored', 'times': [0.5], 'offset_s': 0.2}))

    def test_eyes_lead_the_head_and_the_sum_stays_on_target(self):
        curves = F.perform(performance(gaze=[{'at': 0.5, 'yaw_deg': 30, 'pitch_deg': 0}]))
        self.assertGreater(angle(curves, 'gaze', 'yaw', 0.57), 25)
        self.assertLess(abs(angle(curves, 'head', 'yaw', 0.57)), 0.5)
        self.assertAlmostEqual(angle(curves, 'head', 'yaw', 1.5), 12.0, delta=0.2)
        self.assertAlmostEqual(angle(curves, 'gaze', 'yaw', 1.5) + angle(curves, 'head', 'yaw', 1.5), 30, delta=0.3)

    def test_a_second_look_starts_from_where_the_head_is(self):
        curves = F.perform(performance(gaze=[{'at': 0.3, 'yaw_deg': 40, 'pitch_deg': 0},
                                             {'at': 0.55, 'yaw_deg': -40, 'pitch_deg': 0}]))
        head = np.array(curves['head']['yaw'])
        steps = np.abs(np.diff(np.interp(np.arange(0, 2, 0.005), head[:, 0], head[:, 1])))
        self.assertLess(float(steps.max()), 1.5)          # no snap

    def test_gaze_is_clamped_to_the_eye_range(self):
        curves = F.perform(performance(head_follow=False, gaze=[{'at': 0.2, 'yaw_deg': -80, 'pitch_deg': 50}]))
        self.assertAlmostEqual(angle(curves, 'gaze', 'yaw', 1.0), -32.0, delta=0.2)
        self.assertAlmostEqual(angle(curves, 'gaze', 'pitch', 1.0), 20.0, delta=0.2)

    def test_saccades_and_blinks_are_seeded(self):
        spec = performance(12.0, saccades=True, blinks={'mode': 'auto'}, seed=7)
        first = F.perform(spec)
        self.assertEqual(first, F.perform(copy.deepcopy(spec)))
        self.assertNotEqual(first['gaze'], F.perform({**spec, 'seed': 8})['gaze'])
        yaw = np.array(first['gaze']['yaw'])[:, 1]
        self.assertGreater(float(np.ptp(yaw)), 0.5)
        self.assertLess(float(np.abs(yaw).max()), 3.0)
        self.assertGreaterEqual(len(first['blinks']), 2)


class Vocals(unittest.TestCase):
    def test_every_channel_produces_mouth_motion_only_inside_its_cue(self):
        for kind in F.VOCAL_CHANNELS:
            curves = F.perform(performance(vocal=[{'channel': kind, 'start': 0.5, 'end': 1.5}]))
            self.assertTrue(curves['controls'], kind)
            for name in curves['controls']:
                self.assertLess(value(curves, name, 0.2), 0.01, (kind, name))
                self.assertLess(value(curves, name, 1.9), 0.01, (kind, name))

    def test_pant_is_rhythmic_and_bark_pulses(self):
        for kind, floor in (('pant', 0.25), ('bark', 0.6)):
            curves = F.perform(performance(vocal=[{'channel': kind, 'start': 0.2, 'end': 1.8}]))
            name = 'AU26' if kind == 'pant' else 'AU27'
            samples = [value(curves, name, t) for t in np.arange(0.4, 1.6, 0.01)]
            self.assertGreater(max(samples) - min(samples), floor, kind)

    def test_unknown_channels_and_fields_are_refused(self):
        with self.assertRaisesRegex(ValueError, 'Unknown vocal'):
            F.perform(performance(vocal=[{'channel': 'moo', 'start': 0, 'end': 1}]))
        with self.assertRaisesRegex(ValueError, 'performance'):
            F.perform(performance(mood='happy'))


def action(bones, duration=2.0):
    identity = [[1, 0, 0], [0, 1, 0], [0, 0, 1]]
    return {'schema': 'skeletal-action/v1', 'rig': {'bones': [{'name': b, 'rest_rotation': identity} for b in bones]},
            'frames': [{'time': t, 'rotation_quaternions': {b: [1, 0, 0, 0] for b in bones}, 'missing_bones': []}
                       for t in (0, duration)]}


FACE_BONES = ['head', 'DEF_jaw', 'DEF_eye.L', 'DEF_eye.R', 'DEF_eyelid_upper.L', 'DEF_eyelid_upper.R',
              'DEF_eyelid_lower.L', 'DEF_eyelid_lower.R']


def x_degrees(frame, bone):
    w, x, _, _ = frame['rotation_quaternions'][bone]
    return math.degrees(2 * math.atan2(x, w))


class Bake(unittest.TestCase):
    def test_bones_and_shapes_reach_the_action_without_touching_the_input(self):
        curves = F.perform(performance(phonemes=speech((0.2, 0.6, 'a')),
                                       gaze=[{'at': 0.8, 'yaw_deg': 0, 'pitch_deg': 10}]))
        base = action(FACE_BONES)
        original = copy.deepcopy(base)
        out = F.bake(base, curves, 'Face', ARKIT, ('jaw', 'lids'))
        self.assertEqual(base, original)
        frame = min(out['frames'], key=lambda f: abs(f['time'] - 0.4))
        self.assertAlmostEqual(x_degrees(frame, 'DEF_jaw'), 24 * 0.0 + 14 * 0.95, delta=0.3)
        late = out['frames'][-1]
        self.assertAlmostEqual(x_degrees(late, 'DEF_eye.L'), -10, delta=0.3)          # look up
        self.assertAlmostEqual(x_degrees(late, 'DEF_eyelid_upper.L'), -3, delta=0.2)  # lid follows at 0.3
        shapes = {t['shape'] for t in out['shape_tracks']}
        self.assertNotIn('jawOpen', shapes)
        self.assertIn('mouthLowerDownLeft', shapes)

    def test_missing_face_bones_and_clashing_tracks_are_refused(self):
        curves = F.perform(performance(phonemes=speech((0.2, 0.6, 'a'))))
        with self.assertRaisesRegex(ValueError, 'DEF_jaw'):
            F.bake(action(['head']), curves, 'Face', ARKIT, ('jaw',))
        first = F.bake(action(['head']), curves, 'Face', ARKIT)
        with self.assertRaisesRegex(ValueError, 'conflicts'):
            F.bake(first, curves, 'Face', ARKIT)
        with self.assertRaisesRegex(ValueError, 'ends at'):
            F.bake(action(['head'], 1.0), curves, 'Face', ARKIT)


if __name__ == '__main__':
    unittest.main()
