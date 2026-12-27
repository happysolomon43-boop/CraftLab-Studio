"""Path B start to finish: tracked and self-solved inputs, atomic output and fail-closed publication."""
import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

from world_engine import place_pipeline as L
from world_engine import place_scene as S
from world_engine import place_solve as P
from world_engine.world_project import build_inputs

from tests.worlds_look import place_fixtures as F
from tests.worlds_look import place_render as R
from tests.worlds_look.test_place_scene import KIT, survey

ROOT = Path(__file__).resolve().parents[2]


def surveyed(root, **job_extra):
    observations = F.observation_set(root, points=job_extra.pop('points', survey()))
    return F.job(**job_extra), observations


def digest(folder):
    return json.loads((folder / L.REPORT_NAME).read_text())['artifacts']


class Surveyed(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        cls.root = Path(cls.temp.name)
        cls.job, cls.observations = surveyed(cls.root)
        cls.report = L.reconstruct(cls.job, cls.observations, cls.root)
        cls.out = cls.root / 'places/corner'

    def test_writes_every_artifact_with_its_hash(self):
        self.assertTrue(self.report['passed'])
        self.assertEqual(self.report['mode'], 'measured')
        for name in ('cameras.json', 'scene_inventory.json', 'world_shell.json', 'vertex_tags.json',
                     'delight_handoff.json', 'verification.json', L.PROJECT_NAME, 'overlays/oblique_plus.png'):
            self.assertIn(name, self.report['artifacts'])
        for name, expected in self.report['artifacts'].items():
            self.assertEqual(hashlib.sha256((self.out / name).read_bytes()).hexdigest(), expected, name)
        handoff = json.loads((self.out / 'delight_handoff.json').read_text())
        for surface in handoff['surfaces']:
            self.assertIn(surface['composite']['path'], self.report['artifacts'])

    def test_the_world_project_is_what_publication_consumes(self):
        bible, root, inputs = build_inputs(self.out / L.PROJECT_NAME)
        self.assertEqual((bible['world_id'], root), ('corner', self.out.resolve()))
        self.assertEqual(len(inputs['shell']['objects']), self.report['counts']['walls'] + 1)

    def test_a_second_run_reproduces_every_byte_and_replaces_the_first(self):
        first = digest(self.out)
        (self.out / 'stale.txt').write_text('left over')
        L.reconstruct(self.job, self.observations, self.root)
        self.assertEqual(digest(self.out), first)
        self.assertFalse((self.out / 'stale.txt').exists())
        self.assertEqual([p.name for p in (self.root / 'places').iterdir()], ['corner'])

    def test_a_folder_it_did_not_write_is_never_replaced(self):
        mine = self.root / 'precious'
        mine.mkdir()
        (mine / 'notes.txt').write_text('keep me')
        with self.assertRaisesRegex(ValueError, 'not an earlier place reconstruction'):
            L.reconstruct(self.job, self.observations, self.root, mine)
        self.assertEqual((mine / 'notes.txt').read_text(), 'keep me')
        with self.assertRaisesRegex(ValueError, 'cannot contain'):
            L.reconstruct(self.job, self.observations, self.root, self.root)

    def test_a_crash_leaves_the_previous_result_untouched(self):
        first = digest(self.out)
        with mock.patch.object(L.place_overlay, 'verify', side_effect=RuntimeError('boom')):
            with self.assertRaises(RuntimeError):
                L.reconstruct(self.job, self.observations, self.root)
        self.assertEqual(digest(self.out), first)
        self.assertEqual([p.name for p in (self.root / 'places').iterdir()], ['corner'])

    def test_a_failed_audit_withholds_the_publishable_file(self):
        real = L.place_scene.stamp

        def greedy(shell, *args):
            stamps = real(shell, *args)
            for obj in shell['objects']:
                stamps[obj['id']]['observed'] = list(range(len(obj['vertices'])))
            return stamps

        with mock.patch.object(L.place_scene, 'stamp', greedy):
            report = L.reconstruct(self.job, self.observations, self.root, self.root / 'greedy')
        self.assertFalse(report['passed'])
        self.assertGreater(report['verification']['uncalibrated_observed_verts'], 0)
        self.assertNotIn(L.PROJECT_NAME, report['artifacts'])
        self.assertTrue((self.root / 'greedy/verification.json').is_file())

    def test_bad_marks_fail_before_any_image_is_read(self):
        job = F.job(annotations={'silhouettes': [{'id': 'x', 'element': 'sofa', 'views': {'0': [[0, 0]] * 3}}]})
        with mock.patch.object(L.place_solve, 'intake', side_effect=AssertionError('read images')):
            with self.assertRaisesRegex(ValueError, 'silhouette element'):
                L.reconstruct(job, self.observations, self.root, self.root / 'bad')


class Kits(unittest.TestCase):
    def test_placed_kit_meshes_travel_with_the_project(self):
        mesh = {'vertices': [[-.5, 0, 0], [.5, 0, 0], [.5, 0, 2.4], [-.5, 0, 2.4]], 'triangles': [[0, 1, 2], [0, 2, 3]]}
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            job, observations = surveyed(root, kits={'panel': KIT})
            probe = L.reconstruct(job, observations, root)
            walls = json.loads((root / 'places/corner/scene_inventory.json').read_text())['walls']
            wall = next(w for w in walls if 1 - 1 / 1.15 >
                        abs(1 - (np.linalg.norm(np.subtract(w['end_m'], w['start_m'])) - 0.01)
                            / max(1, round(np.linalg.norm(np.subtract(w['end_m'], w['start_m'])) - 0.01))))
            job['kit_walls'] = [{'kit_id': 'panel', 'wall': wall['id']}]
            with self.assertRaisesRegex(ValueError, 'mesh kit/panel.json is missing'):
                L.reconstruct(job, observations, root)
            (root / 'kit').mkdir()
            (root / 'kit/panel.json').write_text(json.dumps(mesh))
            report = L.reconstruct(job, observations, root)
            self.assertEqual((probe['counts']['kit_bays'], report['counts']['kit_bays']), (0, 1))
            _, _, inputs = build_inputs(root / 'places/corner' / L.PROJECT_NAME)
            self.assertEqual(inputs['kit_meshes'], {'panel': mesh})


class SelfSolved(unittest.TestCase):
    """No cameras and no tracks: local structure from motion, bundle adjusted."""

    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        cls.root = Path(cls.temp.name)
        cls.observations = R.observation_set(cls.root)
        cls.report = L.reconstruct(R.job(), cls.observations, cls.root)
        cls.cameras = json.loads((cls.root / 'places/textured_corner/cameras.json').read_text())

    def test_cameras_and_walls_match_the_surveyed_truth(self):
        self.assertEqual((self.report['solver'], self.report['mode'], self.report['passed']),
                         ('local_sfm', 'measured', True))
        centres = np.array([-np.array(c['R']).T @ c['t'] for c in self.cameras['cameras'].values()])
        truth = np.array(R.CENTRES)
        error = np.linalg.norm((centres - centres[0]) - (truth - truth[0]), axis=1)
        self.assertLess(error.max(), 0.03)
        inventory = json.loads((self.root / 'places/textured_corner/scene_inventory.json').read_text())
        self.assertEqual(len(inventory['walls']), 2)               # noise must not split a wall in two
        distances = sorted(abs(float(centres[0, :2] @ w['plane']['normal'][:2]) - w['plane']['offset_m'])
                           for w in inventory['walls'])
        np.testing.assert_allclose(distances, [2.1, 4.6], rtol=0.03)

    def test_a_searched_focal_length_is_never_called_observed(self):
        job = R.job()
        del job['focal_px']
        report = L.reconstruct(job, self.observations, self.root, self.root / 'searched')
        self.assertEqual(report['counts']['observed_vertices'], 0)
        self.assertTrue(any('searched' in note for note in report['notes']))


class NoSolution(unittest.TestCase):
    def test_featureless_frames_give_an_honest_blockout(self):
        import cv2
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            observations = R.observation_set(root)
            for row in observations['frames']:
                path = root / row['path']
                cv2.imwrite(str(path), np.full((480, 640, 3), 90, np.uint8))
                row['sha256'] = hashlib.sha256(path.read_bytes()).hexdigest()
            job = R.job(light_hints=[{'id': 'sun', 'kind': 'sun', 'direction_camera': [0, -1, 0], 'frame_idx': 0}])
            report = L.reconstruct(job, observations, root)
            self.assertEqual((report['mode'], report['passed']), ('points_only', True))
            self.assertEqual(report['counts']['observed_vertices'], 0)
            self.assertIn('cameras were discarded', ' '.join(report['notes']))


class Planes(unittest.TestCase):
    def test_noisy_fragments_merge_and_a_buried_parallel_plane_is_reported(self):
        rng = np.random.default_rng(3)
        x, z = rng.uniform(-3, 3, 600), rng.uniform(0.1, 2.4, 600)
        noisy = np.c_[x, 4 + rng.normal(0, 0.035, 600), z]
        self.assertEqual(len(S.find_walls(noisy, 0.03, 1)), 1)
        step = np.c_[rng.uniform(-1, 1, 80), np.full(80, 3.88), rng.uniform(0.1, 2.0, 80)]
        found = S.find_walls(np.vstack([np.c_[x, np.full(600, 4.0), z], step]), 0.03, 1)
        self.assertEqual(len(found), 2)
        walls = [{'normal': n * -np.sign(n[1]), 'offset': o * -np.sign(n[1]), 'members': m} for n, o, m in found]
        notes = []
        kept = S._buildable(walls, np.vstack([np.c_[x, np.full(600, 4.0)], step[:, :2]]), 0.2, notes)
        self.assertEqual(len(kept), 1)
        self.assertIn('not built', notes[0])


class CommandLine(unittest.TestCase):
    def test_the_world_verb_reconstructs_with_the_real_observation_validator(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            job, observations = surveyed(root)
            observations.update({'project_id': 'corner', 'source_sha256': '0' * 64, 'fps': '24/1', 'is_vfr': False,
                                 'vfr_pts': [], 'exif_applied': 1, 'depth_maps': [], 'audio': None,
                                 'perf_capture_ref': None,
                                 'crop_transform': {'src_to_dst': [[1, 0, 0], [0, 1, 0], [0, 0, 1]],
                                                    'dst_to_src': [[1, 0, 0], [0, 1, 0], [0, 0, 1]],
                                                    'exif_applied': 1,
                                                    'src_size': [960, 720], 'dst_size': [960, 720], 'pixel_origin': 'center'},
                                 'field_tags': {'source_sha256': 'stated', 'vfr_pts': 'observed',
                                                'cameras': 'inferred'}})
            (root / 'job.json').write_text(json.dumps(job))
            (root / 'observations.json').write_text(json.dumps(observations))
            run = subprocess.run([sys.executable, 'production_studio.py', 'world', 'reconstruct', str(root / 'job.json'),
                                  str(root / 'observations.json'), '--output', str(root / 'result'), '--project', str(root)],
                                 cwd=ROOT, capture_output=True, text=True, timeout=240)
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
            self.assertTrue((root / 'result' / L.REPORT_NAME).is_file())


if __name__ == '__main__':
    unittest.main()
