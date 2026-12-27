"""P05.3 gate judgements: graph coverage, metric scale, retopo, wardrobe fit, expressions."""
import tempfile
import unittest
from pathlib import Path

from visual_asset_engine.modeling.sculpt_pipeline import rung_blender, rung_checks

try:
    import bpy
except ImportError:
    bpy = None

PARTS = {'torso': 'deforming_hero', 'cape': 'garment', 'smoke': 'volume'}


class Obj(dict):
    def __init__(self, name, part=None):
        super().__init__({'studio_part_id': part} if part else {})
        self.name = name


class CoverageTests(unittest.TestCase):
    def codes(self, rung, objects, height=1.7):
        return [e.split(':')[0] for e in rung_checks.coverage_errors(rung, PARTS, objects, height, 1.7)]

    def test_s1_needs_the_primary_parts_only(self):
        self.assertEqual(self.codes('S1', [Obj('torso'), Obj('scratch')]), [])
        self.assertEqual(self.codes('S1', [Obj('cape')]), ['MISSING_PART'])

    def test_s2_needs_every_solid_part_and_no_strays(self):
        self.assertEqual(self.codes('S2', [Obj('torso')]), ['MISSING_PART'])
        self.assertEqual(self.codes('S2', [Obj('torso'), Obj('cape'), Obj('Cube')]), ['UNMAPPED_GEOMETRY'])
        self.assertEqual(self.codes('S2', [Obj('Body.001', 'torso'), Obj('cape')]), [])

    def test_height_must_match_the_brief(self):
        self.assertEqual(self.codes('S1', [Obj('torso')], height=170.0), ['METRIC_SCALE'])


@unittest.skipUnless(bpy, 'needs bpy')
class LiveCheckTests(unittest.TestCase):
    def setUp(self):
        bpy.ops.wm.read_factory_settings(use_empty=True)

    def cube(self, name, size=1.0, location=(0, 0, 0)):
        import bmesh
        mesh = bpy.data.meshes.new(name)
        bm = bmesh.new()
        bmesh.ops.create_cube(bm, size=size)
        bmesh.ops.subdivide_edges(bm, edges=bm.edges[:], cuts=3, use_grid_fill=True)
        bm.to_mesh(mesh)
        bm.free()
        obj = bpy.data.objects.new(name, mesh)
        obj.location = location
        bpy.context.scene.collection.objects.link(obj)
        bpy.context.view_layer.update()
        return obj

    def test_topology_refuses_triangles_and_missing_seams(self):
        import bmesh
        good, bad = self.cube('good'), self.cube('bad')
        for edge in good.data.edges:
            edge.use_seam = edge.index == 0
        bm = bmesh.new()
        bm.from_mesh(bad.data)
        bmesh.ops.triangulate(bm, faces=bm.faces[:])
        bm.to_mesh(bad.data)
        bm.free()
        report = rung_checks.topology_report([good, bad], {'good': 'organic_skin', 'bad': 'organic_skin'})
        self.assertFalse(report['passed'])
        self.assertTrue(all(f.startswith('bad:') for f in report['failures']), report)
        self.assertEqual(len(report['failures']), 2)

    def test_fit_flags_sunk_and_floating_wardrobe(self):
        body = self.cube('body', 1.0)
        snug = self.cube('snug', 1.01)
        sunk = self.cube('sunk', 0.8)
        floating = self.cube('floating', 0.2, (3, 0, 0))
        roles = {'body': 'organic_skin', 'snug': 'garment', 'sunk': 'garment', 'floating': 'garment'}
        report = rung_checks.fit_report(bpy, [body, snug, sunk, floating], roles)
        failed = {f.split(':')[0] for f in report['failures']}
        self.assertEqual(failed, {'sunk', 'floating'}, report)

    def test_fit_is_not_fooled_by_a_mirrored_body(self):
        body, snug = self.cube('body', 1.0), self.cube('snug', 1.01)
        body.scale.x = -1
        bpy.context.view_layer.update()
        self.assertTrue(rung_checks.fit_report(bpy, [body, snug], {'body': 'organic_skin', 'snug': 'garment'})['passed'])

    def test_expression_keys_become_strip_images_and_are_restored(self):
        head = self.cube('head')
        head.shape_key_add(name='Basis')
        smile = head.shape_key_add(name='expr_smile')
        smile.data[0].co.x -= 0.3
        smile.value = 0.25
        head.shape_key_add(name='fix_elbow')
        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp)
            made = rung_blender.expression_strip(bpy, [head], out, ['head'], 'target', 128, 1)
            self.assertEqual(made, ['smile'])
            self.assertEqual(sorted(p.name for p in out.iterdir()), ['expr_smile.png'])
        self.assertAlmostEqual(smile.value, 0.25)


if __name__ == '__main__':
    unittest.main()
