"""vfx-cache/v1 fails closed; the energy curve follows the baked field. No Blender needed."""
import json
import shutil
import struct
import tempfile
import unittest
import uuid
from pathlib import Path

import numpy as np

from production_engine.time_contracts import FrameClock
from vfx_engine import caches as C
from vfx_engine import recipe as R

FIXTURE = Path(__file__).resolve().parent / 'fixtures' / 'sample_cache'
WALL = 'b' * 64


def empty_vdb(frame: int) -> bytes:
    """A structurally complete OpenVDB file holding no grids, tagged with its frame."""
    def name(text):
        return struct.pack('<I', len(text)) + text.encode()

    head = struct.pack('<qIII?', 0x56444220, 224, 11, 0, True)
    head += str(uuid.uuid5(uuid.NAMESPACE_URL, f'studio-sample/{frame}')).encode()
    meta = struct.pack('<I', 1) + name('frame') + name('int32') + struct.pack('<Ii', 4, frame)
    return head + meta + struct.pack('<i', 0)


def graph():
    return R.compile_recipe({
        'schema': 'vfx-brief/v1', 'id': 'fx_sample', 'driver': 'slow buoyant release from a sealed opening',
        'style_profile': 'cinematic_pbr', 'scale_m': 1.0, 'seed': 7,
        'time_span': {'start_frame': 10, 'end_frame': 16, 'fps_num': 24, 'fps_den': 1},
        'anchors': {'colliders': [{'object_id': 'wall_a', 'hash': WALL}]},
        'layers': {'1': {'builder': 'volumetric', 'scale_m': 1.0}}}, FrameClock(24, 0, 48))


def pin(out_dir, source_dir, **changes):
    frames = {}
    for number in range(10, 16):
        path = Path(source_dir) / f'raw_{number}.vdb'
        path.write_bytes(empty_vdb(number))
        frames[number] = path
    options = dict(graph=graph(), node_id='layer_1_volumetric', solver_kind='mantaflow', blender_version='5.3.1',
                   substeps=2, resolution=[8, 8, 8], collider_snapshot={'wall_a': 'sha256:' + WALL},
                   data_digests={n: f'{n:064x}' for n in frames}, domain_bounds_m=[[0, 0, 0], [2, 2, 2]])
    options.update(changes)
    return C.pin_frames(frames, out_dir, **options)


