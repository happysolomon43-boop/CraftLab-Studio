"""world-shell/v2: metric architecture, the four former hard walls, and replay."""
import copy
import json
import math
import tempfile
import unittest
from pathlib import Path

from world_engine import architecture, forms, solids
from roblox_adapter.worlds import studs as legacy_studs


def evidence():
    return [{'source': 'drawing A', 'confidence': 'stated', 'description': 'Measured detail'}]


def house():
    """Two storeys, stacked windows, a gabled roof, a stair and a balcony."""
    walls = []
    corners = {'south': ([0, 0], [9, 0]), 'east': ([9, 0], [9, 7]),
               'north': ([9, 7], [0, 7]), 'west': ([0, 7], [0, 0])}
    for level in ('ground', 'upper'):
        for side, (a, b) in corners.items():
            walls.append({'id': f'{level}_{side}', 'level_id': level, 'start_m': a, 'end_m': b,
                          'thickness_m': 0.2, 'material': 'plaster'})
    south = walls[0]
    south['openings'] = [
        {'id': 'door', 'kind': 'door', 'center_m': 2.0, 'width_m': 1.0, 'bottom_m': 0, 'height_m': 2.1,
         'frame': {'material': 'timber', 'width_m': 0.06, 'depth_m': 0.24},
         'leaf': {'material': 'timber', 'thickness_m': 0.045, 'hinge': 'start', 'angle_deg': 35,
                  'handle': {'material': 'steel', 'height_m': 1.0}}},
        {'id': 'window_low', 'kind': 'window', 'center_m': 6.0, 'width_m': 1.4, 'bottom_m': 0.9, 'height_m': 0.9,
         'frame': {'material': 'timber', 'width_m': 0.05, 'depth_m': 0.22},
         'glazing': {'material': 'glass', 'thickness_m': 0.012, 'mullions': 2,
                     'mullion_material': 'timber', 'mullion_width_m': 0.04}},
        {'id': 'transom', 'kind': 'window', 'center_m': 6.0, 'width_m': 1.4, 'bottom_m': 2.1, 'height_m': 0.5}]
    south['baseboard'] = {'material': 'timber', 'height_m': 0.12, 'depth_m': 0.02, 'side': 'left'}
    return {
        'schema': 'world-shell/v2', 'name': 'two_storey_house', 'bounds_m': [-1, -2.5, 10, 8],
        'materials': {
            'plaster': {'preset_or_shader_graph': 'plaster', 'tile_size_m': [2, 2], 'color': '#d9d2c5'},
            'timber': {'preset_or_shader_graph': 'oak', 'tile_size_m': [1, 1]},
            'steel': {'preset_or_shader_graph': 'brushed_steel', 'tile_size_m': [1, 1]},
            'glass': {'preset_or_shader_graph': 'clear_glass', 'tile_size_m': [1, 1]},
            'tile': {'preset_or_shader_graph': 'ceramic', 'tile_size_m': [0.3, 0.3],
                     'pattern': {'kind': 'running_bond', 'joint_width_m': 0.004, 'joint_color': '#777777'}},
            'slate': {'preset_or_shader_graph': 'slate', 'tile_size_m': [0.4, 0.25]}},
        'levels': [
            {'id': 'ground', 'z_base_m': 0.0, 'clear_height_m': 2.8, 'slab_thickness_m': 0.25, 'material': 'tile',
             'outline_m': [[-0.1, -0.1], [9.1, -0.1], [9.1, 7.1], [-0.1, 7.1]]},
            {'id': 'upper', 'z_base_m': 3.05, 'clear_height_m': 2.6, 'slab_thickness_m': 0.25, 'material': 'timber',
             'outline_m': [[-0.1, -0.1], [9.1, -0.1], [9.1, 7.1], [-0.1, 7.1]]}],
        'walls': walls,
        'stairwells': [{'id': 'main_stair', 'from_level': 'ground', 'to_level': 'upper', 'start_m': [2.0, 6.0],
                        'heading_deg': 0, 'width_m': 1.0, 'material': 'timber'}],
        'balconies': [{'id': 'front', 'wall_id': 'upper_south', 'center_m': 6.0, 'width_m': 3.0, 'depth_m': 1.2,
                       'side': 'right', 'slab_thickness_m': 0.18, 'guard_height_m': 1.05, 'material': 'timber',
                       'guard_material': 'steel'}],
        'roof': {'kind': 'gabled', 'pitch_deg': 35, 'ridge_axis': 'x', 'eaves_overhang_m': 0.4,
                 'soffit_thickness_m': 0.12, 'material': 'slate'},
        'activity_zones': [{'id': 'hall', 'level_id': 'ground', 'polygon_xy_m': [[0, 0], [4, 0], [4, 4], [0, 4]],
                            'z_min_m': 0, 'z_max_m': 2.8, 'portals': ['ground_south.door', 'main_stair']}],
        'lights': [{'id': 'hall_lamp', 'kind': 'POINT', 'position_m': [2, 2, 2.5], 'power_w_or_irr': 60,
                    'kelvin_or_rgb': 2700, 'zone_id': 'hall'}]}


