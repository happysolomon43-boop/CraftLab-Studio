"""A creative score's effect intents become the placed effects a shot renders."""
import copy
import unittest

from director_engine.creative import atelier
from tests.editorial_audio.test_creative import fixture
from vfx_engine.recipe import compile_scene_effect

BOUNDS = {'min': [-1.0, -2.0, 0.0], 'max': [1.0, 2.0, 1.0]}
DRAWN = {'layers': {'3': {'builder': 'npr', 'scale_m': 0.5, 'params': {'mode': 'burst'}},
                    '6': {'builder': 'light', 'scale_m': 0.4}},
         'light_role': {'casts_shadows': True, 'peak_kelvin_or_rgb': {'kelvin': 3200},
                        'spill_radius_m': 4.0, 'exposure_ev': 1.0}}


def intent(**changes):
    row = {'brief_id': 'floor_flash', 'shot_id': 0, 'span_frames': [30, 70],
           'physical_intent': 'a floor impact throwing streaks and light', 'target_bounds_m': BOUNDS,
           'style_profile_id': 'style_realistic_3d', 'priority': 6, 'recipe': copy.deepcopy(DRAWN)}
    row.update(changes)
    return row


class AtelierEffects(unittest.TestCase):
    def setUp(self):
        self.orig, self.ctx, self.score = fixture()

    def compile(self, *rows):
        self.score['vfx_briefs'] = list(rows)
        return atelier.compile_score(self.score, self.ctx, self.orig)

    def test_intent_without_a_recipe_places_nothing(self):
        row = intent()
        del row['recipe']
        row['status'] = 'compiled'            # an author cannot claim it
        plan, report = self.compile(row)
        self.assertEqual(report['vfx_briefs'][0]['status'], 'awaiting_recipe')
        self.assertTrue(all('physics' not in beat for beat in plan['beats']))

    def test_effect_crossing_a_cut_is_one_graph_on_both_beats(self):
        plan, report = self.compile(intent())
        row = report['vfx_briefs'][0]
        self.assertEqual((row['status'], row['beats']), ('compiled', [0, 1]))
        first, second = (beat['physics']['vfx'][0] for beat in plan['beats'])
        self.assertEqual((first['segment_start_frame'], second['segment_start_frame']), (0, 48))
        self.assertEqual(first['brief'], second['brief'])
        self.assertEqual(compile_scene_effect(first, 24).sha256, row['graph_sha256'])
        self.assertEqual(report['protected_beats'][1]['physics'], plan['beats'][1]['physics'])
        brief = first['brief']
        self.assertEqual(brief['layers']['3']['params']['origin_m'], [0.0, 0.0, 0.5])
        self.assertEqual((brief['scale_m'], brief['style_profile']), (4.0, 'cinematic_pbr'))

    def test_same_score_compiles_the_same_effect(self):
        one = self.compile(intent())[1]['vfx_briefs'][0]
        two = self.compile(intent())[1]['vfx_briefs'][0]
        self.assertEqual((one['graph_sha256'], one['revision']), (two['graph_sha256'], two['revision']))

    def test_the_shot_style_sets_cadence_and_profile(self):
        self.ctx['shot_styles'] = {'0': {'render_family': 'npr_cel', 'animation_rules': {'exposure_cadence': 'on-2s'}}}
        entry = self.compile(intent())[0]['beats'][0]['physics']['vfx'][0]
        self.assertEqual((entry['cadence'], entry['brief']['style_profile']), ('on-2s', 'stylized_npr'))

    def test_a_requirement_can_bind_the_compiled_effect(self):
        revision = self.compile(intent())[1]['vfx_briefs'][0]['revision']
        self.score['requirements'] = [{
            'id': 'flash', 'description': 'The impact flashes across the cut', 'status': 'resolved',
            'asset_kind': 'effect', 'asset_id': 'vfx', 'instance': 'floor_flash', 'start_frame': 30,
            'end_frame': 70, 'revision': revision, 'capabilities': ['shadow_casting_light']}]
        report = self.compile(intent())[1]
        self.assertEqual([s['beat'] for s in report['requirement_bindings'][0]['spans']], [0, 1])

    def test_simulated_layer_needs_a_cache(self):
        row = intent(recipe={'layers': {'4': {'builder': 'geonodes', 'scale_m': 0.3}}})
        with self.assertRaisesRegex(ValueError, 'layer_4_geonodes needs a pinned cache.*physics bake'):
            self.compile(row)

    def test_timing_must_match_the_named_shot(self):
        for changes, message in ((dict(shot_id=1), 'must begin inside shot'),
                                 (dict(shot_id=9), 'no shot is called'),
                                 (dict(span_frames=[30, 97]), 'past the end')):
            with self.subTest(changes), self.assertRaisesRegex(ValueError, message):
                self.compile(intent(**changes))

    def test_bad_recipes_name_the_brief(self):
        for recipe, message in (({'layers': {}}, 'at least one slot'),
                                ({'layers': DRAWN['layers']}, 'needs light_role'),
                                ({**DRAWN, 'preset': 'x'}, 'vfx recipe')):
            with self.subTest(message), self.assertRaisesRegex(ValueError, f'floor_flash.*{message}'):
                self.compile(intent(recipe=recipe))

    def test_cannot_place_the_same_effect_twice(self):
        entry = self.compile(intent())[0]['beats'][0]['physics']['vfx'][0]
        self.score['beats'][0]['native']['physics'] = {'vfx': [entry]}
        with self.assertRaisesRegex(ValueError, 'already places'):
            self.compile(intent())


if __name__ == '__main__':
    unittest.main()
