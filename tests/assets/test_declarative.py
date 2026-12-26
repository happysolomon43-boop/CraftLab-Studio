"""Declarative recipe features: validation, UV math, lights and modifier wiring. No Blender."""
import math
import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS

from visual_asset_engine.construction import declarative as D
from visual_asset_engine.construction.contracts import read
from visual_asset_engine.construction.recipe import compile_recipe

FIXTURE = Path(__file__).resolve().parents[2] / 'examples/construction/assembly'
CUBE_V = [[x, y, z] for x in (-1, 1) for y in (-1, 1) for z in (-1, 1)]
CUBE_F = [[0, 1, 3, 2], [4, 6, 7, 5], [0, 4, 5, 1], [2, 3, 7, 6], [0, 2, 6, 4], [1, 5, 7, 3]]


def uv_area(uvs):
    return abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(uvs, uvs[1:] + uvs[:1]))) / 2


def signed_uv_area(uvs):
    return sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(uvs, uvs[1:] + uvs[:1])) / 2


class ModifierValidationTest(unittest.TestCase):
    def test_every_supported_modifier_validates(self):
        rows = [{'type': 'bevel', 'width': .01}, {'type': 'subsurf', 'levels': 2},
                {'type': 'solidify', 'thickness': .02}, {'type': 'mirror', 'axes': ['x']},
                {'type': 'array', 'count': 3, 'offset': [1, 0, 0]}, {'type': 'weighted_normal'},
                {'type': 'triangulate'}, {'type': 'decimate', 'ratio': .5}]
        self.assertEqual(D.validate_modifiers(rows), rows)

    def test_bad_rows_raise_value_error_not_type_error(self):
        for rows in ([{'type': ['bevel']}], [{'type': 'mirror', 'axes': [['x']]}], [{'type': 'boolean'}],
                     [{'type': 'mirror', 'axes': ['x', 'x']}], [{'type': 'solidify', 'thickness': 0}],
                     [{'type': 'bevel', 'width': .1, 'extra': 1}], 'bevel'):
            with self.assertRaises(ValueError, msg=repr(rows)):
                D.validate_modifiers(rows)

    def test_geometry_multiplication_is_bounded(self):
        with self.assertRaisesRegex(ValueError, '4096'):
            D.validate_modifiers([{'type': 'subsurf', 'levels': 4}, {'type': 'array', 'count': 64, 'offset': [1, 0, 0]}])

    def test_scope_caps(self):
        self.assertEqual(D.component_cap({}), 4096)
        self.assertEqual(D.component_cap({'scope': 'prop'}), 1024)
        with self.assertRaises(ValueError):
            D.component_cap({'scope': 'universe'})


class ShapeValidationTest(unittest.TestCase):
    def test_metaball_needs_a_positive_element(self):
        with self.assertRaisesRegex(ValueError, 'positive'):
            D.validate_metaball({'balls': [{'position': [0, 0, 0], 'radius': 1, 'negative': True}]})

    def test_metaball_voxel_budget(self):
        with self.assertRaisesRegex(ValueError, 'too fine'):
            D.validate_metaball({'balls': [{'position': [0, 0, 0], 'radius': 5}], 'resolution': .002})

    def test_curve_rules(self):
        D.validate_curve({'points': [[0, 0, 0], [0, 0, 1]], 'radii': [.1, 0]})
        for bad in ({'points': [[0, 0, 0], [0, 0, 0]], 'radii': [1, 1]},
                    {'points': [[0, 0, 0], [0, 0, 1]], 'radii': [0, 0]},
                    {'points': [[0, 0, 0], [0, 0, 1]], 'radii': [1]}):
            with self.assertRaises(ValueError):
                D.validate_curve(bad)

    def test_lights_accept_only_their_own_parameters(self):
        base = {'id': 'k', 'position': [0, 0, 2], 'target': [0, 0, 0], 'energy': 10, 'color': [1, 1, 1]}
        D.validate_light({**base, 'size': 1})
        D.validate_light({**base, 'type': 'SPOT', 'radius': .1, 'spot_size': 60, 'spot_blend': .5})
        D.validate_light({**base, 'type': 'SUN', 'angle': 1})
        for bad in (base, {**base, 'type': 'POINT', 'spot_size': 30}, {**base, 'type': 'LASER'}):
            with self.assertRaises(ValueError):
                D.validate_light(bad)


