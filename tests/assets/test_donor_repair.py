import unittest

import numpy as np

from visual_asset_engine.modeling.donor_repair import IndexedTopologyMap, taubin_smooth, zone_weights


def grid(n=9):
    vertices = [[x * 0.1, y * 0.1, 0.0] for y in range(n) for x in range(n)]
    faces = []
    for y in range(n - 1):
        for x in range(n - 1):
            a = y * n + x
            faces += [[a, a + 1, a + n + 1], [a, a + n + 1, a + n]]
    return np.array(vertices), faces


class DonorRepairTest(unittest.TestCase):
    def test_split_corners_weld(self):
        v = [[0, 0, 0], [1, 0, 0], [0, 1, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0]]
        topology = IndexedTopologyMap.build(v, [[0, 1, 2], [3, 4, 5]])
        self.assertEqual(len(topology.positions), 4)
        self.assertEqual(len(topology.edges), 5)

    def test_zones_have_core_feather_and_exterior(self):
        v, f = grid()
        alpha = zone_weights(IndexedTopologyMap.build(v, f), [40], 0.1, 0.2)
        self.assertEqual(alpha[40], 1)
        self.assertEqual(alpha[41], 1)
        self.assertTrue(0 < alpha[42] < 1)
        self.assertEqual(alpha[0], 0)

    def test_smoothing_reduces_spike_and_keeps_exterior_bit_exact(self):
        v, f = grid()
        v[40, 2] = 0.2
        out, alpha = taubin_smooth(v, f, [40], 0.15, 0.15)
        self.assertLess(out[40, 2], 0.15)
        self.assertEqual(np.abs(out[alpha == 0] - v[alpha == 0]).max(), 0.0)
        self.assertEqual(alpha[0], 0)

    def test_split_vertices_stay_coincident(self):
        v, f = grid()
        v[40, 2] = 0.2
        split = np.vstack([v, v[40]])
        faces = [list(face) for face in f]
        next(face for face in faces if 40 in face)[:] = [
            len(v) if i == 40 else i for i in next(face for face in f if 40 in face)]
        out, _ = taubin_smooth(split, faces, [40], 0.15, 0.15)
        np.testing.assert_array_equal(out[40], out[-1])

    def test_bad_input_rejected(self):
        v, f = grid(3)
        with self.assertRaises(ValueError):
            taubin_smooth(v, f, [], 0.1, 0.1)
        with self.assertRaises(ValueError):
            IndexedTopologyMap.build([[np.nan, 0, 0]], [])


if __name__ == '__main__':
    unittest.main()
