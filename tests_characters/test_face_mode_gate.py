"""P08.1: the planar face engine serves ``face_mode: planar_2d`` and nothing else."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from character_engine import facial_animation, portrait, portrait_collection
from director_engine.creative.subject_graph import validate_subject_graph
from studio_core import actor_contract as A


def graph(**extra):
    return {'schema': 'studio-subject-graph/v1', 'subject_id': 'hero', 'identity_bible_sha256': '',
            'nodes': [{'part_id': 'head', 'geometry_role': 'organic_skin'}], 'edges': [], **extra}


class Contract(unittest.TestCase):
    def test_modes_are_closed_and_legacy_records_are_planar_unless_rigged(self):
        self.assertEqual(A.face_mode_of({}), 'planar_2d')
        self.assertEqual(A.face_mode_of({'face_rig': {'schema': 'face-rig-spec/v1'}}), 'anatomical_3d')
        for bad in ('3d', 'PLANAR_2D', ''):
            with self.assertRaises(ValueError):
                A.face_mode_of({'face_mode': bad})

    def test_anatomical_and_faceless_actors_refuse_stickers(self):
        for mode in ('anatomical_3d', 'none'):
            for key in ('face_design', 'face_decal', 'portrait'):
                with self.assertRaisesRegex(ValueError, 'forbids planar'):
                    A.check_face_record({'face_mode': mode, key: {}})
            with self.assertRaisesRegex(ValueError, 'atelier.portrait'):
                A.check_face_record({'face_mode': mode, 'atelier': {'portrait': {'style': 'x'}}})
        self.assertEqual(A.check_face_record({'face_mode': 'hybrid_2d_3d', 'face_design': {}}), 'hybrid_2d_3d')

    def test_actor_control_is_strict(self):
        row = {'schema': 'actor-control/v1', 'actor_id': 'ada', 'face_mode': 'planar_2d'}
        contract = A.actor_control(row)
        self.assertEqual(contract.to_dict(), row)
        contract.require_planar('test')
        for bad in ({**row, 'extra': 1}, {k: v for k, v in row.items() if k != 'face_mode'}):
            with self.assertRaises(ValueError):
                A.actor_control(bad)
        with self.assertRaisesRegex(ValueError, 'planar_2d only'):
            A.actor_control({**row, 'face_mode': 'hybrid_2d_3d'}).require_planar('test')

    def test_subject_graph_carries_the_mode_without_changing_old_hashes(self):
        old = validate_subject_graph(graph())
        self.assertNotIn('face_mode', old.to_dict())
        new = validate_subject_graph(graph(face_mode='anatomical_3d'))
        self.assertEqual(new.to_dict()['face_mode'], 'anatomical_3d')
        self.assertNotEqual(old.sha256(), new.sha256())
        with self.assertRaises(ValueError):
            validate_subject_graph(graph(face_mode='cartoon'))


class PlanarEngine(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        (self.folder / 'avatar.json').write_text(json.dumps({'face_mode': 'anatomical_3d', 'parts': {}}))

    def test_an_anatomical_actor_cannot_reach_any_planar_composer(self):
        calls = (lambda: portrait.build(self.folder, 'classic'),
                 lambda: portrait.compose_frame(self.folder, {}),
                 lambda: portrait_collection.build(self.folder, {}),
                 lambda: facial_animation.compose_managed(self.folder, {}, {}, {}))
        for call in calls:
            with self.assertRaisesRegex(ValueError, 'planar_2d only'):
                call()
        with self.assertRaisesRegex(ValueError, 'planar_2d only'):
            portrait.build(self.folder / 'new', {'face_mode': 'anatomical_3d'})

    def test_native_performance_leaves_anatomical_actors_to_their_rig(self):
        data = {'actors': {'ada': 'ada'}, 'frames': [{'actors': {'ada': {'mouth_motion': {}}}}]}
        with mock.patch.object(facial_animation, 'avatar_dir', return_value=self.folder):
            self.assertEqual(facial_animation.prepare_native(data, self.folder / 'bake.json'), {})
            self.assertEqual(facial_animation.validate_native(data, self.folder / 'bake.json'), {})
        self.assertFalse((self.folder / 'facial_animation').exists())


if __name__ == '__main__':
    unittest.main()