def room(width=8.0, depth=8.0):
    return {'schema': 'world-shell/v2', 'name': 'room', 'bounds_m': [0, 0, width, depth],
            'materials': {'m': {'preset_or_shader_graph': 'matte', 'tile_size_m': [0.4, 0.4]}},
            'levels': [{'id': 'g', 'z_base_m': 0, 'clear_height_m': 3, 'slab_thickness_m': 0.2, 'material': 'm'}],
            'walls': [{'id': 'back', 'level_id': 'g', 'start_m': [0, depth - .1], 'end_m': [width, depth - .1],
                       'thickness_m': 0.2, 'material': 'm'}]}


def parts(shell, role):
    return [o for o in shell['objects'] if o['role'] == role]


class ShellTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.shell = architecture.compile_shell(house())

    def assert_closed(self, obj):
        solids.check_closed(obj, obj['id'])

    def test_every_object_is_a_closed_outward_solid_with_corner_uvs(self):
        for obj in self.shell['objects']:
            with self.subTest(obj['id']):
                self.assert_closed(obj)
                self.assertEqual(len(obj['uvs']), len(obj['triangles']))

    def test_stacked_windows_share_x_but_not_z(self):
        low, high = [o for o in self.shell['openings'] if o['id'] in ('window_low', 'transom')]
        self.assertEqual(low['rect'][:2], high['rect'][:2])
        wall = next(o for o in self.shell['objects'] if o['id'] == 'ground_south')
        holes = 1.0 * 2.1 + 1.4 * 0.9 + 1.4 * 0.5
        self.assertAlmostEqual(solids.volume(wall), (9 * 3.05 - holes) * 0.2, places=6)

    def test_storeys_meet_without_a_slot_in_the_facade(self):
        lower, upper = (solids.bounds(next(o for o in self.shell['objects'] if o['id'] == n))
                        for n in ('ground_north', 'upper_north'))
        self.assertAlmostEqual(lower[1][2], upper[0][2])
        self.assertAlmostEqual(upper[1][2], 3.05 + 2.6)

    def test_overlapping_openings_are_still_rejected(self):
        spec = house()
        spec['walls'][0]['openings'][2]['bottom_m'] = 1.5
        with self.assertRaisesRegex(ValueError, 'overlap'):
            architecture.compile_shell(spec)

    def test_upper_level_walls_and_sills_are_measured_from_their_floor(self):
        spec = house()
        wall = next(w for w in spec['walls'] if w['id'] == 'upper_east')
        wall['openings'] = [{'id': 'w', 'kind': 'window', 'center_m': 3, 'width_m': 1, 'bottom_m': 1, 'height_m': 1}]
        shell = architecture.compile_shell(spec)
        self.assertEqual(shell['openings'][-1]['rect'][2:], [4.05, 5.05])
        self.assertAlmostEqual(solids.bounds(next(o for o in shell['objects'] if o['id'] == 'upper_east'))[0][2], 3.05)
        wall['openings'][0]['bottom_m'] = 0
        with self.assertRaisesRegex(ValueError, 'sill'):
            architecture.compile_shell(spec)

    def test_400_tile_floor_is_one_slab_with_world_metric_uvs(self):
        shell = architecture.compile_shell(room())
        floor = parts(shell, 'floor')
        self.assertEqual(len(floor), 1)
        self.assertLess(len(shell['objects']), 25)
        self.assertAlmostEqual(solids.volume(floor[0]), 8 * 8 * 0.2)
        top = [(t, uv) for t, uv in zip(floor[0]['triangles'], floor[0]['uvs'])
               if all(floor[0]['vertices'][i][2] == 0 for i in t)]
        for triangle, uv in top:
            for index, corner in zip(triangle, uv):
                x, y, _ = floor[0]['vertices'][index]
                self.assertAlmostEqual(corner[0], x / 0.4, places=5)
                self.assertAlmostEqual(corner[1], y / 0.4, places=5)

    def test_stair_cuts_the_slab_above_and_keeps_headroom(self):
        floor = next(o for o in self.shell['objects'] if o['id'] == 'floor_upper')
        self.assertLess(solids.volume(floor), 9.2 * 7.2 * 0.25 - 0.5)
        stair = parts(self.shell, 'stair')[0]
        self.assertTrue(0.14 <= stair['riser_m'] <= 0.21)
        self.assertAlmostEqual(stair['riser_m'] * stair['steps'], 3.05, places=4)
        link = next(v for v in self.shell['links'] if v['kind'] == 'stair')
        self.assertAlmostEqual(link['from_m'][2], 0)
        self.assertAlmostEqual(link['to_m'][2], 3.05)
        # No upper-floor material above any tread that lacks 2 m of headroom.
        for step in range(stair['steps']):
            x, z = 2.0 + (step + 0.5) * stair['tread_m'], (step + 1) * stair['riser_m']
            if 3.05 - 0.25 - z < 2.0:
                for tri in floor['triangles']:
                    pts = [floor['vertices'][i] for i in tri]
                    if all(p[2] == 3.05 for p in pts):
                        self.assertFalse(solids.inside_polygon((x, 6.0), [(p[0], p[1]) for p in pts]))

    def test_roof_kinds_are_closed_and_meet_the_wall_tops(self):
        eave = 3.05 + 2.6
        for kind in architecture.ROOF_KINDS:
            with self.subTest(kind):
                spec = house()
                roof = {'kind': kind, 'soffit_thickness_m': 0.12, 'material': 'slate', 'eaves_overhang_m': 0.2}
                if kind != 'flat':
                    roof['pitch_deg'] = 30
                if kind in ('shed', 'gabled', 'curved_barrel'):
                    roof['ridge_axis'] = 'x'
                spec['roof'] = roof
                shell = architecture.compile_shell(spec)
                solid = parts(shell, 'roof')[0]
                self.assert_closed(solid)
                lo, hi = solids.bounds(solid)
                self.assertGreaterEqual(hi[2], eave + 0.12 - 1e-6)
                infill = parts(shell, 'tympanum')
                self.assertEqual(bool(infill), kind in ('shed', 'gabled', 'curved_barrel', 'curved_dome'))
                for piece in infill:
                    self.assertAlmostEqual(solids.bounds(piece)[0][2], eave)

    def test_balcony_has_a_guard_with_child_safe_gaps(self):
        posts = [o for o in parts(self.shell, 'guard_post') if o['id'].startswith('front_post_1_')]
        xs = sorted(sum(solids.bounds(o)[i][0] for i in (0, 1)) / 2 for o in posts)
        self.assertLessEqual(max(b - a for a, b in zip(xs, xs[1:])), 0.13)
        rails = parts(self.shell, 'guard_rail')
        self.assertEqual(len(rails), 3)
        self.assertAlmostEqual(solids.bounds(rails[0])[1][2], 3.05 + 1.05)

    def test_links_lights_and_zone_floor_are_reported(self):
        door = next(v for v in self.shell['links'] if v['kind'] == 'door')
        self.assertAlmostEqual(door['width_m'], 0.88)
        self.assertLess(door['from_m'][1], 0)
        self.assertGreater(door['to_m'][1], 0)
        spec = house()
        spec['activity_zones'][0]['floor_material'] = 'slate'
        shell = architecture.compile_shell(spec)
        floors = {o['id']: solids.volume(o) for o in parts(shell, 'floor') if o['level_id'] == 'ground'}
        self.assertAlmostEqual(floors['floor_ground_hall'], 4 * 4 * 0.25)
        self.assertAlmostEqual(sum(floors.values()), 9.2 * 7.2 * 0.25)

    def test_schema_guard_rejects_studs_and_bad_metric_values(self):
        cases = [
            (lambda s: s.pop('schema'), 'schema'),
            (lambda s: s['walls'][0].update(thickness_studs=1), 'metric'),
            (lambda s: s['walls'][0].update(thickness_m=2.5), 'thickness'),
            (lambda s: s['levels'][0].update(clear_height_m=1.5), 'clear_height'),
            (lambda s: s['walls'][0]['baseboard'].update(bevel_m=0.2), 'bevel'),
            (lambda s: s['materials'].update(unused={'preset_or_shader_graph': 'x', 'tile_size_m': [1, 1]}), 'Unused'),
            (lambda s: s['materials']['timber'].update(base_color_tex='../secret.png'), 'relative'),
            (lambda s: s['activity_zones'][0].update(portals=['ground_south.window_low']), 'portal'),
            (lambda s: s['levels'][1].update(z_base_m=2.9), 'overlaps'),
        ]
        for mutate, message in cases:
            with self.subTest(message):
                spec = house()
                mutate(spec)
                with self.assertRaisesRegex(ValueError, message):
                    architecture.compile_shell(spec)

    def test_wall_junction_cannot_block_a_door(self):
        spec = house()
        spec['walls'].append({'id': 'partition', 'level_id': 'ground', 'start_m': [2, 0], 'end_m': [2, 3],
                              'thickness_m': 0.1, 'material': 'plaster'})
        with self.assertRaisesRegex(ValueError, 'blocks an opening'):
            architecture.compile_shell(spec)

    def test_kit_bays_need_whole_pitches_within_trim_stretch(self):
        spec = room()
        identity = [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]]
        bay = {'id': 'b', 'kit_asset_id': 'facade', 'socket_a': 'left', 'socket_b': 'right', 'span_m': 6.2,
               'level_id': 'g', 'transform_4x4': identity}
        spec['kit_bays'] = [bay]
        kits = {'facade': {'grid_pitch_m': 2.0}}
        self.assertEqual(architecture.compile_shell(spec, kits)['kit_bays'][0]['bays'], 3)
        bay['span_m'] = 2.6
        with self.assertRaisesRegex(ValueError, 'trim stretch'):
            architecture.compile_shell(spec, kits)
        bay['span_m'] = 4.0
        bay['transform_4x4'] = [[2, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]]
        with self.assertRaisesRegex(ValueError, 'rigid'):
            architecture.compile_shell(spec, kits)
        with self.assertRaisesRegex(ValueError, 'unknown kit'):
            architecture.compile_shell(spec)

    def test_record_replays_and_detects_tampering(self):
        stored = architecture.record(house())
        self.assertEqual(architecture.validate(stored)['evidence'], stored['evidence'])
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'shell.json'
            path.write_text(json.dumps(stored))
            self.assertEqual(architecture.inspect(path)['name'], 'two_storey_house')
        changed = copy.deepcopy(stored)
        changed['recipe']['walls'][0]['thickness_m'] = 0.21
        with self.assertRaisesRegex(ValueError, 'differs'):
            architecture.validate(changed)


