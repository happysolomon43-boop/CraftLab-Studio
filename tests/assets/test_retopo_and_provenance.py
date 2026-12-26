"""P05.4: provenance.exr, retopology switches and feature-line transfer."""
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

from rigging_engine.native_reconstruction import validate
from visual_asset_engine import projection as P

try:
    import bpy
except ImportError:
    bpy = None


def sheet(z, base):
    verts = [[0, 0, z], [1, 0, z], [1, 1, z], [0, 1, z]]
    return verts, [[base, base + 2, base + 1], [base, base + 3, base + 2]]


class ProvenanceTest(unittest.TestCase):
    def test_occlusion_along_the_view_normal(self):
        near, f1 = sheet(-1, 0)     # 'front' looks along -z, so smaller z is nearer
        far, f2 = sheet(0, 4)
        mesh = {'verts': near + far, 'faces': f1 + f2}
        points = np.array([[.5, .5, -1], [.5, .5, 0]], float)
        self.assertEqual(P.occlusion_free(mesh, 'front', points).tolist(), [1.0, 0.0])

    def test_projection_records_status_view_and_angle(self):
        verts, faces = sheet(0, 0)
        mesh = {'verts': verts, 'faces': faces, 'uvs': [[0, 0], [1, 0], [1, 1], [0, 1]],
                'normals': [[0, 0, -1]] * 4}
        atlas = np.zeros((16, 16, 4), np.uint8)
        data = np.zeros((16, 16, 4), np.float32)
        P.project_region(atlas, mesh, 'front', Image.new('RGBA', (8, 8), (255, 0, 0, 255)), data)
        self.assertEqual(data[8, 8, 0], P.STATUS_PROJECTED)
        self.assertAlmostEqual(float(data[8, 8, 1]), 1 / 6, places=5)
        self.assertAlmostEqual(float(data[8, 8, 2]), 1.0, places=5)
        self.assertEqual(data[8, 8, 3], 1.0)

    @unittest.skipUnless(bpy, 'needs bpy to read EXR back')
    def test_exr_round_trips_bit_exact(self):
        planes = np.random.default_rng(1).random((5, 7, 4)).astype(np.float32)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'provenance.exr'
            P.write_exr(path, planes)
            image = bpy.data.images.load(str(path))
            image.colorspace_settings.name = 'Non-Color'
            image.alpha_mode = 'CHANNEL_PACKED'
            got = np.array(image.pixels[:], np.float32).reshape(5, 7, 4)[::-1]
        np.testing.assert_array_equal(got, planes)


class RetopologyContractTest(unittest.TestCase):
    def spec(self, **extra):
        return {'schema': 'studio-native-retopology/v1', 'source_sha256': 'a' * 64, 'geometry_sha256': 'b' * 64,
                'mesh': 'm', 'method': 'quadriflow', 'target_faces': 250000, 'maximum_distance': .1,
                'pose_frames': [1], 'maximum_pose_distance': .1, **extra}

    def test_limits_and_switches(self):
        validate(self.spec(use_mesh_symmetry=False, reproject=True))
        with self.assertRaisesRegex(ValueError, 'face target'):
            validate(self.spec(target_faces=250001))
        with self.assertRaisesRegex(ValueError, 'true or false'):
            validate(self.spec(reproject=1))


@unittest.skipUnless(bpy, 'needs the bpy module or a Blender Python')
class RetopologyLiveTest(unittest.TestCase):
    def test_sharp_and_crease_lines_survive_a_remesh(self):
        import bmesh
        from rigging_engine.foundation_native import capture
        from rigging_engine.native_reconstruction import reconstruct
        bpy.ops.wm.read_factory_settings(use_empty=True)
        bpy.ops.mesh.primitive_cube_add(size=2)
        o = bpy.context.object
        bm = bmesh.new()
        bm.from_mesh(o.data)
        bmesh.ops.subdivide_edges(bm, edges=bm.edges[:], cuts=7, use_grid_fill=True)
        bm.to_mesh(o.data)
        bm.free()
        ridge = [e.index for e in o.data.edges
                 if all(abs(o.data.vertices[i].co.x - 1) < 1e-6 and abs(o.data.vertices[i].co.z - 1) < 1e-6
                        for i in e.vertices)]
        for name, kind, value in (('sharp_edge', 'BOOLEAN', True), ('crease_edge', 'FLOAT', 1.0)):
            attribute = o.data.attributes.get(name) or o.data.attributes.new(name, kind, 'EDGE')
            for i in ridge:
                attribute.data[i].value = value
        spec = {'schema': 'studio-native-retopology/v1', 'source_sha256': 'a' * 64,
                'geometry_sha256': capture(o)['geometry_sha256'], 'mesh': o.name, 'method': 'voxel',
                'voxel_size': .125, 'reproject': True, 'maximum_distance': .2, 'pose_frames': [1],
                'maximum_pose_distance': .2}
        result = reconstruct(bpy, o, spec)
        self.assertGreater(result['features']['sharp_edge'], 4)
        self.assertGreater(result['features']['crease_edge'], 4)
        data = o.data.attributes['sharp_edge'].data
        for e in o.data.edges:
            if data[e.index].value:
                for i in e.vertices:
                    self.assertGreater(o.data.vertices[i].co.x, .75)
                    self.assertGreater(o.data.vertices[i].co.z, .75)


if __name__ == '__main__':
    unittest.main()
