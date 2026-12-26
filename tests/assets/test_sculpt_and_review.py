"""P05.3: rung gates, brushes, Identity Bible sheet and role-aware geometry rules."""
import json
import tempfile
import unittest
from pathlib import Path

import numpy as np

from director_engine.creative.subject_graph import GEOMETRY_ROLES
from visual_asset_engine.construction import declarative
from visual_asset_engine.modeling import sculpt_pipeline as S

try:
    from PIL import Image
except ImportError:
    Image = None
try:
    import bpy
except ImportError:
    bpy = None


def grid(n=5):
    points = np.array([(x, y, 0.0) for y in range(n) for x in range(n)])
    tris = []
    for y in range(n - 1):
        for x in range(n - 1):
            a = y * n + x
            tris += [(a, a + 1, a + n + 1), (a, a + n + 1, a + n)]
    return points, tris


class BrushTest(unittest.TestCase):
    def test_brushes_move_only_the_region(self):
        points, tris = grid()
        for kind, options in (('grab', {'delta': (0, 0, 1)}), ('inflate', {'strength': .5}),
                              ('crease', {'strength': .2})):
            out = S.brush(points, tris, kind, (2, 2, 0), 1.5, **options)
            far = np.linalg.norm(points - (2, 2, 0), axis=1) >= 1.5
            self.assertTrue(np.array_equal(out[far], points[far]), kind)
            self.assertNotEqual(out[12, 2], 0.0, kind)

    def test_smooth_lowers_a_spike_and_unknown_brush_fails(self):
        points, tris = grid()
        points[12, 2] = 1
        out = S.brush(points, tris, 'smooth', (2, 2, 1), 2.0, strength=1.0, iterations=3)
        self.assertLess(out[12, 2], .5)
        with self.assertRaisesRegex(ValueError, 'Unknown sculpt brush'):
            S.brush(points, tris, 'melt', (0, 0, 0), 1)


class RungTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def evidence(self, rung, errors=0):
        out = {}
        for key in S.GATES[rung]:
            path = self.root / (key + '.json')
            body = {'summary': {'errors': errors}} if key == 'geometry_report' else {'passed': True}
            path.write_text(json.dumps(body))
            out[key] = path
        return out

    def test_rungs_advance_in_order_and_failures_do_not(self):
        with self.assertRaisesRegex(ValueError, 'requires S0'):
            S.submit_rung(self.root, 'hero', 'S1', self.evidence('S1'))
        S.submit_rung(self.root, 'hero', 'S0', self.evidence('S0'))
        self.assertFalse(S.submit_rung(self.root, 'hero', 'S1', self.evidence('S1', errors=2))['passed'])
        self.assertEqual(S.load_manifest(self.root, 'hero')['current_rung'], 'S0')
        S.submit_rung(self.root, 'hero', 'S1', self.evidence('S1'))
        S.submit_rung(self.root, 'hero', 'S2', self.evidence('S2'))
        S.submit_rung(self.root, 'hero', 'S1', self.evidence('S1', errors=1))
        self.assertEqual(S.load_manifest(self.root, 'hero')['current_rung'], 'S0')

    def test_missing_evidence_fails(self):
        with self.assertRaisesRegex(ValueError, 'evidence missing'):
            S.submit_rung(self.root, 'hero', 'S0', {})

    def test_roles_match_the_subject_graph(self):
        self.assertEqual(set(declarative.GEOMETRY_ROLES), set(GEOMETRY_ROLES))