class FormProjectionTests(unittest.TestCase):
    def arch(self, **extra):
        return {'id': 'trim', 'kind': 'profile', 'material': 'm', 'profile': [[0, 0], [2, 0], [2, 1], [0, 1]],
                'origin': [0, 0, 0], 'depth': 3, 'yaw': 0, 'evidence': evidence(), **extra}

    def test_seam_sweep_unwraps_arc_length_without_a_wrapped_triangle(self):
        ob, proof = forms.compile_form(self.arch(uv_projection={'mode': 'seam_sweep', 'texel_scale_m': 1}))
        sides = [uv for t, uv in zip(ob['triangles'], ob['uvs']) if len({i // 4 for i in t}) == 2]
        self.assertEqual(len(sides), 8)
        self.assertAlmostEqual(max(c[1] for uv in sides for c in uv), 6.0)   # full perimeter at the seam
        self.assertTrue(all(max(c[1] for c in uv) - min(c[1] for c in uv) <= 2 for uv in sides))
        self.assertTrue(all({c[0] for c in uv} == {0.0, 3.0} for uv in sides))
        self.assertEqual(proof['non_manifold_edges'], 0)

    def test_box_and_triplanar_outputs(self):
        ob, _ = forms.compile_form(self.arch(uv_projection={'mode': 'box', 'texel_scale_m': 0.5}))
        self.assertEqual(len(ob['uvs']), len(ob['triangles']))
        self.assertNotIn('attributes', ob)
        ob, _ = forms.compile_form(self.arch(uv_projection={'mode': 'triplanar', 'texel_scale_m': 0.5}))
        self.assertEqual(len(ob['attributes']['rest_position']), len(ob['vertices']))
        self.assertTrue(all(abs(math.hypot(*n) - 1) < 1e-5 for n in ob['attributes']['rest_normal']))

    def test_old_estimated_tag_is_rejected_but_legacy_sets_still_replay(self):
        old = self.arch()
        old['evidence'][0]['confidence'] = 'estimated'
        with self.assertRaisesRegex(ValueError, 'confidence'):
            forms.compile_form(old)
        ob, proof = legacy_studs._stored_form(old, forms.compile_form)
        self.assertEqual(proof['evidence'][0]['confidence'], 'estimated')
        self.assertEqual(len(ob['triangles']), 12)


if __name__ == '__main__':
    unittest.main()
