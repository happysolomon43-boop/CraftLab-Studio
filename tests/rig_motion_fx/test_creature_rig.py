"""Story creatures: declared rigs (no Blender) and parity with the retired builder."""
import json
import unittest
from pathlib import Path

from roblox_adapter import creature_motion as dog
from roblox_adapter.creatures import STYLES, describe, is_creature

from tests.rig_motion_fx import creature_snapshot

try:
    import bpy
except ImportError:  # pragma: no cover - host without Blender's module
    bpy = None

# Produced by bounce/render/creatures.py in Blender before it was removed.
REFERENCE = Path(__file__).with_name('creature_parity.json')


class DescriptionTests(unittest.TestCase):
    def joints(self, key, **kwargs):
        return {j.props[key] for j in describe('dog', **kwargs).joints if key in j.props}

    def test_dog_rig_declares_exactly_the_animated_joints(self):
        self.assertEqual(self.joints('dog_motion_joint', dog_rig=True), set(dog.JOINTS) | {'body'})
        self.assertEqual(self.joints('dog_face_joint', dog_rig=True, dog_face_rig=True),
                         {'jaw', 'tongue', 'eye_left', 'eye_right'})
        self.assertEqual(describe('dog').joints, [])

    def test_rigging_moves_no_part(self):
        plain, rigged = describe('dog:#112233:#445566:none:chest'), describe(
            'dog:#112233:#445566:none:chest', dog_rig=True)
        self.assertEqual([(p.kind, p.at, p.color) for p in plain.parts],
                         [(p.kind, p.at, p.color) for p in rigged.parts])

    def test_parents_are_declared_before_children(self):
        creature = describe('dog', dog_rig=True, dog_face_rig=True)
        for index, joint in enumerate(creature.joints):
            self.assertTrue(joint.parent is None or joint.parent in creature.joints[:index], joint.name)

    def test_style_strings_are_validated(self):
        self.assertTrue(all(is_creature(s) and describe(s).parts for s in STYLES))
        self.assertFalse(is_creature('turkey'))
        for bad in ('turkey', 'dog:red:#000000:none', 'dog:#000000', 'dog:#000000:#000000:none:hat'):
            with self.assertRaises(ValueError, msg=bad):
                describe(bad)
        with self.assertRaisesRegex(ValueError, 'head rig'):
            describe('dog', dog_face_rig=True)


@unittest.skipUnless(bpy, 'Blender module unavailable')
class ParityTests(unittest.TestCase):
    def test_every_variant_matches_the_retired_builder(self):
        expected = json.loads(REFERENCE.read_text(encoding='utf8'))
        import sys
        for path in creature_snapshot.RENDER_PATHS:
            if path not in sys.path:
                sys.path.insert(0, path)
        import creature_rig
        actual = creature_snapshot.build_all(bpy, creature_rig.build)
        self.assertEqual(set(actual), set(expected))
        for name in expected:
            for kind in ('meshes', 'joints'):
                self.assertEqual(len(actual[name][kind]), len(expected[name][kind]), f'{name} {kind}')
                for index, (got, want) in enumerate(zip(actual[name][kind], expected[name][kind])):
                    self.assert_close(got, want, f'{name} {kind}[{index}]')

    def test_comparison_notices_a_small_move(self):
        want = json.loads(REFERENCE.read_text(encoding='utf8'))['dog']['meshes'][0]
        moved = {**want, 'centre': [want['centre'][0] + .01, *want['centre'][1:]]}
        with self.assertRaises(AssertionError):
            self.assert_close(moved, want, 'dog')

    def assert_close(self, got, want, where):
        if isinstance(want, dict):
            self.assertEqual(set(got), set(want), where)
            for key in want:
                self.assert_close(got[key], want[key], f'{where}.{key}')
        elif isinstance(want, list):
            self.assertEqual(len(got), len(want), where)
            for a, b in zip(got, want):
                self.assert_close(a, b, where)
        elif isinstance(want, float):
            self.assertAlmostEqual(got, want, delta=2e-3, msg=where)
        else:
            self.assertEqual(got, want, where)


if __name__ == '__main__':
    unittest.main()
