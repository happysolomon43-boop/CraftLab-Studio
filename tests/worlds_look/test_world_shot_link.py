"""P07.4: a shot pins a published world, links only what its tier needs and proves what it loaded."""
import json
import math
import tempfile
import unittest
from pathlib import Path

from production_engine.asset_registry import AssetRegistry
from production_engine.runtime import scene_compiler as C
from world_engine import blender_backend as B
from world_engine import shot_world, world_project

try:
    from .test_world_assembly import box, fake_blender
except ImportError:
    from test_world_assembly import box, fake_blender

try:
    import bpy
except ImportError:
    bpy = None

WORLD = 'world_two_rooms'
CAMERA = {'position_m': [0.8, 0.8, 1.7], 'target_m': [6, 2.8, 1.1], 'fov_h_deg': 80, 'fov_v_deg': 50}
AWAY = {'position_m': [2, 2.5, 1.7], 'target_m': [0, 2.5, 1.7], 'fov_h_deg': 50, 'fov_v_deg': 30}


def write_project(folder):
    """A hall and a study with a door between them, one prop and one lamp in each."""
    door = {'id': 'door', 'kind': 'door', 'center_m': 2.5, 'width_m': 1.0, 'bottom_m': 0, 'height_m': 2.1}

    def wall(name, a, b, **extra):
        return {'id': name, 'level_id': 'g', 'start_m': a, 'end_m': b, 'thickness_m': 0.2, 'material': 'm', **extra}

    def zone(name, x0, x1):
        return {'id': name, 'level_id': 'g', 'polygon_xy_m': [[x0, 0], [x1, 0], [x1, 5], [x0, 5]],
                'z_min_m': -0.2, 'z_max_m': 3.2, 'portals': ['mid.door']}

    def lamp(name, x):
        return {'id': name, 'kind': 'POINT', 'position_m': [x, 2.5, 2.4], 'kelvin_or_rgb': 3000,
                'power_w_or_irr': 60, 'zone_id': name.split('_')[0]}

    shell = {'schema': 'world-shell/v2', 'name': 'two_rooms', 'bounds_m': [-1, -1, 11, 6],
             'materials': {'m': {'preset_or_shader_graph': 'matte', 'tile_size_m': [1, 1], 'color': '#a09080'}},
             'levels': [{'id': 'g', 'z_base_m': 0, 'clear_height_m': 3, 'slab_thickness_m': 0.2, 'material': 'm'}],
             'walls': [wall('south', [0, 0], [10, 0]), wall('north', [10, 5], [0, 5]), wall('west', [0, 5], [0, 0]),
                       wall('east', [10, 0], [10, 5]), wall('mid', [6, 0], [6, 5], openings=[door])],
             'activity_zones': [zone('hall', 0, 6), zone('study', 6, 10)],
             'lights': [lamp('hall_lamp', 3), lamp('study_lamp', 8)]}
    record = {'schema': world_project.SCHEMA,
              'bible': {'schema': 'world-bible/v1', 'world_id': 'two_rooms', 'units': 'metres', 'up': 'Z',
                        'seed': 3, 'scale_anchors_m': {'door': 2.1}, 'palette_refs': ['#808080'],
                        'residency_budgets': {'max_triangles': 100_000, 'max_unique_meshes': 64, 'max_tex_mb': 64}},
              'shell': shell,
              'heroes': [{'id': name, 'mesh': box(name, -0.3, -0.3, 0, 0.3, 0.3, 0.7, material='m'),
                          'pos_m': [x, 3.5, 0]} for name, x in (('table', 3), ('desk', 8))]}
    path = folder / 'world.json'
    path.write_text(json.dumps(record))
    return path


def project_dir(root, world):
    folder = root / 'project'
    folder.mkdir(exist_ok=True)
    (folder / 'project_snapshot.json').write_text(json.dumps(
        {'project_id': 'link', 'shots': {'sh010': {'world': world}, 'sh020': {}}}))
    return folder


def compile_shot(folder, world, tier='proxy', **extra):
    return C.compile_scene_revision(folder, 'sh010', tier=tier, world=world, frame_range=[0, 2], **extra)


