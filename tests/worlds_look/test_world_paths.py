"""path_transform lives in the timeline so world scheduling never imports motion runtime."""
import unittest

import numpy as np

from motion_engine import runtime, timeline


class PathTransformTest(unittest.TestCase):
    def test_runtime_reuses_the_timeline_function(self):
        self.assertIs(runtime.path_transform, timeline.path_transform)
        self.assertIs(runtime.path_position, timeline.path_position)

    def test_holds_ends_and_interpolates_optional_channels(self):
        prop = {'pos': [0, 0, 2], 'scale': 3, 'path': [[1, 0, 0, 0], [3, 4, 2, 90, 6, 10, 5]]}
        position, yaw, scale, pitch = timeline.path_transform(prop, 2)
        np.testing.assert_allclose(position, [2, 1, 4])
        self.assertEqual((float(yaw), float(scale), float(pitch)), (45.0, 4.0, 5.0))
        np.testing.assert_allclose(timeline.path_position(prop, 0), [0, 0, 2])
        np.testing.assert_allclose(timeline.path_position(prop, 9), [4, 2, 6])
        self.assertEqual(timeline.path_transform({'pos': [1, 2, 3]}, 5)[1:], (0.0, 1.0, 0.0))


if __name__ == '__main__':
    unittest.main()
