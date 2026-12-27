"""P05.4: donor repair on real GLB and .blend donors in Blender."""
import copy
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

from reference_engine.common import digest
from visual_asset_engine import external_library as X
from visual_asset_engine.modeling import donor_repair as D
from visual_asset_engine.modeling.donor_repair_blender import repair, validate_recipe

try:
    import bpy
except ImportError:
    bpy = None

ROOT = Path(__file__).resolve().parents[2]


def recipe(sha, operations=None, name='panel'):
    return {'schema': 'studio-donor-repair/v1', 'donor_sha256': sha, 'object': name,
            'operations': operations or [{'op': 'taubin', 'seeds': [{'point': [0, 0, .3]}],
                                          'core_radius': .25, 'feather_width': .25, 'iterations': 20}]}


class CoreTest(unittest.TestCase):
    def grid(self, n=9):
        v = np.array([[x * .1, y * .1, 0] for y in range(n) for x in range(n)])
        f = []
        for y in range(n - 1):
            for x in range(n - 1):
                a = y * n + x
                f.append([a, a + 1, a + n + 1, a + n])
        return v, f

    def test_pinned_vertices_do_not_move(self):
        v, f = self.grid()
        v[40, 2] = v[41, 2] = .2
        out, alpha = D.taubin_smooth(v, f, [40], .2, .2, pinned=[41])
        self.assertEqual(float(out[41, 2]), .2)
        self.assertEqual(alpha[41], 0)
        self.assertLess(out[40, 2], .2)

    def test_locked_normals_are_bit_exact_beside_an_edit(self):
        v, f = self.grid()
        after = v.copy()
        after[40, 2] = .2
        normals = np.tile([0., 0, 1], (len(f) * 4, 1))
        locked = np.ones(len(v), bool)
        locked[40] = False
        out = D.rotate_normals(v, after, f, normals, locked=locked)
        corners = np.array([i for face in f for i in face])
        np.testing.assert_array_equal(out[locked[corners]], normals[locked[corners]])
        self.assertTrue((out[corners == 39] == normals[corners == 39]).all())
        self.assertFalse(np.array_equal(D.rotate_normals(v, after, f, normals), normals))

    def test_folded_surface_normal_turns_over(self):
        v = np.array([[0., 0, 0], [1, 0, 0], [0, 1, 0]])
        flipped = D.rotate_normals(v, v * [1, -1, 1], [[0, 1, 2]], np.tile([0., 0, 1], (3, 1)))
        np.testing.assert_allclose(flipped, np.tile([0, 0, -1], (3, 1)), atol=1e-12)

    def test_cotangent_fit_is_independent_of_triangulation_density(self):
        # A rigid lift of the whole handle row must be reproduced by an unevenly spaced strip.
        xs = [0, .05, .1, .4, 1.0]
        v = np.array([[x, y, 0] for y in (0, .3) for x in xs], float)
        f = [[i, i + 1, i + 6, i + 5] for i in range(4)]
        handles = {0: v[0], 5: v[5], 4: v[4] + [0, 0, .2], 9: v[9] + [0, 0, .2]}
        out = D.arap_deform(v, f, handles, 2.0, .1, iterations=30)
        np.testing.assert_allclose(out[:, 1], v[:, 1], atol=1e-6)
        np.testing.assert_allclose(out[[1, 2, 3], 2], out[[6, 7, 8], 2], atol=1e-6)
        self.assertTrue((np.diff(out[:5, 2]) > 0).all())

    def test_recipe_is_validated_before_blender(self):
        good = recipe('a' * 64)
        validate_recipe(good)
        for change in ({'schema': 'x'}, {'donor_sha256': 'z' * 64}, {'operations': []}, {'extra': 1}):
            with self.assertRaises(ValueError):
                validate_recipe({**good, **change})
        for op in ({'op': 'delete'}, {**good['operations'][0], 'core_radius': float('nan')},
                   {**good['operations'][0], 'seeds': [{'vertex': 1, 'point': [0, 0, 0]}]},
                   {'op': 'arap', 'handles': [{'vertex': 1}], 'core_radius': 1, 'feather_width': 1}):
            with self.assertRaises(ValueError):
                validate_recipe(recipe('a' * 64, [op]))


