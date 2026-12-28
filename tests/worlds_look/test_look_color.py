"""look_engine colour and light maths that need no Blender."""
import ast
import unittest
from pathlib import Path

import numpy as np

from look_engine import color as C
from look_engine import lighting as L
from studio_core.io import SchemaError

ROOT = Path(__file__).resolve().parents[2]


class Conversions(unittest.TestCase):
    def test_transfer_curves_round_trip_for_scalars_tuples_and_arrays(self):
        for value in (0.0, 0.002, 0.04045, 0.18, 0.5, 1.0):
            self.assertAlmostEqual(C.linear_to_srgb(C.srgb_to_linear(value)), value, places=6)
        self.assertIsInstance(C.srgb_to_linear((0.5, 0.5, 0.5)), tuple)
        ramp = np.linspace(0, 1, 101)
        np.testing.assert_allclose(C.linear_to_srgb(C.srgb_to_linear(ramp)), ramp, atol=1e-6)
        self.assertAlmostEqual(C.srgb_to_linear(0.5), 0.214041, places=5)

    def test_hex_parsing_is_strict(self):
        self.assertEqual(len(C.hex_to_linear('#ff8000')), 3)
        self.assertEqual(C.hex_to_linear('#ff800080')[3], 128 / 255)
        self.assertEqual(C.hex_to_linear('#ffffff', alpha=0.25)[3], 0.25)
        for bad in ('ff8000', '#ff80', '#gg0000', 0xff):
            with self.assertRaises(SchemaError):
                C.hex_to_linear(bad)

    def test_kelvin_runs_from_red_through_neutral_to_blue(self):
        warm, neutral, cool = (C.kelvin_to_linear_rgb(k) for k in (2700, 6600, 12000))
        self.assertGreater(warm[0], warm[2])
        self.assertLess(cool[0], cool[2])
        self.assertLess(max(neutral) - min(neutral), 0.02)
        for bad in (999, 40001, '6500'):
            with self.assertRaises(SchemaError):
                C.kelvin_to_linear_rgb(bad)

    def test_this_package_is_a_leaf(self):
        allowed = {'__future__', 'contextlib', 'tempfile', 'math', 'pathlib', 'fnmatch', 'hashlib', 'json', 'dataclasses',
                   'numpy', 'PIL', 'cv2', 'scipy', 'bpy', 'bmesh', 'mathutils', 'studio_core', 'look_engine'}
        for path in (ROOT / 'look_engine').glob('*.py'):
            for node in ast.walk(ast.parse(path.read_text(encoding='utf-8'))):
                names = [a.name for a in node.names] if isinstance(node, ast.Import) else \
                    [node.module] if isinstance(node, ast.ImportFrom) and not node.level else []
                for name in names:
                    self.assertIn(name.split('.')[0], allowed, f'{path.name}:{node.lineno} imports {name}')


class ColorScript(unittest.TestCase):
    SCRIPT = {'schema': C.SCRIPT_SCHEMA, 'default': {'white_balance_k': 5600},
              'shots': {'s1': {}, 's2': {'exposure_ev': 2.0}, 's3': {'white_balance_k': 3200},
                        's4': {'exposure_ev': -2.0, 'motivation': 'lights go out'}}}

    def look(self, shot):
        return C.resolve_shot_look(self.SCRIPT, shot)

    def test_shots_inherit_the_default(self):
        self.assertEqual((self.look('s1')['white_balance_k'], self.look('s1')['exposure_ev']), (5600, 0.0))
        self.assertEqual(self.look('unlisted')['view_transform'], 'AgX')

    def test_unmotivated_jumps_are_flagged_and_motivated_ones_pass(self):
        exposure = C.audit_cut_continuity(self.look('s1'), self.look('s2'))
        self.assertEqual([j['kind'] for j in exposure['jumps']], ['exposure'])
        self.assertFalse(exposure['passed'])
        self.assertEqual(C.audit_cut_continuity(self.look('s1'), self.look('s3'))['jumps'][0]['kind'],
                         'white_balance')
        self.assertTrue(C.audit_cut_continuity(self.look('s1'), self.look('s4'))['passed'])

    def test_bad_scripts_are_refused(self):
        for bad in ({'schema': 'x'}, {'schema': C.SCRIPT_SCHEMA, 'shots': {'a': {'gain': 2}}},
                    {'schema': C.SCRIPT_SCHEMA, 'default': {'view_transform': 'Raw'}}):
            with self.assertRaises(SchemaError):
                C.validate_color_script(bad)


