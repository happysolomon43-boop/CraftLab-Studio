"""One production, one chain: SubjectGraph, projection, sealed breakdown, render style, prop tier."""
import json
import tempfile
import unittest
from pathlib import Path

from director_engine.creative import binding, screen_weight as W
from fabrication_engine import prop_tiers
from production_engine.runtime.scene_compiler import SceneRevision, build_render_job, compile_scene_revision
from studio_core.shot_style import check_block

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
