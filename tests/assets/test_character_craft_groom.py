"""P08.1 grooming: spec and shapes without Blender; curves, locks, cards and binding inside it."""
import unittest

import numpy as np

from visual_asset_engine.modeling import face_geometry as F
from visual_asset_engine.modeling import groom_geometry as G

try:
    import bpy
except ImportError:
    bpy = None

HEAD = F.build_head()


class GroomGeometryTests(unittest.TestCase):
    def test_the_spec_is_strict(self):
        self.assertEqual(G.validate_groom_spec({'region': 'brow_L'})['groom_id'], 'brow_L')
        for bad in ({'region': 'beard'}, {'colour': 1}, {'guide_count': 2.5}, {'clump': 2.0},
                    {'root_radius_m': 0.00001, 'tip_radius_m': 0.0001}):
            with self.subTest(bad), self.assertRaises(ValueError):
                G.validate_groom_spec(bad)

    def test_hair_patches_have_one_uv_island_without_overlaps(self):
        for region in G.REGIONS:
            with self.subTest(region):
                used, triangles, uvs = G.patch(HEAD, region)
                self.assertGreater(len(triangles), 4)
                self.assertTrue(((uvs >= 0) & (uvs <= 1)).all())
                t = uvs[np.asarray(triangles)]
                e, f = t[:, 1] - t[:, 0], t[:, 2] - t[:, 0]
                signed = e[:, 0] * f[:, 1] - e[:, 1] * f[:, 0]
                # one winding everywhere (slivers aside) means no folded UVs
                real = signed[np.abs(signed) > 1e-7]
                self.assertTrue((real > 0).all() or (real < 0).all())

    def test_guides_are_seeded_and_stay_out_of_the_head_and_off_the_face(self):
        first = G.styled_paths(HEAD, 40, length=0.09, seed=5)
        again = G.styled_paths(HEAD, 40, length=0.09, seed=5)
        np.testing.assert_array_equal(np.array(first), np.array(again))
        points = np.array(first)[:, 1:].reshape(-1, 3)                  # roots lie on the skin itself
        p = HEAD.proportions
        self.assertGreaterEqual(np.linalg.norm(points / [p.width, p.depth, p.height], axis=1).min(), 0.999)
        eyes = (points[:, 1] < -0.06) & (np.abs(points[:, 0]) < 0.045) & (np.abs(points[:, 2] - p.eye_z) < 0.012)
        self.assertEqual(int(eyes.sum()), 0)

    def test_locks_are_closed_and_cards_are_alpha_masked(self):
        control = G.styled_paths(HEAD, 1, length=0.07, seed=1)[0]
        vertices, faces, roots = G.lock_mesh(control, 0.012, 0.004)
        mesh = F.Mesh('lock', vertices, faces)
        self.assertEqual(F.open_edges(mesh), [])
        self.assertGreater(F.volume(mesh), 0)
        np.testing.assert_allclose(vertices[roots[-1]], control[0])
        alpha = G.card_alpha()
        self.assertGreater(alpha[5, 20:-20].mean(), 0.9)
        self.assertLess(alpha[-5].mean(), 0.5)


@unittest.skipIf(bpy is None, 'Blender (bpy) is not available')
class LiveGroomTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from visual_asset_engine.modeling import character_craft
        cls.craft = character_craft
        bpy.ops.wm.read_factory_settings(use_empty=True)
        cls.face = character_craft.build_face()
        cls.scalp = character_craft.build_scalp(cls.face)

    def check(self, scalp, groom):
        report = self.craft.verify_groom_binding(scalp, groom, self.face.rig)
        self.assertEqual(report.failures, [], groom.name)

    def test_curve_grooms_bind_on_scalp_and_brows_and_can_be_published(self):
        from visual_asset_engine.interoperability import dependencies as D
        for region in G.REGIONS:
            with self.subTest(region):
                scalp = self.scalp if region == 'scalp' else self.craft.build_scalp(self.face, region)
                groom = self.craft.build_curves_groom(
                    scalp, {'region': region, 'groom_id': 'test_' + region}, head=self.face.head)
                self.check(scalp, groom)
                D.node_group_signature(groom.modifiers[0].node_group,
                                       {scalp, groom, self.face.skin, self.face.rig}, {})

    def test_locks_and_cards_bind_and_an_unbound_lock_fails(self):
        paths = G.styled_paths(self.face.head, 3, length=0.07, seed=3)
        lock = self.craft.build_bezier_locks(self.scalp, [{'name': 'lock', 'points': paths[0]}])[0]
        card = self.craft.build_hair_cards(self.scalp, [{'name': 'card', 'points': paths[1]}])[0]
        rigid = self.craft.build_bezier_locks(
            self.scalp, [{'name': 'rigid', 'points': paths[2], 'attach': 'DEF_head'}])[0]
        for ob in (lock, card, rigid):
            self.check(self.scalp, ob)
        lock.modifiers.remove(lock.modifiers['SurfaceDeform'])
        report = self.craft.verify_groom_binding(self.scalp, lock, self.face.rig)
        self.assertFalse(report.passed)


if __name__ == '__main__':
    unittest.main()