@unittest.skipUnless(Image, 'needs Pillow')
class BibleTest(unittest.TestCase):
    def test_sheet_is_deterministic_and_fail_closed(self):
        from visual_asset_engine.construction.identity_bible import REQUIRED, build_identity_bible_sheet
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'bible.json').write_text(json.dumps({
                'asset_id': 'hero', 'rung': 'S4', 'tris': 12000, 'uv_fill': .7, 'height_m': 1.7,
                'sha256': 'a' * 64, 'materials': [{'name': 'skin', 'srgb': [200, 150, 120]}]}))
            with self.assertRaisesRegex(ValueError, 'evidence missing'):
                build_identity_bible_sheet(root, root / 'sheet.png')
            for name in REQUIRED:
                Image.new('RGBA', (64, 96), (120, 120, 120, 255)).save(root / name)
            first = build_identity_bible_sheet(root, root / 'a.png')
            self.assertEqual(first, build_identity_bible_sheet(root, root / 'b.png'))
            with Image.open(root / 'a.png') as sheet:
                self.assertEqual(sheet.size, (3840, 2160))


@unittest.skipUnless(bpy, 'needs the bpy module or a Blender Python')
class RoleGeometryTest(unittest.TestCase):
    def setUp(self):
        bpy.ops.wm.read_factory_settings(use_empty=True)

    def mesh(self, name, verts, faces, group=None, role='organic_skin'):
        data = bpy.data.meshes.new(name)
        data.from_pydata(verts, [], faces)
        o = bpy.data.objects.new(name, data)
        bpy.context.scene.collection.objects.link(o)
        if role:
            o['studio_geometry_role'] = role
        if group:
            o['studio_organic_group'] = group
        return o

    def cube(self, name, at=(0, 0, 0), size=(1, 1, 1), **tags):
        verts = [(at[0] + x * size[0] / 2, at[1] + y * size[1] / 2, at[2] + z * size[2] / 2)
                 for x in (-1, 1) for y in (-1, 1) for z in (-1, 1)]
        faces = [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)]
        return self.mesh(name, verts, faces, **tags)

    def errors(self):
        from visual_asset_engine.construction import check_geometry
        bpy.context.view_layer.update()
        return check_geometry.run(spec={'ground': False}, verbose=False)['errors']

    def test_interpenetrating_group_is_an_error(self):
        self.cube('torso', group='body')
        self.cube('arm', at=(.6, .2, .1), group='body')
        self.assertTrue(any('ASSEMBLED_SHAPES_INTERSECTION' in e for e in self.errors()))

    def test_welded_seam_is_allowed(self):
        self.cube('lower', group='body')
        self.cube('upper', at=(0, 0, 1), group='body')
        self.assertFalse([e for e in self.errors() if 'ASSEMBLED' in e])

    def test_thin_pad_on_skin_is_an_error(self):
        self.cube('torso')
        self.mesh('pad', [(-.3, -.3, .5005), (.3, -.3, .5005), (.3, .3, .5005), (-.3, .3, .5005)],
                  [(0, 1, 2, 3)], role=None, group=None)
        bpy.data.objects['pad']['studio_organic_group'] = 'body'
        self.assertTrue(any('STUCK_ON_PAD_ZFIGHT' in e for e in self.errors()))

    def test_crease_and_negative_scale_depend_on_role(self):
        # A closed wedge with a 20 degree ridge subdivided into four edges.
        import math
        h = math.tan(math.radians(20))
        verts, faces = [], []
        for i in range(5):
            verts += [(i * .25, 0, 0), (i * .25, 1, 0), (i * .25, 1, h)]
        for i in range(4):
            a, b = i * 3, i * 3 + 3
            faces += [(a, b, b + 1, a + 1), (a + 1, b + 1, b + 2, a + 2), (a + 2, b + 2, b, a)]
        faces += [(0, 1, 2), (12, 14, 13)]
        wedge = self.mesh('wedge', verts, faces)
        self.assertTrue(any('HARD_INTERSECTION_CREASE' in e for e in self.errors()))
        wedge['studio_geometry_role'] = 'rigid_prop'
        wedge.scale = (-1, 1, 1)
        self.assertFalse([e for e in self.errors() if 'CREASE' in e or 'negative scale' in e])
        wedge['studio_geometry_role'] = 'deforming_hero'
        self.assertTrue(any('negative scale' in e for e in self.errors()))


if __name__ == '__main__':
    unittest.main()
