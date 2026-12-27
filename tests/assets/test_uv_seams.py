import math
import unittest
from types import SimpleNamespace as NS
from unittest import mock

from visual_asset_engine.modeling import native_blender
from visual_asset_engine.modeling.sculpt_pipeline.native_edit import geometry, validate
from visual_asset_engine.modeling.sculpt_pipeline.recipe import obj_text
from visual_asset_engine.modeling.uv_seams import expand, seam_weld, split_corners

POINTS = [[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 1]]     # a quad bent on its 0-2 diagonal
FACES = [[0, 1, 2], [0, 2, 3]]
SEAMED = [[[0, 0], [1, 0], [1, 1]], [[.5, 0], [.5, 1], [0, 1]]]
WHOLE = [[[0, 0], [1, 0], [1, 1]], [[0, 0], [1, 1], [0, 1]]]


def fake_mesh(corner_uvs):
    loops = [uv for face in corner_uvs for uv in face]
    data = NS(library=None, users=1, shape_keys=None,
              vertices=[NS(co=list(p)) for p in POINTS],
              loop_triangles=[NS(vertices=f, loops=[3 * i, 3 * i + 1, 3 * i + 2]) for i, f in enumerate(FACES)],
              uv_layers=NS(active=NS(data=[NS(uv=uv) for uv in loops])),
              calc_loop_triangles=lambda: None, update=lambda: None)
    return NS(type='MESH', mode='OBJECT', library=None, data=data, parent=None, constraints=[], modifiers=[],
              vertex_groups=[], scale=(1, 1, 1), rotation_euler=(0, 0, 0), location=(0, 0, 0))


class SplitTests(unittest.TestCase):
    def test_unseamed_record_is_unchanged(self):
        vertices, faces, uvs, sources = split_corners(POINTS, FACES, WHOLE)
        self.assertEqual((vertices, faces, sources), (POINTS, FACES, []))
        self.assertEqual(uvs, [[0, 0], [1, 0], [1, 1], [0, 1]])

    def test_seam_duplicates_are_appended(self):
        vertices, faces, uvs, sources = split_corners(POINTS, FACES, SEAMED)
        self.assertEqual(vertices[:4], POINTS)
        self.assertEqual(sources, [0, 2])
        self.assertEqual(faces, [[0, 1, 2], [4, 5, 3]])
        self.assertEqual([uvs[i] for i in faces[1]], SEAMED[1])
        self.assertEqual(expand([10, 11, 12, 13], sources), [10, 11, 12, 13, 10, 12])

    def test_seam_table_is_checked(self):
        record = dict(zip(('vertices', 'faces', 'uvs'), split_corners(POINTS, FACES, SEAMED)))
        self.assertEqual(seam_weld(record, [0, 2]), [0, 1, 2, 3, 0, 2])
        self.assertIsNone(seam_weld(record, None))
        for bad in ([], [1, 2], [0, 4], [0, True], 'x'):
            with self.assertRaises(ValueError):
                seam_weld(record, bad)


class NativeTests(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(native_blender, 'check', lambda bpy: None)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_capture_and_brush_keep_the_seam_closed(self):
        obj = fake_mesh(SEAMED)
        record, sources = native_blender.capture(None, obj)
        self.assertEqual(sources, [0, 2])
        after = native_blender.apply_brush(None, obj, {
            'center': [1, 1, 0], 'normal': [0, 0, 1], 'radius': 1.6, 'strength': 1, 'mask': [.0, .0, .5, .0]})
        for i, source in enumerate(sources):
            self.assertEqual(after['vertices'][4 + i], after['vertices'][source])
        self.assertNotEqual(after['vertices'], record['vertices'])
        self.assertEqual(after['uvs'], record['uvs'])

    def test_contract_accepts_seams_and_welds_normals(self):
        obj = fake_mesh(SEAMED)
        before, _ = native_blender.capture(None, obj)
        obj.data.vertices[1].co = [1, 0, .3]
        after, sources = native_blender.capture(None, obj)
        spec = {'asset': 'quad_v1', 'logical_id': 'quad', 'revision': 1, 'license': 'CC0', 'source': 'test',
                'author': 'test', 'studs_per_unit': 1, 'operation': 'brush', 'before': before, 'after': after,
                'uv_seam_sources': sources}
        _, evidence = validate(spec)
        self.assertEqual(evidence['uv_seam_vertices'], 2)
        unseamed = {k: v for k, v in spec.items() if k != 'uv_seam_sources'}
        self.assertNotIn('uv_seam_vertices', validate(unseamed)[1])

        def normals(text):
            return [tuple(map(float, l.split()[1:])) for l in text.splitlines() if l.startswith('vn ')]

        hard = normals(obj_text(geometry(after)))
        smooth = normals(obj_text(geometry(after), seam_weld(after, sources)))
        self.assertGreater(math.dist(hard[0], hard[4]), .1)
        self.assertEqual((smooth[0], smooth[2]), (smooth[4], smooth[5]))


if __name__ == '__main__':
    unittest.main()
