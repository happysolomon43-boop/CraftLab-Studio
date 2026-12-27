"""P07.3 Path B steps 1-4: intake, camera solve, gravity/scale lock and the sparse gate."""
import tempfile
import unittest
from pathlib import Path

import cv2
import numpy as np

from world_engine import place_solve as P

from tests.worlds_look import place_fixtures as F


def run(root, job=None, **observation_options):
    observations = F.observation_set(root, **observation_options)
    job = job or F.job()
    views = P.intake(job, observations, root)
    solved = P.solve(job, views, observations)
    return job, views, solved


class Intake(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_the_upstream_validator_runs_and_changed_frames_are_refused(self):
        observations, calls = F.observation_set(self.root), []
        P.intake(F.job(), observations, self.root, validator=calls.append)
        self.assertEqual(calls, [observations])
        (self.root / 'intake/frames/000001.png').write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError, 'changed since intake'):
            P.intake(F.job(), observations, self.root)

    def test_bad_jobs_are_refused(self):
        observations = F.observation_set(self.root)
        for change, message in (({'views': [{'frame_idx': 0}]}, 'views'),
                                ({'views': [{'frame_idx': 0}, {'frame_idx': 0}]}, 'Duplicate'),
                                ({'views': [{'frame_idx': 0}, {'frame_idx': 9}]}, 'not in the ObservationSet'),
                                ({'solver': 'magic'}, 'solver'),
                                ({'dynamic_actors': ['nobody']}, 'No masks')):
            with self.subTest(message), self.assertRaisesRegex(ValueError, message):
                P.intake(F.job(**change), observations, self.root)

    def test_dynamic_actor_pixels_never_reach_the_solve(self):
        mask = np.zeros((F.SIZE[1], F.SIZE[0]), np.uint8)
        mask[:, 480:] = 255                              # an actor filling the right half of frame 0
        job, views, solved = run(self.root, F.job(dynamic_actors=['lead']), masks=[(0, 'lead', mask)])
        self.assertGreater(views[0].excluded_fraction, 0.49)
        self.assertGreater(solved.rejected['masked_observations'], 10)
        for observed in solved.pixels:
            if 0 in observed:
                self.assertLess(observed[0][0], 480)

    def test_unknown_and_ambiguous_mask_values_are_excluded_unless_unknown_is_kept(self):
        mask = np.zeros((F.SIZE[1], F.SIZE[0]), np.uint8)
        mask[:100], mask[-100:] = 64, 128
        observations = F.observation_set(self.root, masks=[(0, 'lead', mask)])
        strict = P.intake(F.job(), observations, self.root)[0]
        loose = P.intake(F.job(keep_unknown=True), observations, self.root)[0]
        self.assertFalse(strict.allows((10, 10)))
        self.assertTrue(loose.allows((10, 10)))
        self.assertFalse(loose.allows((10, F.SIZE[1] - 10)))


