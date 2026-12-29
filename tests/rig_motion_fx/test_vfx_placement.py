"""A placed effect through requirement binding, native bake and the Blender render path."""
import copy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

try:
    import bpy
except ImportError:
    bpy = None

from director_engine.creative import requirements as Q
from vfx_engine import caches as C
from vfx_engine import recipe as R
from tests.rig_motion_fx import vfx_fixtures as F

CLOCK = {'fps': 24, 'total_frames': 24, 'segments': [{'start_frame': 0, 'end_frame': 12},
                                                    {'start_frame': 12, 'end_frame': 24}]}
ROLE = {'casts_shadows': True, 'peak_kelvin_or_rgb': {'kelvin': 3000}, 'spill_radius_m': 8, 'exposure_ev': 1}


def brief(layers, **extra):
    return {'schema': R.BRIEF_SCHEMA, 'id': 'floor-burst', 'driver': 'an impact throwing light across the floor',
            'style_profile': 'cinematic_pbr', 'scale_m': 1.0, 'seed': 3,
            'time_span': {'start_frame': 2, 'end_frame': 22, 'fps_num': 24, 'fps_den': 1}, 'layers': layers, **extra}


STROKES = {'3': {'builder': 'npr', 'scale_m': 1.0, 'params': {'mode': 'burst', 'origin_m': [0, 0, 1]}}}


def plan(entry_brief=None):
    entry_brief = entry_brief or brief(STROKES)
    return {'beats': [{'physics': {'vfx': [{'brief': entry_brief, 'segment_start_frame': start}]}}
                      for start in (0, 12)]}


def requirement(revision='0' * 64, **changes):
    return {'id': 'burst_visible', 'description': 'the burst reads on both sides of the cut', 'status': 'resolved',
            'asset_kind': 'effect', 'asset_id': 'vfx', 'instance': 'floor-burst', 'start_frame': 4, 'end_frame': 20,
            'revision': revision, 'capabilities': ['core_emitter', 'world_space_effect'], **changes}


def revision_of(entry_brief):
    entry = R.scene_effect({'brief': entry_brief})
    return R.effect_revision(R.compile_scene_effect(entry, 24), {})


class RequiredEffect(unittest.TestCase):
    def test_binds_across_a_cut_and_survives_the_bake(self):
        good = requirement(revision_of(brief(STROKES)))
        row = Q.bind([good], plan(), CLOCK)[0]
        self.assertEqual([(s['start_frame'], s['end_frame']) for s in row['spans']], [(4, 12), (12, 20)])
        record = R.effect_record({'segment_start_frame': 12}, R.compile_scene_effect(
            R.scene_effect({'brief': brief(STROKES)}), 24), {})
        second = copy.deepcopy([row])
        second[0]['spans'] = second[0]['spans'][1:]
        frames = [{'actors': {}}] * 12
        Q.verify_bake(second, 12, 24, 'stage', {}, [], frames, {'vfx': [record]})
        for broken in ([], [{**record, 'revision': '1' * 64}], [{**record, 'segment_start_frame': 0}]):
            with self.subTest(broken=broken), self.assertRaisesRegex(ValueError, 'absent from native bake'):
                Q.verify_bake(second, 12, 24, 'stage', {}, [], frames, {'vfx': broken})

    def test_legacy_stale_and_misplaced_effects_are_refused(self):
        good = requirement(revision_of(brief(STROKES)))
        with self.assertRaisesRegex(ValueError, 'binds asset_id "vfx"'):
            Q.bind([{**good, 'asset_id': 'raincloud'}], plan(), CLOCK)
        with self.assertRaisesRegex(ValueError, 'revision mismatch'):
            Q.bind([requirement()], plan(), CLOCK)
        with self.assertRaisesRegex(ValueError, 'does not cover'):
            Q.bind([{**good, 'end_frame': 24}], plan(), CLOCK)
        shifted = plan()
        shifted['beats'][1]['physics']['vfx'][0]['segment_start_frame'] = 11
        with self.assertRaisesRegex(ValueError, 'segment clock differs'):
            Q.bind([good], shifted, CLOCK)
        changed = plan()
        changed['beats'][1]['physics']['vfx'][0]['brief'] = {**brief(STROKES), 'seed': 4}
        with self.assertRaisesRegex(ValueError, 'inconsistent'):
            Q.bind([good], changed, CLOCK)

    def test_capability_must_come_from_the_compiled_graph(self):
        good = requirement(revision_of(brief(STROKES)), capabilities=['shadow_casting_light'])
        with self.assertRaisesRegex(ValueError, 'lacks geometry evidence'):
            Q.bind([good], plan(), CLOCK)


@unittest.skipUnless(bpy, 'needs Blender')
class RenderPath(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        F.empty_scene(bpy)

    def actor(self):
        root = bpy.data.objects.new('hero_root', None)
        bpy.context.scene.collection.objects.link(root)
        for frame, x in ((1, 0.0), (12, 5.5)):
            root.location = (x, 0, 0)
            root.keyframe_insert('location', frame=frame)
        for curve in root.animation_data.action.layers[0].strips[0].channelbags[0].fcurves:
            for key in curve.keyframe_points:
                key.interpolation = 'LINEAR'
        return {'hero': {'root': root}}

    def test_segment_offset_and_actor_anchor(self):
        from physics_engine.blender_backend import install_effects
        lit = brief({'6': {'builder': 'light', 'scale_m': 0.2}}, light_role=ROLE,
                    anchors={'emitter': {'object_id': 'hero'}})
        entry = R.scene_effect({'brief': lit, 'segment_start_frame': 12})
        rows = install_effects(bpy, self.actor(), {'fps': 24}, [entry])
        self.assertEqual(rows[0]['nodes'], ['layer_6_light'])
        light = bpy.data.objects[rows[0]['objects'][0]]
        scene = bpy.context.scene
        # Film frames 12..21 are this shot's scene frames 1..10.
        scene.frame_set(1)
        self.assertFalse(light.hide_render)
        self.assertAlmostEqual(light.location.x, 0.0, places=4)
        scene.frame_set(10)
        self.assertFalse(light.hide_render)
        self.assertAlmostEqual(light.location.x, 4.5, places=4)
        scene.frame_set(11)
        self.assertTrue(light.hide_render)

    def test_a_pinned_volume_streams_and_tampering_stops_the_shot(self):
        from physics_engine.blender_backend import install_effects
        smoke = brief({'1': {'builder': 'volumetric', 'scale_m': 1.0}})
        graph = R.compile_scene_effect(R.scene_effect({'brief': smoke}), 24)
        cache = C.CacheManifest.load(F.vdb_cache(self.root / 'vol', graph, 'layer_1_volumetric',
                                                 lambda n: np.ones((16,) * 3, np.float32),
                                                 [[-1, -1, -1], [1, 1, 1]], (16,) * 3).base_dir / C.MANIFEST_NAME)
        entry = R.scene_effect({'brief': smoke, 'caches': {'layer_1_volumetric': 'vol/manifest.json'}})
        with patch('physics_engine.blender_backend.ROOT', self.root):
            rows = install_effects(bpy, {}, {'fps': 24}, [entry])
            self.assertEqual(rows[0]['caches'], {'layer_1_volumetric': cache.sha256})
            self.assertTrue(rows[0]['objects'])
            victim = next((self.root / 'vol').rglob('*.vdb'))
            victim.write_bytes(victim.read_bytes() + b'x')
            F.empty_scene(bpy)
            with self.assertRaises(C.CacheVerificationError):
                install_effects(bpy, {}, {'fps': 24}, [entry])


if __name__ == '__main__':
    unittest.main()
