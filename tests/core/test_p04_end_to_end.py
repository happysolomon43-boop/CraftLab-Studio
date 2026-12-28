"""One production, one chain: SubjectGraph, projection, sealed breakdown, render style, prop tier."""
import json
import tempfile
import unittest
from pathlib import Path

from director_engine.creative import atelier, binding, screen_weight as W
from fabrication_engine import prop_tiers
from production_engine.runtime.scene_compiler import SceneRevision, build_render_job, compile_scene_revision
from studio_core.shot_style import check_block

from tests.core.test_p04_binding import Project
from tests.core.test_p04_integrity import CLOCK
from tests.core.test_p04_screen_weight import graph, views


class EndToEnd(unittest.TestCase):
    def test_one_production_from_graph_to_tier_and_render_job(self):
        with tempfile.TemporaryDirectory() as temp:
            project = Path(temp)
            (project / 'thing.json').write_text(json.dumps(graph()))
            (project / 'production.json').write_text(json.dumps({'title': 'e2e', 'style_profile': 'cel'}))
            stats = W.measure(views(2.0), project)
            (project / binding.STATS_NAME).write_text(json.dumps(stats))
            record = binding.compiled(project, 'script', CLOCK)
            binding.write(project, record)

            self.assertEqual('animatic_proxy', record.sw_sources['thing'])
            self.assertEqual(record.sha256, binding.current(project, 'script', CLOCK).sha256)
            self.assertEqual('HERO_INTERACTIVE', prop_tiers.evaluate_tier('thing', record.to_dict(), stats).to_tier)

            revision = compile_scene_revision(project, 'sh010', frame_range=[0, 24])
            self.assertEqual('cel', revision.style['profile']['medium'])
            self.assertEqual(revision.to_dict(), SceneRevision.from_dict(revision.to_dict()).to_dict())
            job = build_render_job(revision, blend_path=project / 'x.blend', blend_sha256='a' * 64,
                                   out_dir=project / 'frames')
            self.assertEqual('cel', check_block(job['style'])['medium'])

    def test_directed_production_keeps_one_chain_and_breaks_loudly(self):
        """Causal graph, measured weight, Atelier score, render job: then tamper with each link."""
        case = Project('test_a_direction_persists_the_breakdown_it_names')
        case.setUp()
        self.addCleanup(case.doCleanups)
        d = case.d
        meta = json.loads((d / 'production.json').read_text())
        (d / 'production.json').write_text(json.dumps({**meta, 'style_profile': 'cel'}))
        total = case.ctx['clock']['total_frames']
        beat = {'objective': 'o', 'conflict': 'c', 'subtext': 's', 'motifs': [], 'dialogue_meaning': 'd',
                'silence_meaning': 'q', 'importance': 'protected', 'world_state': {},
                'emotional_arc': {'valence': 0.0, 'arousal': 0.5, 'turn': 't'}}
        causal = {'schema': 'studio-narrative-graph/v1', 'beats': [
            {**beat, 'beat_id': 'a', 'start_frame': 0, 'end_frame': total // 2, 'audience_knowledge': ['chair'],
             'causal_links': [{'to_beat': 'b', 'kind': 'causes', 'fact_id': 'chair'}]},
            {**beat, 'beat_id': 'b', 'start_frame': total // 2, 'end_frame': total, 'audience_knowledge': [],
             'causal_links': []}]}
        (d / binding.GRAPH_NAME).write_text(json.dumps(causal))
        (d / 'thing.json').write_text(json.dumps(graph()))
        (d / binding.STATS_NAME).write_text(json.dumps(W.measure(views(2.0), d)))

        context = case.authored()
        case.apply()
        stored = json.loads((d / binding.BREAKDOWN_NAME).read_text())
        direction = json.loads((d / 'creative_direction.json').read_text())
        self.assertEqual(stored['sha256'], direction['breakdown_sha256'])
        self.assertEqual(context['bindings']['timebase_ref'], direction['timebase_ref'])
        self.assertIsNotNone(stored['narrative_graph_sha256'])
        self.assertEqual('animatic_proxy', stored['sw_sources']['thing'])
        self.assertIsNotNone(atelier.verify(d, case.ctx['clock']))
        revision = compile_scene_revision(d, 'sh010', frame_range=[0, 24])
        self.assertEqual('cel', revision.style['profile']['medium'])

        stored['screen_weights']['thing'] = 0.01
        (d / binding.BREAKDOWN_NAME).write_text(json.dumps(stored))
        for use in (lambda: atelier.verify(d, case.ctx['clock']),
                    lambda: compile_scene_revision(d, 'sh010', frame_range=[0, 24])):
            with self.assertRaisesRegex(ValueError, 'digest'):
                use()

        (d / binding.BREAKDOWN_NAME).unlink()
        causal['beats'][1]['causal_links'] = [{'to_beat': 'a', 'kind': 'causes', 'fact_id': 'chair'}]
        (d / binding.GRAPH_NAME).write_text(json.dumps(causal))
        with self.assertRaisesRegex(ValueError, 'cycle|only later'):
            binding.compiled(d, 'script', case.ctx['clock'])

    def test_views_for_unknown_shots_are_refused_not_measured_as_zero(self):
        with tempfile.TemporaryDirectory() as temp:
            project = Path(temp)
            (project / 'thing.json').write_text(json.dumps(graph()))
            spec = views()
            spec['shots'] = {'sh999': spec['shots']['0']}
            (project / binding.STATS_NAME).write_text(json.dumps(W.measure(spec, project)))
            with self.assertRaisesRegex(ValueError, 'does not have'):
                binding.compiled(project, 'script', CLOCK)


if __name__ == '__main__':
    unittest.main()