class SolveAndAlign(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.job, cls.views, solved = run(Path(temp.name))
        cls.raw = solved
        cls.solved, cls.frame = P.align(cls.job, cls.views, solved)

    def test_world_is_metric_z_up_with_ground_at_zero(self):
        self.assertEqual((self.frame['up_tag'], self.frame['scale_tag'], self.frame['ground_observed']),
                         ('stated', 'stated', True))
        for i, camera in self.solved.cameras.items():
            self.assertAlmostEqual(float(camera.centre[2]), 1.6, delta=0.02)
        spread = np.linalg.norm(self.solved.cameras[0].centre - self.solved.cameras[2].centre)
        self.assertAlmostEqual(float(spread), float(np.linalg.norm(np.subtract(F.CENTRES[2], F.CENTRES[0]))), 6)
        floor = self.solved.points[np.abs(self.solved.points[:, 2]) < 0.05]
        self.assertGreater(len(floor), 30)

    def test_points_land_on_the_true_surfaces_after_alignment(self):
        estimated = np.array([self.solved.cameras[i].centre for i in range(3)])
        truth = np.array(F.CENTRES, float)
        u, _, vt = np.linalg.svd((estimated - estimated.mean(0)).T @ (truth - truth.mean(0)))
        rotation = (u @ np.diag([1, 1, np.sign(np.linalg.det(u @ vt))]) @ vt).T
        moved = (self.solved.points - estimated.mean(0)) @ rotation.T + truth.mean(0)
        known = F.surface_points()
        error = np.array([np.linalg.norm(known - p, axis=1).min() for p in moved])
        self.assertLess(float(np.median(error)), 0.02)
        self.assertLess(float(error.max()), 0.12)

    def test_reprojection_is_preserved_by_alignment_and_points_are_backed(self):
        before = [max(e.values()) for e in self.raw.errors()]
        after = [max(e.values()) for e in self.solved.errors()]
        np.testing.assert_allclose(before, after, atol=1e-6)
        self.assertGreater(self.solved.backed().mean(), 0.95)
        stats = P.coverage(self.solved)
        self.assertTrue(stats['sufficient'])
        self.assertGreater(stats['inliers'], 100)
        self.assertLess(stats['rms_reproj_px'], 0.6)

    def test_uncalibrated_cameras_back_nothing(self):
        with tempfile.TemporaryDirectory() as temp:
            _, _, solved = run(Path(temp), method='fallback_prior')
            self.assertFalse(solved.backed().any())

    def test_every_scale_anchor_agrees(self):
        a, b = (-3.0, 4.0, 0.0), (-3.0, 4.0, 2.4)
        anchors = ({'kind': 'known_distance', 'distance_m': 2.4,
                    'a': {'0': F.pixel(0, a), '2': F.pixel(2, a)}, 'b': {'0': F.pixel(0, b), '2': F.pixel(2, b)}},
                   {'kind': 'camera_height', 'frame_idx': 1, 'height_m': 1.6})
        expected = self.frame['metres_per_solve_unit']
        for scale in anchors:
            with self.subTest(scale['kind']):
                _, frame = P.align(F.job(scale=scale), self.views, self.raw_copy())
                self.assertAlmostEqual(frame['metres_per_solve_unit'], expected, delta=expected * 0.02)
        _, frame = P.align(F.job(scale={'kind': 'estimated_span', 'span_m': 5.0}), self.views, self.raw_copy())
        self.assertEqual(frame['scale_tag'], 'inferred')

    def raw_copy(self):
        return P.replace(self.raw, notes=[])

    def test_vanishing_point_and_line_gravity(self):
        camera = self.raw.cameras[0]
        up = camera.R.T @ (F.POSES[0][0] @ (0, 0, 1.0))
        vp = F.K @ (F.POSES[0][0] @ (0, 0, 1.0))
        job = F.job(gravity={'kind': 'vertical_vanishing_point', 'frame_idx': 0,
                             'vp_px': [float(vp[0] / vp[2]), float(vp[1] / vp[2])]})
        got, tag, method = P.gravity(job, self.views, self.raw_copy())
        self.assertEqual((tag, method), ('stated', 'vertical_vanishing_point'))
        self.assertGreater(float(got @ up), 0.9999)

        views = []
        for view, pose in zip(self.views, F.POSES):
            image = np.full_like(view.image, 90)
            for x in np.linspace(-2.6, 1.6, 9):
                ends = F.project(pose, [(x, 4.0, 0.1), (x, 4.0, 2.4)])[0].astype(int)
                cv2.line(image, tuple(map(int, ends[0])), tuple(map(int, ends[1])), (240, 240, 240), 3)
            views.append(P.View(view.frame_idx, image, None, view.sha256, view.camera_id))
        got, tag, method = P.gravity(F.job(gravity={'kind': 'auto'}), views, self.raw_copy())
        self.assertEqual((tag, method), ('inferred', 'vertical_lines'))
        self.assertGreater(float(got @ up), 0.9995)


class SparseEvidence(unittest.TestCase):
    def test_under_35_inliers_fails_the_gate(self):
        with tempfile.TemporaryDirectory() as temp:
            job, views, solved = run(Path(temp), points=F.surface_points()[::6])
            solved, _ = P.align(job, views, solved)
            stats = P.coverage(solved)
            self.assertLess(stats['inliers'], P.MIN_INLIERS)
            self.assertFalse(stats['sufficient'])

    def test_featureless_views_are_an_empty_solve_not_an_error(self):
        image = np.full((240, 320, 3), 100, np.uint8)
        views = [P.View(i, image, None, '0' * 64) for i in range(3)]
        solved = P.solve_local_sfm({'place_id': 'blank'}, views)
        self.assertEqual((len(solved.points), solved.cameras), (0, {}))
        self.assertIn('No multi-view solution', solved.notes[0])


if __name__ == '__main__':
    unittest.main()
