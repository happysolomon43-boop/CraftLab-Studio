"""P08.2: material presets and multi-view delighting, checked against known surfaces."""
import hashlib
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

from look_engine import color as C
from look_engine import materials as M

H, W = 80, 120
PAINT = np.array([0.30, 0.22, 0.14])
STRIPE = np.array([0.05, 0.12, 0.40])


def surface():
    albedo = np.tile(PAINT, (H, W, 1))
    albedo[:, 50:70] = STRIPE
    return albedo


def save_view(path, linear, seen=None):
    seen = np.ones((H, W), bool) if seen is None else seen
    rgba = np.zeros((H, W, 4), np.uint8)
    rgba[..., :3] = np.round(C.linear_to_srgb(np.clip(linear, 0, 1)) * 255)
    rgba[..., 3] = seen * 255
    Image.fromarray(rgba, 'RGBA').save(path)
    return path


def load_linear(path):
    with Image.open(path) as image:
        rgba = np.asarray(image.convert('RGBA'), float) / 255
    return C.srgb_to_linear(rgba[..., :3]), rgba[..., 3] > 0.5


class Delight(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def views(self):
        """Light falls off left to right; each camera exposes differently; one sees a highlight."""
        lit = surface() * np.linspace(1.35, 0.7, W)[None, :, None]
        shiny = lit.copy()
        shiny[20:36, 20:36] += 0.45
        return [save_view(self.root / f'view_{i}.png', linear) for i, linear in
                enumerate((lit, shiny * 1.3, lit * 0.75))]

    def test_paint_survives_and_light_and_highlights_do_not(self):
        record = M.delight(self.views(), None, [], self.root / 'out', name='wall')
        result, seen = load_linear(record['provenance']['delit_uri'])
        self.assertTrue(seen.all())
        luma = result @ np.array(C.LUMA_709)
        before = (surface() * np.linspace(1.35, 0.7, W)[None, :, None]) @ np.array(C.LUMA_709)
        unevenness = lambda row: row.max() / row.min()
        self.assertLess(unevenness(luma[60, :45]), 1 + (unevenness(before[60, :45]) - 1) * 0.6)
        np.testing.assert_allclose(result[20:36, 20:36].mean((0, 1)), result[60:76, 20:36].mean((0, 1)), rtol=0.06)
        stripe, paint = result[:, 55:65].mean((0, 1)), result[:, 30:40].mean((0, 1))
        self.assertGreater(stripe[2] / stripe[0], 4)              # the painted stripe is still blue
        self.assertGreater(paint[0] / paint[2], 1.6)
        self.assertGreater(record['view_gains'][2], record['view_gains'][1])
        self.assertIn('exposure_match+median_of_views', record['provenance']['method'])
        self.assertEqual(len(record['provenance']['observed_uri']), 3)

    def test_a_probed_colour_temperature_is_removed_and_unseen_texels_stay_empty(self):
        cast = np.array(C.kelvin_to_linear_rgb(3000))
        seen = np.zeros((H, W), bool)
        seen[:, :90] = True
        view = save_view(self.root / 'warm.png', np.full((H, W, 3), 0.25) * cast, seen)
        probe = [{'kelvin': 3000, 'direction_world': [0, -1, 0]}]
        record = M.delight([view], None, probe, self.root / 'out', normal=[0, -1, 0])
        result, alpha = load_linear(record['provenance']['delit_uri'])
        self.assertFalse(alpha[:, 95:].any())
        self.assertEqual(float(result[:, 95:].max()), 0.0)
        mean = result[:, :90].mean((0, 1))
        self.assertLess(mean.max() / mean.min(), 1.05)
        self.assertIn('probe_white_balance', record['provenance']['method'])
        self.assertAlmostEqual(record['covered_fraction'], 0.75)

    def test_observations_and_earlier_results_are_never_overwritten(self):
        views = self.views()
        digests = [hashlib.sha256(v.read_bytes()).hexdigest() for v in views]
        M.delight(views, None, [], self.root / 'out')
        with self.assertRaises(FileExistsError):
            M.delight(views, None, [], self.root / 'out')
        self.assertEqual(digests, [hashlib.sha256(v.read_bytes()).hexdigest() for v in views])

    def test_handoff_surfaces_are_hash_checked(self):
        view = save_view(self.root / 'crop.png', surface())
        row = {'image': {'path': 'crop.png', 'sha256': hashlib.sha256(view.read_bytes()).hexdigest()}}
        handoff = {'schema': 'delight-handoff/v1', 'light_probes': [], 'surfaces': [
            {'id': 'north', 'pixels_tag': 'observed', 'frame': {'normal': [0, -1, 0]}, 'views': [row]}]}
        records = M.delight_handoff(handoff, self.root, self.root / 'a')
        self.assertEqual([(r['surface_id'], r['pixels_tag']) for r in records], [('north', 'observed')])
        row['image']['sha256'] = '0' * 64
        with self.assertRaisesRegex(ValueError, 'changed'):
            M.delight_handoff(handoff, self.root, self.root / 'b')


class Presets(unittest.TestCase):
    def test_textile_presets_follow_the_specification(self):
        table = {'cotton': (.86, .0004, 180), 'denim_twill': (.82, .0007, 220), 'knitted_wool': (.94, .0018, 65)}
        for name, (roughness, bump, scale) in table.items():
            spec = M.TEXTILES[name]
            self.assertEqual((spec['roughness'], spec['bump_m'], spec['scale']), (roughness, bump, scale))
        self.assertEqual(M.TEXTILES['silk']['inputs']['Anisotropic'], .75)
        self.assertEqual(M.TEXTILES['leather']['roughness_range'], (.42, .58))
        self.assertEqual(set(M.TEXTILES), {'cotton', 'denim_twill', 'silk', 'knitted_wool', 'leather'})

    def test_more_melanin_means_darker_hair(self):
        tones = [sum(M.melanin_colour(m)) for m in (0.05, 0.3, 0.6, 0.95)]
        self.assertEqual(tones, sorted(tones, reverse=True))
        with self.assertRaises(ValueError):
            M.melanin_colour(1.5)


if __name__ == '__main__':
    unittest.main()
