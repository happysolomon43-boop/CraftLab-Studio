"""Timed metric paths and staggered crowd departures."""
import math
import unittest

import numpy as np

from motion_engine.timeline import path_transform
from world_engine import architecture, crowd, layout, navmesh as N
from tests.worlds_look.test_world_navmesh import Ground, ground_graph, quad
from tests.worlds_look.test_world_shell import house


def pose(keys, t):
    position, yaw, _, _ = path_transform({'path': keys, 'pos': [0, 0, 0]}, t)
    return np.asarray(position, float), float(yaw)


def paths(schedule, t):
    return [pose(row['path'], t)[0] for row in schedule['actors']]


class PathKeyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.floor = ground_graph(quad(0, 10, 0, 0, 0, 10))
        shell = architecture.compile_shell(house())
        yard = Ground(quad(-5, 14, -0.001, -0.001, -6, 11))
        cls.house = N.build_navgraph(N.NavBVH.from_world(terrain=yard, shell=shell), 0.3, 1.75)

    def test_keys_reproduce_the_route_through_path_transform(self):
        route = layout.route(self.floor, [1, 1, 0], [9, 7, 0], speed_mps=2.0)
        keys = layout.path_keys(route, depart_s=0.5)
        times = [k[0] for k in keys]
        self.assertEqual(times, sorted(set(times)))
        np.testing.assert_allclose(pose(keys, 0.0)[0], [1, 1, 0], atol=1e-3)
        np.testing.assert_allclose(pose(keys, 0.5 + route['duration_s'])[0], [9, 7, 0], atol=1e-3)
        halfway = pose(keys, 0.5 + route['duration_s'] / 2)[0]
        self.assertAlmostEqual(math.dist(halfway, [1, 1, 0]), route['total_length_m'] / 2, delta=0.05)

    def test_yaw_faces_travel_with_zero_along_plus_y(self):
        for goal, expected in (([1, 8, 0], 0), ([8, 1, 0], -90), ([1, 1, 0], None)):
            start = [1, 1, 0] if expected is not None else [1, 8, 0]
            keys = layout.path_keys(layout.route(self.floor, start, goal))
            yaw = pose(keys, keys[-1][0] / 2)[1]
            self.assertAlmostEqual(abs(yaw % 360), abs((180 if expected is None else expected) % 360), delta=1.0)

    def test_door_wait_holds_the_actor_still_and_keeps_total_duration(self):
        bvh = self.house.bvh
        links = [dict(v, cost_s=3.0) if v['kind'] == 'door' else v for v in bvh.links]
        slow = N.build_navgraph(N.NavBVH(bvh.tri, bvh.tags, links), 0.3, 1.75)
        route = layout.route(slow, [2, -2, 0], [6, 2, 0])
        keys = layout.path_keys(route)
        self.assertAlmostEqual(keys[-1][0], route['duration_s'], delta=0.01)
        still = [b[0] - a[0] for a, b in zip(keys, keys[1:]) if a[1:3] == b[1:3] and a[4] == b[4]]
        self.assertAlmostEqual(sum(still), route['duration_s'] - route['total_length_m'] / 1.35, delta=0.01)
        self.assertAlmostEqual(sum(still), 3.0, delta=0.01)

    def test_yaw_never_takes_the_long_way_round(self):
        keys = layout.path_keys(layout.route(self.house, [1, 1, 0], [7, 3, 3.05]))
        self.assertLessEqual(max(abs(b[3] - a[3]) for a, b in zip(keys, keys[1:])), 180.0)


class CrowdTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.floor = ground_graph(quad(0, 12, 0, 0, 0, 12))

    def actors(self):
        return [{'actor': 'ada', 'start_m': [2, 6, 0], 'goal_m': [10, 6, 0]},
                {'actor': 'bo', 'start_m': [6, 2, 0], 'goal_m': [6, 10, 0]}]

    def test_crossing_actors_are_staggered_and_stay_apart_at_every_frame(self):
        result = crowd.schedule(self.floor, self.actors(), 20, separation_m=1.0)
        self.assertEqual(result['schema'], 'crowd-schedule/v2')
        self.assertEqual(result['actors'][0]['delay_s'], 0)
        self.assertGreater(result['actors'][1]['delay_s'], 0)
        self.assertGreaterEqual(result['min_separation_m'], 1.0 - 1e-6)
        closest = min(np.linalg.norm((np.subtract(*paths(result, f / 30)))[:2]) for f in range(600))
        self.assertGreaterEqual(closest, 1.0 - 0.02)
        self.assertEqual(result, crowd.schedule(self.floor, self.actors(), 20, separation_m=1.0))

    def test_default_separation_is_two_capsule_radii_and_less_is_refused(self):
        self.assertEqual(crowd.schedule(self.floor, self.actors(), 20)['separation_m'], 0.6)
        with self.assertRaisesRegex(ValueError, 'separation_m'):
            crowd.schedule(self.floor, self.actors(), 20, separation_m=0.4)

    def test_impossible_schedules_fail_closed(self):
        with self.assertRaisesRegex(ValueError, 'shot lasts'):
            crowd.schedule(self.floor, self.actors(), 2)
        parked = [{'actor': 'a', 'start_m': [2, 6, 0], 'goal_m': [6, 6, 0]},
                  {'actor': 'b', 'start_m': [10, 6.2, 0], 'goal_m': [6, 6.2, 0]}]
        with self.assertRaisesRegex(ValueError, 'No safe staggered schedule'):
            crowd.schedule(self.floor, parked, 8, separation_m=1.0)

    def test_storeys_do_not_conflict_but_shared_height_does(self):
        below = [(0.0, (0, 0, 0)), (4.0, (4, 0, 0))]
        above = [(0.0, (4, 0, 3.0)), (4.0, (0, 0, 3.0))]
        self.assertEqual(crowd.min_separation(below, above, 1.75), math.inf)
        self.assertAlmostEqual(crowd.min_separation(below, [(t, (x, y, 0)) for t, (x, y, _) in above], 1.75), 0.0)
        climbing = [(0.0, (2, 0, 6.0)), (4.0, (2, 0, 0.0))]
        # They are level only once the climber is below 1.75 m, after the walker has passed x = 2.
        self.assertAlmostEqual(crowd.min_separation(below, climbing, 1.75), 4 * (6 - 1.75) / 6 - 2, places=6)


if __name__ == '__main__':
    unittest.main()
