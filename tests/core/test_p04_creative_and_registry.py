"""P04 unit & contract tests: atelier v2, narrative DAG, breakdown, StyleProfile, SubjectGraph, catalog, hooks."""

from __future__ import annotations

import copy
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from cinematic_engine import config as cine_config
from director_engine.creative import atelier, breakdown, narrative, review, screenplay, series_bible, subject_graph
from production_engine.runtime import progressive_previs
from studio_registry import catalog

ROOT = Path(__file__).resolve().parents[2]


def _identity_mat(tx: float = 0.0, ty: float = 0.0, tz: float = 0.0) -> list[list[float]]:
    return [
        [1.0, 0.0, 0.0, tx],
        [0.0, 1.0, 0.0, ty],
        [0.0, 0.0, 1.0, tz],
        [0.0, 0.0, 0.0, 1.0],
    ]


class TestAtelierV2(unittest.TestCase):
    def test_schema_and_forbidden_references(self) -> None:
        self.assertEqual(atelier.SCHEMA, "cinematic-atelier/v2")
        src = (ROOT / "director_engine" / "creative" / "atelier.py").read_text(encoding="utf-8")
        for forbidden in ("raincloud", "tool_selection", "evidence.build", "thumbnail((480"):
            self.assertNotIn(forbidden, src, f"Forbidden legacy reference left in atelier.py: {forbidden}")

    def test_directing_contract_has_registry_markers_and_model_contract_intact(self) -> None:
        dc = ROOT / "docs" / "directing_contract.md"
        self.assertTrue(dc.is_file())
        txt = dc.read_text(encoding="utf-8")
        self.assertIn("<!-- REGISTRY:BEGIN -->", txt)
        self.assertIn("<!-- REGISTRY:END -->", txt)
        mc = ROOT / "director_engine" / "creative" / "model_contract.md"
        self.assertEqual(len(mc.read_text(encoding="utf-8").splitlines()), 311)

    def test_overlapping_batching_40_shots(self) -> None:
        shots = [{"id": i, "evidence": [{"path": f"f{i}.png"}]} for i in range(40)]
        batches = atelier.partition_shot_batches(shots)
        self.assertGreater(len(batches), 1)
        covered = set()
        for start, end, chunk in batches:
            self.assertEqual(end - start, len(chunk))
            self.assertLessEqual(len(chunk), 16)
            covered.update(range(start, end))
        self.assertEqual(covered, set(range(40)))
        # Verify overlap between adjacent batches
        for (_, end_a, _), (start_b, _, _) in zip(batches, batches[1:]):
            self.assertEqual(end_a - start_b, 2)

    def test_model_score_40_shots_and_registry_injection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            (d / "production_evidence").mkdir()
            img_hashes = {}
            shots = []
            for i in range(40):
                p = d / f"shot_{i:02d}.png"
                Image.new("RGB", (64, 64), (i * 5, 40, 80)).save(p)
                rel = p.name
                img_hashes[rel] = hashlib.sha256(p.read_bytes()).hexdigest()
                shots.append({"id": i, "evidence": [{"path": rel}]})
            (d / "reference.json").write_text(json.dumps({"shots": shots}), encoding="utf-8")
            (d / "production_evidence" / "evidence.json").write_text(
                json.dumps({"image_hashes": img_hashes}), encoding="utf-8"
            )
            ctx = {"mode": "reference", "source_token": "tok"}
            seen_prompts = []

            def fake_req(endpoint, model, key_env, messages, allow_egress=False):
                seen_prompts.append(messages[0]["content"])
                payload = json.loads(messages[1]["content"][0]["text"])
                a, b = payload["batch"]["shot_slice"]
                return {
                    "beats": [{"idx": k} for k in range(a, b)],
                    "rolling_state": {"active_facts": [f"f_{b}"], "open_threads": [], "screen_positions": {}, "motifs": []},
                }

            with patch("studio_core.model_client.request_model", side_effect=fake_req):
                res = atelier.model_score(d, ctx, "https://example.invalid", "m", allow_external=True, images=True)
            self.assertEqual(len(res["beats"]), 40)
            self.assertEqual([b["idx"] for b in res["beats"]], list(range(40)))
            self.assertIn("<!-- REGISTRY:BEGIN -->", seen_prompts[0])
            self.assertIn("studio-registry/v1", seen_prompts[0])

    def test_v1_rejected_and_migrated_explicitly(self) -> None:
        from tests.editorial_audio.test_creative import fixture

        orig, ctx, score_v2 = fixture()
        score_v1 = copy.deepcopy(score_v2)
        score_v1["schema"] = "cinematic-atelier/v1"
        for k in ("breakdown_sha256", "style_profile_id", "timebase_ref", "vfx_briefs"):
            score_v1.pop(k, None)
        with self.assertRaisesRegex(ValueError, "migrate v1"):
            atelier.compile_score(score_v1, ctx, orig)

        real = {"sha256": "c" * 64, "style_profile_id": "style_cel"}
        clock_ref = {"fps_num": 24, "fps_den": 1, "total_frames": 96, "time_contract_sha256": "d" * 64}
        migrated = atelier.migrate_atelier_v1_to_v2(score_v1, real, clock_ref)
        with self.assertRaisesRegex(ValueError, "does not identify"):
            atelier.compile_score(migrated, ctx, orig)          # well-formed references are not proof
        ctx["bindings"] = {"breakdown_sha256": "c" * 64, "style_profile_id": "style_cel", "timebase_ref": clock_ref}
        plan, report = atelier.compile_score(migrated, ctx, orig)
        self.assertEqual(report["schema"], "cinematic-atelier/v2")
        self.assertEqual(report["style_profile_id"], "style_cel")
        self.assertEqual(len(plan["beats"]), 2)

    def test_silent_project_compiles_without_vo_wav(self) -> None:
        from tests.editorial_audio.test_creative import fixture

        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            orig, ctx, score = fixture()
            orig["audio_mode"] = "silent"
            for i, seg in enumerate(ctx["clock"]["segments"]):
                orig["beats"][i].update(seg)
            (d / "plan.json").write_text(json.dumps(orig), encoding="utf-8")
            (d / "production.json").write_text(json.dumps({"schema": 1, "mode": "script", "audio_mode": "silent"}), encoding="utf-8")
            silent_ctx = atelier.source_context(d, clock=ctx["clock"], catalog=ctx["catalog"])
            self.assertEqual(silent_ctx["source"]["audio_mode"], "silent")
            score["source_token"] = silent_ctx["source_token"]
            score.update(copy.deepcopy(silent_ctx["bindings"]))
            _, report = atelier.compile_score(score, silent_ctx, orig)
            self.assertEqual(report["schema"], "cinematic-atelier/v2")

    def test_vfx_brief_validation_and_pending_status(self) -> None:
        from tests.editorial_audio.test_creative import fixture

        orig, ctx, score = fixture()
        score["vfx_briefs"] = [
            {
                "brief_id": "rain_01",
                "shot_id": 0,
                "span_frames": [0, 24],
                "physical_intent": "falling droplets with wind drift",
                "target_bounds_m": {"min": [-2.0, -2.0, 0.0], "max": [2.0, 2.0, 4.0]},
                "style_profile_id": "style_realistic_3d",
                "priority": 6,
            }
        ]
        _, report = atelier.compile_score(score, ctx, orig)
        self.assertEqual(report["vfx_briefs"][0]["status"], "pending_vfx_engine")


