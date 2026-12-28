"""P08: the production job contract for the face and hair builder."""
import unittest

from visual_asset_engine.modeling.face_job import validate_job


def job(**extra):
    return {'schema': 'face-build/v1', **extra}


class FaceJob(unittest.TestCase):
    def test_defaults_are_filled(self):
        out = validate_job(job(grooms=[{'region': 'scalp'}]))
        self.assertEqual('anatomical_3d', out['face']['face_mode'])
        self.assertEqual('curves', out['grooms'][0]['kind'])

    def test_bad_jobs_fail_before_blender(self):
        lock = {'name': 'a', 'points': [[0, 0, 0]] * 4}
        for bad in ({'schema': 'x'}, job(extra=1), job(face={'nose': 1}),
                    job(grooms=[{'region': 'scalp'}, {'region': 'scalp'}]),
                    job(grooms=[{'region': 'beard'}]), job(locks=[{'name': 'a'}]),
                    job(locks=[lock], cards=[lock])):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                validate_job(bad)


if __name__ == '__main__':
    unittest.main()
