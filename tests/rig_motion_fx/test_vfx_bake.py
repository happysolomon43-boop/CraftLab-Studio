"""The effect-cache bake: request checks, pinned reuse, staleness and the CLI around it."""
import copy
import io
import json
import shutil
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

try:
    import bpy
except ImportError:
    bpy = None

import production_studio
from director_engine.creative import atelier
from physics_engine import vfx_bake as V
from studio_core.io import PathSafetyError, SchemaError
from tests.editorial_audio.test_creative import fixture
from tests.rig_motion_fx import vfx_fixtures as F
from vfx_engine import caches as C
from vfx_engine import recipe as R


def entry(layers=None, **extra):
    layers = layers or {'4': {'builder': 'geonodes', 'scale_m': 0.5, 'speed_mps': 2.0,
                              'params': {'rate_per_s': 48, 'max_particles': 40}}}
    return {'brief': {'schema': R.BRIEF_SCHEMA, 'id': 'bake_fx', 'driver': 'a measured physical test case',
                      'style_profile': 'cinematic_pbr', 'scale_m': 1.0, 'seed': 11,
                      'time_span': {'start_frame': 1, 'end_frame': 7, 'fps_num': 24, 'fps_den': 1},
                      'layers': layers, **extra}}


BREAKING = entry({'1': {'builder': 'destruction', 'scale_m': 1.0, 'speed_mps': 1.0, 'params': {'pieces': 6}}},
                 anchors={'targets': ['crate']})
LIQUID = entry({'1': {'builder': 'liquid', 'scale_m': 1.0}})


class Requests(unittest.TestCase):
    def test_solver_layers_need_their_domain_and_the_set(self):
        graph = R.compile_scene_effect(LIQUID, 24)
        with self.assertRaisesRegex(SchemaError, '--domain layer_1_liquid='):
            V.check_request(graph, domains={}, blend=Path('set.blend'))
        with self.assertRaisesRegex(SchemaError, '--blend'):
            V.check_request(graph, domains={'layer_1_liquid': 'tank'}, blend=None)
        with self.assertRaisesRegex(SchemaError, 'layer_9'):
            V.check_request(graph, domains={'layer_9': 'tank'}, blend=Path('set.blend'))

    def test_particles_without_colliders_need_no_set(self):
        V.check_request(R.compile_scene_effect(entry(), 24), domains={}, blend=None)

    def test_domain_flags(self):
        self.assertEqual(V.parse_domains(['a=Tank.001']), {'a': 'Tank.001'})
        for bad in (['a'], ['=x'], ['a='], ['a=x', 'a=y']):
            with self.subTest(bad=bad), self.assertRaises(SchemaError):
                V.parse_domains(bad)

    def test_caches_stay_inside_the_studio(self):
        graph = R.compile_scene_effect(entry(), 24)
        with tempfile.TemporaryDirectory() as root:
            self.assertEqual(V.resolve_out(root, None, graph).name, f'bake_fx-{graph.sha256[:12]}')
            for bad in ('..', '/tmp', '.'):
                with self.subTest(bad=bad), self.assertRaises(PathSafetyError):
                    V.resolve_out(root, bad, graph)

    def test_an_effect_with_nothing_simulated_starts_no_blender(self):
        drawn = entry({'3': {'builder': 'npr', 'scale_m': 0.5, 'params': {'mode': 'burst'}}})

        def runner(*_, **__):
            self.fail('Blender must not start')

        self.assertEqual(V.run_bake(drawn, 24, runner=runner)['caches'], {})


class ScoreRequests(unittest.TestCase):
    def setUp(self):
        _, self.ctx, self.score = fixture()
        self.score['vfx_briefs'] = [{
            'brief_id': 'sparks', 'shot_id': 0, 'span_frames': [30, 70], 'physical_intent': 'grit thrown off a floor',
            'target_bounds_m': {'min': [-1, -1, 0], 'max': [1, 1, 1]}, 'style_profile_id': 'style_realistic_3d',
            'priority': 5, 'recipe': {'layers': {'4': {'builder': 'geonodes', 'scale_m': 0.3, 'speed_mps': 1.0,
                                                       'params': {'rate_per_s': 24, 'max_particles': 16}}}}}]

    def test_the_uncompilable_score_still_yields_the_entry_to_bake(self):
        with self.assertRaisesRegex(ValueError, 'physics bake --context'):
            atelier.compile_score(self.score, self.ctx, fixture()[0])
        placed, fps = atelier.bake_request(self.score, self.ctx, 'sparks')
        graph = R.compile_scene_effect(placed, fps)
        self.assertEqual(R.uncached_layers(graph, placed['caches']), ['layer_4_geonodes'])

    def test_unknown_brief_and_stale_context_are_refused(self):
        with self.assertRaisesRegex(ValueError, 'it has: sparks'):
            atelier.bake_request(self.score, self.ctx, 'smoke')
        self.score['source_token'] = 'f' * 64
        with self.assertRaisesRegex(ValueError, 'different source'):
            atelier.bake_request(self.score, self.ctx, 'sparks')


