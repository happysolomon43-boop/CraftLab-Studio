"""Path B step 8: sight lines, the observed-stamp audit and the overlay measurements."""
import copy
import tempfile
import unittest
from pathlib import Path

import cv2
import numpy as np

from world_engine import place_overlay as O
from world_engine import place_scene as S
from world_engine import place_visibility as V
from world_engine.architecture import compile_shell

from tests.worlds_look import place_fixtures as F
from tests.worlds_look.test_place_scene import marks, rect, run

SQUARE = [(-1, -1, 0), (1, -1, 0), (1, 1, 0), (-1, 1, 0)]


def build(root, job=None, **observed):
    job, views, solved, frame, inventory = run(Path(root), job, **observed)
    spec, kits, _, _ = S.rebuild(job, inventory, solved)
    shell = compile_shell(spec, kits)
    soup = V.scene_soup(shell, props=inventory['props'])
    stamps = S.stamp(shell, inventory, solved, views, soup)
    return dict(job=job, views=views, solved=solved, inventory=inventory, spec=spec, shell=shell, soup=soup,
                stamps=stamps)


def verify(world, out, **change):
    w = {**world, **change}
    return O.verify(w['job'], w['spec'], w['shell'], w['inventory'], w['stamps'], w['solved'], w['views'],
                    w['soup'], out)


class Geometry(unittest.TestCase):
    def setUp(self):
        self.soup = V.Soup()
        self.soup.add('square', SQUARE, [(0, 1, 2), (0, 2, 3)])

    def test_a_triangle_blocks_only_what_is_behind_it(self):
        points = [(0, 0, -1), (0.2, 0.1, 0.0), (0, 0, 0.5), (3, 0, -1)]
        clear = V.unobstructed((0, 0, 2), points, self.soup.triangles)
        self.assertEqual(clear.tolist(), [False, True, True, True])     # behind, on it, in front, past it
        self.assertFalse(V.unobstructed((0, 0, 2), [(0, 0, -2)], self.soup.triangles)[0])   # shared edge

    def test_rasterized_depth_and_coverage_are_exact(self):
        K = np.array([[100.0, 0, 49.5], [0, 100.0, 49.5], [0, 0, 1]])
        depth, ids = V.rasterize(K, np.diag([1.0, -1.0, -1.0]), np.array([0.0, 0.0, 4.0]), (100, 100), self.soup)
        self.assertAlmostEqual(float(depth[50, 50]), 4.0, delta=1e-9)
        self.assertEqual(int(ids[50, 50]), 0)
        self.assertEqual(int(ids[0, 0]), -1)
        self.assertAlmostEqual((ids == 0).sum(), 50 * 50, delta=101)      # 2 m at 4 m and f=100

    def test_triangles_through_the_near_plane_are_clipped_not_dropped(self):
        soup = V.Soup()
        soup.add('floor', [(-5, -1, -5), (5, -1, -5), (0, -1, 5)], [(0, 1, 2)])
        K = np.array([[50.0, 0, 31.5], [0, 50.0, 31.5], [0, 0, 1]])
        depth, ids = V.rasterize(K, np.diag([1.0, -1.0, 1.0]), np.zeros(3), (64, 64), soup)
        self.assertGreater((ids == 0).sum(), 100)
        self.assertTrue(np.all(depth[ids == 0] >= V.NEAR_M - 1e-9))

    def test_point_to_triangle_distance(self):
        got = V.point_triangle_distance([(0, 0, 0.5), (2, 0, 0), (0.3, -0.2, -0.25)], self.soup.triangles)
        np.testing.assert_allclose(got, [0.5, 1.0, 0.25], atol=1e-9)


