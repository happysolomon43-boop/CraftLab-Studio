"""P08.1: anatomical head geometry, measured without Blender."""
import unittest

import numpy as np

from visual_asset_engine.modeling import face_geometry as F

HEAD = F.build_head()


def signed_area(mesh, face):
    a, b, c = mesh.vertices[list(face[:3])]
    return np.cross(b - a, c - a)


class HeadGeometryTests(unittest.TestCase):
    def test_every_part_is_watertight_and_faces_outward(self):
        for mesh in HEAD.meshes():
            with self.subTest(mesh.name):
                self.assertEqual(F.open_edges(mesh), [])
                self.assertGreater(F.volume(mesh), 0)

    def test_each_orbit_has_at_least_sixteen_loops_and_thick_lids(self):
        for side in F.SIDES:
            with self.subTest(side):
                self.assertGreaterEqual(len(HEAD.orbit_rings[side]), 16)
                inner = HEAD.skin.vertices[HEAD.margins[side, 'upper']]
                outer = HEAD.skin.vertices[HEAD.outer_margins[side, 'upper']]
                self.assertGreaterEqual(np.linalg.norm(outer - inner, axis=1).min(), 0.0015)

    def test_lids_clear_the_cornea_by_half_to_one_and_a_half_millimetres(self):
        gap = F.inner_radius(HEAD.eye_radius) - HEAD.eye_radius * F.CORNEA_APEX
        self.assertTrue(0.0005 <= gap <= 0.0015)

    def test_a_full_blink_seals_without_entering_the_cornea(self):
        apex = HEAD.eye_radius * F.CORNEA_APEX
        for side, name in F.SIDE_NAMES.items():
            centre = HEAD.eye_centres[side]
            lid = sorted({i for row in HEAD.orbit_rings[side] for i in row})
            for weight in (0.25, 0.5, 0.75, 1.0):
                moved = HEAD.skin.vertices + weight * HEAD.skin.shapes[f'eyeBlink{name}']
                self.assertGreaterEqual(np.linalg.norm(moved[lid] - centre, axis=1).min(), apex, (side, weight))
            shut = HEAD.skin.vertices + HEAD.skin.shapes[f'eyeBlink{name}']
            gap = np.linalg.norm(shut[HEAD.margins[side, 'upper']] - shut[HEAD.margins[side, 'lower']], axis=1)
            self.assertLessEqual(gap.max(), 0.0005, side)

    def test_the_closed_lips_overlap_so_teeth_cannot_show(self):
        rim, side = HEAD.skin.vertices[HEAD.mouth_rim], HEAD.landmarks['lip_side']
        n = len(rim)
        upper = [column for column in range(n) if side[column] > 0]
        self.assertGreaterEqual(len(upper), 24)
        for column in upper:
            self.assertLess(rim[column][2], rim[(n - column) % n][2], column)

    def test_the_mouth_cavity_stays_behind_the_skin(self):
        cavity = sorted({i for face, label in zip(HEAD.skin.faces, HEAD.skin.regions) if label == 'mouth' for i in face})
        lips = {i for face, label in zip(HEAD.skin.faces, HEAD.skin.regions) if label != 'mouth' for i in face}
        points = HEAD.skin.vertices[[i for i in cavity if i not in lips]]
        self.assertGreaterEqual((points[:, 1] - F.skin_y(points[:, 0], points[:, 2])).min(), F.CAVITY_WALL - 1e-9)

    def test_no_face_on_the_front_of_the_head_is_folded_over(self):
        skin = HEAD.skin
        for face, label in zip(skin.faces, skin.regions):
            if label in ('skin', 'orbit') and skin.vertices[list(face)][:, 1].mean() < -0.055:
                normal = signed_area(skin, face)
                self.assertLess(normal[1] / max(np.linalg.norm(normal), 1e-15), 0.05)

    def test_every_expression_shape_moves_something(self):
        parts = [HEAD.skin, HEAD.tongue]
        names = {name for mesh in parts for name in mesh.shapes}
        for name in sorted(names):
            with self.subTest(name):
                if name.startswith('corr_'):
                    continue
                self.assertGreater(max(np.abs(mesh.shapes[name]).max() for mesh in parts if name in mesh.shapes), 2e-4)

    def test_proportions_change_the_head_and_reject_nonsense(self):
        other = F.build_head(proportions={'eye_x': 0.035, 'mouth_half_width': 0.026, 'nose_length': 0.028})
        self.assertEqual(F.open_edges(other.skin), [])
        self.assertAlmostEqual(other.eye_centres['L'][0], 0.035)
        for bad in ({'eye_x': 1.0}, {'ears': 2}):
            with self.assertRaises(ValueError):
                F.build_head(proportions=bad)

    def test_a_supplied_head_must_be_closed(self):
        vertices, faces = F._skull(F.DEFAULT, 96, 72)
        surface = F.Surface.from_mesh(vertices, faces)
        self.assertEqual(F.open_edges(F.build_head(surface=surface).skin), [])
        with self.assertRaises(ValueError):
            F.Surface.from_mesh(vertices, faces[:-1])


if __name__ == '__main__':
    unittest.main()