class ProjectionTest(unittest.TestCase):
    def test_box_projection_never_mirrors_and_is_metric(self):
        uvs = D.project_uvs(CUBE_V, CUBE_F, 'box', scale=2)
        for i in range(6):
            face = uvs[i * 4:i * 4 + 4]
            self.assertAlmostEqual(uv_area(face), 1.0)
            self.assertGreater(signed_uv_area(face), 0, f'face {i} reads mirrored')

    def test_planar_uses_the_two_widest_axes(self):
        quad = [[0, 0, 0], [0, 4, 0], [0, 4, 2], [0, 0, 2]]
        self.assertAlmostEqual(uv_area(D.project_uvs(quad, [[0, 1, 2, 3]], 'planar')), 1.0)

    def test_cylinder_caps_have_area_and_sides_cross_the_seam_cleanly(self):
        n = 16
        ring = [[math.cos(math.tau * i / n), math.sin(math.tau * i / n)] for i in range(n)]
        verts = [[x, y, 0] for x, y in ring] + [[x, y, 1] for x, y in ring]
        sides = [[i, (i + 1) % n, (i + 1) % n + n, i + n] for i in range(n)]
        caps = [list(range(n))[::-1], list(range(n, 2 * n))]
        uvs = D.project_uvs(verts, sides + caps, 'cylindrical')
        for i in range(n):
            face = uvs[i * 4:i * 4 + 4]
            us = [u for u, _ in face]
            self.assertLess(max(us) - min(us), .5, 'face wraps backwards across the seam')
            self.assertGreater(uv_area(face), 0)
        for start in (n * 4, n * 4 + n):
            cap = uvs[start:start + n]
            self.assertGreater(uv_area(cap), .5)
            self.assertGreater(signed_uv_area(cap), 0)

    def test_spherical_pole_vertex_borrows_its_face_longitude(self):
        uvs = D.project_uvs([[0, 0, 1], [1, 0, 0], [0, 1, 0]], [[0, 1, 2]], 'spherical')
        self.assertTrue(uvs[1][0] <= uvs[0][0] <= uvs[2][0] or uvs[2][0] <= uvs[0][0] <= uvs[1][0])


class LoopValuesTest(unittest.TestCase):
    def test_domain_is_explicit_when_counts_coincide(self):
        # Three vertices and three corners in reversed winding: guessing by length scrambles this.
        corners = [[0, 0], [1, 0], [1, 1]]
        self.assertEqual(D.loop_values(corners, [2, 1, 0], 3, per_corner=True), corners)
        self.assertEqual(D.loop_values(corners, [2, 1, 0], 3), corners[::-1])

    def test_wrong_lengths_are_rejected(self):
        with self.assertRaises(ValueError):
            D.loop_values([[0, 0]], [0, 1, 2], 3)
        with self.assertRaises(ValueError):
            D.loop_values([[0, 0]], [0, 1, 2], 3, per_corner=True)


class Modifiers(list):
    def new(self, name, kind):
        row = NS(name=name, type=kind)
        self.append(row)
        return row


