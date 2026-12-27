import unittest

import numpy as np

from visual_asset_engine.uv_pack import chart_texels, pack_triangles, texel_uvs


def sphere(rows=12, cols=24):
    v, f = [], []
    for r in range(1, rows):
        a = np.pi * r / rows
        for c in range(cols):
            b = 2 * np.pi * c / cols
            v.append((np.sin(a) * np.cos(b), np.sin(a) * np.sin(b), np.cos(a)))
    for r in range(rows - 2):
        for c in range(cols):
            a, b = r * cols + c, r * cols + (c + 1) % cols
            f += [(a, a + cols, b + cols), (a, b + cols, b)]
    return np.array(v), np.array(f)


def mixed():
    rng = np.random.default_rng(7)
    v = rng.random((90, 3)) * [3, 1, .05]
    f = np.arange(90).reshape(30, 3)
    return v, f


class PackTests(unittest.TestCase):
    def assert_valid(self, v, f, resolution):
        charts = pack_triangles(v, f, resolution)
        self.assertEqual(charts.shape, (len(f), 3, 2))
        uv = texel_uvs(charts, resolution)
        self.assertTrue(((uv >= 0) & (uv <= 1)).all())
        owner = np.full((resolution, resolution), -1)
        for i, chart in enumerate(charts):
            xs, ys, bary, _ = chart_texels(chart, resolution)
            self.assertTrue((owner[ys, xs] == -1).all(), f'chart {i} overlaps another, bleed included')
            owner[ys, xs] = i
            np.testing.assert_allclose(bary.sum(axis=1), 1)
        return charts

    def test_no_overlap_including_bleed(self):
        for v, f in (sphere(), mixed()):
            for resolution in (256, 512, 1024):
                self.assert_valid(v, f, resolution)

    def test_shape_and_density_are_preserved(self):
        v, f = sphere()
        charts = self.assert_valid(v, f, 1024)
        lengths = lambda t: np.linalg.norm(np.roll(t, -1, axis=1) - t, axis=2)
        ratio = lengths(charts) / lengths(v[f])
        np.testing.assert_allclose(ratio, np.median(ratio), rtol=1e-6)

    def test_front_faces_are_not_mirrored(self):
        v, f = mixed()
        uv = texel_uvs(pack_triangles(v, f, 512), 512)
        a, b = uv[:, 1] - uv[:, 0], uv[:, 2] - uv[:, 0]
        self.assertTrue((a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0] > 0).all())

    def test_interlocking_fills_well_over_half(self):
        v, f = sphere()
        charts = pack_triangles(v, f, 1024)
        a, b = charts[:, 1] - charts[:, 0], charts[:, 2] - charts[:, 0]
        fill = np.abs(a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0]).sum() / 2 / 1024 ** 2
        self.assertGreater(fill, .6)

    def test_resolution_too_small_and_degenerate_fail(self):
        v, f = sphere(40, 80)
        with self.assertRaisesRegex(ValueError, 'Insufficient atlas resolution'):
            pack_triangles(v, f, 128)
        with self.assertRaisesRegex(ValueError, 'Degenerate'):
            pack_triangles([[0, 0, 0]] * 3, [[0, 1, 2]], 128)

    def test_sliver_still_gets_texels(self):
        charts = pack_triangles([[0, 0, 0], [1, 0, 0], [.5, 1e-6, 0], [0, 1, 0], [1, 1, 0], [0, 2, 0]],
                                [[0, 1, 2], [3, 4, 5]], 256)
        self.assertGreater(chart_texels(charts[0], 256)[3].sum(), 0)


if __name__ == '__main__':
    unittest.main()
