"""P12.1 & P12.2 unit tests: metrics, Dual-Channel reference guidance, critique denylist, review gates, escalation & reinforcement."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

from production_engine.project_state import ProjectSnapshot, load_snapshot, save_snapshot
from production_engine.verify import metrics, refinement_loop, smart_verify
from studio_core.io import GateFailureError, SchemaError, read_json_strict


class TestMetrics(unittest.TestCase):
    def test_silhouette_iou_dice_and_empty_support(self) -> None:
        gt = np.zeros((32, 32), dtype=np.uint8)
        gt[8:24, 8:24] = 255
        gt[0:4, 0:4] = 64
        gt[4:8, 0:4] = 128

        # Exact match ignores 64/128 and scores 1.0
        perfect = np.zeros((32, 32), dtype=np.uint8)
        perfect[8:24, 8:24] = 255
        perfect[0:4, 0:4] = 255  # inside unknown region -> ignored
        res_ok = metrics.silhouette_iou_dice(perfect, gt)
        self.assertEqual(res_ok["status"], "ok")
        self.assertAlmostEqual(res_ok["iou"], 1.0)
        self.assertAlmostEqual(res_ok["dice"], 1.0)

        # All-white prediction fails because known background (0) stays valid
        white = np.full((32, 32), 255, dtype=np.uint8)
        res_white = metrics.silhouette_iou_dice(white, gt)
        self.assertLess(res_white["iou"], 0.35)

        # All unknown/occluded -> empty_support with None (never 0.0)
        unk = np.full((16, 16), 64, dtype=np.uint8)
        res_empty = metrics.silhouette_iou_dice(np.zeros((16, 16), np.uint8), unk)
        self.assertEqual(res_empty["status"], "empty_support")
        self.assertIsNone(res_empty["iou"])
        self.assertIsNone(res_empty["dice"])

        # Invalid value 127 rejected
        bad = np.full((8, 8), 127, dtype=np.uint8)
        with self.assertRaises(SchemaError):
            metrics.silhouette_iou_dice(bad, bad)

    def test_boundary_f_score_and_empty_support(self) -> None:
        gt = np.zeros((40, 40), dtype=np.uint8)
        gt[10:30, 10:30] = 255
        res = metrics.boundary_f_score(gt, gt, bbox_diag_px=28.3)
        self.assertEqual(res["status"], "ok")
        self.assertAlmostEqual(res["f1"], 1.0)

        empty = np.full((16, 16), 128, dtype=np.uint8)
        res_empty = metrics.boundary_f_score(np.zeros((16, 16), np.uint8), empty, bbox_diag_px=16.0)
        self.assertEqual(res_empty["status"], "empty_support")
        self.assertIsNone(res_empty["f1"])

        res_zero = metrics.boundary_f_score(np.zeros((40, 40), np.uint8), gt, bbox_diag_px=28.3)
        self.assertEqual(res_zero["f1"], 0.0)

    def test_landmark_nme_face_and_mirror_chirality(self) -> None:
        gt = np.array([[0.0, 0.0], [10.0, 0.0], [2.0, 6.0], [8.0, 2.0]])
        with self.assertRaises(SchemaError):
            metrics.landmark_nme(gt, gt, mode="face")
        ok = metrics.landmark_nme(gt, gt, mode="face", inter_ocular_px=10.0)
        self.assertEqual(ok["nme"], 0.0)
        self.assertFalse(ok["chirality_flipped"])
        self.assertAlmostEqual(ok["delta_theta_deg"], 0.0)

        mirrored = gt.copy()
        mirrored[:, 0] = 10.0 - mirrored[:, 0]
        mir = metrics.landmark_nme(mirrored, gt, mode="face", inter_ocular_px=10.0)
        self.assertTrue(mir["chirality_flipped"])
        self.assertGreater(abs(mir["delta_theta_deg"]), 90.0)

    def test_surface_chamfer_hausdorff_and_umeyama(self) -> None:
        # Unit tetrahedron vs scaled 2x tetrahedron (raw error high, Umeyama catches scale drift)
        v = np.array([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]])
        f = np.array([[0, 2, 1], [0, 1, 3], [1, 2, 3], [0, 3, 2]])
        same = metrics.surface_chamfer_hausdorff((v, f), (v, f), n_samples=512, seed=42)
        self.assertLess(same["chamfer_m"], 0.05)
        self.assertAlmostEqual(same["median_normal_deg"], 0.0, places=3)

        scaled = metrics.surface_chamfer_hausdorff((v, f), (v * 2.0, f), n_samples=1024, seed=7)
        self.assertGreater(scaled["chamfer_m"], 0.15)
        self.assertGreater(scaled["umeyama_aligned"]["scale_drift_ratio"], 0.5)

    def test_masked_ssim_crop_too_small_and_optional_lpips(self) -> None:
        rng = np.random.default_rng(1)
        img = rng.uniform(0.0, 1.0, (32, 32, 3))
        mask = np.zeros((32, 32), dtype=np.uint8)
        mask[5:7, 5:7] = 255  # 2x2 crop
        tiny = metrics.masked_ssim(img, img, mask)
        self.assertEqual(tiny["status"], "crop_too_small")
        self.assertIsNone(tiny["ssim"])
        self.assertEqual(tiny["lpips"]["status"], "optional_unavailable")

        full = metrics.masked_ssim(img, img)
        self.assertEqual(full["status"], "ok")
        self.assertAlmostEqual(full["ssim"], 1.0, places=5)

    def test_rig_contact_metrics_tolerances(self) -> None:
        ok = metrics.rig_contact_metrics(
            {"weight_sum_err": 5e-4, "foot_drift_m": 0.002, "hover_m": 0.001, "penetration_m": 0.001, "min_bend_ratio": 0.82, "eye_occluded": False},
            stride_m=0.8,
            limb_m=0.5,
            mode="test",
        )
        self.assertTrue(ok["passed"])
        bad_export = metrics.rig_contact_metrics(
            {"weight_sum_err": 5e-4, "foot_drift_m": 0.002},
            stride_m=0.8,
            limb_m=0.5,
            mode="export",
        )
        self.assertFalse(bad_export["passed"])

    def test_baked_albedo_lighting_detector(self) -> None:
        flat = np.full((32, 32, 3), 0.5, dtype=np.float32)
        self.assertFalse(metrics.detect_baked_albedo_lighting(flat)["baked_lighting_detected"])
        ramp = np.tile(np.linspace(0.05, 0.95, 32, dtype=np.float32)[None, :, None], (32, 1, 3))
        self.assertTrue(metrics.detect_baked_albedo_lighting(ramp)["baked_lighting_detected"])


class TestSmartVerify(unittest.TestCase):
    def test_stage_tier_matrix(self) -> None:
        self.assertIn("silhouette_iou_dice", smart_verify.plan_stage_checks(1, "standard"))
        self.assertIn("review_record_continuous", smart_verify.plan_stage_checks(4, "hero"))
        self.assertNotIn("chamfer_hausdorff_10k", smart_verify.plan_stage_checks(1, "draft"))

    def test_reference_guidance_absent_and_active_firewall(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            absent = smart_verify.guide_reference_usage(
                "realize",
                "cel",
                default_anim_ref_root=Path(td) / "no_refs",
            )
            self.assertEqual(absent["channel_a_status"], "absent")
            self.assertEqual(absent["channel_b_status"], "absent")
            self.assertEqual(absent["selected_refs"], [])

            ref_dir = Path(td) / "refs"
            ref_dir.mkdir()
            (ref_dir / "look_mood__turn__cel__on2s.mp4").write_bytes(b"fake")
            pack = {
                "schema": "studio-anchor-pack/v1",
                "source_modality": "game_machinima",
                "allow_face_likeness_from_parent": False,
                "allow_voice_conditioning_on_parent": False,
                "slots": [
                    {
                        "ref_id": "ANCHOR_01",
                        "department": "world_staging",
                        "media_or_proxy_path": "anchors/a1.mp4",
                        "subject_kind": "environment",
                        "upgrade_directives": ["Elevate flat game textures into layered cel painted depth."],
                    },
                    {
                        "ref_id": "ANCHOR_02",
                        "department": "vfx_atmosphere",
                        "media_or_proxy_path": "anchors/a2.mp4",
                        "subject_kind": "vfx",
                        "upgrade_directives": ["Upgrade raw particle billboards to volumetric shafts."],
                    },
                    {
                        "ref_id": "ANCHOR_03",
                        "department": "acting_motion",
                        "media_or_proxy_path": "anchors/a3.mp4",
                        "subject_kind": "creature",
                        "upgrade_directives": ["Sharpen anticipation and follow-through on quadruped arcs."],
                    },
                    {
                        "ref_id": "ANCHOR_04",
                        "department": "camera_edit",
                        "media_or_proxy_path": "anchors/a4.mp4",
                        "subject_kind": "edit",
                        "upgrade_directives": ["Keep cut rhythm crisp without raw jump jitter."],
                    },
                    {
                        "ref_id": "ANCHOR_05",
                        "department": "audio_cadence",
                        "media_or_proxy_path": "anchors/a5.mp4",
                        "subject_kind": "audio",
                        "upgrade_directives": ["Preserve pause tension with clean 48 kHz mastering."],
                    },
                ],
            }
            active = smart_verify.guide_reference_usage(
                "elevate",
                "cel",
                anim_ref_dir=ref_dir,
                perf_anchor_pack=pack,
            )
            self.assertEqual(active["channel_a_status"], "active")
            self.assertEqual(active["channel_b_status"], "active")
            self.assertEqual({r["department"] for r in active["selected_refs"] if r["channel"] == "B"},
                             {"world_staging", "vfx_atmosphere", "acting_motion", "camera_edit", "audio_cadence"})

            # Cross-channel medium contamination blocked
            with self.assertRaises(GateFailureError) as ctx:
                smart_verify.guide_reference_usage(
                    "elevate",
                    "cel",
                    perf_anchor_pack={**pack, "downgrade_to_source_look": True},
                )
            self.assertEqual(ctx.exception.code, "ERR_MEDIUM_CONTAMINATION")

            # Face likeness / voice cloning blocked
            with self.assertRaises(GateFailureError) as ctx2:
                smart_verify.guide_reference_usage(
                    "elevate",
                    "cel",
                    perf_anchor_pack={**pack, "allow_voice_conditioning_on_parent": True},
                )
            self.assertEqual(ctx2.exception.code, "ERR_FORBIDDEN_TRANSFER")

    def test_critique_packet_denylist_and_review_record_gates(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            proj = Path(td)
            img = proj / "frame.png"
            Image.new("RGB", (32, 32), (80, 120, 160)).save(img)

            built = smart_verify.build_critique_packet(
                proj,
                "pkt_01",
                stage="scene_preflight",
                tier="standard",
                objective_spec={"shot_id": "SH001", "aspect_ratio": "16:9"},
                media_files={"renders/SH001_key.png": img},
            )
            self.assertTrue(built["manifest"]["denylist_verified"])

            # Denylist catches injected self_score & "looks great"
            with self.assertRaises(GateFailureError) as ctx:
                smart_verify.build_critique_packet(
                    proj,
                    "pkt_bad",
                    stage="scene_preflight",
                    tier="standard",
                    objective_spec={"shot_id": "SH001", "self_score": 4},
                )
            self.assertEqual(ctx.exception.code, "ERR_CRITIQUE_LEAK")
            self.assertFalse((proj / "verify" / "packet_pkt_bad").exists())

            with self.assertRaises(GateFailureError):
                smart_verify.build_critique_packet(
                    proj,
                    "pkt_bad2",
                    stage="scene_preflight",
                    tier="standard",
                    objective_spec={"note": "looks great after retry"},
                )

            axes = {f"Q{i}": {"score": 4 if i in (2, 3, 7, 8) else 3, "citations": ["f0001"]} for i in range(1, 13)}
            rec = {
                "playable_sha256": "a" * 64,
                "builder_id": "agent_a",
                "reviewer_id": "agent_b",
                "timestamp_iso": "2026-12-29T00:00:00Z",
                "audio_listened": True,
                "video_watched_continuous": True,
                "axis_scores": axes,
                "reference_citations": [],
                "defects": [],
                "verdict": "pass",
            }
            self.assertTrue(smart_verify.validate_review_record(rec, tier="hero", h3_beats=True)["ok"])

            # Self-approval rejected
            with self.assertRaises(GateFailureError) as sa:
                smart_verify.validate_review_record({**rec, "reviewer_id": "agent_a"}, tier="hero")
            self.assertEqual(sa.exception.code, "ERR_SELF_APPROVAL")

            # Active ref ignored -> ERR_AVAILABLE_REF_IGNORED
            guidance = {
                "schema": "reference-guidance/v1",
                "channel_a_status": "active",
                "channel_b_status": "absent",
                "selected_refs": [{"channel": "A", "ref_id": "clip_01", "department": "look_mood"}],
            }
            with self.assertRaises(GateFailureError) as ig:
                smart_verify.validate_review_record(rec, tier="hero", reference_guidance=guidance)
            self.assertEqual(ig.exception.code, "ERR_AVAILABLE_REF_IGNORED")

            rec_cited = {
                **rec,
                "reference_citations": [{"channel": "A", "ref_id": "clip_01", "craft_delta_note": "matched cel shadow step"}],
            }
            self.assertTrue(smart_verify.validate_review_record(rec_cited, tier="hero", reference_guidance=guidance)["ok"])


class TestRefinementLoop(unittest.TestCase):
    def test_8_domain_classifier_and_trf_solver(self) -> None:
        self.assertEqual(refinement_loop.classify_root_cause({"foot_drift_m": 0.02})["root_cause"], "Pose / Blocking")
        self.assertEqual(refinement_loop.classify_root_cause({"min_bend_ratio": 0.55})["root_cause"], "Topology / Rig")
        self.assertEqual(refinement_loop.classify_root_cause({"baked_lighting_detected": True})["root_cause"], "OCIO / Material / Light")
        self.assertEqual(refinement_loop.classify_root_cause({"pcm_drift_samples": 2})["root_cause"], "Audio Mix / Expressive Sound")
        self.assertEqual(refinement_loop.classify_root_cause(["domain_box_wall"])["root_cause"], "VFX Timing / Cache / Comp")
        self.assertEqual(refinement_loop.classify_root_cause({"uv_overlap": 0.2})["root_cause"], "UV / Drawing / Deform")
        self.assertEqual(refinement_loop.classify_root_cause({"chamfer_m": 0.1})["root_cause"], "Silhouette")
        self.assertEqual(refinement_loop.classify_root_cause(["fov_mismatch"])["root_cause"], "Camera / FOV")

        sol = refinement_loop.solve_constrained_fit(
            lambda x: np.array([x[0] - 3.0, x[1] - 0.5]),
            x0=[0.0, 0.0],
            bounds=([-1.0, -1.0], [2.0, 1.0]),
            domain="Camera / FOV",
        )
        self.assertAlmostEqual(sol["x"][0], 2.0, places=5)
        self.assertAlmostEqual(sol["x"][1], 0.5, places=5)
        self.assertTrue(any(b["param_index"] == 0 and b["side"] == "upper" for b in sol["active_bounds"]))

        with self.assertRaises(SchemaError):
            refinement_loop.solve_constrained_fit(lambda x: x, [0.0], ([-1.0], [1.0]), domain="Topology / Rig")

    def test_2_strike_escalation_rollback_and_two_speed_reinforcement(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            proj = Path(td) / "proj"
            pred = ProjectSnapshot(project_id="demo_p12", active_fps="24/1", masters={"m": {"rev": 1}})
            save_snapshot(proj, pred)
            ctrl = refinement_loop.RefinementController(proj)

            a1 = ctrl.record_attempt(
                asset_or_shot_id="lead_01",
                scope_key="head_socket_L",
                method_id="m1",
                root_cause="Topology / Rig",
                metric_delta={"landmark_nme": 0.0},
                improved=False,
                reason="first miss",
            )
            self.assertEqual(a1["escalation_level"], "Local Tweak")
            a2 = ctrl.record_attempt(
                asset_or_shot_id="lead_01",
                scope_key="head_socket_L",
                method_id="m1",
                root_cause="Topology / Rig",
                metric_delta={"landmark_nme": 0.0},
                improved=False,
                reason="second miss",
            )
            self.assertEqual(a2["escalation_level"], "Region Rework")

            # Regression rolls back snapshot atomically
            mutated = ProjectSnapshot(project_id="demo_p12", active_fps="24/1", masters={"m": {"rev": 2}})
            save_snapshot(proj, mutated)
            rev = ctrl.record_attempt(
                asset_or_shot_id="lead_01",
                scope_key="head_socket_L",
                method_id="m2",
                root_cause="Topology / Rig",
                metric_delta={"silhouette_iou": -0.05},
                improved=False,
                regressed=True,
                reason="regressed silhouette",
                predecessor_snapshot=pred,
            )
            self.assertEqual(rev["status"], "reverted")
            self.assertEqual(load_snapshot(proj).masters, {"m": {"rev": 1}})
            rows = [json.loads(line) for line in ctrl.log_path.read_text(encoding="utf-8").splitlines() if line.strip()]
            self.assertEqual(len(rows), 3)
            self.assertIn("peak_resources", rows[-1])

            # Fast loop routes anchor gaps & blocks downgrade attempts
            guidance = {
                "schema": "reference-guidance/v1",
                "selected_refs": [
                    {
                        "channel": "B",
                        "ref_id": "ANCHOR_01",
                        "department": "world_staging",
                        "upgrade_directives": ["Elevate flat staging"],
                    }
                ],
            }
            fast = refinement_loop.reinforce_from_anchors(
                proj,
                "sh010",
                guidance=guidance,
                comparisons=[
                    {"channel": "B", "ref_id": "ANCHOR_01", "blind_verdict": "loss", "symptoms": ["silhouette"]}
                ],
            )
            self.assertEqual(fast["routed"][0]["diagnosis"]["root_cause"], "Silhouette")

            with self.assertRaises(GateFailureError):
                refinement_loop.reinforce_from_anchors(
                    proj,
                    "sh010",
                    guidance=guidance,
                    comparisons=[{"channel": "B", "ref_id": "ANCHOR_01", "downgrade_to_source_look": True}],
                )

            # Slow loop: requires >=2 qualifying wins (Q>=3, H3==4, identity_clean==True)
            cache_dir = Path(td) / "cache"
            base = {
                "shot_sha256": "b" * 64,
                "channel": "B",
                "replaced_slot": "ANCHOR_01",
                "blind_verdict": "win",
                "q_min": 3,
                "h3_score": 4,
                "identity_clean": True,
            }
            g1 = refinement_loop.graduate_house_anchor(base, cache_root=cache_dir)
            self.assertFalse(g1["graduated"])
            g_dirty = refinement_loop.graduate_house_anchor({**base, "identity_clean": False}, cache_root=cache_dir)
            self.assertFalse(g_dirty["graduated"])
            g2 = refinement_loop.graduate_house_anchor({**base, "shot_sha256": "c" * 64}, cache_root=cache_dir)
            self.assertTrue(g2["graduated"])
            self.assertTrue(Path(g2["promoted_path"]).is_file())
            self.assertEqual(read_json_strict(g2["promoted_path"])["qualifying_wins"], 2)


if __name__ == "__main__":
    unittest.main()
