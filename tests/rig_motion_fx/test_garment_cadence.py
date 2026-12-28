"""Audit regression: a garment on twos holds with its wearer."""
import unittest

from rigging_engine.native_garment import hold_on_cadence


def take(bodies):
    frames = {f: [[float(f), 0.0, 0.0]] for f in range(1, 5)}
    review = {str(f): {"body_geometry_sha256": [b], "geometry_sha256": str(f),
                       "minimum_sampled_normal_clearance": 0.01, "maximum_correction": 0.0}
              for f, b in zip(range(1, 5), bodies)}
    return frames, review


class GarmentCadenceTests(unittest.TestCase):
    def test_held_frames_repeat_the_held_cloth(self):
        frames, review = take("aacc")
        hold_on_cadence(frames, review, 1, 2)
        self.assertEqual([frames[f][0][0] for f in range(1, 5)], [1.0, 1.0, 3.0, 3.0])
        self.assertEqual(review["4"]["geometry_sha256"], "3")

    def test_a_body_that_moves_inside_a_hold_is_refused(self):
        frames, review = take("abcd")
        with self.assertRaises(ValueError):
            hold_on_cadence(frames, review, 1, 2)


if __name__ == "__main__":
    unittest.main()