class Grading(unittest.TestCase):
    def test_cdl_identity_slope_and_saturation(self):
        pixels = np.array([[0.2, 0.4, 0.8]])
        np.testing.assert_allclose(C.apply_cdl(pixels, {}), pixels)
        np.testing.assert_allclose(C.apply_cdl(pixels, {'slope': [2, 1, 0.5]}), [[0.4, 0.4, 0.4]])
        grey = C.apply_cdl(pixels, {'saturation': 0})
        self.assertAlmostEqual(grey[0, 0], grey[0, 2])
        with self.assertRaises(SchemaError):
            C.validate_cdl({'power': 0})


class Lights(unittest.TestCase):
    def test_track_is_smooth_and_holds_the_last_key(self):
        light = {'type': 'area', 'position': [0, 0, 3], 'target': [0, 0, 0], 'power': 100, 'size': 1,
                 'color': '#000000', 'keys': [{'frame': 4, 'power': 300, 'color': '#ff0000', 'size': 3}]}
        states = L.sample_light_track(light, 7)
        self.assertEqual((len(states), states[2]['power'], states[2]['size']), (7, 200, 2))
        self.assertEqual((states[6]['color'], states[6]['power']), ((1.0, 0.0, 0.0), 300))
        with self.assertRaises(SchemaError):
            L.sample_light_track(light, 4)

    def test_camera_relative_rig_follows_the_camera(self):
        front = L.camera_relative_rig((0, -5, 1), (0, 0, 1))['lights']
        side = L.camera_relative_rig((5, 0, 1), (0, 0, 1))['lights']
        self.assertEqual([x['id'] for x in front], ['key', 'fill', 'rim'])
        key_front, key_side = front[0]['position_m'], side[0]['position_m']
        np.testing.assert_allclose(key_side[:2], [-key_front[1], key_front[0]])
        self.assertEqual(len(L.camera_relative_rig((0, -5, 1), (0, 0, 1), 'rim')['lights']), 1)

    def test_turntable_directions_match_the_azimuth_convention(self):
        np.testing.assert_allclose(L.direction(0, 0), (0, -1, 0), atol=1e-12)
        np.testing.assert_allclose(L.direction(90, 0), (1, 0, 0), atol=1e-12)
        self.assertAlmostEqual(L.azimuth_of(L.direction(-45, 30)), -45)
        key, fill, rim = L.TURNTABLE
        self.assertAlmostEqual(key[3] / fill[3], 3.0)
        self.assertEqual((key[1], key[2], key[1] + fill[1] - 45, key[1] + rim[1] - 45), (0, 40, 60, 145))

    def test_rig_and_world_contracts(self):
        row = {'id': 'k', 'kind': 'AREA', 'position_m': [0, 0, 1], 'target_m': [0, 0, 0], 'power': 10}
        L.validate_light_rig({'schema': L.RIG_SCHEMA, 'lights': [row]})
        for bad in ([row, row], [{**row, 'color': '#ffffff', 'kelvin': 3000}], [{**row, 'watts': 1}],
                    [{**row, 'keys': [{'frame': 5}, {'frame': 2}]}]):
            with self.assertRaises(SchemaError):
                L.validate_light_rig({'schema': L.RIG_SCHEMA, 'lights': bad})
        with self.assertRaisesRegex(SchemaError, 'needs path'):
            L.validate_world_light({'schema': L.WORLD_SCHEMA, 'kind': 'hdri'})

    def test_relight_report_needs_both_the_flip_and_the_warmth(self):
        warm = np.zeros((8, 8, 4))
        warm[..., 3] = 1
        cool = warm.copy()
        warm[:, :4, :3], warm[:, 4:, :3] = (0.5, 0.3, 0.2), (0.1, 0.06, 0.04)
        cool[:, :4, :3], cool[:, 4:, :3] = (0.1, 0.1, 0.12), (0.4, 0.4, 0.45)
        self.assertTrue(L.relight_report(warm, cool)['passed'])
        self.assertFalse(L.relight_report(warm, warm)['passed'])     # baked-in light does not flip

    def test_style_profile_switches(self):
        photo = L.render_profile_from_style({'render_family': 'pbr', 'camera_rules': {'physical_dof': True}})
        cel = L.render_profile_from_style({'render_family': 'npr', 'framerate_cadence': 'on-2s'})
        self.assertTrue(photo['use_raytracing'] and photo['use_motion_blur'] and photo['use_dof'])
        self.assertFalse(cel['use_raytracing'] or cel['use_motion_blur'] or cel['use_dof'])


if __name__ == '__main__':
    unittest.main()
