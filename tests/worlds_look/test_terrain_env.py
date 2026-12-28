"""W0 terrain, rocks and foliage, W5 weathering and W6 vistas."""
import copy
import hashlib
import math
import tempfile
import unittest
from pathlib import Path

import numpy as np

from tests.worlds_look.test_world_shell import house
from world_engine import architecture, navmesh, solids
from world_engine import terrain_env as T


def spec(**extra):
    base = {'schema': 'terrain/v1', 'width': 97, 'height': 81, 'cell_size_m': 1.0, 'z_scale_m': 12.0,
            'source': {'kind': 'procedural', 'feature_m': 40}}
    base.update(extra)
    return base


def road(**extra):
    row = {'id': 'lane', 'kind': 'road', 'points_m': [[5, 40], [48, 34], [90, 44]], 'width_m': 5}
    row.update(extra)
    return row


def river():
    return {'id': 'brook', 'kind': 'waterway', 'points_m': [[48, 2], [52, 40], [44, 78]], 'width_m': 7,
            'bed_depth_m': 2.0, 'water_depth_m': 1.2}


class Heightfield(unittest.TestCase):
    def test_same_seed_is_bit_identical_and_seeds_differ(self):
        erosion = {'erosion': {'droplets': 1500}, 'thermal': {'max_slope_tan': 0.8}}
        a, b, c = (T.build_heightmap(spec(**erosion), seed) for seed in (7, 7, 8))
        self.assertEqual(a.evidence(), b.evidence())
        self.assertNotEqual(a.evidence()['heights_sha256'], c.evidence()['heights_sha256'])
        self.assertEqual(a.heights.dtype, np.float32)
        self.assertEqual(set(a.masks), set(T.MASKS))
        self.assertTrue(((a.masks['moisture'] >= 0) & (a.masks['moisture'] <= 1)).all())

    def test_erosion_moves_material_without_creating_it(self):
        flat = T.build_heightmap(spec(), 3)
        worn = T.build_heightmap(spec(erosion={'droplets': 4000}), 3)
        self.assertGreater(float(np.abs(worn.heights - flat.heights).max()), 0.05)
        self.assertAlmostEqual(float(worn.heights.sum(dtype=float)), float(flat.heights.sum(dtype=float)),
                               delta=0.5)

    def test_thermal_talus_relaxes_to_the_repose_slope(self):
        relaxed = T.build_heightmap(spec(z_scale_m=60, thermal={'max_slope_tan': 0.6, 'iterations': 4000}), 2)
        h = relaxed.heights.astype(float)
        steepest = max(np.abs(np.diff(h, axis=0)).max(), np.abs(np.diff(h, axis=1)).max())
        self.assertLess(steepest, 0.62)

    def test_file_heightmaps_need_the_reviewed_hash(self):
        with tempfile.TemporaryDirectory() as temp:
            data = np.linspace(0, 1, 16 * 12, dtype=np.float32).reshape(12, 16)
            np.save(Path(temp) / 'h.npy', data)
            digest = hashlib.sha256((Path(temp) / 'h.npy').read_bytes()).hexdigest()
            source = {'kind': 'file', 'path': 'h.npy', 'sha256': digest}
            field = T.build_heightmap(spec(width=16, height=12, z_scale_m=3, source=source), 0, root=temp)
            np.testing.assert_allclose(field.heights, data * 3, rtol=1e-6)
            for bad in ({**source, 'sha256': '0' * 64}, {**source, 'path': '../h.npy'}):
                with self.assertRaises(ValueError):
                    T.build_heightmap(spec(width=16, height=12, source=bad), 0, root=temp)

    def test_saved_terrain_reopens_and_refuses_edits(self):
        field = T.carve_splines(T.build_heightmap(spec(), 5), [road(), river()])
        with tempfile.TemporaryDirectory() as temp:
            where = Path(temp) / 'terrain'
            field.save(where)
            again = T.load_field(where)
            self.assertEqual(again.evidence(), field.evidence())
            np.save(where / 'heights.npy', field.heights + 1)
            with self.assertRaises(ValueError):
                T.load_field(where)


