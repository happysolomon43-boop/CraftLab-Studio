"""P07.4: assembly planning, atomic publication and the Blender backend contract."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock

from world_engine import assembly_plan as A
from world_engine import blender_backend as B
from world_engine import kits_and_assembly as K

try:
    import bpy
except ImportError:
    bpy = None


def box(name, x0, y0, z0, x1, y1, z1, material='stone', **extra):
    v = [[x, y, z] for z in (z0, z1) for y in (y0, y1) for x in (x0, x1)]
    t = [[0, 2, 1], [1, 2, 3], [4, 5, 6], [5, 7, 6], [0, 1, 4], [1, 5, 4],
         [2, 6, 3], [3, 6, 7], [0, 4, 2], [2, 4, 6], [1, 3, 5], [3, 7, 5]]
    return {'id': name, 'vertices': v, 'triangles': t, 'material': material, **extra}


def bible(**budgets):
    return {'schema': K.BIBLE_SCHEMA, 'world_id': 'unit_room', 'units': 'metres', 'up': 'Z', 'seed': 7,
            'scale_anchors_m': {'door': 2.1}, 'palette_refs': ['#804020', '#205080'],
            'residency_budgets': {'max_triangles': 10_000, 'max_unique_meshes': 50, 'max_tex_mb': 64, **budgets}}


MATERIALS = {'stone': {'id': 'stone', 'color': '#808080'}, 'fern': {'id': 'fern', 'preset_or_shader_graph':
             'leaf_card:shrub'}}


def inputs():
    zone = {'id': 'hall', 'polygon_xy_m': [[-5, -5], [5, -5], [5, 5], [-5, 5]], 'z_min_m': -1, 'z_max_m': 4,
            'portals': []}
    shell = {'objects': [box('floor', -4, -4, -0.2, 4, 4, 0, zone_id='hall')], 'zones': [zone],
             'lights': [{'id': 'sun', 'kind': 'SUN', 'position_m': [0, 0, 3], 'target_m': [0, 0, 0],
                         'kelvin_or_rgb': 5600, 'power_w_or_irr': 3.0, 'size_m': 0.1}]}
    leaf = box('tuft', -0.1, -0.1, 0, 0.1, 0.1, 0.2, material='fern')
    point = {'pos_m': [1, 1, 0], 'yaw_rad': 0.5, 'scale': 1.0, 'variant_idx': 0, 'tint_id': 2}
    return {'shell': shell, 'materials': MATERIALS,
            'scatters': [{'id': 'ferns', 'family': [leaf], 'points': [point, {**point, 'pos_m': [2, 1, 0]}]}]}


class Registry:
    def __init__(self, fail=False):
        self.calls, self.fail = [], fail

    def register_asset(self, name, files, **kwargs):
        if self.fail:
            raise RuntimeError('registry down')
        self.calls.append((name, sorted(files), kwargs))


def fake_blender(staging):
    """Writes what headless Blender would, after running the real backend against a recording bpy."""
    raw = (staging / 'plan.json').read_bytes()
    plan = json.loads(raw)
    audit = B.assemble(MagicMock(), plan, staging)
    audit['plan_sha256'] = A.sha256(raw)
    (staging / f"world_{plan['world_id']}.blend").write_bytes(b'BLENDER-fake')
    (staging / 'report.json').write_text(json.dumps(audit))
    (staging / 'blender.log').write_text('log')
    (staging / 'scratch').mkdir()


class Planning(unittest.TestCase):
    def test_decals_get_soft_variants_that_are_never_weathered(self):
        card = {**box('g0', -1, -1, 0.0, 1, 1, 0.01), 'material': 'stone', 'role': 'decal'}
        weathering = {'masks': {'height_damp_m': 0.3},
                      'decals': [{**card, 'decal_kind': 'wall_base'}, {**card, 'id': 'g1', 'decal_kind': 'floor_stain'}]}
        plan = A.build_plan(bible(), weathering=weathering, **inputs())
        soft = {k: v for k, v in plan['materials'].items() if 'decal' in v}
        self.assertEqual({k: v['decal']['floor_contact'] for k, v in soft.items()},
                         {'stone+decal_base': True, 'stone+decal': False})
        self.assertFalse(any('weathering' in v for v in soft.values()))
        self.assertIn('weathering', plan['materials']['stone+weathered'])

    def test_plan_is_deterministic_zoned_and_colored(self):
        first, second = A.build_plan(bible(), **inputs()), A.build_plan(bible(), **inputs())
        self.assertEqual(A.canonical(first), A.canonical(second))
        floor = first['objects'][0]
        self.assertEqual((floor['zone'], floor['collection']), ('hall', 'W1_SHELL/hall'))
        points = first['carriers'][0]['points']
        self.assertEqual(len(points['colors']), 2)
        self.assertEqual(len(points['colors'][0]), 4)
        self.assertNotEqual(points['colors'][0], [1.0, 1.0, 1.0, 1.0])

    def test_budgets_and_missing_inputs_are_refused(self):
        with self.assertRaisesRegex(ValueError, 'triangles'):
            A.build_plan(bible(max_triangles=12), **inputs())
        with self.assertRaisesRegex(ValueError, 'MaterialRef'):
            A.build_plan(bible(), **{**inputs(), 'materials': {}})
        with self.assertRaisesRegex(ValueError, 'terrain or a shell'):
            A.build_plan(bible())

    def test_shot_selection_loads_only_what_the_residency_allows(self):
        manifest = {'zones': [{'id': 'a'}, {'id': 'b'}, {'id': 'c'}], 'collections': [
            {'layer': 'W1_SHELL', 'zone': z, 'name': f'W1_SHELL/{z}'} for z in ('a', 'b', 'c', '_shared')]}
        residency = {'primary_zones': ['a'], 'indirect_zones': ['b'], 'culled_zones': ['c']}
        got = A.shot_selection(manifest, residency)
        self.assertEqual(got['link'], ['W1_SHELL/a', 'W1_SHELL/_shared'])
        self.assertEqual((got['indirect_only'], got['omit']), (['W1_SHELL/b'], ['W1_SHELL/c']))
        with self.assertRaises(ValueError):
            A.shot_selection(manifest, {**residency, 'culled_zones': []})


class Publishing(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def publish(self, **extra):
        options = {'root': self.root, 'assemble': fake_blender, 'registry': Registry(), **inputs(), **extra}
        return K.publish_world(bible(), self.root / 'out', **options)

    def test_publish_is_complete_clean_and_immutable(self):
        registry = Registry()
        manifest = self.publish(registry=registry)
        folder = self.root / 'out/masters/world_unit_room'
        self.assertEqual(sorted(p.name for p in folder.iterdir()),
                         ['plan.json', 'world_assembly.json', 'world_unit_room.blend'])
        self.assertEqual(K.load_world(folder), manifest)
        self.assertEqual(registry.calls[0][0], 'world_unit_room')
        self.assertEqual(registry.calls[0][2]['epistemic_tag'], 'authored')
        self.assertEqual(manifest['layer_counts'], {'W0_TERRAIN': 2, 'W1_SHELL': 1})
        with self.assertRaisesRegex(ValueError, 'immutable'):
            self.publish()
        (folder / 'world_unit_room.blend').write_bytes(b'BLENDER-changed')
        with self.assertRaisesRegex(ValueError, 'changed'):
            K.load_world(folder)

    def test_any_failure_leaves_nothing_behind(self):
        def crash(staging):
            raise RuntimeError('blender crashed')

        def lies(staging):
            fake_blender(staging)
            report = json.loads((staging / 'report.json').read_text())
            (staging / 'report.json').write_text(json.dumps({**report, 'objects': 99}))

        for options, error in (({'assemble': crash}, RuntimeError), ({'assemble': lies}, ValueError),
                               ({'registry': Registry(fail=True)}, RuntimeError)):
            with self.assertRaises(error):
                self.publish(**options)
            self.assertEqual(list((self.root / 'out/masters').iterdir()), [])

    def test_leaf_cards_count_against_the_texture_budget(self):
        with self.assertRaisesRegex(ValueError, 'textures'):
            K.publish_world(bible(max_tex_mb=1), self.root / 'out', root=self.root, registry=False,
                            assemble=fake_blender, **inputs())


@unittest.skipUnless(bpy, 'Blender Python is not available')
class LiveAssembly(unittest.TestCase):
    def test_master_saves_and_a_shot_links_it(self):
        with tempfile.TemporaryDirectory() as temp:
            def assemble(staging):
                B.main([str(staging)])

            manifest = K.publish_world(bible(), temp, root=temp, assemble=assemble, registry=False, **inputs())
            folder = Path(temp) / 'masters/world_unit_room'
            bpy.ops.wm.read_factory_settings(use_empty=True)
            selection = A.shot_selection(manifest, {'primary_zones': ['hall'], 'indirect_zones': [],
                                                    'culled_zones': []})
            shot = B.link_shot(bpy, folder / manifest['blend']['name'], selection)
            self.assertEqual(sorted(c.name for c in shot.children), sorted(selection['link']))
            instances = [i for i in bpy.context.evaluated_depsgraph_get().object_instances if i.is_instance]
            self.assertEqual(len(instances), 2)


if __name__ == '__main__':
    unittest.main()
