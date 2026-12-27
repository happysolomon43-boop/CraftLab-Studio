"""P07.3: every former ``setlib`` reader works from a published world with the Roblox adapter unmounted."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from director_engine.creative import requirements
from fabrication_engine import content
from production_engine import cache, world_library
from production_engine.asset_registry import AssetRegistry
from production_engine.inventory import ADAPTER_REGISTRY
from visual_asset_engine.construction.publication import validate_set_metadata
from world_engine import world_project

try:
    from .test_world_assembly import fake_blender
except ImportError:
    from test_world_assembly import fake_blender

SHELL = {'schema': 'world-shell/v2', 'name': 'gallery', 'bounds_m': [-4, -3, 4, 3],
         'materials': {'plaster': {'preset_or_shader_graph': 'plaster', 'tile_size_m': [1, 1], 'color': '#c8c0b0'}},
         'levels': [{'id': 'ground', 'z_base_m': 0, 'clear_height_m': 3, 'slab_thickness_m': 0.2,
                     'material': 'plaster'}]}


def project(folder, world_id='gallery'):
    cube = {'id': 'frame', 'vertices': [[x, y, z] for z in (1, 1.6) for y in (0, .05) for x in (-.4, .4)],
            'triangles': [[0, 2, 1], [1, 2, 3], [4, 5, 6], [5, 7, 6], [0, 1, 4], [1, 5, 4],
                          [2, 6, 3], [3, 6, 7], [0, 4, 2], [2, 4, 6], [1, 3, 5], [3, 7, 5]],
            'material': 'plaster'}
    record = {'schema': world_project.SCHEMA,
              'bible': {'schema': 'world-bible/v1', 'world_id': world_id, 'units': 'metres', 'up': 'Z', 'seed': 3,
                        'scale_anchors_m': {'door': 2.1}, 'palette_refs': ['#808080'],
                        'residency_budgets': {'max_triangles': 100_000, 'max_unique_meshes': 64, 'max_tex_mb': 64}},
              'shell': 'shell.json',
              'heroes': [{'id': 'poster_mount', 'mesh': cube, 'asset_id': 'poster', 'surface': 'face'}]}
    (folder / 'shell.json').write_text(json.dumps(SHELL))
    path = folder / 'project.json'
    path.write_text(json.dumps(record))
    return path


class PublishedWorldReaders(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.root = Path(cls.tmp.name)
        snapshot = ADAPTER_REGISTRY.snapshot()
        ADAPTER_REGISTRY.clear()                      # the point of these tests
        cls.addClassCleanup(ADAPTER_REGISTRY.restore, snapshot)
        env = patch.dict(os.environ, {'STUDIO_ROOT': str(cls.root), 'STUDIO_ADAPTERS': ''})
        env.start()
        cls.addClassCleanup(env.stop)
        folder = cls.root / 'project'
        folder.mkdir()
        cls.result = world_project.publish_project(project(folder), assemble=fake_blender,
                                                   registry=AssetRegistry(cls.root))
        cls.name = 'world_gallery'

    def test_project_publishes_a_registered_world(self):
        world = world_library.resolve_world(self.name)
        self.assertEqual(self.result['world'], self.name)
        self.assertEqual(world_library.list_worlds(), [self.name])
        self.assertEqual(world.mount('poster_mount')['asset_id'], 'poster')
        self.assertTrue(world.blend_path.read_bytes().startswith(b'BLENDER'))
        self.assertIn('published_world', world.capabilities())
        self.assertIn('architectural_graphic_mounts', world.capabilities())
        self.assertIsNone(world_library.resolve_world('world_absent'))
        self.assertIsNone(world_library.resolve_world('../escape'))

    def test_project_files_cannot_escape_their_folder(self):
        folder = self.root / 'escape'
        folder.mkdir()
        path = project(folder, 'escape')
        record = json.loads(path.read_text())
        record['shell'] = '../project/shell.json'
        path.write_text(json.dumps(record))
        with self.assertRaisesRegex(ValueError, 'escapes'):
            world_project.build_inputs(path)

    def test_requirements_pin_the_world_and_its_mounted_props(self):
        prop = self.root / 'props' / 'poster'
        prop.mkdir(parents=True)
        (prop / 'manifest.json').write_text('{}')
        with patch('physics_engine.assets.LIB', prop.parent), \
                patch('physics_engine.assets.get', return_value=(prop, {'files': {}, 'schema': 2})):
            pinned = requirements.revision('set', self.name)
        world = world_library.resolve_world(self.name)
        self.assertEqual(pinned['world'], world.load_receipt())
        self.assertIn('prop:poster', pinned['files'])
        self.assertIn('world:world_assembly.json', pinned['files'])
        self.assertEqual(pinned['capabilities'], world.capabilities())

    def test_named_mounts_resolve_from_the_manifest(self):
        self.assertEqual(content._set_mount(self.name, 'poster_mount', 'face'),
                         ('poster', self.name + '_poster_mount'))
        with self.assertRaisesRegex(ValueError, 'outward'):
            content._set_mount(self.name, 'poster_mount', 'back')
        with self.assertRaisesRegex(ValueError, 'mount absent'):
            content._set_mount(self.name, 'window_mount', 'face')

    def test_inventory_lists_the_world_without_stud_sets(self):
        rows = world_library.world_rows(self.root)
        self.assertEqual([row['id'] for row in rows], [self.name])
        self.assertEqual(rows[0]['revision_descriptor']['revision'],
                         world_library.resolve_world(self.name).revision)

    def test_cache_hashes_the_published_artifacts(self):
        with patch.object(cache, 'ROOT', self.root):
            files, placed = cache._set_inputs(self.name)
        self.assertEqual(sorted(files), sorted(world_library.resolve_world(self.name).paths.values()))
        self.assertEqual(placed, {'poster'})

    def test_publication_accepts_shells_and_refuses_stud_metadata(self):
        shell = {**SHELL, 'name': 'annex'}
        self.assertEqual(validate_set_metadata(shell, 'annex'), shell)
        with self.assertRaisesRegex(ValueError, 'match the set id'):
            validate_set_metadata(shell, 'other')
        with self.assertRaisesRegex(ValueError, 'revision already exists'):
            validate_set_metadata(shell, self.name)
        with self.assertRaisesRegex(ValueError, 'STUDIO_ADAPTERS=roblox_adapter'):
            validate_set_metadata({'use': 'x'}, 'studded')

    def test_stud_only_assets_say_how_to_enable_the_adapter(self):
        self.assertIsNone(world_library.legacy_library())
        for kind, asset in (('set', 'town'), ('prop', 'bucket')):
            with self.assertRaisesRegex(ValueError, 'STUDIO_ADAPTERS=roblox_adapter'):
                requirements.revision(kind, asset)

    def test_environment_enables_the_adapter_without_an_entry_point(self):
        snapshot = ADAPTER_REGISTRY.snapshot()
        try:
            with patch.dict(os.environ, {'STUDIO_ADAPTERS': 'roblox_adapter'}):
                self.assertIsNotNone(world_library.legacy_library())
        finally:
            ADAPTER_REGISTRY.restore(snapshot)

if __name__ == '__main__':
    unittest.main()
