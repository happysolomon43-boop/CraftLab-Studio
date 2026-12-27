"""world-route/v2: real geometry, storeys, doors, slopes and capsule clearance."""
import math
import unittest

import numpy as np

from world_engine import architecture, navmesh as N
from tests.worlds_look.test_world_shell import house


def quad(x0, x1, z0, z1, y0=0.0, y1=3.0):
    return {'vertices': [[x0, y0, z0], [x1, y0, z1], [x1, y1, z1], [x0, y1, z0]], 'triangles': [[0, 1, 2], [0, 2, 3]]}


class Ground:
    def __init__(self, *quads):
        self.quads = quads

    def mesh(self):
        vertices, triangles = [], []
        for q in self.quads:
            triangles += [[len(vertices) + i for i in t] for t in q['triangles']]
            vertices += q['vertices']
        return {'vertices': vertices, 'triangles': triangles}


def ground_graph(*quads, **options):
    return N.build_navgraph(N.NavBVH.from_world(terrain=Ground(*quads)), 0.3, 1.75, **options)


def positions(route):
    return np.array([w['pos_m'] for w in route['waypoints']])


class HouseRouteTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        shell = architecture.compile_shell(house())
        yard = Ground(quad(-5, 14, -0.001, -0.001, -6, 11))
        cls.bvh = N.NavBVH.from_world(terrain=yard, shell=shell)
        cls.graph = N.build_navgraph(cls.bvh, 0.3, 1.75)

    def test_route_climbs_the_stair_to_the_upper_storey(self):
        route = N.plan_route(self.graph, [1, 1, 0], [7, 3, 3.05])
        self.assertEqual(route['schema'], 'world-route/v2')
        heights = positions(route)[:, 2]
        self.assertAlmostEqual(float(heights[-1]), 3.05, places=2)
        kinds = [w['link_kind'] for w in route['waypoints']]
        self.assertGreater(kinds.count('stair'), 10)
        self.assertTrue((np.diff(heights) <= 0.22 + 1e-6).all())
        for p in positions(route):
            self.assertFalse(N.capsule_blocked(self.bvh, p, p, 0.3, 1.75, N.STAIR_ALLOWANCE), p)

    def test_entering_the_house_goes_through_the_door_link(self):
        route = N.plan_route(self.graph, [2, -2, 0], [6, 2, 0])
        through = [w for w in route['waypoints'] if w['link_kind'] == 'door']
        self.assertEqual({w['door_id'] for w in through}, {'ground_south.door'})
        self.assertEqual(through[0]['required_clearance_m'], 0.6)
        self.assertTrue(any(abs(w['pos_m'][1]) < 0.05 for w in through), 'a waypoint sits in the doorway')
        np.testing.assert_allclose(positions(route)[[0, -1], :2], [[2, -2], [6, 2]], atol=1e-3)
        first = positions(route)[1] - positions(route)[0]
        self.assertGreater(float(first[1]), 0, 'no backtracking away from the goal')

    def test_door_waiting_time_is_part_of_the_duration(self):
        quick = N.plan_route(self.graph, [2, -2, 0], [6, 2, 0])
        links = [dict(v, cost_s=3.0) if v['kind'] == 'door' else v for v in self.bvh.links]
        slow_bvh = N.NavBVH(self.bvh.tri, self.bvh.tags, links)
        slow = N.plan_route(N.build_navgraph(slow_bvh, 0.3, 1.75), [2, -2, 0], [6, 2, 0])
        self.assertAlmostEqual(slow['duration_s'] - quick['duration_s'], 3.0, places=2)

    def test_too_wide_an_actor_cannot_use_the_door_or_walls(self):
        graph = N.build_navgraph(self.bvh, 0.6, 1.75)
        with self.assertRaisesRegex(ValueError, 'No navigable path'):
            N.plan_route(graph, [2, -2, 0], [6, 2, 0])
        with self.assertRaisesRegex(ValueError, 'larger than the capsule'):
            N.plan_route(self.graph, [1, 1, 0], [2, 2, 0], actor_capsule={'radius_m': 0.5, 'height_m': 1.75})

    def test_surface_query_picks_the_storey(self):
        self.assertAlmostEqual(self.bvh.surface_z_at(5, 3, z_hint=0.2)['hit_pos_m'][2], 0.0, places=2)
        self.assertAlmostEqual(self.bvh.surface_z_at(5, 3, z_hint=3.2)['hit_pos_m'][2], 3.05, places=2)


class TerrainRouteTest(unittest.TestCase):
    def valley(self):
        return (quad(0, 2, 0, 0), quad(2, 5, 0, -1.4), quad(5, 8, -1.4, 0), quad(8, 10, 0, 0))

    def test_smoothing_follows_the_ground_through_a_dip(self):
        route = N.plan_route(ground_graph(*self.valley()), [0.5, 1.5, 0], [9.5, 1.5, 0])
        p = positions(route)
        profile = np.interp(np.linspace(0.5, 9.5, 181), [0, 2, 5, 8, 10], [0, 0, -1.4, 0, 0])
        walked = np.interp(np.linspace(0.5, 9.5, 181), p[:, 0], p[:, 2])
        self.assertLess(float(np.abs(walked - profile).max()), 0.09)
        self.assertGreater(float(np.diff(p[:, 0]).min()), 0)

    def test_slope_limit_and_disconnection_fail_closed(self):
        rise = 3 * math.tan(math.radians(50))
        graph = ground_graph(quad(0, 3, 0, 0), quad(3, 6, 0, rise), quad(6, 9, rise, rise))
        with self.assertRaisesRegex(ValueError, 'No navigable path'):
            N.plan_route(graph, [1, 1.5, 0], [8, 1.5, rise])
        with self.assertRaisesRegex(ValueError, 'No navigable path'):
            N.plan_route(ground_graph(quad(0, 3, 0, 0), quad(5, 8, 0, 0)), [1, 1.5, 0], [7, 1.5, 0])

    def test_unwalkable_triangles_are_avoided(self):
        class Wet(Ground):
            def mesh(self):
                mesh = super().mesh()
                mesh['walkable_triangles'] = [True, True, False, False, True, True]
                return mesh

        bvh = N.NavBVH.from_world(terrain=Wet(quad(0, 3, 0, 0), quad(3, 6, 0, 0), quad(6, 9, 0, 0)))
        with self.assertRaisesRegex(ValueError, 'No navigable path'):
            N.plan_route(N.build_navgraph(bvh), [1, 1.5, 0], [8, 1.5, 0])
        self.assertIsNone(bvh.surface_z_at(4.5, 1.5))

    def test_routes_are_deterministic(self):
        first = N.plan_route(ground_graph(*self.valley()), [0.5, 0.5, 0], [9.5, 2.5, 0])
        again = N.plan_route(ground_graph(*self.valley()), [0.5, 0.5, 0], [9.5, 2.5, 0])
        self.assertEqual(first, again)


if __name__ == '__main__':
    unittest.main()
