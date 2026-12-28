"""Comprehensive unit tests for Phase P03: rea-video pruning, full-res intake, 4-value masks, observations & perf_capture."""

from __future__ import annotations

import importlib
import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import cv2
import numpy as np
from PIL import Image, ImageDraw

from studio_core.io import (
    ExternalAccessError,
    IntegrityError,
    SchemaError,
    read_json_strict,
    write_json_atomic,
)
from studio_core.types import EpistemicTag

ROOT = Path(__file__).resolve().parents[2]


class TestIntakeAndPruning(unittest.TestCase):
    def test_rea_video_pruned_and_runtime_imports(self) -> None:
        rea_root = ROOT / "vendor" / "rea-video"
        for pruned in ("docs", "i18n", "skills", "scripts", "eval", ".claude-plugin", ".codex-plugin", ".github"):
            self.assertFalse((rea_root / pruned).exists(), f"Expected pruned dir absent: {pruned}")
        self.assertTrue((rea_root / "rea_video" / "shots.py").is_file())
        self.assertTrue((rea_root / "rea_video" / "media.py").is_file())
        if str(rea_root) not in sys.path:
            sys.path.insert(0, str(rea_root))
        self.assertIsNotNone(importlib.import_module("rea_video.media"))
        self.assertIsNotNone(importlib.import_module("rea_video.shots"))

    def test_vlm_fails_closed_without_egress(self) -> None:
        from reference_engine.intake import run_rea_decompose

        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "clip.mp4"
            src.write_bytes(b"placeholder")
            with patch.dict(os.environ, {}, clear=False):
                os.environ.pop("STUDIO_ALLOW_EGRESS", None)
                with self.assertRaises(ExternalAccessError):
                    run_rea_decompose(src, Path(td) / "out", Path(td) / "mem", vlm=True)

    def test_full_runs_strictly_offline_flags_and_pins_home(self) -> None:
        from reference_engine import intake

        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "clip.mp4"
            src.write_bytes(b"placeholder")
            mem = Path(td) / "intake" / "rea_memory"
            out = Path(td) / "intake" / "rea"
            captured = {}

            def _fake_run(cmd, **kw):
                captured["cmd"] = list(cmd)
                captured["env"] = dict(kw.get("env", {}))

            with patch.dict(os.environ, {"OPENAI_API_KEY": "should-be-redacted"}, clear=False):
                with patch.object(intake, "run_checked", side_effect=_fake_run):
                    res = intake.run_rea_decompose(src, out, mem, vlm=False)
            self.assertEqual(res["mode"], "offline_full")
            self.assertEqual(res["epistemic_tag"], "inferred")
            for flag in ("--no-vlm", "--no-stems", "--no-ocr"):
                self.assertIn(flag, captured["cmd"])
            self.assertEqual(captured["env"]["REA_VIDEO_HOME"], str(mem))
            self.assertNotIn("OPENAI_API_KEY", captured["env"])

    def test_exif_orientation_and_crop_transform_roundtrip(self) -> None:
        from reference_engine.intake import (
            analyze_still,
            build_crop_transform,
            map_points,
            validate_crop_transform,
        )

        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "rotated.jpg"
            im = Image.new("RGB", (80, 40), (20, 40, 200))
            exif = im.getexif()
            exif[274] = 6  # Rotate 90 CW -> canonical display 40x80
            im.save(p, exif=exif)
            man = analyze_still(p, Path(td) / "intake", crop_box=(4.0, 8.0, 36.0, 72.0), dst_size=(512, 1024))
            self.assertEqual(man["exif_applied"], 6)
            self.assertEqual(man["source_size"], [40, 80])
            ct = validate_crop_transform(man["crop_transform"])
            m = np.asarray(ct["src_to_dst"])
            m_inv = np.asarray(ct["dst_to_src"])
            self.assertLess(float(np.linalg.norm(m @ m_inv - np.eye(3), ord="fro")), 1e-6)
            pts = np.array([[0.0, 0.0], [39.0, 0.0], [0.0, 79.0], [39.0, 79.0], [20.0, 40.0]])
            rt = map_points(m_inv, map_points(m, pts))
            self.assertLess(float(np.max(np.abs(rt - pts))), 1e-5)

            # Corrupt inverse matrix must raise IntegrityError
            bad = dict(ct)
            bad["dst_to_src"] = [[1.0, 0.0, 5.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]]
            with self.assertRaises(IntegrityError):
                validate_crop_transform(bad)

    def test_vfr_fixture_intake_speed_and_full_res(self) -> None:
        from reference_engine.intake import (
            analyze,
            extract_vfr_pts,
            validate_crop_transform,
            verify_no_downscaled_geometry_frames,
        )

        fixture = ROOT / "fixtures" / "vfr_clip.mp4"
        self.assertTrue(fixture.is_file(), "Missing fixtures/vfr_clip.mp4")
        t0 = time.monotonic()
        vfr = extract_vfr_pts(fixture)
        self.assertTrue(vfr["is_vfr"])
        self.assertGreater(vfr["duration_spread_s"], 1e-6)
        # Strict monotonicity check
        pts_vals = [row[1] / row[2] for row in vfr["vfr_pts"]]
        self.assertTrue(all(b > a for a, b in zip(pts_vals, pts_vals[1:])))

        with tempfile.TemporaryDirectory() as td:
            proj = analyze(fixture, "vfr_unit_test", project_root=td)
            elapsed = time.monotonic() - t0
            self.assertLess(elapsed, 10.0)
            man = read_json_strict(proj / "intake" / "intake_manifest.json")
            self.assertTrue(man["is_vfr"])
            validate_crop_transform(man["crop_transform"])
            verify_no_downscaled_geometry_frames(proj / "intake" / "frames", man["source_size"])
            cs_man = read_json_strict(proj / "intake" / "contact_sheets" / "manifest.json")
            self.assertEqual(cs_man["purpose"], "visual_preview_only")
            self.assertFalse(cs_man["geometry_safe"])
            self.assertIsNotNone(man["audio"])
            self.assertEqual(len(man["audio"]["pcm_sha256"]), 64)

    def test_pair_in_intake(self) -> None:
        from reference_engine.intake import pair as intake_pair

        img = np.zeros((64, 64), dtype=np.uint8)
        self.assertEqual(intake_pair(img, img)["status"], "identical")


