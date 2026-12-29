"""Whole-graph building, baking and the pure contracts of a placed effect."""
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
ROLE = {'casts_shadows': True, 'peak_kelvin_or_rgb': {'kelvin': 3000}, 'spill_radius_m': 8, 'exposure_ev': 1}


def brief(layers, brief_id='fx_test', **extra):
    return {'schema': R.BRIEF_SCHEMA, 'id': brief_id, 'driver': 'a measured physical test case',
            'style_profile': 'cinematic_pbr', 'scale_m': 1.0, 'seed': 11,
            'time_span': {'start_frame': 1, 'end_frame': 7, 'fps_num': 24, 'fps_den': 1}, 'layers': layers, **extra}


class PlacedEffect(unittest.TestCase):
    def entry(self, **extra):
        return {'brief': brief({'1': {'builder': 'volumetric', 'scale_m': 1.0}}), **extra}

    def test_every_shot_compiles_the_same_graph(self):
        first = R.scene_effect(self.entry(segment_start_frame=0))
        second = R.scene_effect(self.entry(segment_start_frame=4))
        self.assertEqual(R.compile_scene_effect(first, 24).sha256, R.compile_scene_effect(second, 24).sha256)
        with self.assertRaises(ValueError):
            R.compile_scene_effect(first, 30)

    def test_cadence_changes_the_graph(self):
        ones = R.compile_scene_effect(R.scene_effect(self.entry()), 24)
        twos = R.compile_scene_effect(R.scene_effect(self.entry(cadence='on-2s')), 24)
        self.assertNotEqual(ones.sha256, twos.sha256)

    def test_bad_entries_are_refused(self):
        for bad in ({'caches': {}}, self.entry(caches={'a': '../x'}), self.entry(caches={'a': '/x'}),
                    self.entry(segment_start_frame=-1), self.entry(cadence='on-9s'), self.entry(kind='preset')):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                R.scene_effect(bad)

    def test_revision_follows_recipe_and_caches(self):
        graph = R.compile_scene_effect(R.scene_effect(self.entry()), 24)
        base = R.effect_revision(graph, {'layer_1_volumetric': 'a' * 64})
        self.assertEqual(base, R.effect_revision(graph, {'layer_1_volumetric': 'a' * 64}))
        self.assertNotEqual(base, R.effect_revision(graph, {'layer_1_volumetric': 'b' * 64}))
        self.assertEqual(R.capabilities(graph), ['primary_volume', 'world_space_effect'])