class Corridors(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw = T.build_heightmap(spec(), 11)
        cls.field = T.carve_splines(cls.raw, [road(), river()])

    def test_road_holds_its_grade_and_carving_leaves_the_source_alone(self):
        line = np.array(T.carve_splines(self.raw, [road(max_grade=0.06)]).splines[0]['samples_m'])
        step = np.linalg.norm(np.diff(line[:, :2], axis=0), axis=1)
        self.assertLessEqual(float((np.abs(np.diff(line[:, 2])) / step).max()), 0.0605)
        self.assertEqual(self.raw.keep_out, [])
        self.assertNotEqual(self.raw.evidence()['heights_sha256'], self.field.evidence()['heights_sha256'])

    def test_water_only_falls_along_its_course(self):
        line = np.array(self.field.splines[1]['samples_m'])
        self.assertLessEqual(float(np.diff(line[:, 2]).max()), 1e-6)
        self.assertGreater(float(self.field.water_depth().max()), 0.5)
        self.assertIsNotNone(self.field.water_mesh())

    def test_a_road_does_not_reshape_distant_ground(self):
        steep = T.build_heightmap(spec(z_scale_m=80), 4)
        carved = T.carve_splines(steep, [road()])
        x, y = steep.nodes_xy()
        points = np.stack([x.ravel(), y.ravel()], 1)
        line = np.array(carved.splines[0]['samples_m'])[:, :2]
        distance, _ = T._to_polyline(points, line)
        far = (distance > carved.splines[0]['reach_m'] + 0.01).reshape(steep.shape)
        self.assertGreater(int(far.sum()), 1000)
        np.testing.assert_array_equal(carved.heights[far], steep.heights[far])

    def test_scatter_never_enters_a_corridor_and_keeps_its_spacing(self):
        rows = T.scatter_points(self.field, {'count': 500, 'min_spacing_m': 2.0, 'clearance_m': 0.5,
                                             'variants': 4, 'max_slope_deg': 60}, 9)
        self.assertGreater(len(rows), 300)
        xy = np.array([r['pos_m'][:2] for r in rows])
        self.assertFalse(self.field.excluded(xy, 0.5 - 1e-3).any())
        gaps = np.linalg.norm(xy[:, None] - xy[None], axis=2)
        np.fill_diagonal(gaps, np.inf)
        self.assertGreaterEqual(float(gaps.min()), 2.0 - 1e-3)
        self.assertEqual(rows, T.scatter_points(self.field, {'count': 500, 'min_spacing_m': 2.0, 'clearance_m': 0.5,
                                                             'variants': 4, 'max_slope_deg': 60}, 9))

    def test_navigation_walks_the_road_but_not_the_deep_water(self):
        world = navmesh.NavBVH.from_world(terrain=self.field)
        graph = navmesh.build_navgraph(world, max_slope_deg=45, cell_m=1.0)
        line = np.array(self.field.splines[0]['samples_m'])
        start, goal = line[4], line[len(line) // 3]
        route = navmesh.plan_route(graph, start.tolist(), goal.tolist())
        self.assertGreater(route['total_length_m'], 10)
        deep = self.field.water_depth() > T.DEEP_WATER_M
        x, y = self.field.nodes_xy()
        j, i = np.argwhere(deep)[len(np.argwhere(deep)) // 2]
        hit = world.surface_z_at(float(x[j, i]), float(y[j, i]), float(self.field.heights[j, i]), 0.5)
        self.assertTrue(hit is None or not world.tags[hit['triangle_id']]['walkable'])


class Families(unittest.TestCase):
    def test_rocks_are_closed_varied_and_sit_on_the_ground(self):
        rule = {'id': 'granite', 'count': 4, 'radius_m': 1.5, 'material': 'granite'}
        rocks = T.build_rock_family(rule, 21)
        self.assertEqual(rocks, T.build_rock_family(rule, 21))
        self.assertEqual(len({str(r['vertices']) for r in rocks}), 4)
        for rock in rocks:
            solids.check_closed(rock, rock['id'])
            z = [v[2] for v in rock['vertices']]
            self.assertAlmostEqual(min(z), 0.0, places=6)
            self.assertEqual(len(rock['uvs']), len(rock['triangles']))
            self.assertGreater(solids.volume(rock), 1.5)
        with self.assertRaises(ValueError):
            T.build_rock_family({**rule, 'count': 2}, 1)

    def test_foliage_tapers_conserves_area_and_carries_wind_weights(self):
        for habit in ('broadleaf', 'conifer', 'shrub'):
            rule = {'id': habit, 'count': 2, 'habit': habit, 'height_m': 6, 'trunk_radius_m': 0.18,
                    'bark_material': 'bark', 'leaf_material': 'leaf'}
            plants = T.build_foliage_family(rule, 5)
            with self.subTest(habit=habit):
                self.assertEqual(plants, T.build_foliage_family(rule, 5))
                plant = plants[0]
                count = len(plant['vertices'])
                self.assertEqual((len(plant['normals']), len(plant['attributes']['wind_weight'])), (count, count))
                self.assertEqual(len(plant['material_index']), len(plant['triangles']))
                self.assertEqual(set(plant['material_index']), {0, 1})
                wind = plant['attributes']['wind_weight']
                self.assertEqual(min(wind), 0.0)
                self.assertEqual(max(wind), 1.0)
                base = [w for v, w in zip(plant['vertices'], wind) if v[2] < 0.05]
                self.assertTrue(base and max(base) < 0.02)
                radius = lambda z0, z1: max(math.hypot(v[0], v[1]) for v, w in zip(plant['vertices'], wind)
                                            if z0 <= v[2] <= z1 and w <= 0.3)
                if habit != 'shrub':
                    self.assertLess(radius(0, 0.02), 0.18 * 1.6)
                for normal in plant['normals']:
                    self.assertAlmostEqual(sum(x * x for x in normal), 1.0, places=4)

    def test_leaf_card_texture_has_cutout_alpha_and_a_clear_border(self):
        for habit in ('broadleaf', 'conifer'):
            image = T.leaf_alpha(habit, 3, 128)
            self.assertEqual(image.shape, (128, 128, 4))
            cover = float(image[..., 3].mean())
            self.assertGreater(cover, 0.12)
            self.assertLess(cover, 0.75)
            self.assertEqual(float(image[:, 0, 3].max() + image[:, -1, 3].max() + image[-1, :, 3].max()), 0.0)


class Weathering(unittest.TestCase):
    RULES = {'masks': {'puddle_level_m': -1},
             'decals': [{'id': 'grime', 'kind': 'wall_base', 'material': 'grime', 'size_m': [0.8, 0.5], 'count': 12},
                        {'id': 'stain', 'kind': 'floor_stain', 'material': 'stain', 'size_m': [0.6, 0.6], 'count': 6},
                        {'id': 'moss', 'kind': 'terrain_patch', 'material': 'moss', 'size_m': [3, 2], 'count': 8}]}

    @classmethod
    def setUpClass(cls):
        cls.shell = architecture.compile_shell(house())
        cls.field = T.build_heightmap(spec(), 6)
        cls.untouched = copy.deepcopy(cls.shell['objects'])
        cls.layer = T.build_weathering_spec(cls.RULES, cls.field, cls.shell, seed=4)

    def test_cards_sit_exactly_two_millimetres_off_real_surfaces(self):
        decals = self.layer['decals']
        self.assertEqual({d['id'].rsplit('_', 1)[0] for d in decals}, {'grime', 'stain', 'moss'})
        shell = navmesh.NavBVH.from_world(shell=self.shell)
        ground = navmesh.NavBVH.from_world(terrain=self.field)
        for decal in decals:
            world = ground if decal['id'].startswith('moss') else shell
            vertices = np.array(decal['vertices'])
            for face in decal['triangles']:
                a, b, c = vertices[face]
                normal = np.cross(b - a, c - a)
                normal /= np.linalg.norm(normal)
                centre = (a + b + c) / 3
                hit = world.raycast_surface((centre + normal * 0.01).tolist(), (-normal).tolist(), 0.05)
                self.assertIsNotNone(hit, decal['id'] + ' floats over nothing')
                # 10 mm probe plus the 2 mm lift; a card facing into its surface would read 8 mm.
                self.assertAlmostEqual(hit['distance_m'], 0.012, delta=0.0003, msg=decal['id'])
            self.assertFalse(decal['visible_shadow'])
            self.assertFalse(decal['collide'])

    def test_sources_are_never_modified_and_masks_are_bounded(self):
        self.assertEqual(self.shell['objects'], self.untouched)
        self.assertEqual(self.layer['masks']['puddle_level_m'], -1)
        self.assertIn('ao_dist_m', self.layer['masks'])
        with self.assertRaises(ValueError):
            T.build_weathering_spec({'masks': {'cavity_strength': 4}, 'decals': []})


class Vistas(unittest.TestCase):
    SPEC = {'playable_bounds_m': [0, 0, 96, 80],
            'rings': [{'id': 'hills', 'kind': 'ridge', 'distance_m': 200, 'height_m': [20, 60], 'material': 'far'},
                      {'id': 'town', 'kind': 'skyline', 'distance_m': 80, 'height_m': [8, 30], 'material': 'city'},
                      {'id': 'firs', 'kind': 'treeline', 'distance_m': 30, 'height_m': [4, 9], 'material': 'pine'}],
            'sky': {'kind': 'multiple_scattering', 'sun_elevation_deg': 18},
            'mist': {'start_m': 40, 'depth_m': 400, 'extinction': 0.02}}

    def test_silhouettes_stay_outside_the_playable_area(self):
        vista = T.build_vista_layer(self.SPEC, 1)
        self.assertEqual(vista, T.build_vista_layer(self.SPEC, 1))
        for obj in vista['objects']:
            nearest = min(math.hypot(v[0] - 48, v[1] - 40) for v in obj['vertices'])
            self.assertGreater(nearest, vista['inner_radius_m'] + 20, obj['id'])
            self.assertEqual(len(obj['uvs']), len(obj['triangles']))
        self.assertEqual(vista['mist']['falloff'], 'quadratic')

    def test_a_ground_apron_meets_the_terrain_edge_and_faces_up(self):
        field = T.build_heightmap(spec(width=33, height=25, z_scale_m=3), 2)
        vista = T.build_vista_layer({**self.SPEC, 'playable_bounds_m': [0, 0, 32, 24]}, 1, field)
        apron = next(o for o in vista['objects'] if o['vista_kind'] == 'apron')
        self.assertEqual((apron['material'], apron['collide']), ('terrain', False))
        vertices = np.array(apron['vertices'])
        edge = vertices[:len(vertices) // 3]
        np.testing.assert_allclose(edge[:, 2], field.sample(edge[:, :2]), atol=1e-5)
        self.assertEqual(len(edge), 2 * (33 + 25) - 4)
        for face in apron['triangles']:
            a, b, c = vertices[face]
            self.assertGreater(np.cross(b - a, c - a)[2], 0)
        self.assertGreater(np.linalg.norm(vertices[:, :2] - (16, 12), axis=1).max(), vista['far_radius_m'])
        self.assertNotIn('apron', {o['vista_kind'] for o in T.build_vista_layer(self.SPEC, 1)['objects']})

    def test_removed_and_unsafe_skies_are_refused(self):
        for sky in ({'kind': 'nishita'}, {'kind': 'hdri', 'path': '/abs.exr', 'sha256': '0' * 64},
                    {'kind': 'hdri', 'path': 'sky.exr'}):
            with self.assertRaises(ValueError):
                T.build_vista_layer({**self.SPEC, 'sky': sky})


class BuildingPadTest(unittest.TestCase):
    """W0 meets W1: the lowest floor stands on the ground and can be walked into."""

    @classmethod
    def setUpClass(cls):
        cls.shell = architecture.compile_shell(house())
        cls.natural = T.build_heightmap(spec(width=121, height=121, cell_size_m=0.5, z_scale_m=1.2, base_z_m=-1.6,
                                             origin_xy_m=[-25, -27],
                                             source={'kind': 'procedural', 'feature_m': 18}), 11)
        cls.floor = min(level['z_base_m'] for level in cls.shell['levels'])
        ring = np.asarray(min(cls.shell['levels'], key=lambda v: v['z_base_m'])['outline_m'], float)
        (x0, y0), (x1, y1) = ring.min(0), ring.max(0)
        cls.rim = np.array([p for t in np.linspace(0, 1, 40) for p in (
            (x0 + (x1 - x0) * t, y0), (x0 + (x1 - x0) * t, y1), (x0, y0 + (y1 - y0) * t), (x1, y0 + (y1 - y0) * t))])

    def test_the_floor_meets_the_ground_and_the_source_is_untouched(self):
        before = self.natural.heights.copy()
        graded = T.grade_building_pads(self.natural, self.shell)
        self.assertGreater(float((self.floor - self.natural.sample(self.rim)).max()), 0.3)   # it floated before
        np.testing.assert_allclose(self.floor - graded.sample(self.rim), T.PAD_SEAT_M, atol=1e-5)
        np.testing.assert_array_equal(self.natural.heights, before)
        self.assertEqual([p['kind'] for p in graded.pads], ['building'])
        self.assertGreater(graded.pads[0]['fill_m'], 0.3)
        self.assertEqual(graded.reserve([]).pads, graded.pads)

    def test_far_ground_keeps_its_shape_and_the_bank_is_walkable(self):
        graded = T.grade_building_pads(self.natural, self.shell)
        x, y = graded.nodes_xy()
        far = (x < -20) | (y < -20)
        np.testing.assert_array_equal(graded.heights[far], self.natural.heights[far])
        for axis in (0, 1):                             # the navmesh walks slopes up to 38 degrees
            steepest = np.abs(np.diff(graded.heights, axis=axis)).max() / graded.cell
            self.assertLess(float(steepest), np.tan(np.radians(38.0)))

    def test_cellars_upper_floors_and_impossible_heights(self):
        def level(name, z):
            return {'id': name, 'z_base_m': z, 'clear_height_m': 2.6, 'outline_m': [[0, 0], [8, 0], [8, 6], [0, 6]]}
        stacked = {'levels': [level('cellar', -4.0), level('ground', 0.0), level('upper', 2.9)]}
        self.assertEqual([p['id'] for p in T.grade_building_pads(self.natural, stacked).pads], ['ground'])
        with self.assertRaisesRegex(ValueError, 'building_pads'):
            T.grade_building_pads(self.natural, {'levels': [level('sky', 12.0)]})
        road = T.carve_splines(self.natural, [{'id': 'lane', 'kind': 'road', 'points_m': [[-10, 3], [20, 3]],
                                               'width_m': 2.0}])
        with self.assertRaisesRegex(ValueError, 'through the building'):
            T.grade_building_pads(road, stacked)

    def test_grading_survives_a_save(self):
        graded = T.grade_building_pads(self.natural, self.shell)
        with tempfile.TemporaryDirectory() as folder:
            graded.save(Path(folder) / 'terrain')
            self.assertEqual(T.load_field(Path(folder) / 'terrain').pads, graded.pads)


class BuildingKeepOutTest(unittest.TestCase):
    """Scattered rocks and plants must never grow through anything built."""

    def setUp(self):
        self.field = T.build_heightmap(
            {'schema': T.TERRAIN_SCHEMA, 'width': 64, 'height': 64, 'cell_size_m': 0.5, 'z_scale_m': 0.1,
             'base_z_m': -0.12, 'origin_xy_m': [-11, -12], 'source': {'kind': 'procedural', 'feature_m': 8}}, 3)

    def placed(self, field, **extra):
        points = T.scatter_points(field, {'count': 600, 'min_spacing_m': 0.6, **extra}, 5)
        return np.array([p['pos_m'][:2] for p in points])

    def gap(self, xy, x0, y0, x1, y1):
        dx = np.maximum(np.maximum(x0 - xy[:, 0], xy[:, 0] - x1), 0)
        dy = np.maximum(np.maximum(y0 - xy[:, 1], xy[:, 1] - y1), 0)
        return float(np.hypot(dx, dy).min())

    def test_building_and_kit_pieces_are_kept_clear(self):
        shell = architecture.compile_shell(house())
        fence = {'vertices': [[12, -5, 0], [14, -5, 0], [14, -4.8, 1], [12, -4.8, 1]]}
        self.assertEqual(self.gap(self.placed(self.field), -0.1, -0.1, 9.1, 7.1), 0.0)
        reserved = self.field.reserve(T.building_footprints(shell, [fence]))
        xy = self.placed(reserved)
        self.assertGreater(len(xy), 100)
        self.assertGreater(self.gap(xy, -0.1, -0.1, 9.1, 7.1), 0.3)
        self.assertGreater(self.gap(xy, 12, -5, 14, -4.8), 0.3)
        wide = self.placed(reserved, body_radius_m=1.0, scale_range=[1.0, 1.5])
        self.assertGreater(self.gap(wide, -0.1, -0.1, 9.1, 7.1), 1.8)
        self.assertEqual(self.field.keep_out, [], 'the original field is left alone')
        self.assertEqual(reserved.heights.tobytes(), self.field.heights.tobytes())

    def test_a_basement_reserves_nothing_above_it(self):
        cellar = {'levels': [{'id': 'cellar', 'z_base_m': -4.0, 'clear_height_m': 2.5,
                              'outline_m': [[5, -10], [15, -10], [15, -5], [5, -5]]}]}
        self.assertEqual(T.building_footprints(cellar, ground=self.field), [])
        self.assertEqual(len(T.building_footprints(cellar)), 1)


if __name__ == '__main__':
    unittest.main()