class TestMasksAndSemanticRepair(unittest.TestCase):
    def test_mask4_validation_rejects_127_and_iou_rules(self) -> None:
        from visual_asset_engine.reconstruct import (
            MASK_BACKGROUND,
            MASK_FOREGROUND,
            MASK_OCCLUDED,
            MASK_UNKNOWN,
            mask4_iou,
            save_mask4,
            validate_mask4,
        )

        # Reject invalid value 127
        bad = np.full((8, 8), 127, dtype=np.uint8)
        with self.assertRaises(SchemaError):
            validate_mask4(bad)

        # Known background (0) counts toward union; unknown (64) and occluded (128) are ignored.
        gt = np.full((4, 4), MASK_BACKGROUND, dtype=np.uint8)
        gt[0:2, 0:2] = MASK_FOREGROUND  # 4 fg pixels
        gt[2, 2] = MASK_UNKNOWN  # ignored
        gt[3, 3] = MASK_OCCLUDED  # ignored

        pred = np.full((4, 4), MASK_BACKGROUND, dtype=np.uint8)
        pred[0:2, 0:2] = MASK_FOREGROUND  # 4 TP
        pred[0, 2] = MASK_FOREGROUND  # 1 FP on known background -> MUST hurt IoU (union = 5, iou = 4/5 = 0.8)
        pred[2, 2] = MASK_FOREGROUND  # inside GT unknown (64) -> MUST be ignored
        pred[3, 3] = MASK_FOREGROUND  # inside GT occluded (128) -> MUST be ignored

        res = mask4_iou(pred, gt)
        self.assertEqual(res["intersection"], 4)
        self.assertEqual(res["union"], 5)
        self.assertEqual(res["false_positives_on_known_bg"], 1)
        self.assertEqual(res["ignored_unknown_or_occluded"], 2)
        self.assertAlmostEqual(res["iou"], 0.8)

        with tempfile.TemporaryDirectory() as td:
            out_png = Path(td) / "mask.png"
            saved = save_mask4(pred, out_png)
            self.assertEqual(saved["encoding"], "mask_0_64_128_255")
            loaded = validate_mask4(out_png)
            self.assertTrue(np.array_equal(loaded, pred))

    def test_sam2_subprocess_skips_when_unavailable(self) -> None:
        from visual_asset_engine.reconstruct import run_sam2_subprocess

        with tempfile.TemporaryDirectory() as td:
            receipt = run_sam2_subprocess(
                td, [0], [{"subject_id": "hero", "frame_idx": 0}], Path(td) / "out", worker_module="nonexistent_sam2_pkg_xyz"
            )
            self.assertEqual(receipt["schema"], "sam2-mask-receipt/v1")
            self.assertEqual(receipt["status"], "skipped")
            self.assertEqual(receipt["reason"], "sam2_unavailable")

    def test_semantic_repair_blocks_large_and_protected_regions(self) -> None:
        from visual_asset_engine import semantic

        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            # 1. Refuse > 0.2 maximum_fraction
            src = p / "src.png"
            arr = np.full((40, 40, 4), [120, 140, 160, 255], dtype=np.uint8)
            arr[10:14, 10:14, 3] = 0  # small hole touching protected text box
            arr[26:28, 26:28, 3] = 0  # unprotected tiny hole (4 px)
            Image.fromarray(arr).save(src)
            with self.assertRaises(ValueError):
                semantic.repair(src, p / "o0.png", p / "m0.png", maximum_fraction=0.25)

            # 2. Refuse protected text box while repairing unrelated small hole
            res = semantic.repair(
                src,
                p / "out.png",
                p / "mask.png",
                maximum_fraction=0.05,
                protected_regions=[{"label": "sign_text", "bbox_xyxy": [8, 8, 16, 16]}],
            )
            self.assertEqual(res["refused_protected_pixels"], 16)
            self.assertEqual(res["pixels_repaired"], 4)
            self.assertEqual(res["protected_regions"][0]["epistemic_tag"], "observed")
            self.assertEqual(res["protected_regions"][0]["readability"], "unreadable")
            out = np.asarray(Image.open(p / "out.png"))
            self.assertEqual(int(out[11, 11, 3]), 0)  # protected hole preserved
            self.assertEqual(int(out[26, 26, 3]), 255)  # unprotected tiny hole repaired


