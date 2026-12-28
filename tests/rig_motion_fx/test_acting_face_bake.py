"""Audit regression: face controls and gaze reach mesh shapes on the actor's cadence."""
import unittest

from motion_engine import acting


def performance():
    rows = []
    for i, frame in enumerate((0, 2, 4)):
        rows.append({"frame": frame, "seconds": frame / 24,
                     "face": {"controls": {"AU12": 0.5 * i, "AU26": 0.8}, "gaze": {"yaw": 16.0, "pitch": -5.0}}})
    return {"samples": rows}


SHAPES = {"mouthSmileLeft", "mouthSmileRight", "jawOpen", "eyeLookOutLeft", "eyeLookInRight"}


class FaceTrackTests(unittest.TestCase):
    def test_controls_and_gaze_become_shape_weights_on_held_frames(self):
        out = acting.face_tracks(performance(), SHAPES)
        self.assertEqual(out["frames"], [0, 2, 4])
        self.assertEqual(out["shapes"]["mouthSmileLeft"], [0.0, 0.5, 1.0])
        self.assertAlmostEqual(out["shapes"]["jawOpen"][0], 0.44)
        self.assertAlmostEqual(out["shapes"]["eyeLookOutLeft"][0], 0.5)
        self.assertNotIn("eyeLookInLeft", out["shapes"])

    def test_a_jaw_bone_or_eye_bones_are_never_doubled_by_shapes(self):
        out = acting.face_tracks(performance(), SHAPES, jaw_bone=True, eye_bones=True)
        self.assertNotIn("jawOpen", out["shapes"])
        self.assertFalse([n for n in out["shapes"] if n.startswith("eyeLook")])
        self.assertEqual(out["eyes"][0], (16.0, -5.0))

    def test_controls_the_mesh_lacks_are_reported(self):
        self.assertEqual(acting.face_tracks(performance(), {"jawOpen"})["skipped"], ["AU12"])


if __name__ == "__main__":
    unittest.main()