class TestBreakdownAndStyleProfile(unittest.TestCase):
    def test_all_8_mediums_and_deep_merge_ops(self) -> None:
        expected = {
            "realistic_3d",
            "stylized_3d",
            "painterly_npr",
            "cel",
            "voxel",
            "brick",
            "stop_motion",
            "hybrid_2d_25d",
        }
        self.assertEqual(set(breakdown.SUPPORTED_MEDIUMS), expected)
        for m in expected:
            prof = breakdown.resolve_style(
                {"medium": m, "exempt_checks": ["check_a"]},
                sequence_style={"palette_rules": {"custom_seq": 1}},
                shot_style={"exempt_checks": {"+append": ["check_b"]}},
                asset_style={"exempt_checks": {"+remove": ["check_a"]}},
            )
            self.assertEqual(prof.medium, m)
            self.assertEqual(prof.palette_rules["custom_seq"], 1)
            self.assertEqual(prof.exempt_checks, ("check_b",))

        # Unknown + op raises ValueError
        with self.assertRaises(ValueError):
            breakdown.resolve_style("realistic_3d", shot_style={"exempt_checks": {"+merge": ["x"]}})

        # cinematic_engine.config wiring
        block = cine_config.resolved_style_block({"style_profile": {"medium": "brick"}})
        self.assertEqual(block["medium"], "brick")
        self.assertEqual(block["palette_rules"]["pitch_mm"], 8.0)

    def test_screen_weight_closeup_vs_distant_and_animatic_stats(self) -> None:
        shots = [
            {"shot_id": "sh1", "start_frame": 0, "end_frame": 24},
            {"shot_id": "sh2", "start_frame": 24, "end_frame": 120},
        ]
        hero = {"asset_id": "cup", "tier": "H0", "start_frame": 0, "end_frame": 12}
        distant = {"asset_id": "tower", "tier": "H2", "start_frame": 24, "end_frame": 120}
        proxy_bboxes = {
            "cup": {"sh1": {"frame_h": 1080, "projected_bbox_height_px": 486, "coc_norm": 0.0, "blur_norm": 0.0}},
            "tower": {"sh2": {"frame_h": 1080, "projected_bbox_height_px": 54, "coc_norm": 0.8, "blur_norm": 0.5}},
        }
        sw_hero = breakdown.estimate_screen_weight(hero, shots, proxy_bboxes)
        sw_dist = breakdown.estimate_screen_weight(distant, shots, proxy_bboxes)
        self.assertGreater(sw_hero, sw_dist)
        self.assertAlmostEqual(sw_hero, 0.45, places=4)

        intent = breakdown.ProductionIntent(
            intent_id="i1",
            mode="script",
            premise="test premise",
            target_runtime_s=5.0,
            timebase={"fps_num": 24, "fps_den": 1, "total_frames": 120},
            project_style={"medium": "realistic_3d"},
        )
        outline = {"shots": shots, "assets": [hero, distant]}
        bd_prior = breakdown.compile_breakdown(intent, outline=outline)
        self.assertEqual(bd_prior.sw_source, "prior")
        stats = progressive_previs.compute_animatic_stats(bd_prior, proxy_bboxes=proxy_bboxes)
        bd_proxy = breakdown.compile_breakdown(intent, outline=outline, animatic_stats=stats)
        self.assertEqual(bd_proxy.sw_source, "animatic_proxy")
        self.assertEqual(bd_proxy.hero_tiers["cup"], "H3")