@unittest.skipUnless(bpy, 'needs Blender')
class WholeGraph(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.out = Path(temp.name)
        F.empty_scene(bpy)

    def lit_volume(self, brief_id, where):
        graph = F.graph({'1': {'builder': 'volumetric', 'scale_m': 1.0}, '6': {'builder': 'light', 'scale_m': 0.2}},
                        light_role=ROLE, brief_id=brief_id)

        def field(_):
            grid = np.zeros((32, 32, 32), np.float32)
            grid[where] = 1.0
            return grid

        cache = F.vdb_cache(self.out / brief_id, graph, 'layer_1_volumetric', field, BOUNDS, (32, 32, 32))
        return graph, {'layer_1_volumetric': cache}

    def test_two_effects_share_one_scene_and_come_off_independently(self):
        low = self.lit_volume('low_fx', (slice(4, 8), slice(14, 18), slice(14, 18)))
        high = self.lit_volume('high_fx', (slice(24, 28), slice(14, 18), slice(14, 18)))
        first = B.build_graph(bpy, *low)
        before = sorted(o.name for o in bpy.data.objects)
        second = B.build_graph(bpy, *high)
        self.assertNotEqual(first['scope'], second['scope'])
        # Each light sits at its own field's centroid, read from the pinned grids.
        bpy.context.scene.frame_set(3)
        centres = [bpy.data.objects[report['nodes'][1]['objects'][0]].location.x for report in (first, second)]
        self.assertLess(centres[0], -0.5)
        self.assertGreater(centres[1], 0.5)
        B.remove_graph(bpy, second)
        self.assertEqual(sorted(o.name for o in bpy.data.objects), before)
        B.remove_graph(bpy, first)
        self.assertEqual(list(bpy.data.objects), [])

    def test_a_failing_node_leaves_nothing_behind(self):
        graph = F.graph({'1': {'builder': 'volumetric', 'scale_m': 1.0},
                         '5': {'builder': 'optical', 'scale_m': 1.0, 'params': {'mode': 'rim', 'nonsense': 1}}})
        cache = F.vdb_cache(self.out, graph, 'layer_1_volumetric', lambda n: np.ones((16,) * 3), BOUNDS, (16,) * 3)
        with self.assertRaises(ValueError):
            B.build_graph(bpy, graph, {'layer_1_volumetric': cache})
        self.assertEqual(list(bpy.data.objects), [])
        self.assertEqual(list(bpy.data.volumes), [])

    def test_missing_cache_stale_recipe_and_refused_compositing(self):
        graph, caches = self.lit_volume('fx_test', (slice(0, 4),) * 3)
        with self.assertRaises(ValueError):
            B.build_graph(bpy, graph)
        with self.assertRaises(ValueError):
            B.build_graph(bpy, graph, {**caches, 'layer_9_compositor': caches['layer_1_volumetric']})
        changed = F.graph({'1': {'builder': 'volumetric', 'scale_m': 2.0},
                           '6': {'builder': 'light', 'scale_m': 0.2}}, light_role=ROLE)
        with self.assertRaises(C.CacheVerificationError):
            B.build_graph(bpy, changed, caches)
        hazy = F.graph({'9': {'builder': 'compositor', 'scale_m': 1.0, 'params': {'bloom': 0.5}}})
        with self.assertRaises(ValueError):
            B.build_graph(bpy, hazy, composite=False)
        self.assertEqual(list(bpy.data.objects), [])
        report = B.build_graph(bpy, hazy)
        self.assertTrue(report['compositor'])
        B.remove_graph(bpy, report)
        self.assertIsNone(bpy.context.scene.compositing_node_group)

    def simulated(self):
        layers = {'4': {'builder': 'geonodes', 'scale_m': 0.5, 'speed_mps': 2.0,
                        'params': {'rate_per_s': 48, 'max_particles': 40}},
                  '1': {'builder': 'destruction', 'scale_m': 1.0, 'speed_mps': 1.0, 'params': {'pieces': 6}}}
        return F.graph(layers, anchors={'targets': ['crate']}, brief_id='break_fx')

    def test_bake_pins_simulated_layers_and_playback_streams_them(self):
        F.box(bpy, 'crate', (1, 1, 1), (0, 0, 2))
        graph = self.simulated()
        with self.assertRaises(ValueError):
            B.build_graph(bpy, graph)
        caches = B.bake_graph(bpy, graph, self.out)
        self.assertEqual(sorted(caches), ['layer_1_destruction', 'layer_4_geonodes'])
        self.assertEqual([o.name for o in bpy.data.objects], ['crate'])      # authoring objects are gone
        self.assertFalse(bpy.data.objects['crate'].hide_render)
        report = B.build_graph(bpy, graph, caches)
        names = [name for row in report['nodes'] for name in row['objects']]
        self.assertEqual(len(names), 12)                                    # six frames of each layer
        bpy.context.scene.frame_set(5)
        visible = [n for n in names if not bpy.data.objects[n].hide_render]
        self.assertEqual(len(visible), 2)
        self.assertTrue(bpy.data.objects['crate'].hide_render)
        B.remove_graph(bpy, report)
        self.assertEqual([o.name for o in bpy.data.objects], ['crate'])
        self.assertFalse(bpy.data.objects['crate'].hide_render)
        relative = {k: f'{k}/manifest.json' for k in caches}
        self.assertEqual(sorted(C.load_scene_caches(self.out, relative, graph)), sorted(caches))


if __name__ == '__main__':
    unittest.main()
