import unittest
from types import SimpleNamespace as NS

import numpy as np

from director_engine.creative.breakdown import SUPPORTED_MEDIUMS
from look_engine import styles as S


class StylePlanTest(unittest.TestCase):
    def test_every_supported_medium_maps_to_its_builders(self):
        plans = {name: S.style_plan_from_profile(profile) for name, profile in SUPPORTED_MEDIUMS.items()}
        self.assertEqual({n for n, p in plans.items() if p['shading'] == 'cel'}, {'cel', 'painterly_npr'})
        self.assertEqual({n: p['contour'] for n, p in plans.items() if p['contour']},
                         {'cel': 'inverted_hull', 'hybrid_2d_25d': 'lineart'})
        self.assertEqual({n for n, p in plans.items() if p['allow_standard_2d']}, {'hybrid_2d_25d'})
        self.assertEqual(plans['cel']['width_px'], 2.0)          # the authored ink thickness
        self.assertEqual(plans['painterly_npr']['grain'], 0.3)

    def test_explicit_linework_settings_win(self):
        plan = S.style_plan_from_profile({'shading_model': 'ink_hatch', 'linework': {
            'enabled': True, 'method': 'line_art', 'width_px': 2.4, 'crease_deg': 150}})
        self.assertEqual((plan['contour'], plan['width_px'], plan['crease_deg']), ('lineart', 2.4, 150.0))
        self.assertIsNotNone(plan['hatching'])
        with self.assertRaises(ValueError):
            S.style_plan_from_profile(None)


class BuilderInputTest(unittest.TestCase):
    def test_band_rules(self):
        self.assertEqual(len(S.validate_bands(S.CEL_BANDS)), 3)
        for bad in ([(0.0, 1.0)], [(0.1, 0.4), (0.5, 1.0)], [(0.0, 0.4), (0.0, 1.0)], [(0.0, 0.4), (1.0, 1.0)],
                    [(0.0, 0.4), (0.5, 2.0)]):
            with self.assertRaises(ValueError):
                S.validate_bands(bad)

    def test_pixel_size_follows_sensor_fit_and_projection(self):
        camera = NS(type='PERSP', sensor_fit='AUTO', sensor_width=36.0, sensor_height=24.0, lens=50.0,
                    ortho_scale=2.0)
        self.assertAlmostEqual(S.pixel_size_per_metre(camera, (1920, 1080)), 36 / 50 / 1920)
        self.assertAlmostEqual(S.pixel_size_per_metre(camera, (1080, 1920)), 36 / 50 / 1920)
        camera.sensor_fit = 'VERTICAL'
        self.assertAlmostEqual(S.pixel_size_per_metre(camera, (1920, 1080)), 24 / 50 / 1080)
        camera.type = 'ORTHO'
        self.assertAlmostEqual(S.pixel_size_per_metre(camera, (400, 200)), 2.0 / 400)


def moving_square(frames=24, *, texture_follows, size=64):
    """A textured square drifting right by one pixel a frame, with exact motion vectors."""
    rng = np.random.default_rng(3)
    pattern = rng.random((size, size + frames))
    images, vectors, masks = [], [], []
    for index in range(frames):
        mask = np.zeros((size, size), bool)
        mask[16:48, 8 + index:40 + index] = True
        source = pattern[:, frames - index:frames - index + size] if texture_follows else pattern[:, :size]
        images.append(np.repeat((source * mask)[..., None], 3, axis=2))
        vectors.append(np.dstack([np.full((size, size), -1.0), np.zeros((size, size))]))
        masks.append(mask)
    return images, vectors, masks


class StabilityMeasureTest(unittest.TestCase):
    def test_a_pattern_stuck_to_the_surface_passes(self):
        report = S.verify_temporal_stability(*moving_square(texture_follows=True))
        self.assertTrue(report.passed, report)
        self.assertLess(report.luminance_rms, 1e-6)
        self.assertEqual(report.to_dict()['frames'], 24)

    def test_a_pattern_stuck_to_the_screen_fails(self):
        report = S.verify_temporal_stability(*moving_square(texture_follows=False))
        self.assertFalse(report.passed)
        self.assertGreater(report.luminance_rms, S.FLICKER_MAX_RMS)

    def test_a_short_or_misaligned_proof_is_refused(self):
        with self.assertRaises(ValueError):
            S.verify_temporal_stability(*moving_square(8, texture_follows=True))
        images, vectors, masks = moving_square(texture_follows=True)
        with self.assertRaises(ValueError):
            S.verify_temporal_stability(images, vectors[:-1], masks)


if __name__ == '__main__':
    unittest.main()