class TestObservationsAndPerfCapture(unittest.TestCase):
    def test_single_frame_fallback_and_vanishing_line_calibration(self) -> None:
        from reference_engine.observations import calibrate_single_frame

        blank = np.full((180, 320), 128, dtype=np.uint8)
        fb = calibrate_single_frame(blank, camera_id="CAM_DIAG_00")
        self.assertEqual(fb["id"], "CAM_DIAG_00")
        self.assertEqual(fb["kind"], "diagnostic")
        self.assertTrue(fb["locked"])
        self.assertEqual(fb["calibration_method"], "fallback_prior")
        self.assertEqual(fb["epistemic_tag"], "inferred")
        self.assertEqual(fb["intrinsics"]["sensor_width_mm"], 36.0)

        # Synthetic perspective lines converging on two orthogonal vanishing points
        im = Image.new("L", (640, 360), 20)
        draw = ImageDraw.Draw(im)
        vp1 = (-280.0, 180.0)
        vp2 = (920.0, 180.0)
        for y_tgt in (60, 110, 250, 300, 330):
            draw.line([vp1, (320, y_tgt)], fill=235, width=2)
            draw.line([vp2, (320, y_tgt)], fill=235, width=2)
        cal = calibrate_single_frame(np.asarray(im), camera_id="CAM_DIAG_01")
        self.assertTrue(cal["id"].startswith("CAM_DIAG_"))
        self.assertEqual(cal["epistemic_tag"], "inferred")
        self.assertIn(cal["calibration_method"], ("vanishing_lines", "fallback_prior"))

    def test_synthetic_rigid_multiview_reprojection_accuracy(self) -> None:
        from reference_engine.observations import (
            assert_diagnostic_cameras_isolated,
            intrinsics_matrix,
            solve_multiview_cameras,
        )

        w, h = 1280, 720
        intr = {
            "fx": 1000.0,
            "fy": 1000.0,
            "cx": 640.0,
            "cy": 360.0,
            "width": w,
            "height": h,
            "dist_coeffs": [0.0, 0.0, 0.0, 0.0, 0.0],
            "sensor_width_mm": 36.0,
            "pixel_aspect": 1.0,
        }
        k = intrinsics_matrix(intr)
        rng = np.random.default_rng(42)
        pts3 = np.column_stack([rng.uniform(-2.0, 2.0, 60), rng.uniform(-1.2, 1.2, 60), rng.uniform(4.5, 9.0, 60)])
        r1, _ = cv2.Rodrigues(np.array([0.04, -0.18, 0.02]))
        t1 = np.array([[0.8], [-0.05], [0.15]])
        p0 = k @ np.hstack([np.eye(3), np.zeros((3, 1))])
        p1 = k @ np.hstack([r1, t1])
        hom = np.hstack([pts3, np.ones((len(pts3), 1))])
        q0 = (hom @ p0.T)
        q0 = q0[:, :2] / q0[:, 2:3]
        q1 = (hom @ p1.T)
        q1 = q1[:, :2] / q1[:, 2:3]

        sol = solve_multiview_cameras(q0, q1, intr, frame_width=w)
        self.assertLess(sol["median_reproj_error_px"], 1.0)
        self.assertLess(sol["max_reproj_error_pct_width"], 2.0)
        assert_diagnostic_cameras_isolated(sol["cameras"], [{"id": "CAM_PROD_00"}])
        with self.assertRaises(IntegrityError):
            assert_diagnostic_cameras_isolated(sol["cameras"], [{"id": "CAM_DIAG_00"}])

    def test_pose_conditioned_body_local_triangulation(self) -> None:
        from reference_engine.observations import intrinsics_matrix, pose_conditioned_triangulation

        k = intrinsics_matrix({"fx": 800.0, "fy": 800.0, "cx": 320.0, "cy": 240.0})
        p_world = k @ np.hstack([np.eye(3), np.zeros((3, 1))])
        local_pt = np.array([0.25, -0.15, 0.4, 1.0])
        obs = []
        p_list = []
        poses = []
        for dx, dy, dz, yaw in ((0.0, 0.0, 5.0, 0.0), (0.9, 0.2, 5.3, 0.35), (-0.7, -0.1, 4.8, -0.25)):
            r, _ = cv2.Rodrigues(np.array([0.0, yaw, 0.0]))
            t = np.eye(4)
            t[:3, :3] = r
            t[:3, 3] = [dx, dy, dz]
            uv_h = p_world @ (t @ local_pt)
            obs.append(uv_h[:2] / uv_h[2])
            p_list.append(p_world)
            poses.append(t)
        rec, med_err = pose_conditioned_triangulation(obs, p_list, poses)
        self.assertLess(float(np.linalg.norm(rec - local_pt[:3])), 1e-5)
        self.assertLess(med_err, 1e-4)

    def test_observation_set_roundtrip_and_rejects_estimated(self) -> None:
        from reference_engine.intake import analyze_still
        from reference_engine.observations import build_observation_set, validate_observation_set

        with tempfile.TemporaryDirectory() as td:
            tp = Path(td)
            img = tp / "still.png"
            Image.new("RGB", (128, 72), (50, 90, 140)).save(img)
            analyze_still(img, tp / "intake")
            obs = build_observation_set(tp, write_file=True)
            reloaded = read_json_strict(tp / "intake" / "observation_set.json")
            self.assertEqual(obs, reloaded)
            validate_observation_set(reloaded)

            bad = dict(reloaded)
            bad["field_tags"] = dict(reloaded["field_tags"], cameras="estimated")
            with self.assertRaises(SchemaError):
                validate_observation_set(bad)

    def test_perf_capture_skip_and_non_humanoid_5_keypoint(self) -> None:
        from reference_engine.perf_capture import (
            capture_performance,
            fill_occluded_spans,
            parse_perf_capture,
        )

        # Skips cleanly when backend weights absent.
        with patch("reference_engine.perf_capture.has_perf_capture_backend", return_value=False):
            skipped = capture_performance("clip.mp4", "drone_01", ["hub", "arm_a", "arm_b", "arm_c", "arm_d"])
        self.assertEqual(skipped["schema"], "perf-capture/v1")
        self.assertEqual(skipped["status"], "skipped")
        self.assertEqual(skipped["reason"], "perf_capture_unavailable")

        # Non-humanoid 5-keypoint mock clip with occluded frame 1.
        kp_names = ["body", "front_l", "front_r", "rear_l", "rear_r"]
        edges = [["body", "front_l"], ["body", "front_r"], ["body", "rear_l"], ["body", "rear_r"]]

        def _mock_backend(source, subject_id, keypoint_names):
            return {
                "schema": "perf-capture/v1",
                "subject_id": subject_id,
                "keypoint_names": keypoint_names,
                "bone_graph": edges,
                "frames": [
                    {
                        "frame_idx": 0,
                        "pts_num": 0,
                        "pts_den": 24,
                        "keypoints": {
                            "body": [0.0, 0.0, 0.5, 0.99, EpistemicTag.OBSERVED.value],
                            "front_l": [0.2, 0.2, 0.0, 0.95, EpistemicTag.OBSERVED.value],
                        },
                    },
                    {
                        "frame_idx": 1,
                        "pts_num": 1,
                        "pts_den": 24,
                        "keypoints": {
                            "body": [0.1, 0.0, 0.5, 0.98, EpistemicTag.OBSERVED.value],
                        },
                    },
                    {
                        "frame_idx": 2,
                        "pts_num": 2,
                        "pts_den": 24,
                        "keypoints": {
                            "body": [0.2, 0.0, 0.5, 0.97, EpistemicTag.OBSERVED.value],
                            "front_l": [0.4, 0.2, 0.0, 0.94, EpistemicTag.OBSERVED.value],
                        },
                    },
                ],
            }

        doc = capture_performance("quad.mp4", "quad_01", kp_names, edges, backend_fn=_mock_backend)
        parsed = parse_perf_capture(doc)
        filled = fill_occluded_spans(parsed, max_gap_frames=4)
        occ_kp = filled["frames"][1]["keypoints"]["front_l"]
        self.assertAlmostEqual(occ_kp[0], 0.3)
        self.assertEqual(occ_kp[3], 0.0)
        self.assertEqual(occ_kp[4], "inferred")

    def test_solve_pnp_camera_recovers_locked_diag_pose(self) -> None:
        from reference_engine.observations import intrinsics_matrix, solve_pnp_camera

        intr = {
            "fx": 900.0,
            "fy": 900.0,
            "cx": 640.0,
            "cy": 360.0,
            "width": 1280,
            "height": 720,
            "dist_coeffs": [0.0, 0.0, 0.0, 0.0, 0.0],
            "sensor_width_mm": 36.0,
            "pixel_aspect": 1.0,
        }
        k = intrinsics_matrix(intr)
        rng = np.random.default_rng(7)
        pts3 = np.column_stack([rng.uniform(-1.5, 1.5, 24), rng.uniform(-1.0, 1.0, 24), rng.uniform(4.0, 8.0, 24)])
        r_gt, _ = cv2.Rodrigues(np.array([0.05, -0.12, 0.03]))
        t_gt = np.array([[0.3], [-0.1], [0.2]])
        hom = np.hstack([pts3, np.ones((len(pts3), 1))])
        proj = k @ np.hstack([r_gt, t_gt])
        p2 = hom @ proj.T
        p2 = p2[:, :2] / p2[:, 2:3]
        cam = solve_pnp_camera(pts3, p2, intr, camera_id="CAM_DIAG_PNP_00")
        self.assertEqual(cam["id"], "CAM_DIAG_PNP_00")
        self.assertEqual(cam["kind"], "diagnostic")
        self.assertTrue(cam["locked"])
        self.assertLess(cam["reproj_error_px"], 0.5)
        self.assertEqual(cam["epistemic_tag"], "inferred")

    def test_geojson_polygons_and_sam2_receipt_validation(self) -> None:
        from visual_asset_engine.reconstruct import (
            MASK_BACKGROUND,
            MASK_FOREGROUND,
            mask4_iou,
            rasterize_polygon_mask,
            save_mask4,
            validate_sam2_receipt,
        )

        # GeoJSON Polygon with an interior hole.
        gj = {
            "type": "Polygon",
            "coordinates": [
                [[2, 2], [18, 2], [18, 18], [2, 18]],
                [[8, 8], [12, 8], [12, 12], [8, 12]],
            ],
        }
        m = rasterize_polygon_mask((20, 20), [gj], value=MASK_FOREGROUND)
        self.assertEqual(int(m[5, 5]), MASK_FOREGROUND)
        self.assertEqual(int(m[10, 10]), MASK_BACKGROUND)
        scores = mask4_iou(m, m)
        self.assertAlmostEqual(scores["dice"], 1.0)
        self.assertAlmostEqual(scores["precision"], 1.0)
        self.assertAlmostEqual(scores["recall"], 1.0)

        with tempfile.TemporaryDirectory() as td:
            mp = Path(td) / "m.png"
            saved = save_mask4(m, mp)
            receipt = {
                "schema": "sam2-mask-receipt/v1",
                "status": "ok",
                "masks": [{"frame_idx": 0, "path": str(mp), "sha256": saved["sha256"]}],
            }
            self.assertEqual(validate_sam2_receipt(receipt)["status"], "ok")
            bad = dict(receipt, masks=[{"frame_idx": 0, "path": str(mp), "sha256": "0" * 64}])
            with self.assertRaises(IntegrityError):
                validate_sam2_receipt(bad)

    def test_observation_set_rejects_non_monotonic_vfr_and_missing_field_tags(self) -> None:
        from reference_engine.intake import analyze_still
        from reference_engine.observations import build_observation_set, validate_observation_set

        with tempfile.TemporaryDirectory() as td:
            tp = Path(td)
            img = tp / "still.png"
            Image.new("RGB", (96, 64), (30, 60, 90)).save(img)
            analyze_still(img, tp / "intake")
            obs = build_observation_set(tp, write_file=False)

            bad_vfr = dict(obs, vfr_pts=[[0, 10, 24, 1, 24], [1, 10, 24, 1, 24]])
            with self.assertRaises(IntegrityError):
                validate_observation_set(bad_vfr)

            bad_tags = dict(obs, field_tags={"source_sha256": "observed"})
            with self.assertRaises(SchemaError):
                validate_observation_set(bad_tags)

    def test_semantic_repair_protects_polygon_region(self) -> None:
        from visual_asset_engine import semantic

        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            src = p / "poly.png"
            arr = np.full((40, 40, 4), [100, 130, 160, 255], dtype=np.uint8)
            arr[10:14, 10:14, 3] = 0
            Image.fromarray(arr).save(src)
            res = semantic.repair(
                src,
                p / "out.png",
                p / "mask.png",
                maximum_fraction=0.05,
                protected_regions=[{"label": "logo_poly", "polygon": [[8, 8], [16, 8], [16, 16], [8, 16]]}],
            )
            self.assertEqual(res["refused_protected_pixels"], 16)
            self.assertEqual(res["pixels_repaired"], 0)
            self.assertEqual(res["epistemic_tag"], "observed")

    def test_extract_frames_lossless_forbids_downscale(self) -> None:
        from reference_engine.intake import extract_frames_lossless

        with self.assertRaises(SchemaError):
            extract_frames_lossless("unused.mp4", [(0, "out.png")], preserve_full_res=False)


