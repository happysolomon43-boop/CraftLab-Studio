"""P05.4: split-normal rotation, ARAP fit, donor intake and guarded transfer."""
import json
import os
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

from reference_engine.common import digest
from visual_asset_engine import external_library as E
from visual_asset_engine.modeling import donor_repair as D
from visual_asset_engine.modeling.topology_transfer import CorrespondenceError, transfer


def grid(n=7):
    v = np.array([(x, y, 0.0) for y in range(n) for x in range(n)])
    faces = [(y * n + x, y * n + x + 1, (y + 1) * n + x + 1, (y + 1) * n + x)
             for y in range(n - 1) for x in range(n - 1)]
    return v, faces


class NormalAndArapTest(unittest.TestCase):
    def test_rigid_rotation_carries_split_normals(self):
        v, faces = grid(3)
        turn = np.array([[1, 0, 0], [0, 0, -1], [0, 1, 0]], float)
        corners = np.tile([0.0, 0.0, 1.0], (16, 1))
        out = D.rotate_normals(v, v @ turn.T, faces, corners)
        np.testing.assert_allclose(out, np.tile(turn @ [0, 0, 1], (16, 1)), atol=1e-9)
        self.assertTrue(np.array_equal(D.rotate_normals(v, v, faces, corners), corners))

    def test_arap_moves_the_handle_and_locks_the_exterior(self):
        v, faces = grid()
        out = D.arap_deform(v, faces, {24: (3, 3, 1)}, core_radius=.5, feather_width=1.5)
        np.testing.assert_allclose(out[24], (3, 3, 1))
        far = np.linalg.norm(v - v[24], axis=1) > 2.9
        self.assertTrue(np.array_equal(out[far], v[far]))
        self.assertGreater(out[23, 2], .05)
        self.assertLess(out[23, 2], 1.0)


class TransferGuardTest(unittest.TestCase):
    def shell(self):
        """Two opposite-facing sheets 0.02 apart; the target belongs to the upper one."""
        low = [[0, 0, 0], [1, 0, 0], [0, 1, 0]]
        high = [[0, 0, .02], [1, 0, .02], [0, 1, .02]]
        return {'schema': 'studio-topology-transfer/v1', 'attributes': {}, 'maximum_distance': .1,
                'source': {'vertices': low + high, 'faces': [[0, 2, 1], [3, 4, 5]], 'uvs': None},
                'target': {'vertices': [[.1, .1, .005], [.5, .1, .005], [.1, .5, .005]], 'faces': [[0, 1, 2]], 'uvs': None}}

    def test_normal_cone_rejects_the_nearer_back_face(self):
        result = transfer(self.shell())
        self.assertEqual({row['triangle'] for row in result['correspondence']}, {1})

    def test_part_tags_restrict_and_fail_closed(self):
        s = self.shell()
        s['source_face_tags'] = ['torso:skin', 'arm:skin']
        s['target_vertex_tags'] = ['torso:skin'] * 3
        with self.assertRaisesRegex(CorrespondenceError, 'matching part'):
            transfer(s)
        del s['target_vertex_tags']
        with self.assertRaisesRegex(ValueError, 'both sides'):
            transfer(s)


class DonorIntakeTest(unittest.TestCase):
    def test_cli_freezes_and_verifies_a_donor(self):
        import contextlib, io
        from reference_engine.common import digest
        import visual_asset_studio
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {'STUDIO_DONOR_DIR': tmp + '/donors'}):
            body = json.dumps({'asset': {'version': '2.0'}}).encode()
            body += b' ' * (-len(body) % 4)
            glb = Path(tmp) / 'chair.glb'
            glb.write_bytes(struct.pack('<4sIIII', b'glTF', 2, 20 + len(body), len(body), 0x4E4F534A) + body)
            args = {'license': 'CC0-1.0', 'author': 'someone', 'source': 'test', 'expected_sha256': digest(glb)}
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                visual_asset_studio.main(['donor-intake', str(glb), 'chair_v1', '--license', 'CC0-1.0',
                                          '--author', 'A', '--source', 'S', '--sha256', digest(glb)])
                visual_asset_studio.main(['donor-verify', 'chair_v1'])
            self.assertEqual(out.getvalue().count(digest(glb)) >= 2, True)

    def test_intake_is_immutable_and_verified(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {'STUDIO_DONOR_DIR': tmp + '/donors'}):
            body = json.dumps({'asset': {'version': '2.0'}}).encode()
            body += b' ' * (-len(body) % 4)
            glb = Path(tmp) / 'chair.glb'
            glb.write_bytes(struct.pack('<4sIIII', b'glTF', 2, 20 + len(body), len(body), 0x4E4F534A) + body)
            args = {'license': 'CC0-1.0', 'author': 'someone', 'source': 'test', 'expected_sha256': digest(glb)}
            E.intake_donor(glb, 'chair_v1', **args)
            path, record = E.verify_donor('chair_v1')
            self.assertEqual(record['license'], 'CC0-1.0')
            with self.assertRaisesRegex(ValueError, 'immutable'):
                E.intake_donor(glb, 'chair_v1', **args)
            with self.assertRaisesRegex(ValueError, 'SHA-256'):
                E.intake_donor(glb, 'chair_v2', **{**args, 'expected_sha256': '0' * 64})
            path.write_bytes(path.read_bytes() + b'x')
            with self.assertRaisesRegex(ValueError, 'changed since intake'):
                E.verify_donor('chair_v1')


if __name__ == '__main__':
    unittest.main()