class TestSubjectGraph(unittest.TestCase):
    def _base_graph(self) -> dict:
        return {
            "schema": subject_graph.SUBJECT_GRAPH_SCHEMA,
            "subject_id": "hero_01",
            "identity_bible_sha256": "0" * 64,
            "sym_plane": {"axis": "X", "offset_m": 0.0},
            "nodes": [
                {
                    "part_id": "torso",
                    "parent_id": None,
                    "geometry_role": "deforming_hero",
                    "symmetry_side": "C",
                    "protected_asymmetry": [],
                    "sockets": {"neck": {"matrix_4x4": _identity_mat(0.0, 0.0, 1.5), "radius_m": 0.1, "axis_role": "Z"}},
                    "retopo_anchor_hash": "a" * 64,
                },
                {
                    "part_id": "arm_l",
                    "parent_id": "torso",
                    "geometry_role": "deforming_hero",
                    "symmetry_side": "L",
                    "protected_asymmetry": [],
                    "sockets": {"wrist": {"matrix_4x4": _identity_mat(-0.5, 0.0, 1.1), "radius_m": 0.05, "axis_role": "Z"}},
                    "retopo_anchor_hash": "b" * 64,
                },
                {
                    "part_id": "arm_r",
                    "parent_id": "torso",
                    "geometry_role": "deforming_hero",
                    "symmetry_side": "R",
                    "protected_asymmetry": [],
                    "sockets": {"wrist": {"matrix_4x4": _identity_mat(0.5, 0.0, 1.1), "radius_m": 0.05, "axis_role": "Z"}},
                    "retopo_anchor_hash": "c" * 64,
                },
            ],
            "edges": [
                {"src": "arm_l", "dst": "torso", "relation": "part_of", "params": {}},
                {"src": "arm_r", "dst": "torso", "relation": "part_of", "params": {}},
                {"src": "arm_l", "dst": "arm_r", "relation": "symmetry_pair", "params": {}},
            ],
        }

    def test_valid_graph_passes(self) -> None:
        sg = subject_graph.validate_subject_graph(self._base_graph())
        self.assertEqual(len(sg.nodes), 3)
        self.assertEqual(len(subject_graph.ALL_RELATIONS), 11)

    def test_rejections(self) -> None:
        # Duplicate part_id
        g = self._base_graph()
        g["nodes"].append(copy.deepcopy(g["nodes"][0]))
        with self.assertRaises(ValueError):
            subject_graph.validate_subject_graph(g)

        # Dangling edge
        g = self._base_graph()
        g["edges"].append({"src": "arm_l", "dst": "missing_part", "relation": "adjacent", "params": {}})
        with self.assertRaises(ValueError):
            subject_graph.validate_subject_graph(g)

        # part_of -> contains cycle
        g = self._base_graph()
        g["edges"].append({"src": "torso", "dst": "arm_l", "relation": "contains", "params": {}})
        with self.assertRaisesRegex(ValueError, "cycle"):
            subject_graph.validate_subject_graph(g)

        # Non-orthonormal socket det=1.05
        g = self._base_graph()
        bad_mat = _identity_mat(0.0, 0.0, 1.5)
        bad_mat[0][0] = 1.05
        g["nodes"][0]["sockets"]["neck"]["matrix_4x4"] = bad_mat
        with self.assertRaises(ValueError):
            subject_graph.validate_subject_graph(g)

        # Asymmetric symmetry_pair not protected
        g = self._base_graph()
        g["nodes"][2]["sockets"]["wrist"]["matrix_4x4"] = _identity_mat(0.55, 0.0, 1.1)
        with self.assertRaisesRegex(ValueError, "asymmetry"):
            subject_graph.validate_subject_graph(g)

        # Exempted via protected_asymmetry passes
        g["nodes"][2]["protected_asymmetry"].append("wrist")
        subject_graph.validate_subject_graph(g)


