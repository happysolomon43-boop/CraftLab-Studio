"""Path B step 7: rectified crops carry exactly what the photographs saw, the right way round."""
import tempfile
import unittest
from pathlib import Path

import cv2
import numpy as np

from world_engine import place_delight as D
from world_engine import place_visibility as V

from tests.worlds_look import place_fixtures as F
from tests.worlds_look.test_place_overlay import build
from tests.worlds_look.test_place_scene import marks, rect

RED, BLUE = (0, 0, 255), (255, 0, 0)
# Two marks painted on the back wall (y = 4), both inside every view.
LEFT, RIGHT = (-1.6, 4.0, 1.4), (0.6, 4.0, 1.4)


def paint(world):
    """Draw the two marks into the photographs, exactly where a painted wall would put them."""
    for view in world['views']:
        for point, colour in ((LEFT, RED), (RIGHT, BLUE)):
            x, y, z = point
            corners = [(x + dx, y, z + dz) for dx, dz in ((-.15, -.15), (.15, -.15), (.15, .15), (-.15, .15))]
            polygon = F.project(F.POSES[view.frame_idx], corners)[0]
            cv2.fillPoly(view.image, [np.rint(polygon).astype(np.int32)], colour)


def to_world(world, point):
    """Fixture truth to aligned world: alignment recentres and yaws the room."""
    R, t = F.POSES[0]
    camera = world['solved'].cameras[0]
    return camera.R.T @ (R @ np.asarray(point, float) + t - camera.t)


def handoff(world, out, **change):
    w = {**world, **change}
    return D.handoff(w['job'], w['spec'], w['shell'], w['inventory'], w['solved'], w['views'], w['soup'], out)


def texel(world, surface, point):
    frame = surface['frame']
    offset = to_world(world, point) - frame['origin_m']
    width, height = surface['size_px']
    x = offset @ frame['u_axis'] / frame['size_m'][0] * width
    y = (1 - offset @ frame['v_axis'] / frame['size_m'][1]) * height
    return int(x), int(y)


class MeasuredSurfaces(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        cls.root = Path(cls.temp.name)
        openings = [{'id': 'window', 'kind': 'window', 'views': marks((0, 1), rect(4.0, 0.9, 1.5, 0.5, 1.1))}]
        job = F.job(annotations={'openings': openings},
                    light_hints=[{'id': 'sun', 'kind': 'sun', 'direction_world': [0, 0, 2], 'kelvin': 5600}])
        cls.world = build(cls.root, job)
        paint(cls.world)
        cls.record = handoff(cls.world, cls.root / 'out')
        cls.surfaces = {s['id']: s for s in cls.record['surfaces']}
        cls.back = max((s for s in cls.record['surfaces'] if s['kind'] == 'wall'), key=lambda s: -s['frame']['normal'][1])

    def image(self, row):
        return cv2.imread(str(self.root / 'out' / row['path']), cv2.IMREAD_UNCHANGED)

    def test_every_measured_surface_is_rectified_per_view_and_composited(self):
        kinds = sorted(s['kind'] for s in self.record['surfaces'])
        self.assertEqual(kinds, ['floor', 'wall', 'wall'])
        for surface in self.record['surfaces']:
            self.assertGreater(len(surface['views']), 1)
            self.assertGreater(surface['covered_fraction'], 0.3)
            self.assertLessEqual(max(surface['size_px']), D.MAX_TEXTURE_PX)
            image = self.image(surface['composite'])
            self.assertEqual(image.shape, (surface['size_px'][1], surface['size_px'][0], 4))
        self.assertEqual(self.record['lighting_state'], 'captured_lit')

    def test_the_texture_is_upright_and_not_mirrored(self):
        image = self.image(self.back['composite'])
        for point, colour in ((LEFT, RED), (RIGHT, BLUE)):
            x, y = texel(self.world, self.back, point)
            np.testing.assert_allclose(image[y, x, :3], colour, atol=12)
        self.assertLess(texel(self.world, self.back, LEFT)[0], texel(self.world, self.back, RIGHT)[0])
        self.assertLess(texel(self.world, self.back, (0, 4, 2.0))[1], texel(self.world, self.back, (0, 4, 0.5))[1])

    def test_what_no_view_saw_stays_transparent_and_black(self):
        image = self.image(self.back['composite'])
        x, y = texel(self.world, self.back, (1.2, 4.0, 0.8))                    # the middle of the cut window
        self.assertEqual(image[y, x].tolist(), [0, 0, 0, 0])
        self.assertTrue(np.all(image[image[..., 3] == 0] == 0))

    def test_probes_separate_stated_hints_from_the_window_guess(self):
        sun, window = self.record['light_probes']
        self.assertEqual((sun['tag'], sun['direction_world'], sun['kelvin']), ('stated', [0.0, 0.0, 1.0], 5600.0))
        self.assertEqual((window['tag'], window['basis']), ('inferred', 'window_opening'))
        np.testing.assert_allclose(window['position_m'], to_world(self.world, (1.2, 4.0, 0.8)), atol=0.08)
        self.assertLess(np.dot(window['direction_world'], self.back['frame']['normal']), 0)    # out through the wall

    def test_an_occluder_is_cut_out_instead_of_baked_in(self):
        soup = V.scene_soup(self.world['shell'])
        corners = [(-1.9, 3.5, 0), (-1.3, 3.5, 0), (-1.3, 3.5, 2.4), (-1.9, 3.5, 2.4)]
        soup.add('screen', [to_world(self.world, c) for c in corners], [(0, 1, 2), (0, 2, 3)])
        record = handoff(self.world, self.root / 'screened', soup=soup)
        back = next(s for s in record['surfaces'] if s['id'] == self.back['id'])
        self.assertLess(back['covered_fraction'], self.back['covered_fraction'])


class Contracts(unittest.TestCase):
    def test_composite_takes_the_median_of_the_views_that_saw_a_texel(self):
        crops = [np.array([[[v, v, v, 255], [v, v, v, a]]], np.uint8) for v, a in ((10, 255), (200, 0), (30, 255))]
        got = D.composite(crops)
        self.assertEqual(got[0, 0].tolist(), [30, 30, 30, 255])
        self.assertEqual(got[0, 1].tolist(), [20, 20, 20, 255])

    def test_bad_light_hints_are_refused(self):
        for row, message in (({'id': 'a', 'kind': 'sun'}, 'not both'),
                             ({'id': 'a', 'kind': 'fire', 'direction_world': [0, 0, 1]}, 'kind'),
                             ({'id': 'a', 'kind': 'sun', 'direction_world': [0, 0, 0]}, 'zero'),
                             ({'id': 'a', 'kind': 'sun', 'direction_camera': [0, 0, 1], 'frame_idx': 9}, 'solved')):
            with self.assertRaisesRegex(ValueError, message):
                D.light_hints({'light_hints': [row]}, None)

    def test_a_blockout_has_nothing_to_hand_over(self):
        with tempfile.TemporaryDirectory() as temp:
            world = build(temp, F.job(blockout={'size_m': [6, 5], 'height_m': 2.6}),
                          points=F.surface_points()[::6][:30])
            record = handoff(world, Path(temp) / 'out')
            self.assertEqual(record['surfaces'], [])
            self.assertEqual(record['skipped'], [{'id': None, 'reason': 'no_measured_surfaces'}])


if __name__ == '__main__':
    unittest.main()