class Audit(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        cls.world = build(cls.temp.name)

    def audit(self, stamps, soup=None):
        w = self.world
        return O.audit_observed(w['shell'], stamps, w['inventory'], w['solved'], w['views'], soup or w['soup'])

    def test_honest_stamps_pass(self):
        got = self.audit(self.world['stamps'])
        self.assertGreater(got['observed_vertices'], 0)
        self.assertEqual(got['uncalibrated_observed_verts'], 0, got['reasons'])

    def test_claiming_every_vertex_is_caught_with_reasons(self):
        greedy = copy.deepcopy(self.world['stamps'])
        for obj in self.world['shell']['objects']:
            greedy[obj['id']]['observed'] = list(range(len(obj['vertices'])))
        got = self.audit(greedy)
        self.assertGreater(got['uncalibrated_observed_verts'], 0)
        self.assertIn('off_measured_plane', got['reasons'])

    def test_something_in_the_way_revokes_observed(self):
        soup = V.scene_soup(self.world['shell'])
        y = max(c.centre[1] for c in self.world['solved'].cameras.values()) + 0.02   # right before the lenses
        soup.add('screen', [(-40, y, -9), (40, y, -9), (40, y, 20), (-40, y, 20)], [(0, 1, 2), (0, 2, 3)])
        hidden = S.stamp(self.world['shell'], self.world['inventory'], self.world['solved'], self.world['views'],
                         soup)
        self.assertGreater(sum(len(t['observed']) for t in self.world['stamps'].values()), 0)
        self.assertEqual(sum(len(t['observed']) for t in hidden.values()), 0)
        got = self.audit(self.world['stamps'], soup)
        self.assertIn('not_seen_by_two_calibrated_views', got['reasons'])

    def test_stamps_for_another_shell_are_refused(self):
        with self.assertRaisesRegex(ValueError, 'does not have'):
            self.audit({'wall_99': {'observed': [0]}})
        wall = self.world['shell']['objects'][0]
        with self.assertRaisesRegex(ValueError, 'not vertices'):
            self.audit({wall['id']: {'observed': [len(wall['vertices'])]}})


class Overlays(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        root = Path(cls.temp.name)
        back = rect(4.0, -3.0, 2.0, 0.0, 2.4)
        cls.world = build(root, F.job(annotations={'silhouettes': [
            {'id': 'back_wall', 'element': 'wall', 'views': marks((1,), back)}]}))
        cls.report = verify(cls.world, root / 'out/overlays')
        cls.root = root

    def test_passes_with_matched_and_oblique_images_on_disk(self):
        report = self.report
        self.assertTrue(report['passed'])
        self.assertEqual(report['uncalibrated_observed_verts'], 0)
        self.assertEqual([m['view'] for m in report['matched']], [0, 1, 2])
        self.assertEqual([o['angle_deg'] for o in report['oblique']], [35.0, -35.0])
        self.assertEqual(len(report['overlays']), 5)
        for row in report['overlays']:
            image = cv2.imread(str(self.root / 'out' / row['path']))
            self.assertEqual(image.shape, (F.SIZE[1], F.SIZE[0], 3))
        self.assertLess(report['rms_reproj_px'], 0.6)

    def test_marked_outline_of_the_true_wall_scores_high(self):
        row, = self.report['silhouettes']
        self.assertEqual(row['target'].split('_')[0], 'wall')
        self.assertGreater(row['iou'], 0.95)
        self.assertEqual(self.report['silhouette_iou'], row['iou'])

    def test_the_model_agrees_with_the_evidence_from_the_side(self):
        for row in self.report['oblique']:
            self.assertLess(row['in_front_fraction'], 0.02)
            self.assertGreater(row['evidence_points']['on_surface'], 80)
        self.assertLess(self.report['evidence_distance_m']['p95'], 0.04)
        self.assertEqual([w for w in self.report['warnings'] if 'front' in w], [])

    def test_a_wall_built_too_far_away_is_reported(self):
        shell = copy.deepcopy(self.world['shell'])
        normals = {w['id']: np.array(w['plane']['normal']) for w in self.world['inventory']['walls']}
        for obj in shell['objects']:
            if obj['id'] in normals:
                obj['vertices'] = (np.array(obj['vertices']) - 0.4 * normals[obj['id']]).tolist()
        empty = {name: {**row, 'observed': []} for name, row in self.world['stamps'].items()}
        report = verify(self.world, self.root / 'moved/overlays', shell=shell, soup=V.scene_soup(shell),
                        stamps=empty)
        self.assertGreater(max(o['in_front_fraction'] for o in report['oblique']), 0.3)
        self.assertGreater(report['evidence_distance_m']['p95'], 0.3)
        self.assertLess(report['silhouette_iou'], self.report['silhouette_iou'])
        self.assertTrue(any('in front' in w for w in report['warnings']))

    def test_no_outline_means_no_silhouette_number(self):
        job = {k: v for k, v in self.world['job'].items() if k != 'annotations'}
        report = verify(self.world, self.root / 'plain/overlays', job=job)
        self.assertIsNone(report['silhouette_iou'])
        self.assertTrue(any('not measured' in w for w in report['warnings']))


class OpeningsAndSparse(unittest.TestCase):
    def test_cut_openings_reproject_onto_their_marks(self):
        with tempfile.TemporaryDirectory() as temp:
            door = rect(4.0, -1.5, -0.5, 0.0, 2.0)
            world = build(temp, F.job(annotations={'openings': [
                {'id': 'door', 'kind': 'door', 'views': marks((0, 1), door)}]}))
            report = verify(world, Path(temp) / 'out/overlays')
            self.assertEqual([r['view'] for r in report['openings']], [0, 1])
            for row in report['openings']:
                self.assertGreater(row['outline_iou'], 0.97)
                self.assertLess(row['corner_rms_px'], 4.0)
            # wall evidence inside the doorway is set aside, not reported as a misplaced wall
            self.assertGreater(report['evidence_distance_m']['inside_openings'], 0)
            self.assertLess(report['evidence_distance_m']['p95'], 0.04)
            self.assertEqual([w for w in report['warnings'] if 'front' in w or 'p95' in w], [])

    def test_a_blockout_claims_nothing_and_still_draws(self):
        with tempfile.TemporaryDirectory() as temp:
            world = build(temp, F.job(blockout={'size_m': [6, 5], 'height_m': 2.6}),
                          points=F.surface_points()[::6][:30])
            report = verify(world, Path(temp) / 'out/overlays')
            self.assertTrue(report['passed'])
            self.assertEqual(report['observed_vertices'], 0)
            self.assertIsNone(report['evidence_distance_m']['p95'])
            self.assertEqual(len(report['overlays']), 5)


if __name__ == '__main__':
    unittest.main()
