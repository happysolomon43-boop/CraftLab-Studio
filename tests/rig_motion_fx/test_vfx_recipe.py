"""vfx-brief/v1 compiles deterministically; generic parameters drive every effect."""
import copy
import unittest

import numpy as np

from production_engine.time_contracts import FrameClock
from vfx_engine import recipe as R


def brief(**changes):
    value = {
        'schema': 'vfx-brief/v1', 'id': 'fx_vent_plume_01',
        'driver': 'pressurized radial gas expansion with thermal glow', 'style_profile': 'cinematic_pbr',
        'scale_m': 2.4, 'seed': 4201,
        'time_span': {'start_frame': 100, 'end_frame': 220, 'fps_num': 24000, 'fps_den': 1001},
        'anchors': {'emitter': {'object_id': 'nozzle_01', 'socket': 'tip'},
                    'colliders': [{'object_id': 'wall_a', 'hash': 'sha256:' + 'a' * 64}]},
        'light_role': {'casts_shadows': True, 'peak_kelvin_or_rgb': {'kelvin': 3100}, 'spill_radius_m': 6.0,
                       'exposure_ev': 1.2},
        'layers': {str(i): {'builder': b, 'scale_m': 1.0 + i / 10, 'speed_mps': i, 'freq_hz': 0.5}
                   for i, b in enumerate(('volumetric', 'geonodes', 'geonodes', 'destruction', 'optical', 'light',
                                          'optical', 'geonodes', 'compositor', 'audio_cue'), 1)}}
    value.update(changes)
    return value


CLOCK = FrameClock('24000/1001', 0, 240)


class Envelope(unittest.TestCase):
    def test_legacy_fade_window_is_unchanged(self):
        e = {'at': .1, 'until': .9, 'fade_in': .2, 'fade_out': .2, 'intensity': .8}
        for t, expected in ((0.05, 0), (.2, .4), (.5, .8), (.8, .4), (.9, 0)):
            self.assertAlmostEqual(R.envelope(e, t), expected)

    def test_phases_run_in_order_and_end_silent(self):
        env = R.PhaseEnvelope.build(0, 100)
        levels = [env.intensity(f) for f in range(100)]
        self.assertEqual(levels[0], 0)
        self.assertEqual(max(levels), 1.0)
        self.assertEqual([env.phase_at(f) for f in (0, 15, 25, 45, 70, 90)], list(R.PHASES))
        self.assertEqual(levels[-1], 0.0)
        rising = levels[:env.bounds[1]]
        self.assertEqual(rising, sorted(rising))
        self.assertEqual(env.evaluate(50)['release'], 1.0)
        self.assertEqual(env.evaluate(100)['intensity'], 0.0)

    def test_curves_loops_and_bad_bounds(self):
        stepped = R.PhaseEnvelope.build(0, 60, curves={'sustain': {'kind': 'stepped', 'on_n': 3}})
        a, b = stepped._span(3)
        self.assertEqual(stepped.evaluate(a)['sustain'], stepped.evaluate(a + 2)['sustain'])
        eased = R.PhaseEnvelope.build(0, 60, curves={'release': {'kind': 'bezier', 'c': [0.1, 0.9]}})
        values = [eased.evaluate(f)['release'] for f in range(*eased._span(1))]
        self.assertEqual(values, sorted(values))
        loop = R.PhaseEnvelope.build(10, 40, [10, 14, 20, 26, 30, 30], loop=True)
        self.assertEqual(loop.intensity(12), loop.intensity(32))
        for kwargs in (dict(bounds=[0, 5, 9, 9, 9, 9]), dict(bounds=[5, 4, 9, 9, 9, 10]),
                       dict(bounds=[5, 6, 9, 9, 9, 200]), dict(curves={'peak': {'kind': 'bezier', 'c': [.9, .1]}}),
                       dict(curves={'peak': {'kind': 'ease'}})):
            with self.assertRaises(ValueError, msg=kwargs):
                R.PhaseEnvelope.build(0, 100, **kwargs)