class TestNarrativeGraph(unittest.TestCase):
    def _beat(self, bid: str, start: int, end: int, **extra) -> dict:
        base = {
            "beat_id": bid,
            "start_frame": start,
            "end_frame": end,
            "objective": "obj",
            "conflict": "conf",
            "subtext": "sub",
            "emotional_arc": {"valence": 0.2, "arousal": 0.5, "turn": "shift"},
            "causal_links": [],
            "audience_knowledge": [],
            "world_state": {},
            "motifs": [],
            "dialogue_meaning": "literal",
            "silence_meaning": "tension",
            "importance": "protected",
        }
        base.update(extra)
        return base

    def test_valid_and_cycle_rejection(self) -> None:
        g = {
            "schema": narrative.NARRATIVE_GRAPH_SCHEMA,
            "beats": [
                self._beat("b1", 0, 48, audience_knowledge=["key_found"], causal_links=[{"to_beat": "b2", "kind": "causes", "fact_id": "key_found"}]),
                self._beat("b2", 48, 96, causal_links=[{"to_beat": "b1", "kind": "pays_off", "fact_id": "key_found"}]),
            ],
        }
        narrative.validate_narrative_graph(g)
        self.assertFalse(narrative.can_trim_or_merge_beat(g["beats"][0]))

        # Cycle across causes/enables fails
        g["beats"][1]["causal_links"] = [{"to_beat": "b1", "kind": "enables", "fact_id": "key_found"}]
        with self.assertRaisesRegex(ValueError, "cycle"):
            narrative.validate_narrative_graph(g)


