"""Path B steps 5-6 against the surveyed room corner."""
import tempfile
import unittest
from pathlib import Path

import numpy as np

from world_engine import place_scene as S
from world_engine import place_solve as P
from world_engine.architecture import compile_shell

from tests.worlds_look import place_fixtures as F


def survey():
    """The fixture room with a denser left wall, so both walls clear the support floor."""
    extra = [(-3.0, y, z) for y in np.linspace(2.7, 3.9, 6) for z in np.linspace(0.3, 2.25, 5)]
    return np.vstack([F.surface_points(), extra])


def run(root, job=None, **observed):
    job = job or F.job()
    observed.setdefault('points', survey())
    observations = F.observation_set(root, **observed)
    views = P.intake(job, observations, root)
    solved, frame = P.align(job, views, P.solve(job, views, observations))
    inventory = S.inventory(job, views, solved, frame, P.coverage(solved))
    return job, views, solved, frame, inventory


def marks(views, corners):
    return {str(v): [F.pixel(v, c) for c in corners] for v in views}


def rect(y, x0, x1, z0, z1):
    return [(x0, y, z0), (x1, y, z0), (x1, y, z1), (x0, y, z1)]


KIT = {'schema': 'kit-asset/v1', 'kit_id': 'panel', 'grid_pitch_m': 1.0, 'height_m': 2.4,
       'sockets': [{'id': i, 'local_pos_m': [x, 0, 0], 'local_normal': [n, 0, 0], 'cardinal_dir': d,
                    'compatible_tags': ['wall']} for i, x, n, d in (('a', -.5, -1, '-X'), ('b', .5, 1, '+X'))],
       'trim_sheet': {'atlas_uri': 'kit/atlas.png', 'strips': [{'id': 's', 'v0': 0, 'v1': 1, 'world_height_m': 1}],
                      'target_px_per_m': 256, 'actual_px_per_m': 256},
       'collider_mesh': 'kit/panel.json', 'mesh_uri': 'kit/panel.json'}