class Compile(unittest.TestCase):
    def test_ten_layers_compile_identically_twice(self):
        first, second = R.compile_recipe(brief(), CLOCK), R.compile_recipe(copy.deepcopy(brief()), CLOCK)
        self.assertEqual(first.sha256, second.sha256)
        self.assertEqual(first.to_json(), second.to_json())
        self.assertEqual(len(first.nodes), 10)
        self.assertEqual(R.VFXGraph.from_dict(first.to_dict()).sha256, first.sha256)

    def test_order_follows_inputs_and_seeds_are_derived(self):
        graph = R.compile_recipe(brief(), CLOCK)
        position = {n['id']: i for i, n in enumerate(graph.nodes)}
        for node in graph.nodes:
            self.assertTrue(all(position[i] < position[node['id']] for i in node['inputs']), node['id'])
            self.assertEqual(node['seed_derived'], R.seed_for(4201, node['id']))
        self.assertEqual(graph.node('layer_6_light')['inputs'],
                         ['layer_1_volumetric', 'layer_2_geonodes', 'layer_3_geonodes'])
        self.assertEqual(graph['audio_cues'][0]['gain_source'], 'layer_6_light')

    def test_physical_parameters_not_names_change_the_result(self):
        slow = brief()
        fast = brief(layers={**brief()['layers'], '1': {'builder': 'volumetric', 'scale_m': 9.0, 'speed_mps': 40,
                                                          'params': {'buoyancy': -2.0}}})
        a, b = R.compile_recipe(slow, CLOCK), R.compile_recipe(fast, CLOCK)
        self.assertNotEqual(a.sha256, b.sha256)
        self.assertEqual(b.node('layer_1_volumetric')['params']['buoyancy'], -2.0)
        # The same numbers under a different narrative driver build the same nodes.
        c = R.compile_recipe(brief(driver='cold dense vapour sinking from a cracked seal'), CLOCK)
        self.assertEqual(c.nodes, a.nodes)

    def test_layer_timing_follows_its_phases(self):
        graph = R.compile_recipe(brief(layers={'4': {'builder': 'destruction', 'scale_m': 1,
                                                     'phases': ['release', 'peak']},
                                               '8': {'builder': 'geonodes', 'scale_m': 1,
                                                     'phases': ['residue']}}), CLOCK)
        env = graph.envelope
        self.assertEqual((graph.nodes[0]['start_frame'], graph.nodes[0]['end_frame']),
                         (env.bounds[0], env.bounds[2]))
        self.assertEqual(graph.nodes[1]['end_frame'], 220)

    def test_stylized_cadence_reaches_npr_nodes(self):
        graph = R.compile_recipe(brief(layers={'2': {'builder': 'npr', 'scale_m': 1}}), CLOCK,
                                 {'animation_rules': {'exposure_cadence': 'on-2s'}})
        self.assertEqual(graph.nodes[0]['params']['hold_frames'], 2)

    def test_fail_closed(self):
        layers = brief()['layers']
        cases = [
            dict(schema='vfx-brief/v0'), dict(id='Bad ID'), dict(driver='   '), dict(style_profile='neon'),
            dict(scale_m=0), dict(seed=2 ** 32), dict(layers={}), dict(layers={'11': layers['1']}),
            dict(layers={'01': layers['1']}), dict(layers={'1': {'builder': 'volumetric', 'scale_m': 0}}),
            dict(layers={'1': {'builder': 'smokey', 'scale_m': 1}}),
            dict(layers={'1': {**layers['1'], 'inputs': [2]}}),
            dict(layers={'1': {**layers['1'], 'inputs': [2]}, '2': {**layers['2'], 'inputs': [1]}}),
            dict(light_role={**brief()['light_role'], 'casts_shadows': False}),
            dict(anchors={'colliders': [{'object_id': 'a', 'hash': 'abc'}]}),
            dict(state_delta_out='../outside.json'),
            dict(time_span={'start_frame': 100, 'end_frame': 100, 'fps_num': 24, 'fps_den': 1}),
        ]
        for change in cases:
            with self.assertRaises(ValueError, msg=change):
                R.compile_recipe(brief(**change), CLOCK)
        with self.assertRaisesRegex(ValueError, 'clock is'):
            R.compile_recipe(brief(), FrameClock(24, 0, 240))
        with self.assertRaisesRegex(ValueError, 'leave the clock'):
            R.compile_recipe(brief(), FrameClock('24000/1001', 0, 150))
        with self.assertRaisesRegex(ValueError, 'light_role'):
            R.compile_recipe({k: v for k, v in brief().items() if k != 'light_role'}, CLOCK)
        tampered = R.compile_recipe(brief(), CLOCK).to_dict()
        tampered['seed'] = 1
        with self.assertRaisesRegex(ValueError, 'hash'):
            R.VFXGraph.from_dict(tampered)


