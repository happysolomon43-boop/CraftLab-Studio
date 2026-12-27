"""P07.4: every W0-W6 layer, produced by the real generators, through publication."""
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from world_engine import assembly_plan as A
from world_engine import dressing as D
from world_engine import kits_and_assembly as K
from world_engine import terrain_env as T
from world_engine.navmesh import NavBVH

from tests.worlds_look.test_world_assembly import bible, box, fake_blender

KIT = {'schema': K.KIT_SCHEMA, 'kit_id': 'wall_kit', 'grid_pitch_m': 2.0, 'height_m': 3.0,
       'mesh_uri': 'kits/wall.blend', 'collider_mesh': 'kits/wall_col.obj',
       'sockets': [{'id': i, 'local_pos_m': [x, 0, 0], 'local_normal': [n, 0, 0], 'cardinal_dir': d,
                    'compatible_tags': ['wall']} for i, x, n, d in (('a', -1, -1, '-X'), ('b', 1, 1, '+X'))],
       'trim_sheet': {'atlas_uri': 'kits/trim.png', 'target_px_per_m': 256, 'actual_px_per_m': 256,
                      'strips': [{'id': 'base', 'v0': 0, 'v1': 0.5, 'world_height_m': 1.0}]}}


def item(size):
    w, d, h = size
    return box('item', -w / 2, -d / 2, 0, w / 2, d / 2, h)


def world(root, sky):
    (root / 'light.ies').write_text('IESNA:LM-63-2002\nTILT=NONE\n')
    field = T.build_heightmap({'schema': T.TERRAIN_SCHEMA, 'width': 32, 'height': 32, 'cell_size_m': 0.5,
                               'z_scale_m': 0.3, 'base_z_m': -1.0, 'origin_xy_m': [-8, -8],
                               'source': {'kind': 'procedural', 'feature_m': 8}}, 5, root)
    zone = {'id': 'hall', 'polygon_xy_m': [[-6, -6], [6, -6], [6, 6], [-6, 6]], 'z_min_m': -2, 'z_max_m': 5,
            'portals': []}
    floor = box('floor', -4, -4, -0.2, 4, 4, 0, zone_id='hall', walkable=True, role='floor')
    shell = {'objects': [floor], 'zones': [zone],
             'kit_bays': [{'id': 'north', 'kit_asset_id': 'wall_kit', 'socket_a': 'a', 'socket_b': 'b', 'bays': 3,
                           'stretch': 1.0, 'transform_4x4': [[1, 0, 0, -2], [0, 1, 0, 3.8], [0, 0, 1, 0],
                                                             [0, 0, 0, 1]]}],
             'lights': [{'id': 'lamp', 'kind': 'POINT', 'position_m': [0, 0, 2.5], 'kelvin_or_rgb': 3200,
                         'power_w_or_irr': 60, 'size_m': 0.1, 'ies_path': 'light.ies'}]}
    kit = {'schema': D.KIT_SCHEMA, 'id': 'clutter', 'items': [{'id': 'crate', 'size_m': [0.4, 0.3, 0.25],
                                                               'variants': 2, 'tints': 2}]}
    rules = [{'id': 'skirting', 'grammar': 'edge_accumulate', 'items': ['crate'], 'count': 6, 'min_count': 3,
              'edges': [{'a_m': [-4, -4, 0], 'b_m': [4, -4, 0], 'inward': [0, 1, 0]}]}]
    dressing = D.dress(kit, rules, NavBVH.from_world(shell=shell), seed=3)
    rocks = T.build_rock_family({'id': 'rocks', 'count': 3, 'radius_m': 0.3, 'material': 'rock',
                                 'subdivisions': 2}, 4)
    plants = T.build_foliage_family({'id': 'shrubs', 'count': 3, 'habit': 'shrub', 'height_m': 0.8,
                                     'trunk_radius_m': 0.04, 'bark_material': 'bark', 'leaf_material': 'leaf'}, 6)
    scatters = [{'id': name, 'family': family,
                 'points': T.scatter_points(field, {'count': 8, 'min_spacing_m': 1.5, 'variants': 3}, seed)}
                for name, family, seed in (('rocks', rocks, 8), ('shrubs', plants, 9))]
    weathering = T.build_weathering_spec(
        {'masks': {}, 'decals': [{'id': 'grime', 'kind': 'floor_stain', 'material': 'grime',
                                  'size_m': [0.5, 0.5], 'count': 3}]}, shell=shell, seed=2)
    vistas = T.build_vista_layer({'playable_bounds_m': [-8, -8, 8, 8], 'sky': sky,
                                  'mist': {'start_m': 5, 'depth_m': 60, 'extinction': 0.1},
                                  'rings': [{'id': 'hills', 'kind': 'ridge', 'distance_m': 40,
                                             'height_m': [3, 9], 'material': 'far'}]}, seed=1)
    materials = {n: {'id': n, 'color': '#706050'} for n in
                 ('stone', 'terrain', 'water', 'rock', 'bark', 'grime', 'far', 'steel')}
    materials['leaf'] = {'id': 'leaf', 'preset_or_shader_graph': 'leaf_card:shrub'}
    return dict(terrain=field, shell=shell, kits={'wall_kit': KIT},
                kit_meshes={'wall_kit': box('wall', -1, -0.1, 0, 1, 0.1, 3)}, dressing=dressing,
                item_meshes={'crate': [item([0.4, 0.3, 0.25])] * 2}, scatters=scatters,
                heroes=[{'id': 'anvil', 'mesh': box('anvil', -.3, -.2, 0, .3, .2, .5, material='steel'),
                         'pos_m': [1, 1, 0], 'yaw_rad': 0.7}],
                weathering=weathering, vistas=vistas, materials=materials)


class FullWorld(unittest.TestCase):
    def publish(self, sky, prepare=None):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        if prepare:
            sky = prepare(root)
        inputs = world(root, sky)
        room = bible(max_triangles=2_000_000, max_unique_meshes=500, max_tex_mb=256)
        manifest = K.publish_world(room, root / 'out', root=root, assemble=fake_blender, registry=False, **inputs)
        plan = json.loads((root / 'out/masters/world_unit_room/plan.json').read_text())
        return manifest, plan

    def test_every_layer_reaches_the_plan(self):
        manifest, plan = self.publish({'kind': 'stylized_gradient'})
        self.assertEqual(set(manifest['layer_counts']), set(A.LAYERS) - {'LIGHTS'})
        self.assertEqual(manifest['layer_counts']['W2_KITS'], 3)
        self.assertEqual(len(manifest['socket_graph']), 0)      # one bay: nothing meets another bay
        self.assertEqual(len(manifest['sockets']), 6)
        self.assertEqual(len(plan['sky']['horizon_linear']), 4)
        self.assertEqual(len(plan['sky']['zenith_linear']), 4)
        self.assertIn('light.ies', manifest['source_files'])
        self.assertTrue(plan['lights'][0]['ies_path'].startswith('resources/'))

    def test_hdri_sky_is_pinned_and_staged(self):
        def prepare(root):
            Image.new('RGB', (16, 8), (90, 120, 200)).save(root / 'sky.png')
            digest = hashlib.sha256((root / 'sky.png').read_bytes()).hexdigest()
            return {'kind': 'hdri', 'path': 'sky.png', 'sha256': digest}

        manifest, plan = self.publish(None, prepare)
        self.assertIn('sky.png', manifest['source_files'])
        self.assertTrue(plan['sky']['path'].startswith('resources/'))


if __name__ == '__main__':
    unittest.main()