class MeasuredCorner(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        job = F.job(annotations={
            'openings': [{'id': 'door', 'kind': 'door', 'views': marks((0, 1), rect(4.0, -1.5, -0.5, 0.0, 2.0))},
                         {'id': 'window', 'kind': 'window', 'views': marks((1,), rect(4.0, 0.4, 1.2, 1.0, 1.8))}],
            'props': [{'id': 'crate', 'hero': True,
                       'views': {str(v): [F.pixel(v, (0.0, 3.0, 0.0)), F.pixel(v, (0.0, 3.0, 0.5))] for v in (0, 2)}}]})
        cls.job, cls.views, cls.solved, cls.frame, cls.inv = run(Path(cls.temp.name), job)
        cls.spec, cls.kits, cls.faces, cls.notes = S.rebuild(cls.job, cls.inv, cls.solved)
        cls.shell = compile_shell(cls.spec, cls.kits)

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def test_two_perpendicular_walls_and_a_floor_are_observed(self):
        walls = self.inv['walls']
        self.assertEqual(len(walls), 2)
        a, b = (np.array(w['plane']['normal']) for w in walls)
        self.assertAlmostEqual(float(a @ b), 0.0, delta=0.01)
        self.assertEqual([w['tag'] for w in walls] + [self.inv['floor']['tag']], ['observed'] * 3)
        self.assertTrue(all(w['rms_m'] < 0.02 and any(w['corner']) for w in walls))
        self.assertIsNone(self.inv['ceiling'])
        self.assertNotIn('roof', self.spec)          # no lid is invented

    def test_dimensions_are_metric(self):
        lengths = sorted(np.linalg.norm(np.subtract(w['end_m'], w['start_m'])) for w in self.inv['walls'])
        self.assertAlmostEqual(lengths[1], 5.0, delta=0.05)
        for wall in self.inv['walls']:
            self.assertAlmostEqual(wall['top_m'], 2.4, delta=0.05)

    def test_openings_are_cut_where_marked_with_honest_tags(self):
        rows = {o['id']: o for o in self.inv['openings']}
        self.assertEqual((rows['door']['tag'], rows['window']['tag']), ('observed', 'inferred'))
        cut = {o['id']: o for o in self.shell['openings']}
        for name, width, sill, height in (('door', 1.0, 0.0, 2.0), ('window', 0.8, 1.0, 0.8)):
            x0, x1, z0, z1 = cut[name]['rect']
            self.assertAlmostEqual(x1 - x0, width, delta=0.03)
            self.assertAlmostEqual(z0, sill, delta=0.03)
            self.assertAlmostEqual(z1 - z0, height, delta=0.03)

    def test_prop_is_placed_and_sized_from_two_views(self):
        crate = self.inv['props'][0]
        self.assertEqual((crate['tag'], crate['hero']), ('observed', True))
        self.assertAlmostEqual(crate['height_m'], 0.5, delta=0.02)
        self.assertAlmostEqual(crate['pos_m'][2], 0.0, delta=0.02)

    def test_only_supported_twice_seen_vertices_are_stamped(self):
        tags = S.stamp(self.shell, self.inv, self.solved, self.views)
        backed = self.solved.points[self.solved.backed()]
        total = 0
        for obj in self.shell['objects']:
            for k in tags[obj['id']]['observed']:
                vertex = np.array(obj['vertices'][k])
                self.assertLessEqual(np.linalg.norm(backed - vertex, axis=1).min(), self.inv['support_radius_m'])
                total += 1
        self.assertGreater(total, 0)
        self.assertLess(total, sum(len(o['vertices']) for o in self.shell['objects']))

    def test_kits_snap_along_a_wall_with_a_reveal(self):
        long_wall = max(self.faces, key=lambda w: np.linalg.norm(np.subtract(w['end_m'], w['start_m'])))
        job = {**self.job, 'kits': {'panel': KIT}, 'kit_walls': [{'kit_id': 'panel', 'wall': long_wall['id']}]}
        spec, kits, _, _ = S.rebuild(job, self.inv, self.solved)
        bay = compile_shell(spec, kits)['kit_bays'][0]
        self.assertEqual(bay['bays'], 5)
        first = np.array(bay['transform_4x4']) @ (-0.5 * bay['stretch'], 0, 0, 1)
        self.assertAlmostEqual(np.linalg.norm(first[:2] - long_wall['start_m']), S.KIT_REVEAL, delta=1e-4)
        with self.assertRaisesRegex(ValueError, 'Unknown wall'):
            S.rebuild({**job, 'kit_walls': [{'kit_id': 'panel', 'wall': 'wall_9'}]}, self.inv, self.solved)


class Honesty(unittest.TestCase):
    def test_sparse_input_becomes_a_blockout_with_nothing_observed(self):
        with tempfile.TemporaryDirectory() as temp:
            job = F.job(blockout={'size_m': [6, 5], 'height_m': 2.6})
            job, views, solved, _, inv = run(Path(temp), job, points=F.surface_points()[::6][:30])
            self.assertEqual(inv['mode'], 'points_only')
            spec, kits, faces, notes = S.rebuild(job, inv, solved)
            shell = compile_shell(spec, kits)
            tags = S.stamp(shell, inv, solved, views)
            self.assertEqual(sum(len(t['observed']) for t in tags.values()), 0)
            self.assertEqual({t['default'] for t in tags.values()}, {'authored'})
            self.assertEqual({f['tag'] for f in faces}, {'authored'})
            self.assertIn('job_blockout', ' '.join(notes))

    def test_an_estimated_scale_observes_nothing(self):
        with tempfile.TemporaryDirectory() as temp:
            job = F.job(scale={'kind': 'estimated_span', 'span_m': 5.0})
            job, views, solved, _, inv = run(Path(temp), job)
            self.assertEqual({w['tag'] for w in inv['walls']} | {inv['floor']['tag']}, {'inferred'})
            spec, kits, _, _ = S.rebuild(job, inv, solved)
            tags = S.stamp(compile_shell(spec, kits), inv, solved, views)
            self.assertEqual(sum(len(t['observed']) for t in tags.values()), 0)


if __name__ == '__main__':
    unittest.main()
