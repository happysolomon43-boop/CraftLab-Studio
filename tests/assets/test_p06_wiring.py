"""P06: recipe options and command specs that connect the P06 builders."""
import unittest

from visual_asset_engine.construction import hero
from visual_asset_engine.modeling import stylized_host as host


class Kit:
    def apply_hardsurface_stack(self, obj, **options):
        self.options = options


class Obj(dict):
    def __init__(self, tier=None, kind='MESH'):
        super().__init__({'studio_prop_tier': tier} if tier else {})
        self.type = kind


class RecipeOptions(unittest.TestCase):
    def test_hardsurface_reaches_the_modelkit_arguments(self):
        component = {'id': 'case', 'kind': 'box', 'tier': hero.HERO,
                     'hardsurface': {'bevel_m': 0.003, 'solidify_m': 0.004}}
        hero.validate_component(component)
        kit, obj = Kit(), {}
        hero.finish_component(kit, obj, component)
        self.assertEqual(kit.options, {'bevel_width': 0.003, 'solidify_thickness': 0.004})
        self.assertEqual(obj['studio_prop_tier'], hero.HERO)

    def test_bad_options_are_refused(self):
        for extra in ({'tier': 'HERO'}, {'hardsurface': {'cutters': 1}}, {'hardsurface': {}, 'bevel': 0.01},
                      {'hardsurface': {'bevel_m': 0.0001}}, {'hardsurface': {'bevel_segments': 5}},
                      {'hardsurface': {'mirror_axis': [False] * 3}}):
            with self.assertRaises(Exception, msg=extra):
                hero.validate_component({'id': 'c', 'kind': 'box', **extra})
        for material in ({'style': 'oil'}, {'style': 'cel', 'image': 'a.png'}):
            with self.assertRaises(Exception, msg=material):
                hero.validate_style(material)

    def test_only_hero_meshes_are_verified(self):
        objects = {'a': Obj(hero.HERO), 'b': Obj('MIDGROUND'), 'c': Obj(hero.HERO), 'd': Obj(hero.HERO, 'FONT')}
        seen = []
        hero.verify(lambda **kw: seen.append(kw['spec']) or {'errors': []},
                    {'objects': {k: [k] for k in objects}}, objects)
        self.assertEqual(seen, [{'units': 'm', 'verify': {'final': 'a', 'parts': ['c']}}])
        self.assertIsNone(hero.verify(None, {'objects': {'b': ['b']}}, objects))


class StylizedSpec(unittest.TestCase):
    def spec(self, kind, **fields):
        return {'schema': host.SCHEMA, 'kind': kind, **fields}

    def test_each_kind_accepts_a_minimal_spec(self):
        for spec in (self.spec('voxels', voxels=[[0, 0, 0, 1]], palette=[[1, 0, 0]]),
                     self.spec('bricks', bricks=[{'studs_x': 2}]),
                     self.spec('lines', strokes=[{'points': [[0, 0, 0], [1, 0, 0]]}])):
            self.assertIs(host.validate_spec(spec), spec)

    def test_malformed_specs_are_refused(self):
        for spec in (self.spec('voxels', voxels=[[0, 0, 0, 2]], palette=[[1, 0, 0]]),
                     self.spec('voxels', voxels=[[-1, 0, 0, 1]], palette=[[1, 0, 0]]),
                     self.spec('bricks', bricks=[{'studs_x': 0}]), self.spec('bricks', bricks=[]),
                     self.spec('lines', strokes=[{'points': [[0, 0, 0]]}]), self.spec('clay')):
            with self.assertRaises(Exception, msg=spec):
                host.validate_spec(spec)


if __name__ == '__main__':
    unittest.main()