class Scratch(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def sample(self):
        target = self.root / 'copy'
        shutil.copytree(FIXTURE, target)
        return target

    def code(self, manifest, **kwargs):
        with self.assertRaises(C.CacheVerificationError) as caught:
            C.verify_cache(manifest, **kwargs)
        return caught.exception.code


class Verify(Scratch):
    def test_committed_sample_verifies(self):
        report = C.verify_cache(FIXTURE / 'manifest.json', expected_graph=graph(),
                                expected_collider_hashes={'wall_a': WALL}, blender_version='5.3.0')
        self.assertTrue(report['ok'])
        self.assertEqual(report['frames'], 6)

    def test_a_deleted_frame_is_missing(self):
        root = self.sample()
        (root / 'caches' / 'layer_1_volumetric' / 'f_0012.vdb').unlink()
        self.assertEqual(self.code(root / 'manifest.json'), 'MISSING_FRAME')

    def test_one_flipped_byte_anywhere_is_caught(self):
        root = self.sample()
        path = root / 'caches' / 'layer_1_volumetric' / 'f_0013.vdb'
        original = path.read_bytes()
        for index in (0, 20, len(original) - 1):
            damaged = bytearray(original)
            damaged[index] ^= 1
            path.write_bytes(bytes(damaged))
            self.assertEqual(self.code(root / 'manifest.json'), 'HASH_MISMATCH', index)

    def test_collider_clock_recipe_and_blender_drift(self):
        manifest = FIXTURE / 'manifest.json'
        self.assertEqual(self.code(manifest, expected_collider_hashes={'wall_a': 'c' * 64}), 'COLLIDER_DRIFT')
        self.assertEqual(self.code(manifest, expected_collider_hashes={}), 'COLLIDER_DRIFT')
        self.assertEqual(self.code(manifest, blender_version='5.2.0'), 'BLENDER_MINOR_MISMATCH')
        slower = graph().to_dict()
        slower['clock'] = {'fps_num': 25, 'fps_den': 1}
        slower.pop('graph_sha256')
        slower['graph_sha256'] = R.sha256_of(slower)
        self.assertEqual(self.code(manifest, expected_graph=R.VFXGraph.from_dict(slower)), 'CLOCK_MISMATCH')

    def test_paths_cannot_leave_the_cache(self):
        for bad in ('../outside.vdb', '/etc/hosts', 'caches\\x.vdb', 'C:/x.vdb'):
            root = self.sample()
            data = json.loads((root / 'manifest.json').read_text())
            data['frames']['10']['rel_path'] = bad
            (root / 'manifest.json').write_text(json.dumps(data))
            self.assertEqual(self.code(root / 'manifest.json'), 'PATH_ESCAPE', bad)
            shutil.rmtree(root)
        root = self.sample()
        frame = root / 'caches' / 'layer_1_volumetric' / 'f_0010.vdb'
        outside = self.root / 'elsewhere.vdb'
        shutil.move(frame, outside)
        frame.symlink_to(outside)
        self.assertEqual(self.code(root / 'manifest.json'), 'PATH_ESCAPE')

    def test_a_manifest_with_a_gap_or_junk_is_refused(self):
        root = self.sample()
        data = json.loads((root / 'manifest.json').read_text())
        del data['frames']['11']
        (root / 'manifest.json').write_text(json.dumps(data))
        self.assertEqual(self.code(root / 'manifest.json'), 'MISSING_FRAME')
        (root / 'manifest.json').write_text('{"schema": "vfx-cache/v1"}')
        self.assertEqual(self.code(root / 'manifest.json'), 'INVALID_MANIFEST')


class Pin(Scratch):
    def test_pinning_copies_hashes_and_round_trips(self):
        manifest = pin(self.root / 'out', self.root)
        self.assertEqual(manifest['frame_range'], [10, 16])
        self.assertEqual(manifest['seed'], R.seed_for(7, 'layer_1_volumetric'))
        self.assertTrue(C.verify_cache(manifest.path, expected_graph=graph(), blender_version='5.3.9')['ok'])
        self.assertEqual(C.CacheManifest.load(manifest.path).sha256, manifest.sha256)
        self.assertEqual(sorted(p.name for p in (self.root / 'out' / 'caches').iterdir()), ['layer_1_volumetric'])

    def test_a_cache_directory_is_written_once(self):
        pin(self.root / 'out', self.root)
        with self.assertRaises(ValueError):
            pin(self.root / 'out', self.root)

    def test_wrong_colliders_or_missing_frames_leave_nothing_behind(self):
        for changes in ({'collider_snapshot': {'wall_a': 'd' * 64}}, {'collider_snapshot': {}}):
            with self.assertRaises(C.CacheVerificationError) as caught:
                pin(self.root / 'out', self.root, **changes)
            self.assertEqual(caught.exception.code, 'COLLIDER_DRIFT')
        junk = self.root / 'raw.vdb'
        junk.write_bytes(b'not a volume at all')
        with self.assertRaises(ValueError):
            C.pin_frames({n: junk for n in range(10, 16)}, self.root / 'out', graph=graph(),
                         node_id='layer_1_volumetric', solver_kind='mantaflow', blender_version='5.3.1',
                         collider_snapshot={'wall_a': WALL})
        self.assertFalse((self.root / 'out' / 'manifest.json').exists())
        self.assertEqual(list((self.root / 'out').rglob('*.vdb')), [])

    def test_residue_travels_as_a_state_delta(self):
        residue = C.residue_document([[0, 0, 0], [1, 0, 0], [0, 1, 0]], [[0, 1, 2]], 'concrete')
        manifest = pin(self.root / 'out', self.root, residue=residue)
        delta = C.state_delta_record(manifest, source_shot_id='shot_01', end_frame=15)
        self.assertEqual(delta['sim_residues'][0]['id'], 'res_layer_1_volumetric')
        stored = manifest.base_dir / delta['sim_residues'][0]['artifact_uri']
        self.assertEqual(json.loads(stored.read_text())['schema'], 'mesh-residue/v1')
        stored.write_text('{}')
        self.assertEqual(self.code(manifest.path), 'HASH_MISMATCH')


class Energy(Scratch):
    def test_moments_of_a_known_ball(self):
        axis = np.arange(41) + 0.5 - 20.5
        x, y, z = np.meshgrid(axis, axis, axis, indexing='ij')
        ball = ((x * x + y * y + z * z) <= 15 ** 2).astype(np.float32)
        peak, centroid, spread = C.grid_moments(ball, origin=(3, 0, 0))
        self.assertEqual(peak, 1.0)
        np.testing.assert_allclose(centroid, [23.5, 20.5, 20.5], atol=1e-6)
        self.assertAlmostEqual(float(np.sqrt(5 / 3 * spread.sum())), 15, delta=0.3)
        self.assertEqual(C.grid_moments(np.zeros((4, 4, 4)))[1], None)

    def test_track_follows_the_decoder_and_holds_position_when_dark(self):
        manifest = pin(self.root / 'out', self.root)

        def decoder(path, frame):
            if frame >= 14:
                return 0.0, None, np.zeros(3), None
            return float(frame - 9), np.array([frame / 10, 0, 1.0]), np.full(3, 0.2), 'emission'

        track = C.extract_energy_curve(manifest.base_dir, manifest, decoder=decoder)
        self.assertEqual([s['frame'] for s in track.samples], list(range(10, 16)))
        self.assertEqual(track.peak, 4.0)
        self.assertEqual(track.gain(13), 1.0)
        self.assertEqual(track.samples[-1]['centroid_world_m'], [1.3, 0.0, 1.0])
        self.assertEqual(track.gain(15), 0.0)
        self.assertEqual(track.gain(9), 0.0)
        self.assertAlmostEqual(track.samples[0]['eff_radius_m'], 1.0)
        self.assertEqual(C.ScalarTrack.from_dict(track.to_dict()), track)

    def test_kinetic_energy_of_a_moving_surface(self):
        triangle = [[0, 0, 0], [1, 0, 0], [0, 1, 0]]
        moved = [[v[0], v[1], v[2] + 0.5] for v in triangle]
        energy, centroid, _ = C.surface_moments(moved, [[0, 1, 2]], previous=triangle, dt=0.5)
        self.assertAlmostEqual(energy, 1.0)
        np.testing.assert_allclose(centroid, [1 / 3, 1 / 3, 0.5])
        self.assertEqual(C.mesh_digest(triangle, [[0, 1, 2]]), C.mesh_digest(triangle, [[0, 1, 2]]))
        self.assertNotEqual(C.mesh_digest(triangle, [[0, 1, 2]]), C.mesh_digest(moved, [[0, 1, 2]]))


if __name__ == '__main__':
    unittest.main()
