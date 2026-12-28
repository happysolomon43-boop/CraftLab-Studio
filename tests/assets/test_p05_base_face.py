"""P08: facial performance on the reusable female base (ARKit shapes, no eye bones)."""
import math
import unittest

import numpy as np

from rigging_engine import facial
from rigging_engine.p05_base import ARKIT_SHAPES, FACE_OBJECTS, perform_on_base

# Head bone pointing up, so bone-local axes differ from armature axes.
REST = [[1, 0, 0], [0, 0, -1], [0, 1, 0]]


def action(duration=2.0):
    rig = {'bones': [{'name': 'head_joint', 'parent': None, 'rest_rotation': REST}]}
    frames = [{'time': t, 'rotation_quaternions': {'head_joint': [1, 0, 0, 0]}, 'missing_bones': []}
              for t in (0.0, duration)]
    return {'schema': 'skeletal-action/v1', 'rig': rig, 'frames': frames}


def spec(yaw=0, pitch=0, **extra):
    row = {'schema': 'face-performance/v1', 'duration': 2.0, 'saccades': False, 'blinks': {'mode': 'none'},
           'gaze': [{'at': 0.2, 'yaw_deg': yaw, 'pitch_deg': pitch}]}
    row.update(extra)
    return row


def value(doc, obj, shape, at=1.8):
    for row in doc.get('shape_tracks', []):
        if (row['object'], row['shape']) == (obj, shape):
            keys = np.array(row['keys'])
            return float(np.interp(at, keys[:, 0], keys[:, 1]))
    return 0.0


def forward(q):
    """Armature-space facing direction after the head's parent-space quaternion."""
    w, x, y, z = q
    r = np.array([[1-2*(y*y+z*z), 2*(x*y-z*w), 2*(x*z+y*w)],
                  [2*(x*y+z*w), 1-2*(x*x+z*z), 2*(y*z-x*w)],
                  [2*(x*z-y*w), 2*(y*z+x*w), 1-2*(x*x+y*y)]])
    rest = np.array(REST, float)
    return rest @ r @ rest.T @ [0.0, -1.0, 0.0]


class BaseFace(unittest.TestCase):
    def test_contract_has_exactly_52_unique_shapes(self):
        self.assertEqual(52, len(set(ARKIT_SHAPES)))
        self.assertEqual(52, len(ARKIT_SHAPES))

    def test_looking_left_uses_out_on_left_eye_and_in_on_right(self):
        doc, _ = perform_on_base(action(), spec(yaw=10))
        for obj in FACE_OBJECTS:
            self.assertGreater(value(doc, obj, 'eyeLookOutLeft'), 0.2)
            self.assertGreater(value(doc, obj, 'eyeLookInRight'), 0.2)
            self.assertEqual(0.0, value(doc, obj, 'eyeLookInLeft'))
            self.assertEqual(0.0, value(doc, obj, 'eyeLookOutRight'))

    def test_looking_down(self):
        doc, _ = perform_on_base(action(), spec(pitch=-10))
        self.assertAlmostEqual(0.4, value(doc, 'Face', 'eyeLookDownLeft'), places=2)
        self.assertEqual(0.0, value(doc, 'Face', 'eyeLookUpLeft'))

    def test_head_and_eyes_together_reach_the_target(self):
        doc, _ = perform_on_base(action(), spec(yaw=30))
        ahead = forward(doc['frames'][-1]['rotation_quaternions']['head_joint'])
        head_yaw = math.degrees(math.atan2(ahead[0], -ahead[1]))
        eye_yaw = value(doc, 'Face', 'eyeLookOutLeft', 2.0) * facial.GAZE_YAW_DEG
        self.assertAlmostEqual(12.0, head_yaw, delta=0.5)
        self.assertAlmostEqual(30.0, head_yaw + eye_yaw, delta=1.0)

    def test_head_pitches_up_not_down(self):
        doc, _ = perform_on_base(action(), spec(pitch=20))
        self.assertGreater(forward(doc['frames'][-1]['rotation_quaternions']['head_joint'])[2], 0.05)

    def test_without_head_turn_eyes_cover_the_whole_angle(self):
        doc, _ = perform_on_base(action(), spec(yaw=24), turn_head=False)
        self.assertAlmostEqual(0.75, value(doc, 'Face', 'eyeLookOutLeft', 2.0), places=2)
        self.assertEqual([1, 0, 0, 0], doc['frames'][-1]['rotation_quaternions']['head_joint'])

    def test_face_and_head_stay_in_lockstep(self):
        doc, report = perform_on_base(action(), spec(expressions=[
            {'start': 0.3, 'end': 1.5, 'controls': {'AU12': 1.0, 'AU45': 0.5}}]))
        rows = {obj: {r['shape']: r['keys'] for r in doc['shape_tracks'] if r['object'] == obj}
                for obj in FACE_OBJECTS}
        self.assertEqual(rows['Face'], rows['Head'])
        self.assertIn('mouthSmileLeft', rows['Face'])
        self.assertEqual(report['shape_tracks'], len(doc['shape_tracks']))

    def test_unsupported_control_is_reported_and_input_untouched(self):
        source = action()
        _, report = perform_on_base(source, spec(phonemes=[{'start': 0.2, 'end': 0.6, 'phoneme': 'L'}]))
        self.assertEqual(['tongue_tip'], report['skipped_controls'])
        self.assertNotIn('shape_tracks', source)

    def test_bilabial_closes_the_lips(self):
        doc, _ = perform_on_base(action(), spec(phonemes=[
            {'start': 0.2, 'end': 0.6, 'phoneme': 'AA'}, {'start': 0.6, 'end': 0.8, 'phoneme': 'M'}]))
        self.assertGreater(value(doc, 'Face', 'jawOpen', 0.4), 0.3)
        self.assertLess(value(doc, 'Face', 'jawOpen', 0.7), 0.02)


if __name__ == '__main__':
    unittest.main()
