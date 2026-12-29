"""Regression tests for P03 re-audit hardening items.

Covers:
- Complete ObservationSet integrity validation (audio SHA, word_alignment report SHA,
  perf_capture_ref file/schema/hash, mask4 pixel values, nested track validation,
  vfr_pts frame_idx monotonicity & frame membership, source_sha256 against file).
- SAM 2 receipt prompt_sha256 & source_image_sha256 binding and strict (subject_id, frame_idx) matching.
- Protected-mask sidecar (.protected.json) binding in semantic.repair().
- Strict OS-level network namespace isolation enforced by default in offline REA mode.
- Controlled optical-flow keyframe selection on synthetic action + occlusion footage.
"""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np
from PIL import Image

from reference_engine import intake
from reference_engine.common import digest, sha256_file
from reference_engine.observations import build_observation_set, validate_observation_set
from studio_core.io import ExternalAccessError, IntegrityError, SchemaError
from visual_asset_engine import reconstruct, semantic

ROOT = Path(__file__).resolve().parents[2]


def _make_project(td: str) -> tuple[Path, dict]:
    proj = intake.analyze(ROOT / "fixtures" / "vfr_clip.mp4", "p03rev", project_root=td)
    doc = build_observation_set(proj)
    return proj, doc


class TestObservationSetDeepValidation(unittest.TestCase):
    def test_audio_and_word_alignment_hash_tampering_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            proj, doc = _make_project(td)
            wav_rel = "intake/audio.wav"
            wav_path = proj / wav_rel
            wav_path.write_bytes(b"RIFF0000WAVEfake")
            rep_rel = "word_alignment.json"
            rep_path = proj / "intake" / rep_rel
            rep_path.write_text(json.dumps({"words": []}), encoding="utf-8")

            doc["audio"] = {
                "path": wav_rel,
                "pcm_sha256": sha256_file(wav_path),
                "word_alignment": {
                    "report": rep_rel,
                    "report_sha256": sha256_file(rep_path),
                },
            }
            validate_observation_set(doc, root=proj)

            # Tamper audio file
            wav_path.write_bytes(b"RIFF0000WAVEevil")
            with self.assertRaisesRegex(IntegrityError, "audio SHA-256 mismatch"):
                validate_observation_set(doc, root=proj)

            # Restore audio, tamper word_alignment report
            wav_path.write_bytes(b"RIFF0000WAVEfake")
            rep_path.write_text(json.dumps({"words": [{"w": "hi"}]}), encoding="utf-8")
            with self.assertRaisesRegex(IntegrityError, "word_alignment report SHA-256 mismatch"):
                validate_observation_set(doc, root=proj)

    def test_perf_capture_ref_validation(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            proj, doc = _make_project(td)
            valid_pc = {
                "schema": "perf-capture/v1",
                "subject_id": "actor",
                "keypoint_names": ["nose"],
                "bone_graph": [],
                "frames": [
                    {
                        "frame_idx": 0,
                        "pts_num": 0,
                        "pts_den": 24,
                        "keypoints": {"nose": [10.0, 20.0, None, 0.9, "observed"]},
                    }
                ],
                "epistemic_tag": "observed",
            }
            pc_path = proj / "perf_capture.json"
            pc_path.write_text(json.dumps(valid_pc), encoding="utf-8")
            pc_sha = sha256_file(pc_path)

            # Both string ref and {path, sha256} ref pass when valid
            doc["perf_capture_ref"] = "perf_capture.json"
            validate_observation_set(doc, root=proj)
            doc["perf_capture_ref"] = {"path": "perf_capture.json", "sha256": pc_sha}
            validate_observation_set(doc, root=proj)

            # Tampered hash rejected
            doc["perf_capture_ref"] = {"path": "perf_capture.json", "sha256": "0" * 64}
            with self.assertRaises(IntegrityError):
                validate_observation_set(doc, root=proj)

            # Invalid schema rejected
            pc_path.write_text(json.dumps({"schema": "bad/v0"}), encoding="utf-8")
            doc["perf_capture_ref"] = {"path": "perf_capture.json", "sha256": sha256_file(pc_path)}
            with self.assertRaises(SchemaError):
                validate_observation_set(doc, root=proj)

    def test_mask4_pixels_validated_even_when_hash_matches(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            proj, doc = _make_project(td)
            bad_mask = proj / "bad_mask.png"
            Image.fromarray(np.full((8, 8), 100, np.uint8)).save(bad_mask)
            doc["masks"] = [
                {
                    "frame_idx": doc["frames"][0]["frame_idx"],
                    "subject_id": "hero",
                    "path": "bad_mask.png",
                    "sha256": sha256_file(bad_mask),
                    "encoding": "mask_0_64_128_255",
                }
            ]
            with self.assertRaises(ValueError):
                validate_observation_set(doc, root=proj)

    def test_nested_tracks_and_duplicate_ids_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            proj, doc = _make_project(td)
            f0 = doc["frames"][0]["frame_idx"]
            good = {"id": "t1", "frames": [{"frame_idx": f0, "uv": [1.0, 2.0], "confidence": 0.8}]}
            doc["tracks"] = [good]
            validate_observation_set(doc, root=proj)

            # Bad uv shape
            doc["tracks"] = [{"id": "t1", "frames": [{"frame_idx": f0, "uv": [1.0]}]}]
            with self.assertRaises(SchemaError):
                validate_observation_set(doc, root=proj)

            # Confidence > 1
            doc["tracks"] = [{"id": "t1", "frames": [{"frame_idx": f0, "confidence": 1.5}]}]
            with self.assertRaises(SchemaError):
                validate_observation_set(doc, root=proj)

            # Duplicate frame_idx in track
            doc["tracks"] = [{"id": "t1", "frames": [f0, f0]}]
            with self.assertRaises(IntegrityError):
                validate_observation_set(doc, root=proj)

            # Duplicate track id
            doc["tracks"] = [good, dict(good)]
            with self.assertRaises(IntegrityError):
                validate_observation_set(doc, root=proj)

    def test_vfr_pts_frame_idx_and_source_sha256_verified(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            proj, doc = _make_project(td)
            f0 = doc["frames"][0]["frame_idx"]

            # Non-increasing frame_idx in vfr_pts rejected
            bad_vfr = [list(r) for r in doc["vfr_pts"]]
            if len(bad_vfr) >= 2:
                bad_vfr[1][0] = bad_vfr[0][0]
            else:
                bad_vfr.append([bad_vfr[0][0], bad_vfr[0][1] + 1, bad_vfr[0][2], 1, 30])
            doc_bad = {**doc, "vfr_pts": bad_vfr}
            with self.assertRaisesRegex(IntegrityError, "frame_idx non-increasing"):
                validate_observation_set(doc_bad, root=proj)

            # Missing frame index in vfr_pts rejected
            doc_missing = {
                **doc,
                "vfr_pts": [r for r in doc["vfr_pts"] if r[0] != f0],
            }
            if doc_missing["vfr_pts"]:
                with self.assertRaisesRegex(IntegrityError, "missing from vfr_pts"):
                    validate_observation_set(doc_missing, root=proj)

            # Source media SHA-256 mismatch against file inside project root
            local_src = proj / "src_copy.mp4"
            local_src.write_bytes(b"different-source-bytes")
            manifest_path = proj / "intake" / "intake_manifest.json"
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            manifest["source"] = "src_copy.mp4"
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            with self.assertRaisesRegex(IntegrityError, "source_sha256 mismatch"):
                validate_observation_set(doc, root=proj)


class TestSegmentationEvidenceBinding(unittest.TestCase):
    def test_sam2_receipt_binds_prompt_and_source_frame_hashes(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            mp = d / "m0.png"
            mask_sha = reconstruct.save_mask4(np.zeros((8, 8), np.uint8), mp)["sha256"]
            prompt_sha = "a" * 64
            frame_sha = "b" * 64

            # Valid bound receipt passes
            receipt = {
                "schema": "sam2-mask-receipt/v1",
                "status": "ok",
                "prompt_sha256": prompt_sha,
                "masks": [
                    {
                        "frame_idx": 0,
                        "subject_id": "hero",
                        "path": str(mp),
                        "sha256": mask_sha,
                        "source_image_sha256": frame_sha,
                        "prompt_sha256": prompt_sha,
                    }
                ],
            }
            reconstruct.validate_sam2_receipt(
                receipt,
                root=d,
                expected_prompt_sha256=prompt_sha,
                expected_frame_sha256={"0": frame_sha},
            )

            # Missing/mismatched top-level prompt_sha256 rejected
            with self.assertRaisesRegex(IntegrityError, "prompt_sha256"):
                reconstruct.validate_sam2_receipt(
                    {**receipt, "prompt_sha256": "c" * 64},
                    root=d,
                    expected_prompt_sha256=prompt_sha,
                    expected_frame_sha256={"0": frame_sha},
                )

            # Mismatched source_image_sha256 rejected
            bad_entry = {**receipt["masks"][0], "source_image_sha256": "d" * 64}
            with self.assertRaisesRegex(IntegrityError, "source frame hash mismatch"):
                reconstruct.validate_sam2_receipt(
                    {**receipt, "masks": [bad_entry]},
                    root=d,
                    expected_prompt_sha256=prompt_sha,
                    expected_frame_sha256={"0": frame_sha},
                )

    def test_segment_subject_mask4_rejects_wrong_subject_from_sam2(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            src = d / "frame_000000.png"
            Image.new("RGB", (16, 16), (120, 120, 120)).save(src)
            mp = d / "wrong.png"
            mask_sha = reconstruct.save_mask4(np.full((16, 16), 255, np.uint8), mp)["sha256"]
            fake_receipt = {
                "schema": "sam2-mask-receipt/v1",
                "status": "ok",
                "masks": [{"frame_idx": 0, "subject_id": "other_actor", "path": str(mp), "sha256": mask_sha}],
            }
            with patch.object(reconstruct, "run_sam2_subprocess", return_value=fake_receipt):
                with self.assertRaisesRegex(IntegrityError, "no mask matching subject_id"):
                    reconstruct.segment_subject_mask4(
                        src,
                        d / "out_mask.png",
                        use_sam2=True,
                        subject_id="hero",
                        frame_idx=0,
                    )

    def test_protected_mask_sidecar_cryptographically_bound_in_repair(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            src = d / "s.png"
            arr = np.full((32, 32, 4), (180, 180, 180, 255), np.uint8)
            arr[14:18, 14:18] = (0, 0, 0, 0)
            Image.fromarray(arr).save(src)
            seg = reconstruct.segment_subject_mask4(src, d / "m.png")
            meta_path = Path(seg["protected_meta"])
            prot_path = Path(seg["protected_mask"])

            # Valid sidecar works
            semantic.repair(src, d / "ok1.png", d / "ok1_mask.png")

            # Stale source image (same dimensions, different pixels) rejected
            arr2 = arr.copy()
            arr2[0, 0] = (10, 20, 30, 255)
            Image.fromarray(arr2).save(src)
            with self.assertRaises(ValueError):
                semantic.repair(src, d / "ok2.png", d / "ok2_mask.png")

            # Restore image, tamper protected mask PNG -> rejected
            Image.fromarray(arr).save(src)
            prot_arr = np.asarray(Image.open(prot_path)).copy()
            prot_arr[0, 0] = 0 if prot_arr[0, 0] else 255
            Image.fromarray(prot_arr).save(prot_path)
            with self.assertRaises(ValueError):
                semantic.repair(src, d / "ok3.png", d / "ok3_mask.png")

            # Missing .protected.json sidecar manifest -> rejected
            meta_path.unlink()
            with self.assertRaises(ValueError):
                semantic.repair(src, d / "ok4.png", d / "ok4_mask.png")


class TestOfflineIsolationDefault(unittest.TestCase):
    def test_os_isolation_required_by_default(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            src = ROOT / "fixtures" / "vfr_clip.mp4"
            env = {k: v for k, v in os.environ.items() if k != "STUDIO_REQUIRE_OS_ISOLATION"}
            with patch.dict(os.environ, env, clear=True), \
                    patch.object(intake, "_network_isolation_prefix", return_value=[]):
                with self.assertRaisesRegex(ExternalAccessError, "OS network isolation is required"):
                    intake.run_rea_decompose(src, Path(td) / "out", Path(td) / "mem")

    def test_unshare_network_namespace_available_on_host(self) -> None:
        prefix = intake._network_isolation_prefix()
        self.assertTrue(prefix, "Expected unshare -rn isolation prefix on this Linux host")


class TestOpticalFlowKeyframeSelection(unittest.TestCase):
    def test_synthetic_action_and_occlusion_transitions_selected(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            clip = Path(td) / "synth_motion.mp4"
            w, h, fps = 320, 240, 24.0
            writer = cv2.VideoWriter(str(clip), cv2.VideoWriter_fourcc(*"mp4v"), fps, (w, h))
            rng = np.random.default_rng(7)
            bg = cv2.GaussianBlur(rng.integers(30, 230, (h, w, 3), np.uint8), (5, 5), 1.2)
            patch_tex = cv2.GaussianBlur(rng.integers(0, 255, (80, 80, 3), np.uint8), (5, 5), 1.2)

            def write_frame(frame: np.ndarray) -> None:
                writer.write(frame)

            # Frames 0..9: static scene
            for _ in range(10):
                f = bg.copy()
                f[80:160, 40:120] = patch_tex
                write_frame(f)
            # Frames 10..25: smooth ramp translation (action start at ~10, peak speed mid-segment)
            shift = 0
            for i in range(16):
                speed = 2 + int(round(4 * np.sin(np.pi * i / 15.0)))
                shift += speed
                f = np.roll(bg, shift, axis=1)
                # At frame 20, drop a flat occluder over the left half while right half keeps moving.
                if i >= 10:
                    f[:, : w // 2] = 20
                write_frame(f)
            # Frames 26..35: static occluded scene at final position (action stop at ~26)
            tail = np.roll(bg, shift, axis=1)
            tail[:, : w // 2] = 20
            for _ in range(10):
                write_frame(tail)
            writer.release()

            shots = [type("Shot", (), {"start_frame": 0, "end_frame": 36})()]
            ev = intake.detect_evidence_frames(clip, shots, width=320)
            self.assertTrue(ev["action_frames"], f"Expected action frames, got {ev['action_frames']}")
            self.assertTrue(ev["occlusion_frames"], f"Expected occlusion frames, got {ev['occlusion_frames']}")
            self.assertTrue(any(8 <= idx <= 13 for idx in ev["action_frames"]), ev["action_frames"])
            self.assertTrue(any(18 <= idx <= 23 for idx in ev["occlusion_frames"]), ev["occlusion_frames"])

            selected = intake.select_keyframes(
                shots,
                action_frames=ev["action_frames"],
                occlusion_frames=ev["occlusion_frames"],
                motion=ev["motion"],
                max_keyframes=64,
            )
            reasons = {r for _, r in selected}
            self.assertIn("action_boundary", reasons)
            self.assertIn("occlusion_transition", reasons)
            self.assertIn("motion_peak", reasons)


if __name__ == "__main__":
    unittest.main()
