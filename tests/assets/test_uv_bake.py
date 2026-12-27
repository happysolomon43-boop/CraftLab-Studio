"""P05.4: the UV audit gate (pure) and atlas/baking in real Blender."""
import struct
import tempfile
import unittest
from pathlib import Path

import numpy as np

from visual_asset_engine import uv_bake as U

try:
    import bpy
except ImportError:
    bpy = None


def quad(u0, v0, size):
    uvs = [[(u0, v0), (u0 + size, v0), (u0 + size, v0 + size)], [(u0, v0), (u0 + size, v0 + size), (u0, v0 + size)]]
    positions = [[(*p, 0) for p in tri] for tri in uvs]
    return uvs, positions


class AuditTest(unittest.TestCase):
    def test_full_tile_has_no_overlap(self):
        m = U.audit_uv(*quad(0, 0, 1), resolution=256)
        self.assertGreater(m['fill'], .99)
        self.assertEqual(m['overlap'], 0)
        self.assertAlmostEqual(m['area_stretch_p95'], 1)
        self.assertTrue(U.gate(m)['passed'])

    def test_overlap_and_low_fill_fail_except_background(self):
        uvs, positions = quad(0, 0, .5)
        m = U.audit_uv(uvs + uvs, positions + positions, resolution=256)
        self.assertGreater(m['overlap'], .99)
        self.assertEqual(len(U.gate(m)['failures']), 2)
        self.assertFalse(U.gate(m)['passed'])
        self.assertTrue(U.gate(m, 'BACKGROUND')['passed'])

    def test_udim_tiles_are_separate_and_straddling_fails(self):
        a, b = quad(0, 0, 1), quad(1, 0, 1)
        m = U.audit_uv(a[0] + b[0], a[1] + b[1], resolution=128)
        self.assertEqual(m['tiles'], [1001, 1002])
        with self.assertRaisesRegex(ValueError, 'tile boundary'):
            U.audit_uv(*quad(.6, 0, .8))


def png_depth(path):
    return struct.unpack('>B', Path(path).read_bytes()[24:25])[0]


class DilateTest(unittest.TestCase):
    def test_grows_from_known_texels_only(self):
        values = np.zeros((5, 5), np.float32)
        known = np.zeros((5, 5), bool)
        values[2, 2], known[2, 2] = -.5, True
        once = U.dilate(values, known, steps=1)
        self.assertEqual(int((once != 0).sum()), 9)
        np.testing.assert_allclose(U.dilate(values, known, steps=8), -.5)


