"""``vfx_engine.compositor``: pass matrix and settings without Blender, then real renders and EXR masters."""
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

try:
    import bpy
except ImportError:
    bpy = None

from vfx_engine import builders as B
from vfx_engine import compositor as V
from tests.rig_motion_fx import vfx_fixtures as F

SIZE = 64
PX_PER_M = 16                      # ortho scale 4 m across 64 px


class Settings(unittest.TestCase):
    def test_seven_passes_on_cycles_and_no_indirect_volume_on_eevee(self):
        self.assertEqual(len(V.engine_passes('CYCLES')), 7)
        self.assertEqual(set(V.engine_passes('CYCLES')) - set(V.engine_passes('BLENDER_EEVEE')), {'Volume Indirect'})
        with self.assertRaisesRegex(ValueError, 'WORKBENCH'):
            V.engine_passes('BLENDER_WORKBENCH')

    def test_exr_profile_is_closed(self):
        self.assertEqual(V.exr_settings(), {'color_depth': '16', 'codec': 'ZIP'})
        self.assertEqual(V.exr_settings({'color_depth': 32, 'codec': 'DWAA'}), {'color_depth': '32', 'codec': 'DWAA'})
        for bad in ({'codec': 'PIZ'}, {'color_depth': '8'}, {'compression': 'ZIP'}):
            with self.assertRaises(ValueError):
                V.exr_settings(bad)


def read_exr(path) -> dict:
    """``{layer: (height, width, channels)}`` for every part of a multilayer file."""
    bundled = (Path(bpy.utils.resource_path('LOCAL')) / 'python' / 'lib'
               / f'python{sys.version_info[0]}.{sys.version_info[1]}' / 'site-packages')
    if str(bundled) not in sys.path:
        sys.path.append(str(bundled))
    import OpenImageIO as oiio

    source = oiio.ImageInput.open(str(path))
    out, part = {}, 0
    while source.seek_subimage(part, 0):
        spec = source.spec()
        out[spec.getattribute('oiio:subimagename')] = np.array(source.read_image(part, 0, 0, spec.nchannels, 'float'))
        part += 1
    source.close()
    return out


def emissive(name, colour, strength=1.0):
    material = bpy.data.materials.new(name)
    material.use_nodes = True
    tree = material.node_tree
    tree.nodes.clear()
    emission = B.shader(tree, 'ShaderNodeEmission', {'Color': (*colour, 1.0), 'Strength': strength})
    B.shader(tree, 'ShaderNodeOutputMaterial', {'Surface': emission.outputs[0]})
    return material


def solid(name, size, location, colour, strength=1.0):
    obj = F.box(bpy, name, size, location)
    obj.data.materials.append(emissive(name, colour, strength))
    return obj


def graph(params, *, shimmer=None, anchors=None, end=7):
    layers = {'9': {'builder': 'compositor', 'scale_m': 1.0, 'params': params}}
    if shimmer is not None:
        layers['5'] = {'builder': 'optical', 'scale_m': 1.0, 'params': {'mode': 'shimmer', **shimmer}}
    return F.graph(layers, end=end, anchors=anchors)


