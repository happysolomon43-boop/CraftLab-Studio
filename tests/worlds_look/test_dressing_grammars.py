"""P07.3 dressing: grounding, anti-clip, undo, promotion and the six grammars."""
import copy
import math
import unittest

import numpy as np

from world_engine import dressing as D
from world_engine import solids, terrain_env
from world_engine.navmesh import NavBVH

KIT = {'schema': D.KIT_SCHEMA, 'id': 'clutter', 'items': [
    {'id': 'book', 'size_m': [0.05, 0.18, 0.24], 'tints': 4},
    {'id': 'mug', 'size_m': [0.09, 0.09, 0.1]},
    {'id': 'vase', 'size_m': [0.18, 0.18, 0.35]},
    {'id': 'crate', 'size_m': [0.4, 0.3, 0.25], 'variants': 3},
    {'id': 'frame', 'size_m': [0.4, 0.03, 0.5]},
    {'id': 'lamp', 'size_m': [0.3, 0.3, 0.4]},
]}


def room():
    """6 x 5 m room, 3 m high, with a shelf plank at 1.2 m and a table top at 0.75 m."""
    shell = [solids.box((3, 2.5, -0.1), (6.4, 5.4, 0.2)), solids.box((3, 2.5, 3.1), (6.4, 5.4, 0.2)),
             solids.box((3, -0.1, 1.5), (6.4, 0.2, 3)), solids.box((3, 5.1, 1.5), (6.4, 0.2, 3)),
             solids.box((-0.1, 2.5, 1.5), (0.2, 5, 3)), solids.box((6.1, 2.5, 1.5), (0.2, 5, 3)),
             solids.box((1.5, 4.85, 1.18), (2.0, 0.3, 0.04)), solids.box((4, 2.5, 0.73), (1.4, 0.9, 0.04))]
    objects = [{**s, 'id': f'o{i}', 'walkable': True} for i, s in enumerate(shell)]
    return NavBVH.from_world(shell={'objects': objects})


RULES = [
    {'id': 'shelf', 'grammar': 'shelf_row', 'items': ['book'], 'count': 14, 'min_count': 10,
     'plank': {'start_m': [0.55, 4.85, 1.2], 'end_m': [2.45, 4.85, 1.2], 'depth_m': 0.3}},
    {'id': 'table', 'grammar': 'table_cluster', 'items': ['vase', 'mug'], 'anchor': 'vase', 'count': 5, 'min_count': 3,
     'radius_m': 0.45, 'table': {'polygon_xy_m': [[3.3, 2.05], [4.7, 2.05], [4.7, 2.95], [3.3, 2.95]], 'z_m': 0.75}},
    {'id': 'skirting', 'grammar': 'edge_accumulate', 'items': ['crate', 'mug'], 'count': 12, 'min_count': 8,
     'edges': [{'a_m': [0, 0, 0], 'b_m': [6, 0, 0], 'inward': [0, 1, 0]},
               {'a_m': [6, 0, 0], 'b_m': [6, 5, 0], 'inward': [-1, 0, 0]}]},
    {'id': 'gallery', 'grammar': 'wall_grid', 'items': ['frame'], 'count': 4, 'min_count': 3, 'cell_m': [0.7, 0.6],
     'wall': {'origin_m': [0, 0, 0], 'u_axis': [0, 1, 0], 'normal': [1, 0, 0], 'width_m': 5, 'height_m': 3},
     'exclusions_uv_m': [[0, 0, 1.5, 3]]},
    {'id': 'lamps', 'grammar': 'beam_hang', 'items': ['lamp'], 'count': 2, 'min_count': 2,
     'drop_m': [0.1, 0.3], 'anchors_m': [[2, 2.5, 1.5], [4, 4.0, 1.5]]},
]


def run(**options):
    return D.dress(KIT, copy.deepcopy(options.pop('rules', RULES)), room(), seed=11, **options)


class DressingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = run()
        cls.by_rule = {}
        for p in cls.result['placements']:
            cls.by_rule.setdefault(p['rule'], []).append(p)

    def test_same_seed_same_set(self):
        self.assertEqual(run()['sha256'], self.result['sha256'])

    def test_every_resting_item_is_grounded_within_a_millimetre(self):
        for rule, height in (('shelf', 1.2), ('table', 0.75), ('skirting', 0.0)):
            for p in self.by_rule[rule]:
                self.assertLess(abs(p['pos_m'][2] - height), 0.001, p['id'])

    def test_only_resting_items_cast_a_contact_card(self):
        radius = {D.HUNG_GRAMMARS.__contains__(r['grammar']): set() for r in run()['rules']}
        grammar = {r['id']: r['grammar'] for r in run()['rules']}
        for p in run()['placements']:
            radius[grammar[p['rule']] in D.HUNG_GRAMMARS].add(p['grounding']['contact_shadow_radius_m'] > 0)
        self.assertEqual(radius, {True: {False}, False: {True}})

    def test_nothing_intersects_anything(self):
        items = self.result['placements']
        bvh = room()
        for i, a in enumerate(items):
            self.assertFalse(D.box_hits_triangles(D.box_of(a), bvh.tri), a['id'])
            for b in items[i + 1:]:
                self.assertFalse(D.boxes_overlap(D.box_of(a), D.box_of(b)), (a['id'], b['id']))

    def test_frames_bear_on_the_wall_at_eye_height_and_miss_the_opening(self):
        for p in self.by_rule['gallery']:
            self.assertAlmostEqual(p['pos_m'][0], 0.015, places=3)
            self.assertGreaterEqual(p['pos_m'][1], 1.7)
            self.assertTrue(1.2 <= p['pos_m'][2] + p['size_m'][2] / 2 <= 1.8)

    def test_hanging_lamps_leave_headroom(self):
        for p in self.by_rule['lamps']:
            self.assertAlmostEqual(p['anchor_m'][2], 3.0, places=6)
            self.assertGreaterEqual(p['pos_m'][2], 2.1)

    def test_actor_paths_stay_clear_and_leave_footprints(self):
        path = [[0.5, 0.25, 0], [5.5, 0.25, 0]]
        result = run(actor_paths=[path], rules=[RULES[2]])
        self.assertGreater(result['rules'][0]['rejected'].get('actor_path', 0), 0)
        for p in result['placements']:
            x, y = p['pos_m'][:2]
            gap = math.hypot(x - min(max(x, 0.5), 5.5), y - 0.25)
            self.assertGreaterEqual(gap, 0.35, p['id'])
        self.assertEqual([m['foot'] for m in result['contact_marks'][:2]], ['left', 'right'])

    def test_hero_face_sight_line_stays_clean(self):
        camera = {'position_m': [4, 0.5, 1.2], 'target_m': [4, 2.5, 1.0], 'fov_v_deg': 40}
        rules = [{**RULES[1], 'min_count': 0}]
        clear = run(camera=camera, hero_faces=[{'pos_m': [4, 3.4, 0.9], 'clear_radius_m': 0.4}], rules=rules)
        self.assertGreater(clear['rules'][0]['rejected'].get('hero_face', 0), 0)
        eye, face = np.array(camera['position_m']), np.array([4, 3.4, 0.9])
        for p in clear['placements']:
            item = D.box_of(p)[0] - eye
            angle = math.acos((face - eye) @ item / np.linalg.norm(face - eye) / np.linalg.norm(item))
            self.assertGreater(angle, math.atan2(0.4, np.linalg.norm(face - eye)), p['id'])

    def test_promotion_thresholds(self):
        item = {'pos_m': [0, 0, 0], 'yaw_rad': 0.0, 'size_m': [0.2, 0.2, 1.0]}
        at = lambda d: [{'position_m': [d, 0, 0.5], 'fov_v_deg': 40}]
        self.assertEqual(D.promotion(item, at(100))['tier'], 'AMBIENT')
        self.assertEqual(D.promotion(item, at(15))['tier'], 'SUPPORTING')         # SW 0.092
        self.assertEqual(D.promotion(item, at(5))['tier'], 'HERO')                # SW 0.275
        self.assertEqual(D.promotion(item, at(2), hero_distance_m=2.5)['tier'], 'HERO')
        for flag in ({'actor_contact': True}, {'story_override': True}):
            self.assertEqual((D.promotion(item, at(100), **flag)['layer']), 'W3')

    def test_only_the_named_instance_is_promoted_by_contact(self):
        name = self.by_rule['skirting'][0]['id']
        result = run(actor_contacts=[name])
        self.assertEqual([p['id'] for p in result['placements'] if p['tier'] == 'HERO'], [name])

    def test_hand_overrides_persist_and_cannot_collide(self):
        first, second = self.by_rule['table'][0], self.by_rule['table'][1]
        removed = run(hand_overrides=[{'id': first['id'], 'remove': True}])
        self.assertNotIn(first['id'], [p['id'] for p in removed['placements']])
        with self.assertRaisesRegex(ValueError, 'collides'):
            run(hand_overrides=[{'id': first['id'], 'pos_m': second['pos_m']}])
        with self.assertRaisesRegex(ValueError, 'no longer exists'):
            run(hand_overrides=[{'id': 'table.9999', 'remove': True}])

    def test_unmet_minimum_fails_with_the_reason(self):
        rules = [{**RULES[1], 'keep': 1}]
        with self.assertRaises(ValueError):
            run(rules=rules)
        keep = [{'polygon_xy_m': [[3, 1.5], [5, 1.5], [5, 3.5], [3, 3.5]], 'z_min_m': 0, 'z_max_m': 2}]
        with self.assertRaisesRegex(ValueError, 'keep_out'):
            run(rules=[RULES[1]], keep_out=keep)

    def test_undo_restores_the_identical_state(self):
        state = D.DressingState()
        for p in self.result['placements'][:6]:
            state.add(p)
        before = state.fingerprint()
        state.push()
        state.remove(self.result['placements'][0]['id'])
        state.push()
        state.add(self.result['placements'][7])
        state.commit()
        self.assertNotEqual(state.fingerprint(), before)
        state.rollback()
        self.assertEqual(state.fingerprint(), before)

    def test_rotated_boxes_use_every_separating_axis(self):
        a = D.box_of({'pos_m': [0, 0, 0], 'yaw_rad': 0.0, 'size_m': [1, 1, 1]})
        b = D.box_of({'pos_m': [1.15, 0, 0], 'yaw_rad': math.pi / 4, 'size_m': [1, 1, 1]})
        self.assertTrue(D.boxes_overlap(a, b))
        far = D.box_of({'pos_m': [1.25, 0, 0], 'yaw_rad': math.pi / 4, 'size_m': [1, 1, 1]})
        self.assertFalse(D.boxes_overlap(a, far))


class BiomeTests(unittest.TestCase):
    def test_scatter_grounds_on_terrain_outside_keep_out(self):
        field = terrain_env.build_heightmap({'schema': 'terrain/v1', 'width': 64, 'height': 64, 'cell_size_m': 0.5,
                                             'z_scale_m': 3.0, 'source': {'kind': 'procedural', 'feature_m': 20}}, 3)
        bvh = NavBVH.from_world(terrain=field)
        keep = [{'polygon_xy_m': [[8, 8], [22, 8], [22, 22], [8, 22]], 'z_min_m': -50, 'z_max_m': 50}]
        rules = [{'id': 'scrub', 'grammar': 'biome_scatter', 'items': ['crate'], 'count': 120, 'min_count': 40,
                  'scale_range': [0.5, 1.2]}]
        result = D.dress(KIT, rules, bvh, seed=5, terrain=field, keep_out=keep)
        for p in result['placements']:
            x, y, z = p['pos_m']
            self.assertLess(abs(z - bvh.surface_z_at(x, y)['hit_pos_m'][2]), 0.001)
            self.assertFalse(8 < x < 22 and 8 < y < 22)
            self.assertTrue(p['instanced'])


if __name__ == '__main__':
    unittest.main()