class TestP03Hardening(unittest.TestCase):
    def test_subprocess_env_is_an_allowlist(self) -> None:
        from reference_engine.intake import _sanitized_env

        fake = {"PATH": "x", "DATABASE_URL": "s", "MY_KEY": "s", "OPENAI_API_KEY": "s"}
        with patch.dict(os.environ, fake, clear=True):
            self.assertEqual(sorted(_sanitized_env()), ["PATH", "PYTHONNOUSERSITE"])
            self.assertIn("MY_KEY", _sanitized_env(allow=("MY_KEY",)))
            self.assertNotIn("DATABASE_URL", _sanitized_env(allow=("MY_KEY",)))

    def test_offline_bootstrap_blocks_the_network(self) -> None:
        from reference_engine.intake import _OFFLINE_BOOTSTRAP

        code = _OFFLINE_BOOTSTRAP.split("sys.argv =")[0] + "socket.create_connection(('example.com', 80))"
        done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
        self.assertIn("network access is blocked", done.stderr)

    def test_alignment_is_called_on_mono_audio(self) -> None:
        from audio_tools import word_alignment
        from reference_engine.intake import extract_audio_pcm

        seen = {}

        def fake(wav, text, model_dir):
            seen.update(word_alignment.audio_contract(wav), text=text)
            return {"ready": True, "matched_words": 2}

        with tempfile.TemporaryDirectory() as td, patch.object(word_alignment, "align", fake):
            out = Path(td) / "a.wav"
            got = extract_audio_pcm(ROOT / "fixtures" / "vfr_clip.mp4", out, transcribe=True,
                                    transcript="hello there", model_dir=td)
        self.assertEqual(got["word_alignment"]["status"], "aligned")
        self.assertEqual((seen["sample_rate"], seen["text"]), (48000, "hello there"))
        self.assertEqual(seen["samples"], got["sample_count"])

    def test_vanishing_line_calibration_succeeds(self) -> None:
        from reference_engine.observations import calibrate_single_frame

        k = np.array([[900.0, 0, 640], [0, 900.0, 360], [0, 0, 1]])
        rot, _ = cv2.Rodrigues(np.array([0.35, 0.6, 0.0]))
        img = np.full((720, 1280), 255, np.uint8)
        ticks = np.linspace(-2, 2, 7)
        for axis in range(3):
            other = [i for i in range(3) if i != axis]
            for a in ticks:
                ends = np.zeros((2, 3))
                ends[:, axis], ends[:, other[0]], ends[:, other[1]] = (-2, 2), a, 2 if axis != 2 else -2
                cam = ends @ rot.T + [0, 0, 9]
                uv = cam @ k.T
                p, q = (uv[:, :2] / uv[:, 2:]).round().astype(int)
                cv2.line(img, p.tolist(), q.tolist(), 0, 2, cv2.LINE_AA)
        cam = calibrate_single_frame(img)
        self.assertNotEqual(cam["calibration_method"], "fallback_prior")
        np.testing.assert_allclose(cam["intrinsics"]["fx"], 900.0, rtol=0.1)

    def test_cameras_recovered_from_images_alone(self) -> None:
        from reference_engine.observations import solve_cameras_from_frames

        rng = np.random.default_rng(3)
        k = np.array([[700.0, 0, 320], [0, 700.0, 240], [0, 0, 1]])
        pts = rng.uniform([-3, -2, 5], [3, 2, 11], (260, 3))
        patches = rng.integers(0, 255, (260, 7, 7), np.uint8)
        intr = {"fx": 700.0, "fy": 700.0, "cx": 320.0, "cy": 240.0, "width": 640, "height": 480}
        with tempfile.TemporaryDirectory() as td:
            paths = []
            for n, shift in enumerate((0.0, -0.6)):
                img = np.full((480, 640), 128, np.uint8)
                uv = (pts + [shift, 0, 0]) @ k.T
                xy = (uv[:, :2] / uv[:, 2:]).round().astype(int)
                for (x, y), tile in zip(xy, patches):
                    if 15 < x < 625 and 15 < y < 465:
                        img[y - 10:y + 11, x - 10:x + 11] = np.kron(tile, np.ones((3, 3), np.uint8))
                paths.append(Path(td) / f"{n}.png")
                cv2.imwrite(str(paths[-1]), img)
            result, note = solve_cameras_from_frames(paths, intr)
        self.assertIsNotNone(result, note)
        centre = np.array(result["cameras"][1]["extrinsics_c2w"])[:3, 3]
        np.testing.assert_allclose(np.abs(centre / np.linalg.norm(centre)), [1, 0, 0], atol=0.1)

    def test_video_intake_to_validated_cameras_and_tamper_detection(self) -> None:
        from reference_engine.intake import analyze
        from reference_engine.observations import build_observation_set, export_diag_cameras, validate_observation_set

        with tempfile.TemporaryDirectory() as td:
            proj = analyze(ROOT / "fixtures" / "vfr_clip.mp4", "p03e2e", project_root=td)
            doc = build_observation_set(proj)
            self.assertGreaterEqual(len(export_diag_cameras(doc)), 1)
            validate_observation_set(doc, root=proj)
            (proj / doc["frames"][0]["path"]).write_bytes(b"tampered")
            with self.assertRaises(IntegrityError):
                validate_observation_set(doc, root=proj)

    def test_protection_carries_from_segmentation_to_repair(self) -> None:
        from visual_asset_engine import semantic
        from visual_asset_engine.reconstruct import segment_subject_mask4

        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            arr = np.full((40, 40, 4), (200, 200, 200, 255), np.uint8)
            arr[18:22, 18:22] = (0, 0, 0, 0)      # plain hole: repairable
            arr[8:12, 6:34, :3] = 20              # marking
            arr[12:15, 10:13] = (0, 0, 0, 0)      # hole touching the marking: protected
            Image.fromarray(arr).save(p / "s.png")
            seg = segment_subject_mask4(p / "s.png", p / "m.png")
            protected = np.array(Image.open(seg["protected_mask"]))
            res = semantic.repair(p / "s.png", p / "out.png", p / "fill.png")
            filled = np.array(Image.open(p / "fill.png")) > 0
        np.testing.assert_array_equal(filled & (protected > 0), False)
        self.assertGreater(res["refused_protected_pixels"], 0)
        np.testing.assert_array_equal(filled[18:22, 18:22], True)
        np.testing.assert_array_equal(filled[12:15, 10:13], False)

    def test_sam2_receipt_requires_hash_and_safe_path(self) -> None:
        from visual_asset_engine.reconstruct import save_mask4, validate_sam2_receipt

        with tempfile.TemporaryDirectory() as td:
            mp = Path(td) / "m.png"
            sha = save_mask4(np.zeros((8, 8), np.uint8), mp)["sha256"]
            receipt = {"schema": "sam2-mask-receipt/v1", "status": "ok",
                       "masks": [{"frame_idx": 0, "path": str(mp)}]}
            with self.assertRaises(SchemaError):
                validate_sam2_receipt(receipt)
            receipt["masks"][0]["sha256"] = sha
            with self.assertRaises(IntegrityError):
                validate_sam2_receipt(receipt, root=Path(td) / "elsewhere")


