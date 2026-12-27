"""Regression tests closing remaining P07 audit gaps (kit joins, Path B auto-segmentation, auto-dressing)."""
from __future__ import annotations

import unittest
import numpy as np

from world_engine.architecture import compile_shell
from world_engine.dressing import discover_dressing_targets
from world_engine.kits_and_assembly import validate_kit_asset
from world_engine.place_scene import segment_openings_and_props


def _wall_kit(kit_id: str, width_m: float = 2.0, height_m: float = 3.0) -> dict:
    hw = width_m / 2.0
    return {
        'schema': 'kit-asset/v1',
        'kit_id': kit_id,
        'grid_pitch_m': width_m,
        'height_m': height_m,
        'lod_specs': [{'level': 0, 'max_triangles': 120, 'from_distance_m': 0.0}],
        'sockets': [
            {
                'id': 'left',
                'local_pos_m': [-hw, 0.0, 0.0],
                'local_normal': [-1.0, 0.0, 0.0],
                'cardinal_dir': '-X',
                'compatible_tags': ['wall_bay'],
            },
            {
                'id': 'right',
                'local_pos_m': [hw, 0.0, 0.0],
                'local_normal': [1.0, 0.0, 0.0],
                'cardinal_dir': '+X',
                'compatible_tags': ['wall_bay'],
            },
        ],
        'trim_sheet': {
            'atlas_uri': 'assets/trim/wall.png',
            'strips': [{'id': 'base', 'v0': 0.0, 'v1': 0.5, 'world_height_m': 1.5}],
            'target_px_per_m': 512.0,
            'actual_px_per_m': 512.0,
        },
        'collider_mesh': 'assets/kits/wall_col.obj',
        'mesh_uri': f'assets/kits/{kit_id}.obj',
    }


def _mat():
    return {
        'plaster': {'preset_or_shader_graph': 'plaster', 'tile_size_m': [1, 1], 'color': '#d0c8b8'},
        'tile': {'preset_or_shader_graph': 'tile', 'tile_size_m': [0.5, 0.5], 'color': '#887766'},
    }


def _wall(wid, start, end, level='l0', mat='plaster'):
    return {'id': wid, 'level_id': level, 'start_m': start, 'end_m': end, 'thickness_m': 0.2, 'material': mat}