class ApplyModifiersTest(unittest.TestCase):
    def obj(self, size=1.0):
        corners = [NS(co=[x * size, y * size, z * size]) for x, y, z in CUBE_V]
        return NS(name='part', modifiers=Modifiers(), scale=[1, 1, 1], data=NS(vertices=corners))

    def test_stack_order_and_settings(self):
        obj = self.obj()
        D.apply_modifiers(obj, [{'type': 'mirror', 'axes': ['y']}, {'type': 'subsurf', 'levels': 2},
                                {'type': 'array', 'count': 3, 'offset': [2, 0, 0]}])
        self.assertEqual([m.type for m in obj.modifiers], ['MIRROR', 'SUBSURF', 'ARRAY'])
        self.assertEqual(obj.modifiers[0].use_axis, [False, True, False])
        self.assertEqual((obj.modifiers[1].levels, obj.modifiers[1].render_levels), (2, 2))
        self.assertEqual(obj.modifiers[2].constant_offset_displace, [2, 0, 0])

    def test_remesh_budget_is_checked_against_real_size(self):
        D.apply_modifiers(self.obj(), [{'type': 'remesh', 'voxel_size': .05}])
        with self.assertRaisesRegex(ValueError, 'faces'):
            D.apply_modifiers(self.obj(50), [{'type': 'remesh', 'voxel_size': .002}])


class CompileRecipeTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / 'scene'
        shutil.copytree(FIXTURE, self.root)
        (self.root / 'art.png').write_bytes(b'not decoded at compile time')

    def scene(self, *components, materials=None):
        data = read(self.root / 'scene.json')
        data['materials'] = {'metal': {'color': [.5, .5, .5]}, 'label': {'color': [1, 1, 1], 'image': 'art.png'},
                             **(materials or {})}
        data['components'] = list(components)
        data['relations'] = []
        return data

    def compile(self, *components):
        return compile_recipe(self.root, self.scene(*components))

    def test_new_kinds_modifiers_and_rungs_compile(self):
        out = self.compile(
            {'id': 'blob', 'kind': 'metaball', 'group': 'g', 'material': 'metal',
             'balls': [{'position': [0, 0, 0], 'radius': .5}], 'stage_rung': 'S1',
             'modifiers': [{'type': 'decimate', 'ratio': .5}]},
            {'id': 'tail', 'kind': 'curve', 'group': 'g', 'material': 'label', 'uv_projection': 'cylindrical',
             'points': [[0, 0, 0], [1, 0, 1]], 'radii': [.2, .05]})
        self.assertEqual([c['id'] for c in out['components']], ['blob', 'tail'])
        self.assertIn('art.png', out['inputs'])

    def test_textured_component_needs_a_uv_source(self):
        with self.assertRaisesRegex(ValueError, 'needs UVs'):
            self.compile({'id': 'a', 'kind': 'box', 'group': 'g', 'material': 'label', 'size': [1, 1, 1]})

    def test_remesh_is_refused_when_it_would_destroy_uvs(self):
        for extra in ({'material': 'label', 'uv_projection': 'box'}, {'material': 'metal', 'uv_projection': 'box'}):
            with self.assertRaisesRegex(ValueError, 'discards UVs'):
                self.compile({'id': 'a', 'kind': 'box', 'group': 'g', 'size': [1, 1, 1],
                              'modifiers': [{'type': 'remesh', 'voxel_size': .1}], **extra})

    def wall(self, **extra):
        return {'id': 'w', 'kind': 'wall', 'group': 'g', 'material': 'metal', 'start': [0, 0], 'end': [4, 0],
                'height': 3, 'thickness': .2,
                'openings': [{'id': 'win', 'span': [1, 2], 'vertical': [1, 2],
                              'frame': {'width': .05, 'depth': .2, 'material': 'label'}}], **extra}

    def test_textured_wall_frame_needs_projection(self):
        with self.assertRaisesRegex(ValueError, 'uv_projection'):
            self.compile(self.wall())
        out = self.compile(self.wall(uv_projection='box', uv_scale=.5))
        self.assertTrue(all(c['uv_projection'] == 'box' and c['uv_scale'] == .5 for c in out['components']))

    def test_prop_scope_enforces_its_cap(self):
        data = self.scene(*[{'id': f'b{i}', 'kind': 'box', 'group': 'g', 'material': 'metal', 'size': [1, 1, 1]}
                            for i in range(1025)])
        data['scope'] = 'prop'
        with self.assertRaises(ValueError):
            compile_recipe(self.root, data)


if __name__ == '__main__':
    unittest.main()
