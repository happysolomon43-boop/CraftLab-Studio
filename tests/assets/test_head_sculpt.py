"""Native head surface deformation and repeatable component fit."""
import math
import unittest

from character_engine import geometry as G
from reference_engine.common import ROOT, read


class NativeHeadTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base = read(ROOT/'assets/avatars_classic/ben/avatar.json')

    def test_different_identities_preserve_native_topology_and_neck_joint(self):
        mesh = G.reshape(self.base, G.shape({'head': 1.12}))['parts']['Head']
        shape = G.HeadFit(G.bounds(mesh), {'jaw': .9, 'cheeks': .7, 'temples': -.6, 'face_depth': .8})
        result = shape.mesh(mesh)
        for key in ('pivot', 'center', 'uvs', 'faces'):
            self.assertEqual(mesh[key], result[key])
        self.assertNotEqual(mesh['verts'], result['verts'])
        self.assertNotEqual(mesh['normals'], result['normals'])
        self.assertTrue(all(abs(math.hypot(*n)-1) < 1e-10 for n in result['normals']))
        self.assertTrue(all(math.isfinite(x) for vertex in result['verts'] for x in vertex))
        _, y, _ = G.bounds(mesh)
        self.assertEqual(y, G.bounds(result)[1])

    def test_component_fit_is_repeatable_across_wardrobe_variants(self):
        head = self.base['parts']['Head']
        first = G.HeadFit(G.bounds(head), {'face_depth': -.7, 'jaw': .8})
        later = G.HeadFit(first.reference, first.controls)
        eyewear = G.procedural('glasses')[0][2]
        self.assertNotEqual(first.mesh(eyewear)['verts'], eyewear['verts'])
        self.assertEqual(first.mesh(eyewear), later.mesh(eyewear))

    def test_procedural_glasses_follow_eye_spacing(self):
        narrow = G.procedural('glasses', eye_spacing=.75)[0][2]
        wide = G.procedural('glasses', eye_spacing=1.25)[0][2]
        self.assertNotEqual(narrow['verts'], wide['verts'])
        self.assertEqual(narrow['faces'], wide['faces'])
        self.assertTrue(all(len(set(triangle)) == 3 for triangle in wide['faces']))

    def test_curl_crown_is_clear_of_the_front_eye_line(self):
        for kind in ('curly', 'afro'):
            mesh = G.procedural(kind)[0][2]
            self.assertTrue(all(y >= .27 for x,y,z in mesh['verts'] if abs(x) < .27 and z < -.52))

    def test_zero_controls_are_a_geometry_noop_and_invalid_controls_are_rejected(self):
        head = self.base['parts']['Head']
        self.assertEqual(G.HeadFit(G.bounds(head), {'jaw': 0}).mesh(head), head)
        for controls in ({}, {'jaw': True}, {'jaw': 1.01}, {'face_depth': float('nan')}, {'nose': .2}):
            with self.subTest(controls=controls), self.assertRaises(ValueError):
                G.head_sculpt(controls)


if __name__ == '__main__':
    unittest.main()
