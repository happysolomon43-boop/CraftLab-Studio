"""P08.3: one owner for colour, light and surface rules; the legacy owners are gone."""
import tempfile
import unittest
from pathlib import Path

from look_engine import materials as M
from tools import check_single_owner as owner
from tools.check_imports import violations

ROOT = Path(__file__).resolve().parents[2]


class Material(dict):
    name = 'oak_wood'


class SingleOwner(unittest.TestCase):
    def test_the_repository_has_one_owner_for_each_look_primitive(self):
        self.assertEqual(owner.violations(), [])

    def test_the_checker_catches_each_kind_of_second_owner(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / 'look_engine').mkdir()
            (root / 'look_engine/color.py').write_text(
                'def srgb_to_linear(c): return (c + 0.055) / 1.055\n'
                'def hex_to_linear(c): pass\ndef kelvin_to_linear_rgb(k): pass\ndef linear_to_srgb(c): pass\n')
            (root / 'look_engine/lighting.py').write_text('def apply_turntable_rig(): pass\n')
            self.assertEqual(owner.violations(root=root), [])
            (root / 'engine').mkdir()
            (root / 'engine/bad.py').write_text(
                'def hex_to_linear(v): pass\n'
                'def decode(c): return ((c + 0.055) / 1.055) ** 2.4\n'
                'def show(scene):\n    scene.view_settings.view_transform = "Raw"\n'
                '    setattr(scene.view_settings, "view_transform", "AgX")\n'
                'def apply_turntable_rig(): pass\n')
            found = owner.violations(root=root)
            self.assertEqual(len(found), 5, found)

    def test_retired_modules_are_gone_and_the_world_backend_stays(self):
        for name in ('materials', 'light_track', 'post'):
            self.assertFalse((ROOT / f'cinematic_engine/{name}.py').exists(), name)
        self.assertTrue((ROOT / 'world_engine/blender_backend.py').is_file())
        self.assertFalse((ROOT / 'bounce/render/blender_render.py').exists())


class Leaf(unittest.TestCase):
    def test_look_engine_imports_no_other_studio_package(self):
        allowed = {'studio_core', 'look_engine'}
        packages = {p.name for p in ROOT.iterdir() if (p / '__init__.py').is_file()}
        self.assertEqual(violations(['look_engine'], packages - allowed, ROOT), [])


class ProtectionFlags(unittest.TestCase):
    def allowed(self, flags, rule=None, explicit=False):
        return M.permission(Material(flags), rule or {'kind': 'wood'}, explicit=explicit)

    def test_plain_materials_accept_any_rule(self):
        self.assertTrue(self.allowed({}))
        self.assertTrue(self.allowed({}, explicit=True))

    def test_native_materials_refuse_explicit_rules_and_skip_automatic_ones(self):
        self.assertFalse(self.allowed({'studio_native_preserve_material': True}))
        with self.assertRaisesRegex(ValueError, 'native material'):
            self.allowed({'studio_native_preserve_material': True}, explicit=True)

    def test_architectural_and_fabricated_surfaces_change_only_on_request(self):
        for flag in ('studio_architectural_finish', 'studio_fabricated_surface'):
            self.assertFalse(self.allowed({flag: True}))
            self.assertTrue(self.allowed({flag: True}, explicit=True))

    def test_printed_artwork_is_never_recoloured(self):
        flags = {'studio_fabricated_surface': True, 'studio_fabricated_artwork': True}
        self.assertTrue(self.allowed(flags, {'kind': 'wood'}, explicit=True))
        with self.assertRaisesRegex(ValueError, 'artwork'):
            self.allowed(flags, {'kind': 'wood', 'color': '#ffffff'}, explicit=True)


if __name__ == '__main__':
    unittest.main()
