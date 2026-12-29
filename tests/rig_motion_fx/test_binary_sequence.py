"""Registered mesh sequences play from a pinned Alembic copy, frame for frame."""
import tempfile
import unittest
from pathlib import Path
from unittest import mock

try:
    import bpy
except ImportError:
    bpy = None

from physics_engine import liquid, mesh_cache
from physics_engine import vfx_bake as V


@unittest.skipUnless(bpy, 'needs Blender')
class BinarySequence(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        patch = mock.patch.object(mesh_cache, 'LIB', self.root / 'lib')
        patch.start()
        self.addCleanup(patch.stop)
        liquid.publish({'frames': 6, 'fps': 30, 'spacing': .25, 'domain': [[-1, -1, 0], [1, 1, 2]],
                        'fill': [[-.5, -.5, .75], [.5, .5, 1.5]], 'surface_resolution': 24, 'substeps': 6},
                       self.root / 'seq')
        mesh_cache.register('water_v1', self.root / 'seq', 'CC0', 'tests', 'tests')

    def runner(self, script, args, **_):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        V._worker(*args)

    def spec(self, **extra):
        return {'asset': 'water_v1', 'name': 'water', 'pos': [1, 0, 0], 'scale': 1.0, 'yaw': 0,
                'color': [.1, .3, .8], 'roughness': .1, **extra}

    def play(self, entry, frames):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        scene = bpy.context.scene
        scene.render.fps, scene.render.fps_base = 30, 1.0
        update = mesh_cache.install(bpy, scene, [entry])
        rows = []
        for frame in range(1, frames + 1):
            scene.frame_set(frame)
            update(frame)
            obj = bpy.data.objects['water']
            mesh = obj.evaluated_get(bpy.context.evaluated_depsgraph_get()).data
            rows.append((len(mesh.vertices), round(sum(v.co.z for v in mesh.vertices), 2),
                         mesh.polygons[0].use_smooth, mesh.materials[0].name, round(obj.location.x, 3)))
        return rows

    def test_binary_playback_matches_the_legacy_frames_including_the_source_offset(self):
        legacy = mesh_cache.compile_entry(self.spec(start_frame=2), 4, 30)
        self.assertNotIn('binary_sha256', legacy)
        before = self.play(legacy, 4)
        pinned = V.pin_sequence('water_v1', root=self.root, runner=self.runner)
        self.assertEqual(V.pin_sequence('water_v1', root=self.root, runner=self.runner), pinned)
        entry = mesh_cache.compile_entry(self.spec(start_frame=2), 4, 30)
        self.assertEqual(entry['binary_sha256'], pinned['sha256'])
        self.assertEqual(self.play(entry, 4), before)
        self.assertEqual([o.type for o in bpy.data.objects], ['MESH'])
        smooth = mesh_cache.compile_entry(self.spec(smooth=True), 2, 30)
        self.assertTrue(all(row[2] for row in self.play(smooth, 2)))

    def test_a_damaged_binary_is_never_silently_replaced_by_json(self):
        V.pin_sequence('water_v1', root=self.root, runner=self.runner)
        entry = mesh_cache.compile_entry(self.spec(), 6, 30)
        path = mesh_cache.binary_dir('water_v1') / 'water_v1.abc'
        path.write_bytes(path.read_bytes() + b'x')
        with self.assertRaises(ValueError):
            mesh_cache.compile_entry(self.spec(), 6, 30)
        with self.assertRaises(ValueError):
            self.play(entry, 1)


if __name__ == '__main__':
    unittest.main()
