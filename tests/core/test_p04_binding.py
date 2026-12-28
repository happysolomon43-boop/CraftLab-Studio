"""P04 end to end: the score, the breakdown, the causal graph and the clock must be the same production."""
import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from director_engine.creative import atelier, binding
from production_engine.time_contracts import clock as native_clock
from reference_engine.common import B, digest, read, write
from studio_registry import catalog as registry

from tests.core.test_p04_creative_and_registry import TestNarrativeGraph
from tests.editorial_audio.test_creative import bind, fixture


class Project(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.d = Path(self.temp.name)
        self.orig, self.ctx, self.score = fixture()
        (self.d / "story.py").write_text(
            "import sys\nsys.path.insert(0," + repr(str(B / "tools")) + ")\nimport plan_story\n"
            "FPS, SEGMENTS, frames_of, build = plan_story.load(" + repr(str(self.d)) + ")\n")
        write(self.d / "plan.json", self.orig)
        (self.d / "audio").mkdir()
        (self.d / "audio/vo.wav").write_bytes(b"fixture-clock-only")
        write(self.d / "timings.json", {"words": ["Mira", "waits.", "She", "sees", "the", "chair."],
                                        "times": [[0, .6], [.7, 1.3], [2, 2.3], [2.4, 2.7], [2.8, 3], [3.1, 3.8]],
                                        "duration": 4})
        for name in ("script.txt", "original_script.txt"):
            (self.d / name).write_text("Mira waits. She sees the chair.")
        write(self.d / "production.json", {"schema": 1, "mode": "script",
                                           "source_sha256": digest(self.d / "original_script.txt")})
        self.catalog = self.ctx["catalog"]

    def context(self):
        return atelier.source_context(self.d, self.ctx["clock"], catalog=self.catalog)

    def apply(self, **kwargs):
        with patch.object(atelier.inventory, "catalog", return_value=self.catalog):
            return atelier.apply(self.d, score=self.score, clock=self.ctx["clock"], **kwargs)

    def authored(self):
        context = self.context()
        bind(self.score, context)
        return context

    def test_a_direction_persists_the_breakdown_it_names(self):
        context = self.authored()
        self.apply()
        stored = read(self.d / binding.BREAKDOWN_NAME)
        record = read(self.d / "creative_direction.json")
        self.assertEqual(stored["sha256"], record["breakdown_sha256"])
        self.assertEqual(record["binding"], context["bindings"])
        self.assertEqual(stored["timebase_ref"], record["timebase_ref"])
        self.assertIsNotNone(atelier.verify(self.d, self.ctx["clock"]))

    def test_well_formed_but_wrong_references_are_refused(self):
        for field, value in (("breakdown_sha256", "a" * 64), ("style_profile_id", "style_cel"),
                             ("timebase_ref", {"fps_num": 24, "fps_den": 1, "total_frames": 96,
                                               "time_contract_sha256": "b" * 64})):
            self.authored()
            self.score[field] = value
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, field):
                self.apply()
        self.assertFalse((self.d / binding.BREAKDOWN_NAME).exists(), "a refused direction writes nothing")

    def test_a_tampered_or_stale_breakdown_stops_the_production(self):
        self.authored()
        self.apply()
        path = self.d / binding.BREAKDOWN_NAME
        good = path.read_bytes()
        doc = json.loads(good)
        doc["hero_tiers"]["forged"] = "H3"
        path.write_text(json.dumps(doc))
        with self.assertRaisesRegex(ValueError, "digest does not match"):
            atelier.verify(self.d, self.ctx["clock"])
        path.write_bytes(good)
        write(self.d / "production.json", {**read(self.d / "production.json"), "style_profile": "cel"})
        with self.assertRaisesRegex(ValueError, "stale"):
            atelier.verify(self.d, self.ctx["clock"])

    def test_the_project_causal_graph_is_enforced(self):
        beat = TestNarrativeGraph()._beat
        graph = {"schema": "studio-narrative-graph/v1",
                 "beats": [beat("b1", 0, 48, causal_links=[{"to_beat": "b2", "kind": "causes", "fact_id": "ghost"}]),
                           beat("b2", 48, 96)]}
        write(self.d / binding.GRAPH_NAME, graph)
        with self.assertRaisesRegex(ValueError, "establishes"):
            self.context()
        graph["beats"][0]["audience_knowledge"] = ["ghost"]
        write(self.d / binding.GRAPH_NAME, graph)
        first = self.context()["bindings"]["breakdown_sha256"]
        graph["beats"][1]["objective"] = "something else"
        write(self.d / binding.GRAPH_NAME, graph)
        self.assertNotEqual(self.context()["bindings"]["breakdown_sha256"], first)

    def test_the_clock_digest_is_the_production_clock(self):
        context = self.context()
        breakdown = binding.compiled(self.d, "script", native_clock(self.d, "script"))
        self.assertEqual(context["bindings"]["timebase_ref"], binding.references(breakdown)["timebase_ref"])


class ActionPorts(unittest.TestCase):
    """The schema shown to the director is the schema the compiler enforces, per bound subject."""

    def compile_with(self, record, action):
        orig, ctx, score = fixture()
        ctx["catalog"] = [r for r in ctx["catalog"] if r["kind"] != "character"] + [record]
        score["beats"][1]["native"]["do"] = [action]
        return atelier.compile_score(score, ctx, orig)

    def test_each_subject_is_validated_against_its_own_verbs(self):
        van = {"kind": "character", "id": "ben", "rig_class": "vehicle"}
        move = {"who": "mira", "do": "move", "frame": 8, "to": [1, 0]}
        with self.assertRaisesRegex(ValueError, "unsupported action 'move' for role 'mira'"):
            self.compile_with({"kind": "character", "id": "ben"}, move)
        try:
            self.compile_with(van, move)
        except ValueError as exc:                      # later continuity checks may still object to the edit
            self.assertNotIn("unsupported action", str(exc))
        dog = {"kind": "character", "id": "ben", "rig_class": "quadruped"}
        with self.assertRaisesRegex(ValueError, "unsupported action 'face'"):
            self.compile_with(dog, {"who": "mira", "do": "face", "frame": 8, "face": "happy"})

    def test_an_explicit_capability_record_wins(self):
        record = {"kind": "character", "id": "ben", "actions": {"look": ["turn", "nod"], "salute": []}}
        self.assertEqual(set(registry.action_ports(record)), {"look", "salute"})
        with self.assertRaisesRegex(ValueError, "unsupported action 'face'"):
            self.compile_with(record, {"who": "mira", "do": "face", "frame": 8, "face": "happy"})


if __name__ == "__main__":
    unittest.main()
