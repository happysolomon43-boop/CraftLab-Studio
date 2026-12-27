"""The indexed nearest-surface search must agree with the exhaustive one."""
import unittest

import numpy as np

from rigging_engine.surface_fit import closest
from rigging_engine.surface_index import TriangleIndex
from visual_asset_engine.modeling.topology_transfer import CorrespondenceError, transfer


def sheet(n, z=lambda x, y: 0 * x):
    x, y = np.meshgrid(np.linspace(0, 1, n), np.linspace(0, 1, n))
    v = np.stack([x, y, z(x, y)], axis=-1).reshape(-1, 3)
    f = []
    for j in range(n - 1):
        for i in range(n - 1):
            a = j * n + i
            f += [[a, a + 1, a + n + 1], [a, a + n + 1, a + n]]
    return v, f


class IndexTest(unittest.TestCase):
    def test_matches_exhaustive_search_on_random_triangles(self):
        rng = np.random.default_rng(7)
        for size in (1, 7, 8, 9, 257, 1500):
            triangles = rng.random((size, 1, 3)) + rng.random((size, 3, 3)) * .15
            points = rng.random((600, 3)) * 1.6 - .3
            q, _, _, _ = closest(points, triangles, correspondence=True)
            found, index = TriangleIndex(triangles).nearest(points)
            np.testing.assert_allclose(np.linalg.norm(points - found, axis=1),
                                       np.linalg.norm(points - q, axis=1), atol=1e-9)
            self.assertTrue((index >= 0).all())

    def test_filter_and_radius_match_exhaustive_search(self):
        rng = np.random.default_rng(3)
        triangles = rng.random((400, 1, 3)) + rng.random((400, 3, 3)) * .1
        points = rng.random((300, 3))
        group_t, group_p = rng.integers(0, 3, 400), rng.integers(0, 3, 300)
        q, _, _, ids = closest(points, triangles, correspondence=True,
                               allowed=lambda a, b: group_p[a:b, None] == group_t[None, :])
        found, index = TriangleIndex(triangles).nearest(points, radius=.12,
                                                        allowed=lambda p, t: group_p[p] == group_t[t])
        distance = np.linalg.norm(points - q, axis=1)
        near = distance <= .12
        np.testing.assert_array_equal(index >= 0, near)
        np.testing.assert_allclose(np.linalg.norm(points[near] - found[near], axis=1), distance[near], atol=1e-9)
        self.assertTrue((group_t[index[near]] == group_p[near]).all())

    def test_nothing_eligible_is_reported_with_or_without_radius(self):
        index = TriangleIndex([[[0, 0, 0], [1, 0, 0], [0, 1, 0]]])
        for radius in (None, 10):
            _, found = index.nearest([[0, 0, 0]], radius=radius, allowed=lambda p, t: t < 0)
            self.assertEqual(found[0], -1)

    def test_degenerate_triangle_is_finite(self):
        triangles = [[[0, 0, 0], [1, 0, 0], [2, 0, 0]], [[0, 0, 0], [0, 0, 0], [0, 0, 0]]]
        q, index = TriangleIndex(triangles).nearest([[1.5, 1, 0]])
        np.testing.assert_allclose(q[0], [1.5, 0, 0])
        self.assertEqual(index[0], 0)

    def test_transfer_beyond_the_old_pair_budget(self):
        v, f = sheet(91, lambda x, y: .05 * np.sin(4 * x))        # 16,200 triangles
        t, g = sheet(61, lambda x, y: .05 * np.sin(4 * x))        # 3,721 vertices
        self.assertGreater(len(t) * len(f), 8_000_000)
        spec = {'schema': 'studio-topology-transfer/v1', 'attributes': {}, 'maximum_distance': .01,
                'source': {'vertices': v.tolist(), 'faces': f, 'uvs': None},
                'target': {'vertices': t.tolist(), 'faces': g, 'uvs': None}}
        result = transfer(spec)
        self.assertEqual(len(result['correspondence']), len(t))
        self.assertLess(result['evidence']['maximum_surface_distance'], 1e-3)
        spec['target']['vertices'] = (t + [0, 0, .5]).tolist()
        with self.assertRaisesRegex(CorrespondenceError, 'distance'):
            transfer(spec)
        spec['target']['vertices'] = t.tolist()
        spec['target']['faces'] = [face[::-1] for face in g]      # faces the other way
        with self.assertRaisesRegex(CorrespondenceError, 'matching part and facing'):
            transfer(spec)


if __name__ == '__main__':
    unittest.main()