class TestP03Remaining(unittest.TestCase):
    K = np.array([[700.0, 0, 320], [0, 700.0, 240], [0, 0, 1]])

    def _views(self, folder: Path, shifts) -> None:
        rng = np.random.default_rng(3)
        pts = rng.uniform([-3, -2, 5], [3, 2, 11], (350, 3))
        tiles = rng.integers(0, 255, (350, 7, 7), np.uint8)
        for n, shift in enumerate(shifts):
            img = np.full((480, 640), 128, np.uint8)
            uv = (pts + [shift, 0, 0]) @ self.K.T
            xy = (uv[:, :2] / uv[:, 2:]).round().astype(int)
            for i in np.argsort(-pts[:, 2]):
                x, y = xy[i]
                if 15 < x < 625 and 15 < y < 465:
                    img[y - 10:y + 11, x - 10:x + 11] = np.kron(tiles[i], np.ones((3, 3), np.uint8))
            cv2.imwrite(str(folder / f"frame_{n:06d}.png"), img)

    def test_colmap_runs_on_real_images(self) -> None:
        from reference_engine.observations import run_colmap_optional

        if importlib.util.find_spec("pycolmap") is None:
            self.skipTest("pycolmap not installed")
        with tempfile.TemporaryDirectory() as td:
            images = Path(td) / "images"
            images.mkdir()
            self._views(images, (0.0, -0.3, -0.6, -0.9, -1.2))
            result = run_colmap_optional(images, Path(td) / "out")
        self.assertEqual(result["status"], "ok", result.get("reason"))
        centres = np.array([c["extrinsics_c2w"] for c in result["cameras"]])[:, :3, 3]
        self.assertGreaterEqual(len(centres), 3)
        spread = np.linalg.svd(centres - centres.mean(axis=0), compute_uv=False)
        np.testing.assert_array_less(spread[1:], 0.05 * spread[0])      # the true path is a straight line

    def test_moving_actor_landmark_and_metric_scale(self) -> None:
        from reference_engine.observations import triangulate_actor_landmarks

        intr = {"fx": 700.0, "fy": 700.0, "cx": 320.0, "cy": 240.0}
        poses = np.tile(np.eye(4), (3, 1, 1))
        poses[:, :3, 3] = [[0, 0, 6], [0.8, 0.1, 6.5], [-0.6, -0.2, 5.5]]
        local = np.array([0.2, -0.1, 0.3, 1.0])
        uv = (poses @ local)[:, :3] @ self.K.T
        uv = uv[:, :2] / uv[:, 2:]
        cameras = [{"frame_idx": i, "intrinsics": intr, "extrinsics_c2w": np.eye(4).tolist()} for i in range(3)]
        rows = [{"frame_idx": i, "uv": uv[i].tolist(), "local_to_world": poses[i].tolist()} for i in range(3)]
        track = triangulate_actor_landmarks(cameras, {"nose": rows})[0]
        np.testing.assert_allclose(track["point_local"], local[:3], atol=1e-5)

    def test_baseline_sets_metres(self) -> None:
        from reference_engine.intake import analyze_still
        from reference_engine.observations import build_observation_set

        cams = []
        for n, x in enumerate((0.0, 1.0)):
            pose = np.eye(4)
            pose[0, 3] = x
            cams.append({"id": f"CAM_DIAG_0{n}", "kind": "diagnostic", "locked": True, "epistemic_tag": "inferred",
                         "intrinsics": {"fx": 1.0, "fy": 1.0, "cx": 0.0, "cy": 0.0},
                         "extrinsics_c2w": pose.tolist()})
        with tempfile.TemporaryDirectory() as td:
            Image.new("RGB", (64, 48)).save(Path(td) / "s.png")
            analyze_still(Path(td) / "s.png", Path(td) / "intake")
            doc = build_observation_set(td, cameras=cams, baseline_m=2.5, write_file=False)
        np.testing.assert_allclose(np.array(doc["cameras"][1]["extrinsics_c2w"])[:3, 3], [2.5, 0, 0])

    def test_mediapipe_backend_maps_pixels(self) -> None:
        from unittest.mock import MagicMock
        from enum import IntEnum
        from reference_engine.perf_capture import capture_performance

        mp = MagicMock()
        vision = mp.tasks.python.vision
        vision.PoseLandmark = IntEnum("PoseLandmark", {"NOSE": 0})
        detector = vision.PoseLandmarker.create_from_options.return_value.__enter__.return_value
        detector.detect_for_video.return_value.pose_landmarks = [[MagicMock(x=0.5, y=0.25, visibility=0.9)]]
        modules = {"mediapipe": mp, "mediapipe.tasks": mp.tasks, "mediapipe.tasks.python": mp.tasks.python}
        mp.tasks.python.vision = vision
        clip = ROOT / "fixtures" / "vfr_clip.mp4"
        with tempfile.TemporaryDirectory() as td, patch.dict(sys.modules, modules), \
                patch("importlib.util.find_spec", return_value=object()):
            model = Path(td) / "pose.task"
            model.write_bytes(b"x")
            doc = capture_performance(str(clip), "actor", ["nose"], model_path=str(model))
        video = cv2.VideoCapture(str(clip))
        size = np.array([video.get(cv2.CAP_PROP_FRAME_WIDTH), video.get(cv2.CAP_PROP_FRAME_HEIGHT)])
        video.release()
        got = np.array([f["keypoints"]["nose"][:2] for f in doc["frames"]])
        np.testing.assert_allclose(got, np.tile(size * [0.5, 0.25], (len(got), 1)))


if __name__ == "__main__":
    unittest.main()