@unittest.skipUnless(bpy, 'needs the bpy module or a Blender Python')
class RepairLiveTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def panel(self, skinned=False):
        """A dented panel with a UV seam down x=0.25 and tilted authored normals."""
        bpy.ops.wm.read_factory_settings(use_empty=True)
        bpy.ops.mesh.primitive_grid_add(x_subdivisions=16, y_subdivisions=16, size=2)
        obj = bpy.context.object
        obj.name = obj.data.name = 'panel'
        mesh = obj.data
        for v in mesh.vertices:
            v.co.z = .3 * max(0, 1 - (v.co.x ** 2 + v.co.y ** 2) / .06)
        layer = mesh.uv_layers.active
        for polygon in mesh.polygons:
            if polygon.center.x > .25:
                for i in polygon.loop_indices:
                    layer.uv[i].vector.x += .5
        tilt = np.array([.2, .1, 1.])
        mesh.normals_split_custom_set([tuple(tilt / np.linalg.norm(tilt))] * len(mesh.loops))
        if skinned:
            obj.vertex_groups.new(name='bone').add(range(len(mesh.vertices)), 1.0, 'REPLACE')
        return obj

    def coords(self, name='panel'):
        return np.array([tuple(v.co) for v in bpy.data.objects[name].data.vertices])

    def blend_donor(self, skinned=False):
        self.panel(skinned)
        before = self.coords()
        path = self.root / 'donor.blend'
        bpy.ops.wm.save_as_mainfile(filepath=str(path))
        return path, before

    def test_static_donor_keeps_exterior_and_normals_bit_exact(self):
        donor, before = self.blend_donor()
        sha = digest(donor)
        report = repair(bpy, donor, recipe(sha), self.root / 'fixed.blend')
        self.assertEqual(digest(donor), sha)
        self.assertEqual(report['normal_storage'], 'free_float')
        self.assertEqual(report['max_locked_coordinate_delta'], 0.0)
        self.assertEqual(report['max_locked_normal_error'], 0.0)
        self.assertGreater(report['moved_vertices'], 0)
        self.assertGreater(report['pinned_seam_vertices'], 0)
        after = self.coords()
        self.assertLess(after[:, 2].max(), before[:, 2].max() * .8)
        seam = np.abs(before[:, 0] - .25) < 1e-6
        np.testing.assert_array_equal(after[seam], before[seam])
        far = np.hypot(before[:, 0], before[:, 1]) > .75
        np.testing.assert_array_equal(after[far], before[far])

    def test_skinned_donor_uses_deforming_normals_and_keeps_weights(self):
        donor, _ = self.blend_donor(skinned=True)
        report = repair(bpy, donor, recipe(digest(donor)), self.root / 'fixed.blend')
        self.assertEqual(report['normal_storage'], 'fan_space')
        self.assertLess(report['max_locked_normal_error'], 2e-3)
        group = bpy.data.objects['panel'].data.vertices[0].groups[0]
        self.assertEqual(group.weight, 1.0)

    def test_arap_moves_the_handle_to_its_target(self):
        donor, _ = self.blend_donor()
        operations = [{'op': 'arap', 'handles': [{'point': [0, 0, .3], 'target': [0, 0, .5]}],
                       'core_radius': .3, 'feather_width': .3}]
        repair(bpy, donor, recipe(digest(donor), operations), self.root / 'fixed.blend')
        self.assertAlmostEqual(float(self.coords()[:, 2].max()), .5, delta=1e-6)

    def test_glb_donor_split_at_its_seam_stays_closed(self):
        self.panel()
        path = self.root / 'donor.glb'
        bpy.ops.export_scene.gltf(filepath=str(path), export_format='GLB', export_normals=True)
        report = repair(bpy, path, recipe(digest(path)), self.root / 'fixed.blend')
        self.assertGreater(report['vertex_count'], 17 * 17)     # seam split on export
        self.assertEqual(report['max_locked_coordinate_delta'], 0.0)
        welded = D.IndexedTopologyMap.build(self.coords(), [[0, 1, 2]])
        self.assertEqual(len(welded.positions), 17 * 17)

    def test_refusals(self):
        donor, _ = self.blend_donor()
        sha = digest(donor)
        for bad, message in ((recipe(sha, name='missing'), 'local mesh'),
                             (recipe(sha, [{'op': 'taubin', 'seeds': [{'point': [9, 9, 9]}], 'core_radius': .1,
                                            'feather_width': .1}]), 'no vertex within')):
            with self.assertRaisesRegex(ValueError, message):
                repair(bpy, donor, bad, self.root / 'never.blend')
        self.assertFalse((self.root / 'never.blend').exists())

    def test_intake_repair_command_publishes_candidate_and_receipt(self):
        shim = os.environ.get('BLENDER') or __import__('shutil').which('blender')
        if not shim:
            self.skipTest('needs a Blender executable')
        donor, _ = self.blend_donor()
        sha = digest(donor)
        env = {**os.environ, 'STUDIO_DONOR_DIR': str(self.root / 'donors')}
        with patch.dict(os.environ, {'STUDIO_DONOR_DIR': env['STUDIO_DONOR_DIR']}):
            X.intake_donor(donor, 'panel_v1', license='CC0-1.0', author='test', source='test', expected_sha256=sha)
        path = self.root / 'recipe.json'
        path.write_text(json.dumps(recipe(sha)))
        out = self.root / 'out' / 'fixed.blend'
        run = subprocess.run([sys.executable, str(ROOT / 'visual_asset_studio.py'), 'donor-repair', 'panel_v1',
                              str(path), str(out)], env=env, cwd=ROOT, capture_output=True, text=True, timeout=600)
        self.assertEqual(run.returncode, 0, run.stdout[-1500:] + run.stderr[-1500:])
        receipt = json.loads(out.with_suffix('.receipt.json').read_text())
        self.assertEqual((receipt['status'], receipt['license']), ('repair_candidate', 'CC0-1.0'))
        self.assertEqual(receipt['output_sha256'], digest(out))
        stale = copy.deepcopy(recipe('0' * 64))
        path.write_text(json.dumps(stale))
        again = subprocess.run([sys.executable, str(ROOT / 'visual_asset_studio.py'), 'donor-repair', 'panel_v1',
                                str(path), str(self.root / 'other.blend')], env=env, cwd=ROOT,
                               capture_output=True, text=True, timeout=600)
        self.assertNotEqual(again.returncode, 0)
        self.assertFalse((self.root / 'other.blend').exists())


if __name__ == '__main__':
    unittest.main()
