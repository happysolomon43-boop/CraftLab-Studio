"""P07.3 world contracts: bible, kit sockets, zone residency and the story track."""
import copy
import unittest

from world_engine import kits_and_assembly as K

BIBLE = {'schema': K.BIBLE_SCHEMA, 'world_id': 'harbour', 'units': 'metres', 'up': 'Z', 'seed': 7,
         'scale_anchors_m': {'door': 2.1},
         'residency_budgets': {'max_triangles': 1000000, 'max_unique_meshes': 64, 'max_tex_mb': 512}}


def socket(name, x, direction):
    return {'id': name, 'local_pos_m': [x, 0, 0], 'local_normal': [1 if direction == '+X' else -1, 0, 0],
            'cardinal_dir': direction, 'compatible_tags': ['wall']}


KIT = {'schema': K.KIT_SCHEMA, 'kit_id': 'brick_bay', 'grid_pitch_m': 2.0, 'height_m': 3.0,
       'sockets': [socket('left', -1, '-X'), socket('right', 1, '+X')],
       'trim_sheet': {'atlas_uri': 'kits/brick.png', 'target_px_per_m': 512, 'actual_px_per_m': 512,
                      'strips': [{'id': 'cornice', 'v0': 0.8, 'v1': 1.0, 'world_height_m': 0.3}]},
       'collider_mesh': 'kits/brick_col.json', 'mesh_uri': 'kits/brick.json'}


def bay(name, x, yaw180=False):
    r = -1 if yaw180 else 1
    return {'id': name, 'kit_asset_id': 'brick_bay', 'socket_a': 'left', 'socket_b': 'right',
            'transform_4x4': [[r, 0, 0, x], [0, r, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]]}


def zone(name, x0, x1, portals=()):
    return {'id': name, 'polygon_xy_m': [[x0, 0], [x1, 0], [x1, 4], [x0, 4]], 'z_min_m': 0, 'z_max_m': 3,
            'portals': list(portals)}


class ContractTests(unittest.TestCase):
    def test_bible_is_metric_z_up(self):
        self.assertEqual(K.validate_world_bible(BIBLE)['world_id'], 'harbour')
        for change in ({'units': 'studs'}, {'up': 'Y'}, {'scale_anchors_m': {}}):
            with self.assertRaises(ValueError):
                K.validate_world_bible({**BIBLE, **change})

    def test_coarse_trim_sheets_fail_closed(self):
        kit = copy.deepcopy(KIT)
        kit['trim_sheet']['actual_px_per_m'] = 434
        with self.assertRaisesRegex(ValueError, 'too coarse'):
            K.validate_kit_asset(kit)
        kit['trim_sheet']['actual_px_per_m'] = 436
        K.validate_kit_asset(kit)

    def test_socket_normal_must_match_its_direction(self):
        kit = copy.deepcopy(KIT)
        kit['sockets'][0]['local_normal'] = [1, 0, 0]
        with self.assertRaisesRegex(ValueError, 'does not point'):
            K.validate_kit_asset(kit)

    def test_adjacent_bays_snap_and_stacked_ones_are_refused(self):
        kits = {'brick_bay': K.validate_kit_asset(KIT)}
        self.assertEqual(K.socket_graph([bay('a', 0), bay('b', 2)], kits), [{'a': 'a.right', 'b': 'b.left'}])
        with self.assertRaisesRegex(ValueError, 'face each other'):
            K.socket_graph([bay('a', 0), bay('b', 0)], kits)


class ResidencyTests(unittest.TestCase):
    ZONES = {'zones': [zone('hall', 0, 4, ['door']), zone('office', 4, 8, ['door', 'hatch']),
                       zone('store', 8, 12, ['hatch']), zone('shed', 100, 104)]}
    # Stands in the hall looking away from every other room.
    CAMERA = {'position_m': [2, 2, 1.6], 'target_m': [-10, 2, 1.6], 'fov_h_deg': 60, 'fov_v_deg': 40}

    def solve(self, **options):
        return K.solve_zone_residency(self.ZONES, self.CAMERA, **options)

    def test_open_portals_bring_rooms_in_up_to_the_depth_budget(self):
        self.assertEqual(self.solve()['primary_zones'], ['hall'])
        self.assertEqual(self.solve(active_portals=['door', 'hatch'], portal_depth=1)['primary_zones'],
                         ['hall', 'office'])
        self.assertEqual(self.solve(active_portals=['door', 'hatch'])['primary_zones'], ['hall', 'office', 'store'])

    def test_frustum_keeps_what_it_sees(self):
        look = {**self.CAMERA, 'target_m': [20, 2, 1.6], 'far_m': 20}
        result = K.solve_zone_residency(self.ZONES, look)
        self.assertEqual((result['primary_zones'], result['culled_zones']), (['hall', 'office', 'store'], ['shed']))

    def test_shadow_casters_and_probes_are_indirect_only(self):
        low_sun = self.solve(sun_dir=[1, 0, 0.1])
        self.assertEqual(low_sun['indirect_zones'], ['office', 'store'])     # the shed is too far to reach
        self.assertEqual(self.solve(sun_dir=[1, 0, 0.01])['indirect_zones'], ['office', 'store', 'shed'])
        self.assertEqual(self.solve(sun_dir=[0, 0, 1])['indirect_zones'], [])
        probe = self.solve(reflection_probes=[{'id': 'p', 'position_m': [2, 2, 1], 'radius_m': 3}])
        self.assertEqual((probe['indirect_zones'], probe['culled_zones']), (['office'], ['store', 'shed']))


class StoryTrackTests(unittest.TestCase):
    def door(self, frac):
        return {'id': 'front_door', 'angle_rad': frac * 1.5, 'open_frac': frac}

    def test_reverse_angles_read_the_same_state(self):
        track = K.StoryTrack('scene_1')
        track.add(0, 'joints_and_doors', self.door(0))
        track.add('2/1', 'joints_and_doors', self.door(1))
        track.add('2/1', 'lights', {'id': 'porch', 'state': 'off'})
        a = track.snapshot('shot_a', 1, 48, '24000/1001')
        b = track.snapshot('shot_b', '3/2', 36, '24/1')
        self.assertEqual(a['joints_and_doors'], b['joints_and_doors'])
        self.assertEqual(a['lights'], [{'id': 'porch', 'state': 'off', 'level': 0.0}])
        self.assertEqual(track.state_at('1999/1000')['joints_and_doors'][0]['open_frac'], 0)

    def test_state_carries_into_the_next_scene(self):
        first, second = K.StoryTrack('one'), K.StoryTrack('two')
        first.add(1, 'joints_and_doors', self.door(0.5))
        first.add(1, 'removed', 'vase')
        first.add(2, 'spawned', 'shards')
        second.apply(first.snapshot('s1', 0, 72, '24/1'), 0)
        state = second.state_at(0)
        self.assertEqual((state['removed'], state['spawned']), (['vase'], ['shards']))
        self.assertEqual(state['joints_and_doors'][0]['open_frac'], 0.5)

    def test_floats_and_contradictions_are_refused(self):
        track = K.StoryTrack('s')
        with self.assertRaisesRegex(ValueError, 'never a float'):
            track.add(0.5, 'removed', 'vase')
        with self.assertRaisesRegex(ValueError, 'contradicts'):
            track.add(0, 'lights', {'id': 'l', 'state': 'off', 'level': 0.5})


if __name__ == '__main__':
    unittest.main()