class LegacyInput(unittest.TestCase):
    """§5: the retired named effects are refused, and migration never invents their timing."""

    def test_the_old_score_field_is_a_hard_error(self):
        orig, ctx, score = fixture()
        score['timed_effects'] = [{'id': 'cloud', 'kind': 'raincloud', 'start_frame': 0, 'end_frame': 10}]
        with self.assertRaisesRegex(ValueError, 'timed_effects'):
            atelier.compile_score(score, ctx, orig)

    def test_migration_keeps_the_frame_window(self):
        clock = {'fps_num': 24, 'fps_den': 1, 'total_frames': 96, 'time_contract_sha256': 'd' * 64}
        bound = {'sha256': 'c' * 64, 'style_profile_id': 'style_cel'}
        old = {'schema': atelier.LEGACY_SCHEMA_V1,
               'timed_effects': [{'id': 'cloud', 'kind': 'raincloud', 'start_frame': 12, 'end_frame': 60}]}
        row = atelier.migrate_atelier_v1_to_v2(old, bound, clock)['vfx_briefs'][0]
        self.assertEqual((row['span_frames'], row['status']), ([12, 60], 'awaiting_recipe'))
        del old['timed_effects'][0]['start_frame']
        with self.assertRaisesRegex(ValueError, 'no frame window'):
            atelier.migrate_atelier_v1_to_v2(old, bound, clock)


