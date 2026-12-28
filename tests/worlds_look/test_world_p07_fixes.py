"""Regression tests for P07 screenshot fixes & hardening."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

from production_engine import cache
from production_engine.runtime import native_scene_blender
from world_engine import architecture as A
from world_engine import assembly_plan as AP
from world_engine import blender_backend as B
from world_engine import dressing as D
from world_engine import kits_and_assembly as K
from world_engine import navmesh as N
from world_engine import place_solve


def _simple_shell():
    return {
        'schema': 'world-shell/v2',
        'name': 'fix_room',
        'bounds_m': [-4, -3, 4, 3],
        'materials': {
            'plaster': {'preset_or_shader_graph': 'plaster', 'tile_size_m': [1, 1], 'color': '#d0c8b8'},
            'tile': {'preset_or_shader_graph': 'tile', 'tile_size_m': [0.5, 0.5], 'color': '#887766'},
        },
        'levels': [{'id': 'l0', 'z_base_m': 0.0, 'clear_height_m': 3.0, 'slab_thickness_m': 0.2,
                    'material': 'tile', 'outline_m': [[-3, -2], [3, -2], [3, 2], [-3, 2]]}],
        'walls': [
            {'id': 'w_s', 'level_id': 'l0', 'start_m': [-3, -2], 'end_m': [3, -2], 'thickness_m': 0.2,
             'material': 'plaster', 'openings': []},
            {'id': 'w_n', 'level_id': 'l0', 'start_m': [-3, 2], 'end_m': [3, 2], 'thickness_m': 0.2,
             'material': 'plaster', 'openings': []},
        ],
        'roof': {'kind': 'flat', 'material': 'plaster', 'soffit_thickness_m': 0.2},
        'activity_zones': [{'id': 'main', 'level_id': 'l0',
                            'polygon_xy_m': [[-3, -2], [3, -2], [3, 2], [-3, 2]],
                            'z_min_m': 0.0, 'z_max_m': 3.0}],
    }


def _flat_bvh():
    tris = np.array([
        [[-10, -10, 0], [10, -10, 0], [10, 10, 0]],
        [[-10, -10, 0], [10, 10, 0], [-10, 10, 0]],
    ], float)
    tags = [{'layer': 'W1', 'zone_id': 'main', 'walkable': True, 'object': 'floor'}] * 2
    return N.NavBVH(tris, tags)


def _kit_box():
    return {
        'schema': 'dressing-kit/v1',
        'id': 'fix_kit',
        'items': [{'id': 'crate', 'size_m': [0.3, 0.3, 0.3], 'weight': 1.0, 'variants': 1, 'tints': 1}],
    }


def _unit_box_mesh(size=(0.3, 0.3, 0.3), mat='plaster'):
    hx, hy, hz = size[0] / 2, size[1] / 2, size[2]
    v = [[-hx, -hy, 0], [hx, -hy, 0], [hx, hy, 0], [-hx, hy, 0],
         [-hx, -hy, hz], [hx, -hy, hz], [hx, hy, hz], [-hx, hy, hz]]
    t = [[0, 2, 1], [0, 3, 2], [4, 5, 6], [4, 6, 7],
         [0, 1, 5], [0, 5, 4], [2, 3, 7], [2, 7, 6],
         [1, 2, 6], [1, 6, 5], [3, 0, 4], [3, 4, 7]]
    return {'vertices': v, 'triangles': t, 'material': mat}


def _box_order(points):
    """Order eight corners the way ``_unit_box_mesh`` triangles expect."""
    p = np.array(points, float)
    lo, hi = p.min(axis=0), p.max(axis=0)
    unit = np.array(_unit_box_mesh((1, 1, 1))['vertices'], float) + [0.5, 0.5, 0]
    return (lo + unit * (hi - lo)).tolist()


class P07FixesTests(unittest.TestCase):
    def test_angled_wall_edge_follows_the_wall(self):
        spec = _simple_shell()
        spec['walls'] = [{'id': 'w_d', 'level_id': 'l0', 'start_m': [-2, -1.5], 'end_m': [1, 1.5],
                          'thickness_m': 0.2, 'material': 'plaster', 'openings': []}]
        targets = D.discover_dressing_targets(A.compile_shell(spec))
        ends = np.array([[e['a_m'][:2], e['b_m'][:2]] for e in targets['edges']])
        offsets = (ends - [-2, -1.5]) @ (np.array([-1, 1]) / np.sqrt(2))
        np.testing.assert_allclose(np.abs(offsets), 0.1, atol=1e-5)      # both ends lie on a wall face
        np.testing.assert_allclose([w['width_m'] for w in targets['walls']], np.hypot(3, 3), atol=1e-5)

    def test_rules_without_targets_use_the_shell_and_hand_written_wins(self):
        shell = A.compile_shell(_simple_shell())
        rule = {'id': 'litter', 'grammar': 'edge_accumulate', 'items': ['crate'], 'count': 6, 'spread_m': 0.0}
        auto = D.dress(_kit_box(), [rule], _flat_bvh(), shell=shell, seed=2)
        y = np.abs(np.array([p['pos_m'][1] for p in auto['placements']]))
        np.testing.assert_array_less(1.5, y)
        hand = {**rule, 'edges': [{'a_m': [-2, 0, 0], 'b_m': [2, 0, 0], 'inward': [0, 1, 0]}]}
        mine = D.dress(_kit_box(), [hand], _flat_bvh(), shell=shell, seed=2)
        np.testing.assert_array_less(np.abs([p['pos_m'][1] for p in mine['placements']]), 0.5)

    def test_dress_adds_framing_when_asked(self):
        cam = {'position_m': [0.0, -4.0, 1.4], 'target_m': [0.0, 0.0, 1.4], 'fov_v_deg': 45.0}
        rule = {'id': 'litter', 'grammar': 'edge_accumulate', 'items': ['crate'], 'count': 2,
                'edges': [{'a_m': [-4, 3, 0], 'b_m': [4, 3, 0], 'inward': [0, 1, 0]}]}
        result = D.dress(_kit_box(), [rule], _flat_bvh(), camera=cam, framing={'item': 'crate', 'distance_m': 1.5})
        self.assertEqual(result['rules'][-1], {'id': 'fg_frame', 'grammar': 'table_cluster', 'placed': 2,
                                               'rejected': {}})

    def test_mist_failure_is_reported(self):
        bpy = mock.MagicMock()
        bpy.data.node_groups.new.side_effect = RuntimeError('boom')
        self.assertIn('boom', B._wire_mist_compositor(bpy, mock.MagicMock(), {}, None))

    def test_worker_scripts_independent_of_studio_root(self):
        self.assertTrue(native_scene_blender.SCENE_WORKER.is_file())
        self.assertTrue(native_scene_blender.RENDER_WORKER.is_file())
        self.assertIn('blender/studio_scene_worker.py', native_scene_blender.SCENE_WORKER.as_posix())

    def test_cache_excludes_bounce_when_adapter_disabled(self):
        with mock.patch('production_engine.world_library.legacy_library', return_value=None):
            cache.clear_caches()
            files = cache._core_code_files()
            paths = np.array([p.as_posix() for p in files])
            np.testing.assert_array_equal(np.char.find(paths, '/bounce/'), -1)
        cache.clear_caches()

    def test_architecture_inspect_reads_world_assembly_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / 'world_assembly.json'
            p.write_text(json.dumps({'schema': 'world-assembly/v1', 'world_id': 'demo_w',
                                     'layers': {}, 'zones': [{'id': 'z0'}]}), encoding='utf-8')
            out = A.inspect(p)
            self.assertEqual(out['world_id'], 'demo_w')
            self.assertEqual(out['schema'], 'world-assembly/v1')
            self.assertIn('manifest_sha256', out)

    def test_promotion_attaches_uv_and_bevel_metadata(self):
        base = {'id': 'p0', 'pos_m': [0.0, 0.0, 0.0], 'yaw_rad': 0.0, 'size_m': [0.4, 0.4, 0.4]}
        far = D.promotion(base, [{'position_m': [0.0, 30.0, 1.5], 'target_m': [0, 0, 0], 'fov_v_deg': 40}])
        near = D.promotion(base, [{'position_m': [0.0, 1.2, 1.0], 'target_m': [0, 0, 0], 'fov_v_deg': 40}])
        self.assertEqual(far['tier'], 'AMBIENT')
        self.assertFalse(far['dedicated_uv'])
        self.assertEqual(far['bevel_m'], 0.0)
        self.assertEqual(near['tier'], 'HERO')
        self.assertTrue(near['dedicated_uv'])
        self.assertGreater(near['bevel_m'], 0.0)

    def test_discover_dressing_targets_finds_walls_and_ceiling(self):
        shell = A.compile_shell(_simple_shell())
        targets = D.discover_dressing_targets(shell)
        self.assertGreaterEqual(len(targets['edges']), 2)
        self.assertGreaterEqual(len(targets['walls']), 2)
        self.assertGreaterEqual(len(targets['anchors_m']), 1)

    def test_discovered_walls_face_into_the_room(self):
        def wall(name, x0, y0, x1, y1):
            return {'id': name, 'role': 'wall', 'vertices': [[x, y, z] for x in (x0, x1) for y in (y0, y1) for z in (0, 3)]}
        shell = {'bounds_m': [-4, -3, 4, 3],
                 'zones': [{'polygon_xy_m': [[-4, -3], [4, -3], [4, 3], [-4, 3]]}],
                 'objects': [wall('south', -4.2, -3.2, 4.2, -3), wall('north', -4.2, 3, 4.2, 3.2),
                             wall('west', -4.2, -3, -4, 3), wall('east', 4, -3, 4.2, 3)]}
        for obj in shell['objects']:
            obj['triangles'] = _unit_box_mesh()['triangles']
            obj['vertices'] = _box_order(obj['vertices'])
        got = {e['id']: e for e in D.discover_dressing_targets(shell)['edges']}
        np.testing.assert_allclose([got[k]['inward'][:2] for k in ('south', 'north', 'west', 'east')],
                                   [[0, 1], [0, -1], [1, 0], [-1, 0]], atol=1e-9)
        self.assertEqual((got['south']['a_m'][1], got['north']['a_m'][1]), (-3.0, 3.0))

    def test_edge_accumulate_weights_moisture_and_cavity(self):
        class _FakeTerrain:
            origin_xy_m = (-5.0, -5.0)
            cell_size_m = 1.0
            masks = {
                'moisture': np.pad(np.zeros((10, 5), float), ((0, 0), (0, 5)), constant_values=1.5),
                'mean_curvature': np.zeros((10, 10), float),
            }
        # Left half (x < 0) is dry (0.0); right half (x >= 0) is wet (1.5).
        res = D.dress(
            _kit_box(),
            [{'id': 'litter', 'grammar': 'edge_accumulate', 'items': ['crate'], 'count': 6, 'min_count': 2,
              'edges': [{'a_m': [-4.0, 0.0, 0.0], 'b_m': [4.0, 0.0, 0.0], 'inward': [0.0, 1.0, 0.0]}],
              'corner_bias': 0.0}],
            _flat_bvh(),
            terrain=_FakeTerrain(),
            seed=7,
        )
        self.assertGreaterEqual(res['rules'][0]['placed'], 2)
        self.assertIn('mask_dry', res['rules'][0]['rejected'])

    def test_place_foreground_framing_respects_hero_sightline(self):
        cam = {'position_m': [0.0, -4.0, 1.4], 'target_m': [0.0, 0.0, 1.4], 'fov_v_deg': 45.0}
        placed = D.place_foreground_framing(
            _kit_box(), 'crate', cam, _flat_bvh(),
            distance_m=1.5, side_offset_frac=0.4,
            hero_faces=[{'pos_m': [0.0, 0.0, 1.4], 'clear_radius_m': 0.3}],
        )
        self.assertEqual(len(placed), 2)
        np.testing.assert_array_equal([p['foreground_framing'] for p in placed], True)
        np.testing.assert_array_less(0.3, np.abs(np.array([p['pos_m'] for p in placed])[:, 0]))

    def test_colmap_solver_falls_back_gracefully(self):
        dummy = place_solve.Solve('local_sfm', {}, np.zeros((0, 3)), [], notes=[])
        with mock.patch.dict('sys.modules', {'pycolmap': None}), \
             mock.patch.object(place_solve, 'solve_local_sfm', return_value=dummy):
            res = place_solve.solve({'solver': 'colmap'}, [], {})
        self.assertIn('pycolmap', ' '.join(res.notes).lower())

    def test_assembly_plan_emits_contact_shadows_footprints_and_promoted_props(self):
        shell = A.compile_shell(_simple_shell())
        bible = K.validate_world_bible({
            'schema': K.BIBLE_SCHEMA, 'world_id': 'w_fix_test', 'units': 'metres', 'up': 'Z', 'seed': 1,
            'scale_anchors_m': {'door_height': 2.1},
            'residency_budgets': {'max_triangles': 100000, 'max_unique_meshes': 100, 'max_tex_mb': 64},
        })
        cam = {'position_m': [0.0, -1.5, 1.0], 'target_m': [0.0, 0.0, 0.2], 'fov_v_deg': 45.0}
        dressing = D.dress(
            _kit_box(),
            [{'id': 'tbl', 'grammar': 'table_cluster', 'items': ['crate'], 'count': 1, 'min_count': 1,
              'table': {'polygon_xy_m': [[-1, -1], [1, -1], [1, 1], [-1, 1]], 'z_m': 0.0}}],
            _flat_bvh(),
            camera=cam,
            actor_paths=[[[-2.0, 1.5, 0.0], [2.0, 1.5, 0.0]]],
            seed=3,
        )
        plan = AP.build_plan(
            bible, shell=shell, dressing=dressing, item_meshes={'crate': [_unit_box_mesh()]},
            materials={'grime': {'preset_or_shader_graph': 'grime', 'tile_size_m': [1, 1], 'color': '#221f1c'}},
        )
        w3 = [o for o in plan['objects'] if o['layer'] == 'W3_HERO']
        w5 = [o for o in plan['objects'] if o['layer'] == 'W5_WEATHERING']
        self.assertTrue(w3)
        self.assertTrue(w3[0]['properties'].get('studio_dedicated_uv'))
        self.assertGreater(w3[0]['properties'].get('studio_bevel_m', 0.0), 0.0)
        names = np.array([o['name'] for o in w5])
        self.assertTrue(np.char.startswith(names, 'W5.grounding.contact.').any())
        self.assertTrue(np.char.startswith(names, 'W5.grounding.footprint.').any())
        np.testing.assert_array_equal([o['visible_shadow'] for o in w5], False)

    def test_adjacent_kit_wall_bays_join_cleanly(self):
        kit = {
            'schema': K.KIT_SCHEMA, 'kit_id': 'wall_bay', 'grid_pitch_m': 2.0, 'height_m': 3.0,
            'sockets': [
                {'id': 'left', 'local_pos_m': [0.0, 0.0, 0.0], 'local_normal': [-1.0, 0.0, 0.0],
                 'cardinal_dir': '-X', 'compatible_tags': ['wall']},
                {'id': 'right', 'local_pos_m': [2.0, 0.0, 0.0], 'local_normal': [1.0, 0.0, 0.0],
                 'cardinal_dir': '+X', 'compatible_tags': ['wall']},
            ],
            'trim_sheet': {'atlas_uri': 'trim.png', 'strips': [{'id': 's', 'v0': 0.0, 'v1': 1.0, 'world_height_m': 3.0}],
                           'target_px_per_m': 512, 'actual_px_per_m': 512},
            'collider_mesh': 'wall_col.json', 'mesh_uri': 'wall.json',
        }
        K.validate_kit_asset(kit)
        bay = {'id': 'run_01', 'kit_asset_id': 'wall_bay', 'socket_a': 'left', 'socket_b': 'right',
               'bays': 2, 'stretch': 1.0, 'transform_4x4': np.eye(4).tolist()}
        transforms = np.stack(AP._kit_instances(bay, kit))
        self.assertEqual(len(transforms), 2)
        sockets = np.array([[2.0, 0.0, 0.0, 1.0], [0.0, 0.0, 0.0, 1.0]])
        joined = np.einsum('nij,nj->ni', transforms, sockets)
        np.testing.assert_allclose(joined[0], joined[1], atol=1e-6)


if __name__ == '__main__':
    unittest.main()