class ShotExpansion(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.root = Path(cls.tmp.name)
        world_project.publish_project(write_project(cls.root), cls.root, assemble=fake_blender,
                                      registry=AssetRegistry(cls.root))

    def expand(self, **spec):
        return shot_world.expand({'asset_id': WORLD, **spec}, root=self.root)

    def test_other_world_blocks_pass_through(self):
        for spec in (None, {'blend_path': 'w.blend', 'collection': 'WORLD_main'}):
            self.assertIs(shot_world.expand(spec, root=self.root), spec)
        done = self.expand()
        self.assertIs(shot_world.expand(done, root=self.root), done)

    def test_without_a_camera_every_zone_is_resident(self):
        world = self.expand()
        self.assertEqual(world['residency']['primary_zones'], ['hall', 'study'])
        self.assertIsNone(world['view'])
        hero = world['selections']['production_native']
        self.assertIn('W3_HERO/study', hero['link'])
        self.assertFalse(hero['clay_override'])
        proxy = world['selections']['proxy']
        self.assertTrue(proxy['clay_override'])
        self.assertFalse([n for n in proxy['link'] if n.startswith(('W3_', 'LIGHTS'))])

    def test_a_closed_door_culls_the_other_room_and_an_open_one_keeps_it(self):
        closed = self.expand(camera=AWAY)
        self.assertEqual(closed['residency']['culled_zones'], ['study'])
        self.assertIn('W3_HERO/study', closed['selections']['production_native']['omit'])
        opened = self.expand(camera=AWAY, active_portals=['mid.door'])
        self.assertEqual(opened['residency']['primary_zones'], ['hall', 'study'])
        moving = self.expand(camera=[AWAY, CAMERA])
        self.assertIn('study', moving['residency']['primary_zones'])
        self.assertIsNone(moving['view'])

    def test_bad_specs_fail_closed(self):
        for spec, message in (({'lens': 1}, 'shot world'), ({'revision': '0' * 64}, 'different revision'),
                              ({'camera': {'position_m': [0, 0, 1]}}, 'camera'),
                              ({'active_portals': ['cellar']}, 'cellar'), ({'camera': []}, 'cameras')):
            with self.subTest(spec=spec), self.assertRaisesRegex(ValueError, message):
                self.expand(**spec)
        with self.assertRaisesRegex(ValueError, 'No published world'):
            shot_world.expand({'asset_id': 'world_missing'}, root=self.root)

    def test_snapshot_shot_is_expanded_and_the_compiler_insists_on_it(self):
        folder = project_dir(self.root, {'asset_id': WORLD, 'camera': CAMERA})
        world = shot_world.for_shot(folder, 'sh010', root=self.root)
        self.assertEqual(world['view'], CAMERA)
        self.assertIsNone(shot_world.for_shot(folder, 'sh020', root=self.root))
        with self.assertRaisesRegex(ValueError, 'expanded'):
            compile_shot(folder, None)
        revision = compile_shot(folder, world)
        self.assertEqual(revision.world['selections'], world['selections'])
        again = C.SceneRevision.from_dict(json.loads(json.dumps(revision.to_dict())))
        self.assertEqual(again.compute_sha256(), revision.compute_sha256())
        other = compile_shot(folder, self.expand(camera=AWAY))
        self.assertNotEqual(other.compute_sha256(), revision.compute_sha256())
        swapped = revision.resolve_tier_revision('production_native')
        self.assertEqual(swapped.world, revision.world)

    def test_receipts_must_name_the_pinned_master(self):
        world = self.expand()
        receipt = {'schema': C.SCENE_BUILD_RECEIPT_SCHEMA, 'out_blend_sha256': 'a' * 64, 'linked_masters': []}
        for loaded in (None, [], [{**C.published_world_receipt(world)[0], 'blend_sha256': 'b' * 64}]):
            with self.assertRaisesRegex(ValueError, 'published world'):
                C.validate_build_receipt({**receipt, 'worlds_loaded': loaded}, world=world)
        good = {**receipt, 'worlds_loaded': C.published_world_receipt(world)}
        self.assertIs(C.validate_build_receipt(good, world=world), good)


@unittest.skipUnless(bpy, 'Blender Python is not available')
class LiveShotLink(unittest.TestCase):
    def test_worker_builds_and_swaps_a_published_world_shot(self):
        from blender import studio_scene_worker as worker

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            world_project.publish_project(write_project(root), root, registry=AssetRegistry(root),
                                          assemble=lambda staging: B.main([str(staging)]))
            folder = project_dir(root, {'asset_id': WORLD, 'camera': CAMERA, 'active_portals': ['mid.door']})
            proxy = compile_shot(folder, shot_world.for_shot(folder, 'sh010', root=root),
                                 format_spec='640x360')
            out = folder / 'shot.blend'

            def job(revision, mode):
                return C.build_scene_job(revision, revision_path=folder / 'rev.json', out_blend_path=out,
                                         rel_base_dir=folder, mode=mode)

            built = worker.assemble_scene_with_bpy(bpy, job(proxy, 'build'), proxy.to_dict())
            C.validate_build_receipt(built, world=proxy.world)
            self.assert_shot(proxy)
            camera = [list(row) for row in bpy.context.scene.camera.matrix_world]

            for tier in ('production_native', 'proxy'):
                revision = proxy.resolve_tier_revision(tier)
                swapped = worker.swap_tier_with_bpy(bpy, job(revision, 'swap_tier'), revision.to_dict())
                C.validate_build_receipt(swapped, world=revision.world)
                bpy.ops.wm.open_mainfile(filepath=str(out))
                self.assert_shot(revision)
                for now, before in zip(bpy.context.scene.camera.matrix_world, camera):
                    for a, b in zip(now, before):
                        self.assertAlmostEqual(a, b, places=5)

    def assert_shot(self, revision):
        scene = bpy.context.scene
        selection = revision.world['selections'][revision.tier]
        shot = bpy.data.collections['WORLD_SHOT']
        self.assertEqual(sorted(c.name for c in shot.children),
                         sorted(selection['link'] + selection['indirect_only']))
        self.assertTrue(all(c.library for c in shot.children))
        self.assertIsNotNone(scene.world.library)
        override = scene.view_layers[0].material_override
        self.assertEqual(override and override.name, B.CLAY_MATERIAL if selection['clay_override'] else None)
        cam = scene.camera
        for got, want in zip(cam.matrix_world.translation, CAMERA['position_m']):
            self.assertAlmostEqual(got, want, places=5)
        # every corner of the rendered image stays inside the frustum that decided residency
        for corner in cam.data.view_frame(scene=scene):
            self.assertLessEqual(abs(corner.x / corner.z),
                                 math.tan(math.radians(CAMERA['fov_h_deg']) / 2) + 1e-4)
            self.assertLessEqual(abs(corner.y / corner.z),
                                 math.tan(math.radians(CAMERA['fov_v_deg']) / 2) + 1e-4)


if __name__ == '__main__':
    unittest.main()