class CommandLine(unittest.TestCase):
    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = production_studio.main(['--json', 'physics', *argv])
        return code, json.loads(out.getvalue())

    def test_leading_options_reach_bake(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'entry.json'
            path.write_text(json.dumps(entry()))
            with mock.patch.object(V, 'run_bake', return_value={'caches': {'layer_4_geonodes': 'c/m.json'}}) as run:
                code, body = self.run_cli('bake', '--entry', str(path), '--fps', '24', '--write')
            self.assertEqual((code, body['ok']), (0, True), body)
            self.assertEqual(run.call_args.args[1], '24')
            self.assertEqual(json.loads(path.read_text())['caches'], {'layer_4_geonodes': 'c/m.json'})

    def test_incomplete_requests_are_usage_errors(self):
        for argv in (['bake', '--score', 'x.json'], ['bake', '--entry', 'x.json'], ['bake', '--hash-colliders', 'a']):
            with self.subTest(argv=argv):
                code, body = self.run_cli(*argv)
                self.assertEqual((code, body['ok']), (2, False), body)

    def test_verify_reports_and_fails_closed(self):
        sample = Path(__file__).parent / 'fixtures' / 'sample_cache'
        code, body = self.run_cli('verify', str(sample / 'manifest.json'))
        self.assertEqual(code, 0, body)
        self.assertTrue(body['data']['caches'][0]['ok'])
        with tempfile.TemporaryDirectory() as folder:
            copy_dir = Path(folder) / 'cache'
            shutil.copytree(sample, copy_dir)
            next(copy_dir.rglob('*.vdb')).unlink()
            code, body = self.run_cli('verify', str(copy_dir / 'manifest.json'))
        self.assertNotEqual(code, 0)
        self.assertEqual(body['error']['code'], 'MISSING_FRAME')


@unittest.skipUnless(bpy, 'needs Blender')
class ManagedBake(unittest.TestCase):
    """``run_bake`` end to end; the runner does in this process what managed Blender does in its own."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        F.empty_scene(bpy)
        F.box(bpy, 'crate', (1, 1, 1), (0, 0, 2))
        self.blend = self.save('set.blend')

    def save(self, name):
        path = self.root / name
        bpy.ops.wm.save_as_mainfile(filepath=str(path), copy=True)
        return path

    def runner(self, script, args, *, blend_file, **_):
        self.assertEqual(Path(script).name, 'vfx_bake.py')
        if blend_file is None:
            F.empty_scene(bpy)
        else:
            bpy.ops.wm.open_mainfile(filepath=str(blend_file))
        V._worker(*args)

    def bake(self, what, **kwargs):
        kwargs.setdefault('blend', self.blend)
        return V.run_bake(what, 24, root=self.root, runner=self.runner, **kwargs)

    def statuses(self, result):
        return [row['status'] for row in result['layers']]

    def test_bake_then_reuse_then_refuse_damage_until_rebake(self):
        first = self.bake(BREAKING)
        self.assertEqual(self.statuses(first), ['baked'])
        manifest = self.root / first['caches']['layer_1_destruction']
        self.assertTrue(manifest.is_file())
        again = self.bake(BREAKING)
        self.assertEqual(self.statuses(again), ['reused'])
        self.assertEqual(again['layers'][0]['manifest_sha256'], first['layers'][0]['manifest_sha256'])
        frame = sorted(manifest.parent.rglob('*.abc'))[0]
        frame.write_bytes(frame.read_bytes() + b'x')
        with self.assertRaises(V.BakeError) as caught:
            self.bake(BREAKING)
        self.assertEqual(caught.exception.code, 'HASH_MISMATCH')
        self.assertEqual(self.statuses(self.bake(BREAKING, rebake=True)), ['rebaked'])
        self.assertEqual(self.statuses(self.bake(BREAKING)), ['reused'])
        self.assertEqual(sorted(p.name for p in manifest.parent.parent.iterdir() if p.is_dir()),
                         ['layer_1_destruction'])            # no staging folders left behind

    def test_repeated_seeded_bakes_pin_the_same_data_and_energy(self):
        both = entry({'4': {'builder': 'geonodes', 'scale_m': 0.5, 'speed_mps': 2.0,
                            'params': {'rate_per_s': 48, 'max_particles': 40}},
                      '1': {'builder': 'destruction', 'scale_m': 1.0, 'speed_mps': 1.0, 'params': {'pieces': 6}}},
                     anchors={'targets': ['crate']})
        runs = []
        for out in ('vfx_caches/one', 'vfx_caches/two'):
            result = self.bake(both, out=out)
            bpy.ops.wm.open_mainfile(filepath=str(self.blend))
            run = {}
            for node, relative in result['caches'].items():
                manifest = C.CacheManifest.load(self.root / relative)
                track = C.extract_energy_curve(manifest.base_dir, manifest, bpy=bpy)
                run[node] = ({k: v['data_sha256'] for k, v in manifest['frames'].items()}, track.to_dict())
            runs.append(run)
        self.assertEqual(sorted(runs[0]), ['layer_1_destruction', 'layer_4_geonodes'])
        for node in runs[0]:
            with self.subTest(node=node):
                self.assertEqual(runs[0][node][0], runs[1][node][0])
                self.assertTrue(all(runs[0][node][0].values()))
                self.assertEqual(runs[0][node][1]['samples'], runs[1][node][1]['samples'])

    def test_debris_carries_into_the_next_shot(self):
        from physics_engine.state_delta import apply_incoming_deltas

        crate = bpy.data.objects['crate']
        crate['studio_entity_id'] = 'crate'
        blend = self.save('tracked.blend')
        written = copy.deepcopy(BREAKING)
        written['brief']['state_delta_out'] = 'state/after_shot_0.json'
        with self.assertRaisesRegex(SchemaError, '--delta-root'):
            self.bake(written, blend=blend)
        (self.root / 'projects' / 'film').mkdir(parents=True)
        result = self.bake(written, blend=blend, delta_root='projects/film', shot_id='0')
        self.assertEqual(result['state_delta']['removed'], ['crate'])
        path = self.root / result['state_delta']['path']
        delta = json.loads(path.read_text())
        # The next shot: same set, the crate tracked and intact until the delta lands.
        bpy.ops.wm.open_mainfile(filepath=str(blend))
        scene = bpy.context.scene
        report = apply_incoming_deltas(scene, None, delta, 1, artifact_root=path.parent)
        self.assertTrue(report['verified'])
        scene.frame_set(1)
        self.assertTrue(bpy.data.objects['crate'].hide_render)
        debris = bpy.data.objects['residue_res_bake_fx_layer_1_destruction']
        self.assertFalse(debris.hide_render)
        self.assertGreater(len(debris.data.polygons), 12)

    def test_changing_the_broken_object_invalidates_the_bake(self):
        self.bake(BREAKING)
        bpy.ops.wm.open_mainfile(filepath=str(self.blend))
        bpy.data.objects['crate'].scale = (1.0, 1.0, 1.5)
        with self.assertRaises(V.BakeError) as caught:
            self.bake(BREAKING, blend=self.save('changed.blend'))
        self.assertEqual(caught.exception.code, 'INPUT_DRIFT')

    def test_collider_hashes_and_drift(self):
        hashes = V.collider_hashes(['crate'], blend=self.blend, root=self.root, runner=self.runner)['colliders']
        written = entry(anchors={'colliders': [{'object_id': 'crate', 'hash': hashes['crate']}]})
        self.assertEqual(self.statuses(self.bake(written)), ['baked'])
        stale = copy.deepcopy(written)
        stale['brief']['anchors']['colliders'][0]['hash'] = 'a' * 64
        with self.assertRaises(V.BakeError) as caught:
            self.bake(stale)
        self.assertEqual(caught.exception.code, 'COLLIDER_DRIFT')

    def test_a_solver_bake_in_the_module_fails_with_its_reason(self):
        with self.assertRaises(V.BakeError) as caught:
            self.bake(LIQUID, domains={'layer_1_liquid': 'crate'})
        self.assertRegex(str(caught.exception), 'fluid domain')


if __name__ == '__main__':
    unittest.main()