class CacheInputs(unittest.TestCase):
    def test_render_cache_hashes_the_effect_and_look_code(self):
        from production_engine import cache
        cache.clear_caches()
        names = {p.as_posix() for p in cache.shared_inputs()}
        for tail in ('/vfx_engine/recipe.py', '/look_engine/lighting.py'):
            self.assertTrue(any(n.endswith(tail) for n in names), tail)


class ForceFields(unittest.TestCase):
    def brief(self, forces):
        brief = {'schema': 'vfx-brief/v1', 'id': 'fx_field', 'driver': 'a measured push', 'scale_m': 1.0, 'seed': 3,
                 'style_profile': 'cinematic_pbr',
                 'time_span': {'start_frame': 1, 'end_frame': 49, 'fps_num': 24, 'fps_den': 1},
                 'layers': {'2': {'builder': 'geonodes', 'scale_m': 1.0}}}
        if forces is not None:
            brief['forces'] = forces
        return R.compile_recipe(brief, FrameClock(24, 0, 100))

    def field(self, **values):
        return self.brief([{'id': 'f1', 'shape': 'uniform', 'strength_mps2': 4.0, **values}])['forces'][0]

    def test_recipes_without_fields_keep_their_hash_and_fields_change_it(self):
        plain, empty = self.brief(None), self.brief([])
        self.assertNotIn('forces', plain.data)
        self.assertEqual(plain.sha256, empty.sha256)
        pushed = self.brief([{'id': 'f1', 'shape': 'uniform', 'strength_mps2': 1.0}])
        self.assertNotEqual(plain.sha256, pushed.sha256)
        self.assertEqual(R.VFXGraph.from_dict(pushed.to_dict()).sha256, pushed.sha256)

    def test_bad_fields_fail_closed(self):
        ok = {'id': 'f1', 'shape': 'uniform', 'strength_mps2': 1.0}
        for bad in ([{**ok, 'shape': 'gale'}], [{**ok, 'direction': [0, 0, 0]}], [ok, ok], [{**ok, 'power': 2}],
                    [{**ok, 'front_speed_mps': 3.0}], [{**ok, 'start_frame': 9, 'end_frame': 9}]):
            with self.assertRaises(ValueError, msg=bad):
                self.brief(bad)

    def test_uniform_direction_is_normalised_and_radius_bounds_it(self):
        field = self.field(direction=[3, 4, 0], radius_m=10, falloff=1)
        np.testing.assert_allclose(R.field_acceleration(field, (0, 0, 0), 0), (2.4, 3.2, 0))
        np.testing.assert_allclose(R.field_acceleration(field, (0, 0, 5), 0), (1.2, 1.6, 0))
        np.testing.assert_allclose(R.field_acceleration(field, (0, 0, 11), 0), (0, 0, 0))

    def test_a_radial_front_reaches_a_point_when_distance_equals_speed_times_time(self):
        field = self.field(shape='radial', front_speed_mps=10, front_width_m=1)
        at = lambda seconds: R.field_acceleration(field, (5, 0, 0), seconds)[0]
        self.assertEqual(at(0.0), 0.0)
        self.assertAlmostEqual(at(0.5), 4.0)
        self.assertEqual(at(0.8), 0.0)

    def test_vortex_is_tangential(self):
        field = self.field(shape='vortex', direction=[0, 0, 1])
        acceleration = R.field_acceleration(field, (2, 0, 7), 0)
        np.testing.assert_allclose(acceleration, (0, 4, 0), atol=1e-12)

    def test_turbulence_is_divergence_free_and_evolves(self):
        field = self.field(shape='turbulence', scale_m=1.7, freq_hz=0.5)
        rng, h = np.random.RandomState(4), 1e-5
        for point in rng.uniform(-3, 3, (20, 3)):
            divergence = 0.0
            for axis in range(3):
                step = np.eye(3)[axis] * h
                divergence += (R.field_acceleration(field, point + step, 0.3)[axis]
                               - R.field_acceleration(field, point - step, 0.3)[axis]) / (2 * h)
            self.assertLess(abs(divergence), 1e-5)
        self.assertFalse(np.allclose(R.field_acceleration(field, (1, 1, 1), 0),
                                     R.field_acceleration(field, (1, 1, 1), 0.4)))


if __name__ == '__main__':
    unittest.main()