@unittest.skipUnless(bpy, 'needs Blender')
class Composite(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.out = Path(temp.name)
        self.scene = F.empty_scene(bpy)
        F.camera(bpy, ortho=SIZE / PX_PER_M, size=SIZE, samples=4)
        self.scene.cycles.filter_width = 0.01          # hard pixel edges, so offsets are exact

    def pixels(self, frame=3):
        return F.render(bpy, frame)

    def install(self, g, **options):
        return V.install_vfx_compositor(bpy, self.scene, g, **options)

    def room(self):
        """A lamp box on the left, a mid-grey actor in front of a bright wall."""
        solid('wall', (6, 0.1, 6), (0, 2, 0), (0.5, 0.5, 0.6))
        solid('actor', (1.0, 0.2, 2.0), (0.25, 0, 0), (0.05, 0.05, 0.05))
        solid('lamp', (0.25, 0.25, 0.25), (-1.25, 0, 0), (1.0, 0.6, 0.2), 30.0)

    # ---- masters ------------------------------------------------------------
    def test_master_holds_all_seven_passes_without_nan(self):
        self.room()
        made = self.install(graph({'bloom': 0.5}), shot_id='sh010', exr_root=self.out)
        self.scene.frame_set(3)
        bpy.ops.render.render(write_still=False)
        path = self.out / 'masters' / 'exr' / 'sh010_0003.exr'
        self.assertTrue(path.is_file(), sorted(self.out.rglob('*')))
        parts = read_exr(path)
        for name in made['aov']['passes']:
            self.assertTrue(any(p.startswith(name) for p in parts), f'{name} missing from {sorted(parts)}')
        self.assertEqual(len(made['aov']['passes']), 7)
        self.assertIn('Composite', parts)
        for name, data in parts.items():
            self.assertTrue(np.isfinite(data).all(), f'{name} has NaN or Inf')
        self.assertGreater(float(parts['CryptoObject00'].max()), 0)
        self.assertGreater(float((parts['Composite'] - parts['Image'])[..., :3].max()), 0.01)

    def test_eevee_master_has_six_passes_and_no_indirect_volume(self):
        self.scene.render.engine = 'BLENDER_EEVEE'
        self.scene.eevee.taa_render_samples = 1
        self.room()
        made = self.install(graph({'bloom': 0.5}), shot_id='sh030', exr_root=self.out)
        self.scene.frame_set(3)
        bpy.ops.render.render(write_still=False)
        parts = read_exr(self.out / 'masters' / 'exr' / 'sh030_0003.exr')
        self.assertEqual(len(made['aov']['passes']), 6)
        for name in made['aov']['passes']:
            self.assertTrue(any(p.startswith(name) for p in parts), f'{name} missing from {sorted(parts)}')
        self.assertNotIn('Volume Indirect', parts)
        for name, data in parts.items():
            self.assertTrue(np.isfinite(data).all(), f'{name} has NaN or Inf')

    # ---- bypass -------------------------------------------------------------
    def test_bypassing_the_layers_restores_the_combined_pixels(self):
        self.room()
        base = self.pixels()
        self.install(graph({'bloom': 1.0, 'haze': 0.6, 'haze_start_m': 4, 'haze_depth_m': 6, 'wrap': 1.0},
                           shimmer={'offset_m': 0.3, 'displace_px': 6}, anchors={'targets': ['actor']}))
        ref_node = {'id': 'layer_5_optical', 'layer': 5, 'type': 'optical', 'start_frame': 1, 'end_frame': 7,
                    'params': {'scale_m': 1.0, 'speed_mps': 0.0, 'freq_hz': 0.0, 'mode': 'shimmer',
                               'radius_m': 1.0, 'displace_px': 6, 'noise_scale_m': 0.3}}
        B.build_optical_fx(bpy, ref_node)
        self.assertGreater(np.abs(self.pixels() - base).max(), 0.05)
        self.assertEqual(V.set_bypass(bpy, self.scene, 5), 1)
        self.assertEqual(V.set_bypass(bpy, self.scene, 9), 3)
        self.assertLessEqual(np.abs(self.pixels()[..., :3] - base[..., :3]).max(), 1e-4)
        V.set_bypass(bpy, self.scene, bypass=False)
        self.assertGreater(np.abs(self.pixels() - base).max(), 0.05)

    # ---- each stage ---------------------------------------------------------
    def test_bloom_spreads_light_from_emitters_only_inside_its_window(self):
        solid('lamp', (0.25, 0.25, 0.25), (0, 0, 0), (1.0, 0.6, 0.2), 30.0)
        base = self.pixels()
        self.install(graph({'bloom': 1.0}, end=4))
        halo = lambda image: float(image[32, 38:44, 0].mean())        # just right of the 4 px lamp
        self.assertGreater(halo(self.pixels(2)), halo(base) + 0.02)
        self.assertLessEqual(np.abs(self.pixels(5) - base).max(), 1e-4)

    def test_haze_grows_with_distance_and_keeps_alpha(self):
        solid('near', (1, 0.1, 1), (-1, -2, 0), (0.0, 0.0, 0.0))      # 4 m from the camera
        solid('far', (1, 0.1, 1), (1, 4, 0), (0.0, 0.0, 0.0))         # 10 m
        self.scene.render.film_transparent = True
        base = self.pixels()
        self.install(graph({'haze': 1.0, 'haze_color': [0.4, 0.5, 0.6], 'haze_start_m': 3, 'haze_depth_m': 10}))
        hazed = self.pixels()
        near, far = hazed[32, 16, :3], hazed[32, 48, :3]
        self.assertGreater(float(far[2]), float(near[2]) + 0.2)
        np.testing.assert_allclose(near, np.array([0.4, 0.5, 0.6]) * 0.095, atol=0.04)     # (4-3)/10
        np.testing.assert_allclose(hazed[..., 3], base[..., 3], atol=1e-4)

    def test_light_wrap_brightens_only_the_inside_edge_of_the_named_object(self):
        solid('wall', (6, 0.1, 6), (0, 2, 0), (0.8, 0.8, 0.8))
        solid('actor', (2.0, 0.2, 2.0), (0, 0, 0), (0.02, 0.02, 0.02))       # columns 16..48
        base = self.pixels()
        self.install(graph({'wrap': 1.0, 'wrap_px': 6, 'wrap_objects': ['actor']}))
        added = (self.pixels() - base)[..., 0]
        self.assertGreater(float(added[32, 17]), 0.05)                 # edge of the actor
        self.assertLess(float(added[32, 32]), 0.01)                    # its centre
        self.assertLess(float(np.abs(added[32, 4])), 0.01)             # the wall

    def constant_shift(self, shift_px, dispersion):
        """A white bar, and a full-frame sheet writing one constant displacement vector."""
        solid('bar', (0.75, 0.1, 6), (0, 1, 0), (1.0, 1.0, 1.0))      # columns 26..38
        mesh = bpy.data.meshes.new('sheet')                            # one face, so it writes once
        mesh.from_pydata([(-3, -1, -3), (3, -1, -3), (3, -1, 3), (-3, -1, 3)], [], [(0, 1, 2, 3)])
        sheet = bpy.data.objects.new('sheet', mesh)
        self.scene.collection.objects.link(sheet)
        material = bpy.data.materials.new('aov')
        material.use_nodes = True
        tree = material.node_tree
        tree.nodes.clear()
        out = B.shader(tree, 'ShaderNodeOutputAOV', {'Color': (shift_px, 0.0, 0.0, 1.0)})
        out.aov_name = B.DISPLACE_AOV
        clear = B.shader(tree, 'ShaderNodeBsdfTransparent').outputs[0]
        B.shader(tree, 'ShaderNodeOutputMaterial', {'Surface': clear})
        sheet.data.materials.append(material)
        self.install(graph({}, shimmer={'dispersion': dispersion}))
        row = self.pixels()[32]

        def centre(channel):
            weight = row[:, channel]
            return float((weight * np.arange(SIZE)).sum() / weight.sum())

        return [centre(c) for c in range(3)]

    def test_displacement_is_in_pixels_and_dispersion_is_capped(self):
        red, green, blue = self.constant_shift(8.0, 1.0)
        self.assertAlmostEqual(abs(green - 31.5), 8.0, delta=0.3)
        self.assertLessEqual(abs(red - blue), V.MAX_DISPERSION_PX + 0.1)
        self.assertGreater(abs(red - blue), V.MAX_DISPERSION_PX - 0.3)

    def test_no_dispersion_keeps_the_channels_together(self):
        red, green, blue = self.constant_shift(6.0, 0.0)
        self.assertAlmostEqual(red, green, delta=0.05)
        self.assertAlmostEqual(blue, green, delta=0.05)

    def test_a_shimmer_shell_never_shifts_further_than_displace_px(self):
        g = graph({}, shimmer={'offset_m': 0.1})
        self.install(g, shot_id='sh020', exr_root=self.out)
        node = {'id': 'layer_5_optical', 'layer': 5, 'type': 'optical', 'start_frame': 1, 'end_frame': 7,
                'params': {'scale_m': 1.0, 'speed_mps': 0.0, 'freq_hz': 0.0, 'mode': 'shimmer',
                           'radius_m': 1.5, 'displace_px': 4, 'noise_scale_m': 0.4}}
        B.build_optical_fx(bpy, node)
        self.scene.frame_set(3)
        bpy.ops.render.render(write_still=False)
        vectors = read_exr(self.out / 'masters' / 'exr' / 'sh020_0003.exr')[B.DISPLACE_AOV][..., :2]
        self.assertGreater(float(np.abs(vectors).max()), 0.2)
        self.assertLessEqual(float(np.abs(vectors).max()), 4.0)

    def test_flat_planes_sit_at_their_depth(self):
        solid('front', (0.5, 0.1, 1), (-0.5, -3, 0), (1.0, 0.0, 0.0))     # 3 m from the camera
        solid('back', (0.5, 0.1, 1), (0.5, 3, 0), (1.0, 0.0, 0.0))        # 9 m
        image = bpy.data.images.new('card', SIZE, SIZE, alpha=True, float_buffer=True)
        card = np.zeros((SIZE, SIZE, 4), np.float32)
        card[24:40, :] = (0.0, 1.0, 0.0, 1.0)
        image.pixels.foreach_set(card.ravel())
        self.install(graph({'planes': ['card'], 'plane_depths_m': [6]}))
        out = self.pixels()
        np.testing.assert_allclose(out[32, 24, :3], (1, 0, 0), atol=0.05)     # nearer box covers the card
        np.testing.assert_allclose(out[32, 40, :3], (0, 1, 0), atol=0.05)     # card covers the farther box
        np.testing.assert_allclose(out[4, 40, :3], (0, 0, 0), atol=0.05)      # clear part of the card

    # ---- ownership ----------------------------------------------------------
    def test_refuses_to_drop_a_foreign_compositor_and_restores_it(self):
        other = bpy.data.node_groups.new('mine', 'CompositorNodeTree')
        self.scene.compositing_node_group = other
        with self.assertRaisesRegex(ValueError, 'replace=True'):
            self.install(graph({'bloom': 0.5}))
        self.assertEqual(self.install(graph({'bloom': 0.5}), replace=True)['replaced'], 'mine')
        self.assertEqual(self.install(graph({'bloom': 0.7}))['replaced'], 'mine')      # reinstalling keeps it
        self.assertTrue(V.remove_vfx_compositor(bpy, self.scene))
        self.assertEqual(self.scene.compositing_node_group.name, 'mine')
        self.assertFalse(V.remove_vfx_compositor(bpy, self.scene))

    def test_bad_requests_leave_the_scene_untouched(self):
        for params, message in (({'blom': 1}, 'unknown parameter blom'),
                                ({'wrap': 1}, 'wrap_objects'),
                                ({'planes': ['nothing']}, 'plane_depths_m'),
                                ({'planes': ['nothing'], 'plane_depths_m': [2]}, 'no image named'),
                                ({'wrap': 1, 'wrap_objects': ['ghost']}, 'no object named ghost')):
            with self.subTest(message), self.assertRaisesRegex(ValueError, message):
                self.install(graph(params))
            self.assertIsNone(self.scene.compositing_node_group)
            self.assertFalse([g for g in bpy.data.node_groups if g.get('vfx_compositor')])


if __name__ == '__main__':
    unittest.main()
