"""Live ``vfx_engine.builders`` checks: volumes, liquid sequences and effect lights in real Blender."""
import tempfile
import unittest
from pathlib import Path

import numpy as np

try:
    import bpy
except ImportError:
    bpy = None

from vfx_engine import builders as B
from vfx_engine import caches as C
from vfx_engine import recipe as R
from tests.rig_motion_fx import vfx_fixtures as F

BOUNDS = [[-1.0, -1.0, -1.0], [1.0, 1.0, 1.0]]
RES = (32, 32, 32)


def ball(radius, edge=0.0):
    """Density one inside ``radius`` of the domain centre, ``edge`` everywhere else (normalised units)."""
    axis = (np.arange(32) + 0.5) / 16 - 1
    x, y, z = np.meshgrid(axis, axis, axis, indexing='ij')
    return np.where(x * x + y * y + z * z <= radius * radius, 1.0, edge).astype(np.float32)


def luminance(pixels):
    return pixels[..., :3].mean(-1)


@unittest.skipUnless(bpy, 'needs Blender')
class Volumetric(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.out = Path(temp.name)
        F.empty_scene(bpy)

    def made(self, params, field=lambda n: ball(0.5)):
        graph = F.graph({'1': {'builder': 'volumetric', 'scale_m': 1.0, 'params': params}})
        cache = F.vdb_cache(self.out, graph, 'layer_1_volumetric', field, BOUNDS, RES)
        return graph.nodes[0], cache

    def test_grid_fills_its_domain_and_plays_the_right_file(self):
        from mathutils import Vector

        node, cache = self.made({}, lambda n: np.ones(RES))
        ref = B.build_volumetric(bpy, node, cache, frame_offset=100)
        obj, scene = ref.object(bpy), bpy.context.scene
        scene.frame_end = 200
        for frame, number in ((101, 1), (104, 4), (106, 6)):
            scene.frame_set(frame)
            grids = obj.evaluated_get(bpy.context.evaluated_depsgraph_get()).data.grids
            grids.load()
            self.assertEqual((grids.frame, Path(grids.frame_filepath).name), (number, f'f_{number:04d}.vdb'))
        corners = [obj.matrix_world @ Vector(c) for c in obj.evaluated_get(
            bpy.context.evaluated_depsgraph_get()).bound_box]
        np.testing.assert_allclose([min(c[i] for c in corners) for i in range(3)], BOUNDS[0], atol=1e-5)
        np.testing.assert_allclose([max(c[i] for c in corners) for i in range(3)], BOUNDS[1], atol=1e-5)
        self.assertEqual(obj['vfx_layer_id'], 1)

    def render_emitting(self, field, **params):
        node, cache = self.made({'breakup': 0, 'density': 0.05, 'emission_strength': 0.5,
                                 'emission_from': 'density', **params}, field)
        B.build_volumetric(bpy, node, cache)
        F.camera(bpy, ortho=2.0, size=100, samples=16)
        return luminance(F.render(bpy, 2))

    def test_domain_walls_are_not_visible(self):
        # A field reaching every wall at 30 % of its core: the outer 4 % must add at most 1 % of the peak.
        lum = self.render_emitting(lambda n: ball(0.5, edge=0.3))
        rows, peak = lum[45:55], lum[45:55, 45:55].mean()
        for band in (rows[:, :2], rows[:, -2:]):
            self.assertLessEqual(band.mean() / peak, 0.01)

    def test_a_saturated_box_still_has_no_hard_wall(self):
        lum = self.render_emitting(lambda n: np.ones(RES))
        rows, peak = lum[45:55], lum[45:55, 45:55].mean()
        self.assertLessEqual(rows[:, 0].mean() / peak, 0.01)        # at the wall itself
        self.assertLessEqual(rows[:, :2].mean() / peak, 0.025)      # worst case over the outer 4 %
        self.assertTrue(np.all(np.diff(rows[:, :6].mean(axis=0)) > 0), 'brightness rises smoothly inward')

    def test_hidden_outside_its_window_and_removable(self):
        node, cache = self.made({'emission_strength': 2.0, 'emission_from': 'density', 'emission_kelvin': 2400,
                                 'freq_hz': 1.0, 'speed_mps': 0.5})
        before = {bank: len(getattr(bpy.data, bank)) for bank in ('objects', 'volumes', 'materials')}
        B.build_volumetric(bpy, node, cache)
        F.camera(bpy)
        self.assertGreater(F.render(bpy, 3)[..., :3].max(), 0.05)
        self.assertEqual(F.render(bpy, 9)[..., :3].max(), 0.0)
        with self.assertRaisesRegex(ValueError, 'already built'):
            B.build_volumetric(bpy, node, cache)
        B.remove_built(bpy, node['id'])
        self.assertEqual(len(bpy.data.volumes), before['volumes'])
        self.assertEqual(len(bpy.data.materials), before['materials'])

    def test_unknown_parameters_and_foreign_caches_fail_closed(self):
        node, cache = self.made({})
        with self.assertRaisesRegex(ValueError, 'unknown parameter densty'):
            B.build_volumetric(bpy, {**node, 'params': {**node['params'], 'densty': 2}}, cache)
        with self.assertRaisesRegex(ValueError, 'no flame grid'):
            B.build_volumetric(bpy, {**node, 'params': {**node['params'], 'emission_strength': 1.0}}, cache)
        with self.assertRaisesRegex(ValueError, 'not the cache of'):
            B.build_volumetric(bpy, {**node, 'id': 'layer_2_volumetric'}, cache)
        cache.frame_path(3).write_bytes(cache.frame_path(3).read_bytes() + b'x')
        with self.assertRaises(C.CacheVerificationError):
            B.build_volumetric(bpy, node, cache)
        self.assertFalse(len(bpy.data.objects))


@unittest.skipUnless(bpy, 'needs Blender')
class Liquid(unittest.TestCase):
    def test_streams_changing_topology_from_disk(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        out = Path(temp.name)
        scene = F.empty_scene(bpy)
        graph = F.graph({'1': {'builder': 'liquid', 'scale_m': 1.0, 'params': {'foam': 0.5, 'spray_per_m2': 40}}},
                        end=4)
        node = graph.nodes[0]
        frames = {}
        for number in range(1, 4):
            obj = F.box(bpy, 'slab', (1.0, 1.0, 0.1 * number))
            if number == 3:                                  # different topology on one frame
                obj.modifiers.new('s', 'SUBSURF').levels = 1
            path = out / f'raw_{number:04d}.abc'
            C._export_frame(bpy, scene, [obj], path)
            frames[number] = path
            bpy.data.objects.remove(obj)
        cache = C.pin_frames(frames, out / 'pinned', graph=graph, node_id=node['id'], solver_kind='mantaflow',
                             blender_version=bpy.app.version_string, collider_snapshot={})
        ref = B.build_liquid(bpy, node, cache)
        self.assertEqual(len(ref.names), 3)
        counts, sprayed = [], []
        for index, obj in enumerate(ref.objects(bpy)):
            self.assertEqual(len(obj.data.vertices), 1, 'geometry stays in the external file')
            scene.frame_set(index + 1)
            visible = [o.name for o in ref.objects(bpy) if not o.hide_render]
            self.assertEqual(visible, [obj.name])
            spray = obj.modifiers['vfx_spray']
            spray.show_viewport = False
            graph_ = bpy.context.evaluated_depsgraph_get()
            counts.append(len(obj.evaluated_get(graph_).data.vertices))
            spray.show_viewport = True
            graph_ = bpy.context.evaluated_depsgraph_get()
            sprayed.append(len(obj.evaluated_get(graph_).data.vertices))
        self.assertEqual(counts[:2], [8, 8])
        self.assertGreater(counts[2], 8)
        self.assertTrue(all(more > base for more, base in zip(sprayed, counts)), (counts, sprayed))
        B.remove_built(bpy, node['id'])
        self.assertFalse(len(bpy.data.objects) or len(bpy.data.cache_files))


@unittest.skipUnless(bpy, 'needs Blender')
class InteractiveLight(unittest.TestCase):
    ROLE = {'casts_shadows': True, 'peak_kelvin_or_rgb': {'kelvin': 3000}, 'spill_radius_m': 8.0, 'exposure_ev': 1.0}

    def scene(self):
        F.empty_scene(bpy)
        F.box(bpy, 'floor', (6, 6, 0.1), (0, 0, -0.05))
        F.box(bpy, 'occluder', (0.6, 0.6, 0.05), (0.5, 0, 0.75))
        material = bpy.data.materials.new('grey')
        material.use_nodes = True
        bpy.data.objects['floor'].data.materials.append(material)
        F.camera(bpy, location=(0, 0, 5), rotation=(0, 0, 0), ortho=4.0, size=64, samples=24)

    def track(self):
        envelope = R.PhaseEnvelope.build(1, 21)
        return envelope, B.envelope_track(envelope, 1, 21, (0, 0, 1.5), 0.05)

    def test_casts_a_measurable_shadow_and_follows_the_track(self):
        self.scene()
        envelope, track = self.track()
        ref = B.build_interactive_lights(bpy, self.ROLE, track)
        light = ref.object(bpy)
        self.assertTrue(light.data.use_shadow)
        peak = envelope.bounds[1]
        lum = luminance(F.render(bpy, peak))
        # Camera looks down: 16 px per metre, centre (32, 32). The occluder's shadow falls near x = +1.
        shadow = lum[30:35, 46:51].mean()
        lit = lum[30:35, 13:18].mean()
        self.assertGreater(lit, 0.01)
        self.assertGreaterEqual((lit - shadow) / lit, 0.10)
        scene = bpy.context.scene
        for frame in (1, peak, 20):
            scene.frame_set(frame)
            self.assertAlmostEqual(light.data.energy, B.light_power(self.ROLE, track, frame), delta=1e-3)
        scene.frame_set(peak)
        self.assertAlmostEqual(light.data.energy, 200.0, delta=1e-3)

    def test_colour_comes_from_the_shared_colour_owner(self):
        from look_engine import color

        F.empty_scene(bpy)
        ref = B.build_interactive_lights(bpy, self.ROLE, self.track()[1], kind='AREA')
        np.testing.assert_allclose(ref.object(bpy).data.color, color.kelvin_to_linear_rgb(3000), atol=1e-6)


if __name__ == '__main__':
    unittest.main()