class TestP07Gaps(unittest.TestCase):
    def test_two_wall_kit_sections_join_socket_to_socket(self):
        kit_a = validate_kit_asset(_wall_kit('wall_bay_a', width_m=2.0, height_m=3.0))
        kit_b = validate_kit_asset(_wall_kit('wall_bay_b', width_m=2.0, height_m=3.0))
        sock_out = next(s for s in kit_a['sockets'] if s['id'] == 'right')
        sock_in = next(s for s in kit_b['sockets'] if s['id'] == 'left')
        self.assertEqual(sock_out['cardinal_dir'], '+X')
        self.assertEqual(sock_in['cardinal_dir'], '-X')
        self.assertTrue(set(sock_out['compatible_tags']) & set(sock_in['compatible_tags']))
        self.assertAlmostEqual(kit_a['height_m'], kit_b['height_m'], places=5)
        self.assertAlmostEqual(sock_out['local_pos_m'][2], sock_in['local_pos_m'][2], places=5)

        reveal = 0.005
        pos_a_x = 1.0
        pos_b_x = pos_a_x + sock_out['local_pos_m'][0] - sock_in['local_pos_m'][0] + reveal
        # World-space seam gap between section A right socket and section B left socket equals reveal.
        gap = (pos_b_x + sock_in['local_pos_m'][0]) - (pos_a_x + sock_out['local_pos_m'][0])
        self.assertAlmostEqual(gap, reveal, places=6)

        shell = compile_shell({
            'schema': 'world-shell/v2',
            'name': 'kit_join_room',
            'bounds_m': [-1, -1, 6, 4],
            'materials': {'tile': _mat()['tile']},
            'levels': [{'id': 'l0', 'z_base_m': 0.0, 'clear_height_m': 3.0, 'slab_thickness_m': 0.2,
                        'material': 'tile'}],
            'kit_bays': [
                {
                    'id': 'bay_0', 'kit_asset_id': 'wall_bay_a', 'socket_a': 'left', 'socket_b': 'right',
                    'span_m': 2.0, 'level_id': 'l0',
                    'transform_4x4': [[1, 0, 0, pos_a_x], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]],
                },
                {
                    'id': 'bay_1', 'kit_asset_id': 'wall_bay_b', 'socket_a': 'left', 'socket_b': 'right',
                    'span_m': 2.0, 'level_id': 'l0',
                    'transform_4x4': [[1, 0, 0, pos_b_x], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]],
                },
            ],
        }, kits={'wall_bay_a': kit_a, 'wall_bay_b': kit_b})
        self.assertEqual(len(shell['kit_bays']), 2)
        self.assertAlmostEqual(
            shell['kit_bays'][1]['transform_4x4'][0][3] - shell['kit_bays'][0]['transform_4x4'][0][3],
            2.0 + reveal, places=6,
        )

    def test_auto_segment_detects_door_window_and_prop_as_inferred(self):
        # Build a dense 6.0 m x 3.0 m wall along y = 0 with a door void [1.0, 2.0] x [0, 2.1]
        # and a window void [3.6, 4.8] x [1.0, 2.0].
        wall_pts = []
        for x in np.arange(0.05, 6.0, 0.12):
            for z in np.arange(0.05, 3.0, 0.12):
                in_door = (1.0 <= x <= 2.0) and (0.0 <= z <= 2.1)
                in_window = (3.6 <= x <= 4.8) and (1.0 <= z <= 2.0)
                if not in_door and not in_window:
                    wall_pts.append([x, 0.0, z])
        wall_idx = np.arange(len(wall_pts), dtype=int)

        # Add a prop cluster in front of the wall around (3.0, 1.5, 0.3..0.9).
        prop_pts = []
        for x in np.linspace(2.8, 3.2, 4):
            for y in np.linspace(1.3, 1.7, 4):
                for z in np.linspace(0.3, 0.9, 3):
                    prop_pts.append([x, y, z])

        pts = np.asarray(wall_pts + prop_pts, dtype=float)
        walls = [{'u': np.array([1.0, 0.0]), 's': (0.0, 6.0), 'top': 3.0, 'members': wall_idx}]
        openings, props = segment_openings_and_props(pts, walls, wall_idx, tol=0.05)

        kinds = {o['kind'] for o in openings}
        self.assertIn('door', kinds)
        self.assertIn('window', kinds)
        self.assertTrue(all(o['tag'] == 'inferred' and o['source'] == 'auto_segment' for o in openings))
        self.assertEqual(len(props), 1)
        self.assertEqual(props[0]['tag'], 'inferred')
        self.assertEqual(props[0]['source'], 'auto_segment')
        self.assertAlmostEqual(props[0]['pos_m'][0], 3.0, delta=0.1)

    def test_auto_segment_ignores_sparse_wall(self):
        pts = np.array([[0.0, 0.0, 0.2], [2.0, 0.0, 0.2], [4.0, 0.0, 2.5], [1.0, 0.0, 2.5]])
        walls = [{'u': np.array([1.0, 0.0]), 's': (0.0, 4.0), 'top': 3.0, 'members': np.arange(4)}]
        openings, props = segment_openings_and_props(pts, walls, np.arange(4))
        self.assertEqual(openings, [])
        self.assertEqual(props, [])

    def test_discover_dressing_targets_finds_walls_and_ceiling(self):
        shell = compile_shell({
            'schema': 'world-shell/v2',
            'name': 'auto_dress_room',
            'bounds_m': [-1, -1, 5, 5],
            'materials': _mat(),
            'levels': [{'id': 'l0', 'z_base_m': 0.0, 'clear_height_m': 3.0, 'slab_thickness_m': 0.2,
                        'material': 'tile', 'outline_m': [[0, 0], [4, 0], [4, 4], [0, 4]]}],
            'walls': [
                _wall('w_s', [0, 0], [4, 0]),
                _wall('w_n', [4, 4], [0, 4]),
            ],
            'roof': {'kind': 'flat', 'eaves_overhang_m': 0.2,
                     'soffit_thickness_m': 0.15, 'material': 'plaster'},
        })
        targets = discover_dressing_targets(shell)
        self.assertGreaterEqual(len(targets['edges']), 2)
        self.assertGreaterEqual(len(targets['walls']), 2)
        self.assertGreaterEqual(len(targets['anchors_m']), 1)


if __name__ == '__main__':
    unittest.main()