@unittest.skipUnless(bpy, 'needs the bpy module or a Blender Python')
class BakeTest(unittest.TestCase):
    def setUp(self):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.out = Path(tmp.name)

    def cube(self, name='cube', colors=((.8, .1, .1),), size=2.0):
        bpy.ops.mesh.primitive_cube_add(size=size)
        o = bpy.context.object
        o.name = name
        for i, color in enumerate(colors):
            m = bpy.data.materials.new(f'{name}_{i}')
            m.use_nodes = True
            m.node_tree.nodes['Principled BSDF'].inputs['Base Color'].default_value = (*color, 1)
            m.node_tree.nodes['Principled BSDF'].inputs['Metallic'].default_value = .25
            o.data.materials.append(m)
        for i, p in enumerate(o.data.polygons):
            p.material_index = i % len(colors)
        return o

    def pixels(self, name):
        image = bpy.data.images.load(str(self.out / name))
        image.colorspace_settings.name = 'Non-Color'
        data = np.array(image.pixels[:]).reshape(image.size[1], image.size[0], 4)
        bpy.data.images.remove(image)
        return data

    def test_cube_packs_within_the_gate_and_bakes(self):
        o = self.cube()
        report = U.pack_atlas(o, resolution=1024)
        self.assertTrue(report['passed'], report)
        written = U.bake(o, self.out, maps=('normal', 'albedo', 'metallic'), resolution=64, samples=1)
        self.assertEqual(set(written), {'normal', 'albedo', 'metallic'})
        for files in written.values():
            self.assertEqual(png_depth(self.out / files[0]), 16)
        normal = self.pixels('normal_1001.png')
        self.assertLess(abs(np.median(normal[..., 2]) - 1), .02)
        metallic = self.pixels('metallic_1001.png')
        self.assertLess(abs(np.median(metallic[..., 0]) - .25), .02)
        self.assertEqual(len(o.material_slots[0].material.node_tree.nodes), 2)

    def test_udim_bakes_each_material_to_its_tile_and_restores_uvs(self):
        o = self.cube(colors=((1, 0, 0), (0, 0, 1)))
        report = U.pack_atlas(o, resolution=1024, udim=True, tier='BACKGROUND')
        self.assertEqual(report['tiles'], [1001, 1002])
        before = U.triangles(o)[0]
        U.bake(o, self.out, maps=('albedo',), resolution=64, samples=1, tier='BACKGROUND')
        self.assertTrue(np.allclose(before, U.triangles(o)[0]))
        red, blue = self.pixels('albedo_1001.png'), self.pixels('albedo_1002.png')
        self.assertGreater(red[..., 0].max(), .9)
        self.assertLess(red[..., 2].max(), .1)
        self.assertGreater(blue[..., 2].max(), .9)
        self.assertLess(blue[..., 0].max(), .1)

    def test_displacement_measures_the_high_surface(self):
        low = self.cube('low')
        self.assertTrue(U.pack_atlas(low, resolution=1024)['passed'])
        high = self.cube('high', size=2.02)
        U.bake(low, self.out, maps=('displacement',), resolution=64, high=high)
        values = self.pixels('displacement_1001.exr')[..., 0]
        self.assertAlmostEqual(float(np.median(values[values != 0])), .01, delta=.002)

    def test_object_space_source_normals_rebake_to_tangent_space(self):
        def plane(name):
            bpy.ops.mesh.primitive_plane_add(size=2)
            o = bpy.context.object
            o.name = name
            m = bpy.data.materials.new(name)
            m.use_nodes = True
            o.data.materials.append(m)
            return o

        low, high = plane('low'), plane('high')
        # A provider's object-space map: every texel says "30 degrees toward +X".
        image = bpy.data.images.new('object_normal', 4, 4, alpha=False, float_buffer=True, is_data=True)
        image.pixels.foreach_set(np.array([.75, .5, .5 + np.sqrt(3) / 4, 1] * 16, np.float32))
        tree = high.data.materials[0].node_tree
        texture = tree.nodes.new('ShaderNodeTexImage')
        texture.image = image
        convert = tree.nodes.new('ShaderNodeNormalMap')
        convert.space = 'OBJECT'
        tree.links.new(texture.outputs['Color'], convert.inputs['Color'])
        tree.links.new(convert.outputs['Normal'], tree.nodes['Principled BSDF'].inputs['Normal'])
        U.pack_atlas(low, resolution=256, tier='BACKGROUND')
        U.bake(low, self.out, maps=('normal',), high=high, resolution=64, samples=1, tier='BACKGROUND')
        inside = self.pixels('normal_1001.png')[24:40, 24:40, :3] * 2 - 1
        normal = np.median(inside.reshape(-1, 3), axis=0)
        # Tangent space follows the low-poly UVs, so compare tilt, not the tangent's heading.
        self.assertAlmostEqual(float(normal[2]), np.sqrt(3) / 2, delta=.02)
        self.assertAlmostEqual(float(np.hypot(*normal[:2])), .5, delta=.02)

    def test_udim_displacement_stays_in_its_own_tile(self):
        def cube(name, height):
            o = self.cube(name, colors=((1, 0, 0), (0, 0, 1)))
            for p in o.data.polygons:
                p.material_index = int(abs(p.normal.z) > .5)      # tile 1002 is top and bottom
            for v in o.data.vertices:
                v.co.z *= height
            return o

        low, high = cube('low', 1.0), cube('high', 1.01)
        U.pack_atlas(low, resolution=1024, udim=True, tier='BACKGROUND')
        U.bake(low, self.out, maps=('displacement',), resolution=64, high=high, tier='BACKGROUND')
        sides = self.pixels('displacement_1001.exr')[..., 0]
        caps = self.pixels('displacement_1002.exr')[..., 0]
        self.assertLess(float(np.abs(sides).max()), 1e-5)
        self.assertAlmostEqual(float(np.median(caps[caps != 0])), .01, delta=.002)

    def test_bake_refuses_a_layout_that_fails_the_gate(self):
        o = self.cube()
        U.pack_atlas(o, resolution=1024)
        for item in o.data.uv_layers['StudioUV'].data:
            item.uv *= .25                                        # hand-shrunk after packing
        with self.assertRaisesRegex(ValueError, 'UV audit gate failed'):
            U.bake(o, self.out, maps=('albedo',), resolution=64, samples=1)
        self.assertFalse(list(self.out.iterdir()))

    def test_principled_shader_is_found_by_type_not_name(self):
        o = self.cube()
        o.data.materials[0].node_tree.nodes['Principled BSDF'].name = 'Skin'
        U.pack_atlas(o, resolution=1024)
        U.bake(o, self.out, maps=('metallic',), resolution=64, samples=1)
        self.assertLess(abs(np.median(self.pixels('metallic_1001.png')[..., 0]) - .25), .02)

    def test_displacement_without_high_fails(self):
        o = self.cube()
        U.pack_atlas(o, resolution=1024)
        with self.assertRaisesRegex(ValueError, 'high-resolution'):
            U.bake(o, self.out, maps=('displacement',))


if __name__ == '__main__':
    unittest.main()
