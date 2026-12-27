"""Geometry parity between construction_modelkit and the retired Forma kernel.

The reference meshes in fixtures/forma_parity.json were produced by Forma itself
(revision and library hash are recorded in the file) before it was removed, so
this suite keeps guarding CSG, lathe, extrusion and tube construction without it.
"""
import json
import tempfile
import unittest
from collections import Counter
from pathlib import Path

import numpy as np

try:
    import bpy
    from mathutils.bvhtree import BVHTree
except ImportError:  # pragma: no cover - host without Blender's module
    bpy = None

FIXTURE = Path(__file__).parent / 'fixtures' / 'forma_parity.json'
TOLERANCE = 0.005  # plan: volume and Hausdorff within 0.5 %


def volume(v, f):
    a, b, c = v[f[:, 0]], v[f[:, 1]], v[f[:, 2]]
    return float(np.einsum('ij,ij->i', a, np.cross(b, c)).sum() / 6.0)


def watertight(v, f):
    """Every directed edge appears once and its reverse exists (after position welding)."""
    _, weld = np.unique(np.round(v, 5), axis=0, return_inverse=True)
    w = weld.reshape(-1)[f]
    w = w[(w[:, 0] != w[:, 1]) & (w[:, 1] != w[:, 2]) & (w[:, 2] != w[:, 0])]
    edges = Counter((int(t[i]), int(t[(i + 1) % 3])) for t in w for i in range(3))
    return all(n == 1 and edges.get((b, a)) == 1 for (a, b), n in edges.items())


def samples(v, f, order=4):
    """Deterministic points on every triangle, including corners and edges."""
    bary = np.array([(i, j, order - i - j) for i in range(order + 1) for j in range(order + 1 - i)], float) / order
    return np.einsum('sk,tkd->tsd', bary, v[f]).reshape(-1, 3)


def hausdorff(a, b):
    def one_way(src, dst):
        tree = BVHTree.FromPolygons([tuple(p) for p in dst[0]], [tuple(int(i) for i in t) for t in dst[1]], all_triangles=True)
        return max(tree.find_nearest(tuple(p))[3] for p in samples(*src))
    return max(one_way(a, b), one_way(b, a))


@unittest.skipUnless(bpy, 'Blender module unavailable')
class FormaParityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from visual_asset_engine.modeling import construction_modelkit
        cls.mk = construction_modelkit
        cls.cases = json.loads(FIXTURE.read_text(encoding='utf8'))['cases']

    def setUp(self):
        self.mk.reset_scene()

    def mesh(self, obj):
        bpy.context.view_layer.update()
        graph = bpy.context.evaluated_depsgraph_get()
        evaluated = obj.evaluated_get(graph)
        me = evaluated.to_mesh()
        me.calc_loop_triangles()
        world = obj.matrix_world
        v = np.array([world @ p.co for p in me.vertices], float)
        f = np.array([t.vertices for t in me.loop_triangles], int)
        evaluated.to_mesh_clear()
        return v, f

    def check(self, name, obj):
        case = self.cases[name]
        ref = np.array(case['vertices'], float), np.array(case['triangles'], int)
        got = self.mesh(obj)
        diagonal = float(np.linalg.norm(np.ptp(ref[0], axis=0)))
        self.assertTrue(watertight(*ref), name + ': reference is open')
        self.assertTrue(watertight(*got), name + ': modelkit result is open')
        self.assertLessEqual(abs(volume(*got) - volume(*ref)) / abs(volume(*ref)), TOLERANCE, name + ': volume')
        self.assertLessEqual(hausdorff(got, ref) / diagonal, TOLERANCE, name + ': surface distance')

    def boolean(self, name, operation, cutter):
        target = self.mk.box('target', self.cases[name]['params']['size'])
        self.mk.apply_cuts(target, [cutter], op=operation, overshoot=0.0)
        self.check(name, target)

    def test_difference_through_hole(self):
        p = self.cases['difference']['params']
        self.boolean('difference', 'DIFFERENCE',
                     self.mk.cylinder('cutter', p['radius'], p['depth'], segments=p['segments']))

    def test_union_of_overlapping_boxes(self):
        p = self.cases['union']['params']
        self.boolean('union', 'UNION', self.mk.box('other', p['size'], location=p['offset']))

    def test_intersection_of_overlapping_boxes(self):
        p = self.cases['intersect']['params']
        self.boolean('intersect', 'INTERSECT', self.mk.box('other', p['size'], location=p['offset']))

    def test_lathe(self):
        p = self.cases['lathe']['params']
        self.check('lathe', self.mk.lathe('lathe', p['profile'], segments=p['segments']))

    def test_profile_extrusion(self):
        p = self.cases['extrude']['params']
        self.check('extrude', self.mk.extrude_profile('extrude', p['outline'], p['depth']))

    def test_straight_swept_tube(self):
        p = self.cases['tube_straight']['params']
        self.check('tube_straight', self.mk.tube_mesh('tube', p['points'], p['radius'] * 2, segments=p['segments']))

    def test_curved_swept_tube(self):
        p = self.cases['tube_arc']['params']
        self.check('tube_arc', self.mk.tube_mesh('tube', p['points'], p['radius'] * 2, segments=p['segments']))

    def test_parity_check_rejects_a_slightly_wrong_solid(self):
        p = self.cases['difference']['params']
        target = self.mk.box('target', p['size'])
        cutter = self.mk.cylinder('cutter', p['radius'] * 1.05, p['depth'], segments=p['segments'])
        self.mk.apply_cuts(target, [cutter], overshoot=0.0)
        with self.assertRaisesRegex(AssertionError, 'difference'):
            self.check('difference', target)

    def test_difference_built_by_a_sandboxed_script(self):
        from visual_asset_engine.construction.sandbox import execute_sandboxed
        p = self.cases['difference']['params']
        source = (
            'from visual_asset_engine.modeling import construction_modelkit as mk\n'
            "target = mk.box('target', studio.params['size'])\n"
            "cutter = mk.cylinder('cutter', studio.params['radius'], studio.params['depth'],\n"
            "                     segments=studio.params['segments'])\n"
            'mk.apply_cuts(target, [cutter], overshoot=0.0)\n')
        with tempfile.TemporaryDirectory() as t:
            inputs, scratch = Path(t) / 'inputs', Path(t) / 'scratch'
            inputs.mkdir()
            scratch.mkdir()
            env = execute_sandboxed(source, {'inputs_dir': inputs, 'scratch_dir': scratch, 'params': p})
        self.check('difference', env['target'])


if __name__ == '__main__':
    unittest.main()
