"""P04 integrity: digests are recomputed, records cannot drift, graphs are validated before use."""
import copy
import unittest

from director_engine.creative import breakdown as B
from director_engine.creative import narrative, series_bible, subject_graph
from production_engine.time_contracts import clock_sha256
from studio_core.io import SchemaError
from studio_core.sealed import verify_seal

from tests.core.test_p04_creative_and_registry import TestNarrativeGraph, TestSubjectGraph

CLOCK = {"fps": 24, "total_frames": 96,
         "segments": [{"shot_id": 0, "start_frame": 0, "end_frame": 48},
                      {"shot_id": 1, "start_frame": 48, "end_frame": 96}]}


def intent(**change):
    base = {"intent_id": "i", "mode": "script", "premise": "p", "target_runtime_s": 4.0, "timebase": {"fps": "24/1"},
            "project_style": {"medium": "realistic_3d"}}
    return {**base, **change}


def outline():
    return {"shots": [{"shot_id": 0, "start_frame": 0, "end_frame": 48},
                      {"shot_id": 1, "start_frame": 48, "end_frame": 96}],
            "assets": [{"asset_id": "cup", "tier": "H0"}]}


def build(**kwargs):
    return B.compile_breakdown(intent(), outline=outline(), clock=CLOCK, **kwargs)


class SealedBreakdown(unittest.TestCase):
    def test_round_trip_keeps_the_digest_and_edits_are_rejected(self):
        first = build()
        self.assertEqual(B.ProductionBreakdown.from_dict(first.to_dict()).sha256, first.sha256)
        verify_seal(first.to_dict(), "breakdown")
        for tamper in (lambda d: d["hero_tiers"].update(cup="H3"), lambda d: d.update(style_profile_id="other"),
                       lambda d: d["shots"][0].update(end_frame=47), lambda d: d.update(sha256="0" * 64)):
            doc = first.to_dict()
            tamper(doc)
            with self.assertRaisesRegex(ValueError, "digest does not match"):
                B.ProductionBreakdown.from_dict(doc)

    def test_nested_records_cannot_be_mutated_after_sealing(self):
        record = build()
        for edit in (lambda: record.hero_tiers.__setitem__("cup", "H3"), lambda: record.shots[0].update(end_frame=1),
                     lambda: record.style_profile["linework"].__setitem__("enabled", True)):
            with self.assertRaises(TypeError):
                edit()
        with self.assertRaises(AttributeError):
            record.shots.append({})
        copied = copy.deepcopy(record.hero_tiers)
        copied["cup"] = "H3"                                        # a copy is the caller's own
        self.assertNotEqual(record.hero_tiers["cup"], "H3")

    def test_the_clock_is_authoritative(self):
        self.assertEqual(build().timebase_ref["time_contract_sha256"], clock_sha256(CLOCK))
        for timebase in ({"fps": "30/1"}, {"total_frames": 95}, {"time_contract_sha256": "a" * 64},
                         {"time_contract_sha256": "not-a-digest"}):
            with self.assertRaises(SchemaError):
                B.compile_breakdown(intent(timebase=timebase), outline=outline(), clock=CLOCK)
        moved = copy.deepcopy(CLOCK)
        moved["segments"][0]["end_frame"], moved["segments"][1]["start_frame"] = 40, 40
        self.assertNotEqual(clock_sha256(moved), clock_sha256(CLOCK), "a moved cut is a different clock")

    def test_styles_inherit_by_sequence_shot_and_asset(self):
        rows = outline()
        rows["sequences"] = [{"sequence_id": "s", "shots": [1], "style": {"palette_rules": {"seq": 1}}}]
        rows["shots"][1]["style"] = {"camera_rules": {"physical_dof": False}}
        rows["assets"][0]["style"] = {"medium": "cel"}
        record = B.compile_breakdown(intent(), outline=rows, clock=CLOCK)
        self.assertEqual(list(record.shot_styles), ["1"])
        self.assertEqual(record.shot_styles["1"]["palette_rules"]["seq"], 1)
        self.assertFalse(record.shot_styles["1"]["camera_rules"]["physical_dof"])
        self.assertEqual(record.asset_styles["cup"]["medium"], "cel")


class GraphsAreValidatedBeforeUse(unittest.TestCase):
    def graph(self, **second):
        beat = TestNarrativeGraph()._beat
        return {"schema": narrative.NARRATIVE_GRAPH_SCHEMA,
                "beats": [beat("b1", 0, 48, audience_knowledge=["key"],
                               causal_links=[{"to_beat": "b2", "kind": "causes", "fact_id": "key"}]),
                          beat("b2", 48, 96, **second)]}

    def test_a_valid_graph_is_sealed_into_the_breakdown(self):
        record = B.compile_breakdown(intent(), self.graph(), clock=CLOCK)
        self.assertEqual(record.narrative_graph_sha256, narrative.narrative_graph_sha256(self.graph()))
        self.assertEqual([s["shot_id"] for s in record.shots], ["b1", "b2"])

    def test_malformed_graphs_never_compile(self):
        cycle = self.graph(audience_knowledge=["key"], causal_links=[{"to_beat": "b1", "kind": "enables",
                                                                      "fact_id": "key"}])
        unknown = self.graph()
        unknown["beats"][0]["causal_links"][0]["fact_id"] = "never_established"
        late = self.graph(world_state={"later": 1})
        late["beats"][0]["causal_links"][0]["fact_id"] = "later"
        for bad, message in ((cycle, "cycle"), (unknown, "establishes"), (late, "only later"),
                             ({"beats": [], "shots": []}, "schema")):
            with self.assertRaisesRegex(ValueError, message):
                B.compile_breakdown(intent(), bad, clock=CLOCK)

    def test_identity_hashes_must_be_real_or_explicitly_unbound(self):
        for field, value in (("identity_bible_sha256", "abc"), ("retopo_anchor_hash", "Z" * 64)):
            graph = TestSubjectGraph()._base_graph()
            target = graph if field == "identity_bible_sha256" else graph["nodes"][0]
            target[field] = value
            with self.assertRaisesRegex(ValueError, field):
                subject_graph.validate_subject_graph(graph)
            target[field] = ""
            subject_graph.validate_subject_graph(graph)
        with self.assertRaises(ValueError):
            series_bible.CastWardrobeManifest(actor_id="a", identity_bible_sha256="short")

    def test_the_series_bible_is_immutable_all_the_way_down(self):
        bible = series_bible.SeriesBible(
            series_id="s", cast={"a": series_bible.CastWardrobeManifest("a", "a" * 64, {"v": "coat"})},
            world_bible=series_bible.WorldBible(sites={"shop": {"scale": "m"}}))
        before = bible.sha256()
        for edit in (lambda: bible.cast.pop("a"), lambda: bible.cast["a"].outfit_variants.update(v="x"),
                     lambda: bible.world_bible.sites["shop"].update(scale="ft")):
            with self.assertRaises(TypeError):
                edit()
        bible.resolve_site("shop")["site"] = None
        self.assertEqual(bible.sha256(), before)


if __name__ == "__main__":
    unittest.main()