class TestRegistryCatalog(unittest.TestCase):
    def test_budget_determinism_23_cards_and_missing_extra(self) -> None:
        p1 = catalog.for_stage("direction", max_bytes=4096)
        p2 = catalog.for_stage("direction", max_bytes=4096)
        self.assertLessEqual(len(p1.encode("utf-8")), 4096)
        self.assertEqual(hashlib.sha256(p1.encode("utf-8")).hexdigest(), hashlib.sha256(p2.encode("utf-8")).hexdigest())
        self.assertEqual(len(catalog.craft_cards()), 23)

        missing_entry = catalog.CatalogEntry(
            id="tool:definitely_missing_pkg_xyz",
            kind="tool",
            stages=("direction",),
            optional_package="definitely_missing_pkg_xyz_999",
            priority=1,
            summary="Missing optional tool test",
        )
        p3 = catalog.for_stage("direction", max_bytes=16384, extra_entries=[missing_entry])
        doc = json.loads(p3)
        found = [e for e in doc["entries"] if e["id"] == "tool:definitely_missing_pkg_xyz"]
        self.assertEqual(len(found), 1)
        self.assertFalse(found[0]["a"])


class TestOptionalHooksAndReview(unittest.TestCase):
    def test_screenplay_and_series_bible(self) -> None:
        sp = screenplay.parse_screenplay(
            "INT. WORKSHOP - NIGHT\n\nMira holds the wrench.\n\nMIRA\nWe need to hurry.\n"
        )
        self.assertEqual(len(sp.scenes), 1)
        self.assertIn("wrench", sp.scenes[0].prop_cues)
        self.assertEqual(sp.provisional_intent.mode, "script")

        sb = series_bible.SeriesBible(
            series_id="s1",
            cast={"mira": series_bible.CastWardrobeManifest(actor_id="mira", identity_bible_sha256="a" * 64, outfit_variants={"v1": "apron"})},
            world_bible=series_bible.WorldBible(sites={"workshop": {"scale": "m"}}),
        )
        roundtrip = series_bible.SeriesBible.from_dict(sb.to_dict())
        self.assertEqual(roundtrip.to_dict(), sb.to_dict())

    def test_review_pixel_packet_and_verify_handoff(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            f0 = d / "f0.png"
            f1 = d / "f1.png"
            Image.new("RGB", (64, 64), (20, 60, 120)).save(f0)
            Image.new("RGB", (64, 64), (120, 60, 20)).save(f1)
            pkt = review.build_pixel_review_packet({"schema": "cinematic-atelier/v2"}, [f0, f1], d / "out", blind=True)
            self.assertTrue((d / "out" / "contact_sheet.png").is_file())
            self.assertTrue((d / "out" / "motion_strip.png").is_file())
            self.assertTrue(pkt["blind"])
            handoff = review.submit_for_verification({"schema": "cinematic-atelier/v2"}, [0, 1], {"shot": "sh1"})
            self.assertIn(handoff["status"], ("pending_smart_verify", "ok", "passed", "failed"))


class TestP04Hardening(unittest.TestCase):
    def test_subject_graph_parent_cycle_and_radius_symmetry(self) -> None:
        g = TestSubjectGraph()._base_graph()
        # parent_id cycle without part_of edge must fail
        g["edges"] = []
        g["nodes"][0]["parent_id"] = "arm_l"
        with self.assertRaisesRegex(ValueError, "parent_id"):
            subject_graph.validate_subject_graph(g)

        # Duplicate symmetry_pair rejected
        g = TestSubjectGraph()._base_graph()
        g["edges"].append({"src": "arm_r", "dst": "arm_l", "relation": "symmetry_pair", "params": {}})
        with self.assertRaisesRegex(ValueError, "Duplicate symmetry_pair"):
            subject_graph.validate_subject_graph(g)

        # Socket radius_m asymmetry rejected
        g = TestSubjectGraph()._base_graph()
        g["nodes"][2]["sockets"]["wrist"]["radius_m"] = 0.08
        with self.assertRaisesRegex(ValueError, "radius asymmetry"):
            subject_graph.validate_subject_graph(g)

        # Helper methods on valid graph
        sg = subject_graph.validate_subject_graph(TestSubjectGraph()._base_graph())
        self.assertEqual(len(sg.sha256()), 64)
        self.assertEqual(sg.symmetric_partner("arm_l"), "arm_r")
        self.assertEqual(sg.symmetric_partner("torso"), None)
        self.assertIsNotNone(sg.get_socket("torso", "neck"))

    def test_narrative_helpers(self) -> None:
        g = {
            "schema": narrative.NARRATIVE_GRAPH_SCHEMA,
            "beats": [
                TestNarrativeGraph()._beat("b1", 0, 24, audience_knowledge=["bomb_under_table"], world_state={"door": "shut"}, importance="protected"),
                TestNarrativeGraph()._beat("b2", 24, 48, importance="connective"),
            ],
        }
        self.assertEqual(len(narrative.narrative_graph_sha256(g)), 64)
        irony = narrative.dramatic_irony_facts(g["beats"][0])
        self.assertEqual(irony["audience_only"], ["bomb_under_table"])
        self.assertEqual(irony["world_only"], ["door"])
        self.assertEqual([b["beat_id"] for b in narrative.connective_beats(g)], ["b2"])

    def test_screenplay_hardening(self) -> None:
        src = "FADE IN:\n\nINT./EXT. WORKSHOP - NIGHT #12A#\n\n[[draft note]]\nMira grabs the wrench.\n\nMIRA\nGo!\n\nCUT TO:\n"
        sp = screenplay.parse_screenplay(src)
        self.assertEqual(len(sp.scenes), 1)
        self.assertEqual(sp.scenes[0].scene_id, "sc_12A")
        self.assertEqual(sp.scenes[0].cast, ("MIRA",))
        self.assertNotIn("CUT TO", sp.scenes[0].cast)
        self.assertNotIn("FADE IN", sp.scenes[0].cast)
        self.assertNotIn("[[draft note]]", " ".join(sp.scenes[0].action_blocks))
        with self.assertRaises(ValueError):
            screenplay.parse_screenplay(src, format="xml")
        with self.assertRaises(ValueError):
            screenplay.parse_screenplay(src, words_per_min=0)

    def test_series_bible_resolution_and_mismatch(self) -> None:
        sb = series_bible.SeriesBible(
            series_id="s1",
            cast={"mira": series_bible.CastWardrobeManifest(actor_id="mira", identity_bible_sha256="a" * 64, outfit_variants={"work": "apron"})},
            world_bible=series_bible.WorldBible(sites={"shop": {"scale": "m"}}, lighting_presets={"night": {"kelvin": 3200}}),
        )
        self.assertEqual(len(sb.sha256()), 64)
        self.assertEqual(sb.resolve_actor("mira", outfit="work")["outfit"], "apron")
        self.assertEqual(sb.resolve_site("shop", lighting_preset="night")["lighting_preset"]["kelvin"], 3200)
        with self.assertRaises(ValueError):
            sb.resolve_actor("mira", outfit="missing")
        bad = sb.to_dict()
        bad["cast"]["wrong_key"] = bad["cast"].pop("mira")
        with self.assertRaisesRegex(ValueError, "cast key"):
            series_bible.SeriesBible.from_dict(bad)

    def test_review_luma_warnings_and_packet_sha(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            blk = d / "blk.png"
            wht = d / "wht.png"
            Image.new("RGB", (32, 32), (0, 0, 0)).save(blk)
            Image.new("RGB", (32, 32), (255, 255, 255)).save(wht)
            pkt = review.build_pixel_review_packet({"schema": "cinematic-atelier/v2"}, [blk, wht], d / "out", blind=True)
            self.assertEqual(len(pkt["packet_sha256"]), 64)
            self.assertEqual(len(pkt["warnings"]), 2)
            self.assertEqual(pkt["frames"][0]["luma_mean"], 0.0)
            self.assertEqual(pkt["frames"][1]["luma_mean"], 255.0)

    def test_catalog_get_entry_and_search(self) -> None:
        e = catalog.get_entry("medium:cel")
        self.assertIsNotNone(e)
        self.assertEqual(e.kind, "medium")
        self.assertIsNone(catalog.get_entry("medium:does_not_exist"))
        hits = catalog.search("voxel", kind="medium")
        self.assertTrue(hits and hits[0]["id"] == "medium:voxel")


if __name__ == "__main__":
    unittest.main()
