"""Phase P11 tests: bounds-aware cinematography, unified edl/v1, streaming spatial audio (-14 LUFS), hardened voice."""

from __future__ import annotations

from fractions import Fraction
import io
import json
import math
import os
from pathlib import Path
import resource
import shutil
import sys
import tempfile
import tracemalloc
import unittest
from unittest.mock import patch

import numpy as np
from PIL import Image
import soundfile as sf

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from audio_tools import acoustics, cues as cues_mod, diarization, expression, make_voice, master as master_mod, neural, performance
import blender_runtime
from cinematic_engine import camera as cam_mod
from director_engine.creative import edl as edl_mod
from production_engine.time_contracts import TimebaseContract, exact_audio_samples
from production_engine.verify import still_preflight
from studio_core.io import IntegrityError, ffprobe_json, read_json_strict, video_stream, write_json_atomic
from vfx_engine.recipe import PhaseEnvelope


def _blender_exe() -> str | None:
    return shutil.which("blender")


class CinematographyTests(unittest.TestCase):
    def test_fov_formula_and_inverse_across_five_aspects(self) -> None:
        aspects = [
            ("16:9", 16.0 / 9.0),
            ("9:16", 9.0 / 16.0),
            ("1:1", 1.0),
            ("4:5", 4.0 / 5.0),
            ("2.39:1", 2.39),
        ]
        for preset, (sw, sh) in cam_mod.SENSOR_PRESETS.items():
            for _label, aspect in aspects:
                for focal in (24.0, 50.0, 85.0):
                    fh, fv = cam_mod.compute_fov_deg(focal, sw, sh, aspect, "AUTO")
                    f_inv_h = cam_mod.focal_mm_from_fov_deg(fh, sensor_w_mm=sw, sensor_h_mm=sh, aspect=aspect, sensor_fit="AUTO", axis="horizontal")
                    f_inv_v = cam_mod.focal_mm_from_fov_deg(fv, sensor_w_mm=sw, sensor_h_mm=sh, aspect=aspect, sensor_fit="AUTO", axis="vertical")
                    self.assertAlmostEqual(f_inv_h, focal, places=6, msg=f"{preset} {_label} h")
                    self.assertAlmostEqual(f_inv_v, focal, places=6, msg=f"{preset} {_label} v")
        # Super35 50mm is tighter than Full-Frame 50mm
        ff_h, _ = cam_mod.compute_fov_deg(50.0, *cam_mod.SENSOR_PRESETS["full_frame"], 16.0 / 9.0)
        s35_h, _ = cam_mod.compute_fov_deg(50.0, *cam_mod.SENSOR_PRESETS["super35"], 16.0 / 9.0)
        self.assertLess(s35_h, ff_h)

    @unittest.skipUnless(_blender_exe() is not None, "Blender 5.3.1 required for live view_frame check")
    def test_live_blender_view_frame_fov_five_aspects(self) -> None:
        exe = blender_runtime.executable_identity(_blender_exe())["executable"]
        with tempfile.TemporaryDirectory(prefix="p11_fov_") as td:
            tdir = Path(td)
            worker = tdir / "fov_worker.py"
            receipt = tdir / "receipt.json"
            worker.write_text(
                f"""import bpy, json, sys
from pathlib import Path
sys.path.insert(0, {str(ROOT)!r})
from cinematic_engine.camera import SENSOR_PRESETS, compute_fov_deg, configure_blender_camera_sensor, view_frame_fov_deg
scene = bpy.context.scene
cam = scene.camera
aspects = [('16:9', 1920, 1080), ('9:16', 1080, 1920), ('1:1', 1080, 1080), ('4:5', 1080, 1350), ('2.39:1', 2390, 1000)]
rows = []
for preset, (sw, sh) in SENSOR_PRESETS.items():
    for label, w, h in aspects:
        scene.render.resolution_x = w
        scene.render.resolution_y = h
        aspect = w / h
        configure_blender_camera_sensor(cam, 50.0, sw, sh, aspect, 'AUTO')
        bh, bv = view_frame_fov_deg(cam, scene)
        mh, mv = compute_fov_deg(50.0, sw, sh, aspect, 'AUTO')
        rows.append({{'preset': preset, 'aspect': label, 'bh': bh, 'bv': bv, 'mh': mh, 'mv': mv}})
# Also read native Blender AUTO portrait frustum directly (uses sensor_width vertically)
scene.render.resolution_x = 1080
scene.render.resolution_y = 1920
cam.data.lens = 50.0
cam.data.sensor_width = 36.0
cam.data.sensor_height = 24.0
cam.data.sensor_fit = 'AUTO'
auto_h, auto_v = view_frame_fov_deg(cam, scene)
Path(sys.argv[sys.argv.index('--') + 1]).write_text(json.dumps({{'rows': rows, 'auto_portrait': [auto_h, auto_v]}}))
""",
                encoding="utf-8",
            )
            blender_runtime.run_managed(
                worker,
                [str(receipt)],
                project_dir=tdir,
                job_id="p11_fov_check",
                executable=exe,
                cwd=ROOT,
                log_path=tdir / "fov.log",
            )
            data = read_json_strict(receipt)
            self.assertEqual(len(data["rows"]), 10)
            for row in data["rows"]:
                self.assertLessEqual(abs(row["bh"] - row["mh"]), 1e-3, f"Horizontal FOV mismatch: {row}")
                self.assertLessEqual(abs(row["bv"] - row["mv"]), 1e-3, f"Vertical FOV mismatch: {row}")
            # Native Blender AUTO on 9:16 50mm FF spans 36mm vertically -> ~39.60 deg vertical
            self.assertAlmostEqual(data["auto_portrait"][1], 39.5978, places=2)

    def test_metric_landmarks_and_eight_corner_obb_framing(self) -> None:
        bounds = {"min_m": [-0.4, -0.3, 0.0], "max_m": [0.4, 0.3, 1.8]}
        landmarks = {"head": [0.0, 0.0, 1.72], "eyes": [0.0, -0.1, 1.65], "chest": [0.0, 0.0, 1.3], "feet": [0.0, 0.0, 0.0]}
        state = {"loc": [0.0, 0.0, 0.0], "bounds_m": bounds, "landmarks": landmarks}
        self.assertEqual(cam_mod.actor_anchor(state, landmark="eyes"), [0.0, -0.1, 1.65])
        self.assertEqual(cam_mod.actor_anchor(state, landmark="feet"), [0.0, 0.0, 0.0])
        self.assertEqual(len(cam_mod.obb_corners(bounds)), 8)

        obb = {"center_m": [0.0, 0.0, 0.9], "ext_m": [0.4, 0.3, 0.9], "axes": [[1, 0, 0], [0, 1, 0], [0, 0, 1]]}
        self.assertEqual(len(cam_mod.obb_corners(obb)), 8)

        wide_cam = {"pos": [0.0, -6.0, 1.2], "target": [0.0, 0.0, 0.9], "roll": 0.0, "sx": 0.0, "sy": 0.0}
        res_ok = cam_mod.verify_bounds_framing(wide_cam, obb, aspect=16.0 / 9.0, frame_margin=0.08, focal_mm=35.0, landmarks=landmarks)
        self.assertTrue(res_ok["passed"])
        self.assertEqual(res_ok["outside_corners"], [])
        self.assertGreater(res_ok["headroom"], 0.08)
        self.assertGreater(res_ok["lead_room"], 0.08)
        self.assertIn("eyes", res_ok["landmarks"])

        tight_cam = {"pos": [0.0, -1.2, 0.9], "target": [0.0, 0.0, 0.9], "roll": 0.0, "sx": 0.0, "sy": 0.0}
        res_fail = cam_mod.verify_bounds_framing(tight_cam, obb, aspect=16.0 / 9.0, frame_margin=0.08, focal_mm=85.0)
        self.assertFalse(res_fail["passed"])
        self.assertTrue(len(res_fail["outside_corners"]) > 0)

    def test_diagnostic_camera_hygiene(self) -> None:
        self.assertEqual(cam_mod.classify_camera_role("CAM_DIAG_TURNTABLE"), "diagnostic")
        self.assertEqual(cam_mod.classify_camera_role("CAM_PROD_01"), "production")
        self.assertEqual(cam_mod.require_production_camera("CAM_PROD_HERO"), "CAM_PROD_HERO")
        with self.assertRaises(ValueError):
            cam_mod.require_production_camera("CAM_DIAG_WITNESS")

    def test_arc_length_spline_and_fps_invariant_spring_damper(self) -> None:
        # Unevenly spaced cubic Bezier points still sample at uniform arc-length steps
        bez = cam_mod.ArcLengthSpline([(0, 0, 0), (0.2, 0, 0), (9.8, 0, 0), (10, 0, 0)], kind="bezier", samples_per_seg=64)
        xs = [bez.sample_at_fraction(f)[0] for f in (0.0, 0.25, 0.5, 0.75, 1.0)]
        for got, exp in zip(xs, (0.0, 2.5, 5.0, 7.5, 10.0)):
            self.assertAlmostEqual(got, exp, delta=0.05)

        cr = cam_mod.ArcLengthSpline([(0, 0, 0), (2, 1, 0), (5, 0, 1), (8, -1, 0)], kind="catmull_rom", samples_per_seg=48)
        p0 = cr.sample_at_fraction(0.0)
        p1 = cr.sample_at_fraction(1.0)
        self.assertAlmostEqual(math.dist(p0, (0, 0, 0)), 0.0, places=5)
        self.assertAlmostEqual(math.dist(p1, (8, -1, 0)), 0.0, places=5)

        # Analytical continuous-time spring-damper must match identically across 24/48/60 fps
        sd = cam_mod.SpringDamper(settling_time_s=0.6, damping_ratio=1.0)
        results = {}
        for fps in (24, 48, 60):
            dt = 1.0 / fps
            pos, vel = 0.0, 0.0
            snap = {}
            for step_i in range(1, fps + 1):
                pos, vel = sd.step(pos, vel, 3.0, dt)
                if step_i == fps // 2:
                    snap["t05"] = pos
                if step_i == fps:
                    snap["t10"] = pos
            results[fps] = snap
        for key in ("t05", "t10"):
            self.assertAlmostEqual(results[24][key], results[48][key], places=6)
            self.assertAlmostEqual(results[24][key], results[60][key], places=6)

    def test_axis_of_action_180_rule_and_waivers(self) -> None:
        p_a, p_b = (0.0, 0.0, 0.0), (4.0, 0.0, 0.0)
        # Same side (+Y) passes
        ok = cam_mod.check_axis_of_action(p_a, p_b, (1.0, 3.0, 1.5), (3.0, 2.5, 1.5))
        self.assertTrue(ok["passed"])
        self.assertFalse(ok["flipped"])

        # Cross axis (+Y -> -Y) without waiver fails closed
        with self.assertRaises(ValueError):
            cam_mod.check_axis_of_action(p_a, p_b, (2.0, 3.0, 1.5), (2.0, -3.0, 1.5))
        ns = cam_mod.check_axis_of_action(p_a, p_b, (2.0, 3.0, 1.5), (2.0, -3.0, 1.5), strict=False)
        self.assertFalse(ns["passed"])
        self.assertTrue(ns["flipped"])

        # Valid waivers pass
        for kind in cam_mod.VALID_WAIVER_CUT_KINDS:
            w = cam_mod.check_axis_of_action(
                p_a,
                p_b,
                (2.0, 3.0, 1.5),
                (2.0, -3.0, 1.5),
                crossing_waiver={"reason": f"motivated {kind}", "cut_kind": kind},
            )
            self.assertTrue(w["passed"])
            self.assertTrue(w["waived"])

        # Invalid cut_kind / empty reason fail closed
        with self.assertRaises(ValueError):
            cam_mod.check_axis_of_action(p_a, p_b, (2, 3, 1), (2, -3, 1), crossing_waiver={"reason": "ok", "cut_kind": "jump"})
        with self.assertRaises(ValueError):
            cam_mod.check_axis_of_action(p_a, p_b, (2, 3, 1), (2, -3, 1), crossing_waiver={"reason": "   ", "cut_kind": "whip_pan"})


class EditorialAndSheetTests(unittest.TestCase):
    def test_edl_v1_ntsc_clock_300_shots_and_ram_ceiling(self) -> None:
        total_frames = 300 * 4
        shots = [
            {
                "id": f"sh{i:03d}",
                "start_frame": i * 4,
                "end_frame": (i + 1) * 4,
                "camera_ref": "CAM_PROD_01",
                "color_script_ref": "cs_dawn",
                "audio_handles": {"j_frames": 0, "l_frames": 2},
                "holds": [],
            }
            for i in range(300)
        ]
        doc = edl_mod.compile_edl(
            clock={"fps_num": 24000, "fps_den": 1001, "total_frames": total_frames},
            resolution=[1920, 1080],
            tracks=[{"id": "t2d", "kind": "2d_card", "z": 20}, {"id": "t3d", "kind": "3d_render", "z": 10}],
            shots=shots,
            transitions=[{"kind": "cut", "at_frame": 4, "out_frames": 0, "in_frames": 0, "reason": "reaction"}],
        )
        self.assertEqual([t["id"] for t in doc["tracks"]], ["t3d", "t2d"])
        expected_samples = int(Fraction(total_frames * 48000, Fraction(24000, 1001)))
        self.assertEqual(doc["audio_samples"], expected_samples)

        # Diagnostic camera rejected by validate_edl
        bad = json.loads(json.dumps({k: v for k, v in doc.items() if k != "audio_samples"}))
        bad["shots"][0]["camera_ref"] = "CAM_DIAG_01"
        with self.assertRaises(ValueError):
            edl_mod.validate_edl(bad)

        # Captions SRT & WebVTT export
        cc = [{"start_frame": 0, "end_frame": 24, "text": "Hello world."}]
        self.assertIn("00:00:00,000 --> 00:00:01,001", edl_mod.export_srt(cc, fps="24000/1001"))
        self.assertTrue(edl_mod.export_webvtt(cc, fps="24000/1001").startswith("WEBVTT"))

        # 260-frame (> 240) transition/retime window inside DiskRingBuffer stays well under 256 MiB RAM
        tracemalloc.start()
        rss_before = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024
        frame_buf = np.full((180, 320, 3), 120, dtype=np.uint8)
        with edl_mod.DiskRingBuffer(260, 180, 320) as ring:
            for i in range(260):
                frame_buf[:, :, 0] = i % 256
                ring[i] = frame_buf
            self.assertEqual(int(ring[259][0, 0, 0]), 259 % 256)
        _, peak_py = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        rss_after = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024
        self.assertLess(peak_py, 256 * 1024 * 1024)
        self.assertLess(rss_after - rss_before, 256 * 1024 * 1024)

    def test_cut_boundary_audit_five_dimensions(self) -> None:
        sd_base = {
            "schema": "state-delta/v1",
            "source_shot_id": "sh01",
            "end_frame": 23,
            "fps_rational": "24/1",
            "lights": [{"id": "key", "state": "on", "level": 1.0}],
        }
        sd_diff = {
            "schema": "state-delta/v1",
            "source_shot_id": "sh01",
            "end_frame": 23,
            "fps_rational": "24/1",
            "lights": [{"id": "key", "state": "off", "level": 0.0}],
        }
        color_script = {
            "schema": "color-script/v1",
            "default": {"exposure_ev": 0.0, "white_balance_k": 6500.0},
            "shots": {
                "cs_a": {"exposure_ev": 0.0, "white_balance_k": 6500.0},
                "cs_jump": {"exposure_ev": 2.5, "white_balance_k": 3200.0},
                "cs_mot": {"exposure_ev": 2.5, "white_balance_k": 3200.0, "motivation": "door opens to sunset"},
            },
        }
        wardrobe = {"hero": {"outfit_variants": {"casual": {}, "coat": {}}}}
        sh_a = {
            "id": "sh01",
            "start_frame": 0,
            "end_frame": 24,
            "state_delta_out": sd_base,
            "wardrobe": {"hero": "casual"},
            "end_poses_m": {"hero": [0.0, 0.0, 0.0]},
            "interaction_axis": [[0.0, 0.0, 0.0], [4.0, 0.0, 0.0]],
            "end_camera_pos_m": [2.0, 3.0, 1.5],
            "color_script_ref": "cs_a",
        }
        sh_b_bad = {
            "id": "sh02",
            "start_frame": 24,
            "end_frame": 48,
            "state_delta_in": sd_diff,
            "wardrobe": {"hero": "coat"},
            "start_poses_m": {"hero": [2.0, 0.0, 0.0]},
            "start_camera_pos_m": [2.0, -3.0, 1.5],
            "color_script_ref": "cs_jump",
        }
        rep_bad = edl_mod.audit_cut_boundaries([sh_a, sh_b_bad], color_script=color_script, wardrobe_manifests=wardrobe)
        self.assertFalse(rep_bad["passed"])
        kinds = {i["kind"] for i in rep_bad["cuts"][0]["issues"]}
        self.assertEqual(kinds, {"state_delta_mismatch", "wardrobe_mismatch", "pose_jump", "axis_180_flip", "color_script_jump"})

        sh_b_ok = {
            "id": "sh02",
            "start_frame": 24,
            "end_frame": 48,
            "state_delta_in": sd_base,
            "wardrobe": {"hero": "casual"},
            "start_poses_m": {"hero": [0.1, 0.0, 0.0]},
            "start_camera_pos_m": [2.0, -3.0, 1.5],
            "crossing_waiver": {"reason": "whip transition", "cut_kind": "whip_pan"},
            "color_script_ref": "cs_mot",
        }
        rep_ok = edl_mod.audit_cut_boundaries([sh_a, sh_b_ok], color_script=color_script, wardrobe_manifests=wardrobe)
        self.assertTrue(rep_ok["passed"])

    def test_cut_boundary_sheet_preserves_aspect_ratios(self) -> None:
        with tempfile.TemporaryDirectory(prefix="p11_sheet_") as td:
            tdir = Path(td)
            for label, (w, h) in [("16_9", (1920, 1080)), ("9_16", (1080, 1920)), ("239_1", (2390, 1000)), ("1_1", (1080, 1080))]:
                im_a = Image.new("RGB", (w, h), (30, 60, 120))
                im_b = Image.new("RGB", (w, h), (120, 60, 30))
                out = tdir / f"sheet_{label}.jpg"
                rep = still_preflight.render_cut_boundary_sheet(
                    [{"cut_id": f"c_{label}", "frame_a": 23, "frame_b": 24, "image_a": im_a, "image_b": im_b, "delta_ev": 0.1, "delta_axis_deg": 4.2, "state_delta_status": "ok"}],
                    out,
                    max_tile_edge=480,
                    fps="24000/1001",
                )
                self.assertTrue(out.is_file() and out.stat().st_size > 1000)
                tw, th = rep["pairs"][0]["tile_size"]
                self.assertEqual(max(tw, th), 480)
                self.assertNotEqual((tw, th), (150, 267))
                self.assertLessEqual(abs((tw / th) - (w / h)), 0.01)

    def test_hybrid_2d_over_3d_depth_and_bt709_encode(self) -> None:
        h, w = 90, 160
        rgb_3d = np.full((h, w, 3), 0.1, dtype=np.float32)
        depth_3d = np.full((h, w), 5.0, dtype=np.float32)
        depth_3d[:, : w // 2] = 2.0  # Left half is closer than card
        card_rgba = np.zeros((h, w, 4), dtype=np.float32)
        card_rgba[..., 0] = 0.8
        card_rgba[..., 1] = 0.05
        card_rgba[..., 2] = 0.05
        card_rgba[..., 3] = 1.0
        comp = edl_mod.composite_2d_over_3d_depth(
            rgb_3d, depth_3d, [{"rgba_lin": card_rgba, "depth_m": 3.5}], encode_display=False
        )
        # Left half occluded by 3D foreground; right half shows red 2D card
        self.assertAlmostEqual(float(comp[45, 20, 0]), 0.1, places=4)
        self.assertAlmostEqual(float(comp[45, 120, 0]), 0.8, places=4)

        edl_doc = edl_mod.compile_edl(
            clock={"fps_num": 24, "fps_den": 1, "total_frames": 4},
            resolution=[w, h],
            tracks=[{"id": "t3d", "kind": "3d_render", "z": 10}, {"id": "t2d", "kind": "2d_card", "z": 20}],
            shots=[{"id": "sh01", "start_frame": 0, "end_frame": 4, "camera_ref": "CAM_PROD_01", "color_script_ref": "cs_grade"}],
        )
        color_script = {
            "schema": "color-script/v1",
            "shots": {"cs_grade": {"cdl": {"slope": [1.05, 1.0, 0.95], "offset": [0.0, 0.0, 0.0], "power": [1.0, 1.0, 1.0], "saturation": 1.0}}},
        }
        sources = [{"rgb_3d_lin": rgb_3d, "depth_3d_m": depth_3d, "cards_2d": [{"rgba_lin": card_rgba, "depth_m": 3.5}]} for _ in range(4)]
        with tempfile.TemporaryDirectory(prefix="p11_hybrid_") as td:
            out_mp4 = Path(td) / "hybrid.mp4"
            rep = edl_mod.composite_hybrid_edl(edl_doc, sources, out_mp4, color_script=color_script)
            self.assertTrue(out_mp4.is_file())
            self.assertEqual(rep["frames"], 4)
            info = ffprobe_json(out_mp4)
            vs = video_stream(info)
            self.assertEqual(vs.get("color_space"), "bt709")
            self.assertEqual(vs.get("color_primaries"), "bt709")
            self.assertEqual(vs.get("color_transfer"), "bt709")


class AudioAndVoiceTests(unittest.TestCase):
    def test_zero_import_side_effects(self) -> None:
        import subprocess

        with tempfile.TemporaryDirectory(prefix="p11_imp_") as td:
            p = subprocess.run(
                [sys.executable, "-c", f"import sys; sys.path.insert(0, {str(ROOT)!r}); import audio_tools.cues, audio_tools.master, audio_tools.make_voice, audio_tools.construction_dialogue"],
                cwd=td,
                check=True,
                capture_output=True,
                text=True,
            )
            self.assertEqual(p.returncode, 0)
            self.assertEqual(list(Path(td).iterdir()), [])

    def test_cues_v1_vfx_layer10_consent_metric_foley_and_no_autobed(self) -> None:
        tb = TimebaseContract(fps_num=24, fps_den=1, total_frames=96)
        env = PhaseEnvelope.build(0, 48).to_dict()
        vfx_graph = {
            "graph_sha256": "a" * 64,
            "envelope": env,
            "audio_cues": [{"id": "burst_sfx", "node_id": "n1", "sound": "hit_soft", "start_frame": 0, "end_frame": 48, "distance_m": 5.0, "gain": 0.9}],
        }
        with self.assertRaises(ValueError):
            cues_mod.compile_cues(
                {"voice_consent_manifest": [], "dialogue": [{"speaker_id": "spk", "file": "vo.wav", "start_sample": 0}]},
                tb,
            )
        compiled = cues_mod.compile_cues(
            {
                "voice_consent_manifest": [{"speaker_id": "spk", "source_type": "synthetic", "consent_ref": "c1", "rights": "own", "license": "MIT"}],
                "dialogue": [{"speaker_id": "spk", "file": "vo.wav", "start_sample": 0}],
                "foley": [{"start_sample": 1000, "sound": "thud", "distance_m": 10.0, "ref_dist_m": 2.5, "floor_gain": 0.15}],
                "vfx_graphs": [vfx_graph],
                "silence_spans": [{"start_sample": 48000, "end_sample": 72000, "reason": "beat"}],
                "captions": {"format": "srt", "cues": [{"start_sample": 0, "end_sample": 48000, "text": "Hi."}]},
            },
            tb,
        )
        self.assertIsNone(compiled["music"])
        self.assertAlmostEqual(compiled["foley"][0]["gain"], 0.25, places=5)
        self.assertEqual(len(compiled["vfx_cues"]), 1)
        self.assertEqual(len(compiled["vfx_cues"][0]["gain_curve"]), 48)
        self.assertIn("00:00:00,000 --> 00:00:01,000", cues_mod.export_captions(compiled["captions"]["cues"], "srt"))

    def test_overlap_add_fir_matches_single_pass(self) -> None:
        rng = np.random.default_rng(123)
        stereo = rng.normal(0.0, 0.2, size=(50000, 2)).astype(np.float64)
        t = np.arange(4000, dtype=np.float64) / 48000.0
        impulse = np.stack([np.exp(-t * 40.0) * rng.normal(0, 0.1, 4000), np.exp(-t * 35.0) * rng.normal(0, 0.1, 4000)], axis=1)
        single = acoustics.reflections(stereo, impulse, 0.35)
        chunked = master_mod.convolve_chunked_overlap_add(stereo, impulse, 0.35, chunk_samples=16000)
        self.assertEqual(single.shape, chunked.shape)
        max_delta = float(np.max(np.abs(single - chunked)))
        self.assertLessEqual(max_delta, 1e-5)

    def test_live_two_pass_loudnorm_ntsc_silence_short_ducking_and_silence_span(self) -> None:
        rng = np.random.default_rng(7)
        with tempfile.TemporaryDirectory(prefix="p11_audio_") as td:
            tdir = Path(td)
            # 1) Non-silent 4.0 s (96f @ 24/1) speech-like modulated broadband signal
            n4 = 4 * 48000
            t4 = np.arange(n4) / 48000.0
            env = 0.5 + 0.5 * np.sin(2 * np.pi * 2.5 * t4)
            vo_sig = (env * (0.08 * np.sin(2 * np.pi * 220 * t4) + 0.05 * np.sin(2 * np.pi * 660 * t4) + 0.04 * rng.normal(size=n4))).astype(np.float32)
            vo_wav = tdir / "vo.wav"
            sf.write(vo_wav, vo_sig, 48000)
            tb24 = TimebaseContract(fps_num=24, fps_den=1, total_frames=96)
            m24 = cues_mod.compile_cues(
                {
                    "voice_consent_manifest": [{"speaker_id": "s1", "source_type": "synthetic", "consent_ref": "ok", "rights": "own", "license": "MIT"}],
                    "dialogue": [{"speaker_id": "s1", "file": "vo.wav", "start_sample": 0}],
                },
                tb24,
            )
            rep24 = master_mod.master_cues(m24, tdir, tdir / "master24.wav")
            self.assertEqual(rep24["loudnorm_mode"], "two_pass_linear")
            self.assertGreaterEqual(rep24["ebur128"]["integrated_lufs"], -14.5)
            self.assertLessEqual(rep24["ebur128"]["integrated_lufs"], -13.5)
            self.assertLessEqual(rep24["ebur128"]["true_peak_dbtp"], -1.0)
            self.assertEqual(rep24["pcm_check"]["decoded_samples"], 192000)
            self.assertEqual(rep24["pcm_check"]["drift_samples"], 0)

            # 2) Non-integer NTSC 24000/1001 exact integer sample count
            tb_ntsc = TimebaseContract(fps_num=24000, fps_den=1001, total_frames=96)
            exp_ntsc = exact_audio_samples(96, "24000/1001", 48000)
            self.assertEqual(exp_ntsc, 192192)
            m_ntsc = cues_mod.compile_cues(
                {
                    "voice_consent_manifest": [{"speaker_id": "s1", "source_type": "synthetic", "consent_ref": "ok", "rights": "own", "license": "MIT"}],
                    "dialogue": [{"speaker_id": "s1", "file": "vo.wav", "start_sample": 0}],
                },
                tb_ntsc,
            )
            rep_ntsc = master_mod.master_cues(m_ntsc, tdir, tdir / "master_ntsc.wav")
            self.assertEqual(rep_ntsc["pcm_check"]["decoded_samples"], 192192)
            self.assertEqual(rep_ntsc["pcm_check"]["drift_samples"], 0)

            # 3) Silence fallback (zero marimba auto-bed)
            sil_wav = tdir / "sil.wav"
            sf.write(sil_wav, np.zeros(n4, dtype=np.float32), 48000)
            m_sil = cues_mod.compile_cues(
                {
                    "voice_consent_manifest": [{"speaker_id": "s1", "source_type": "synthetic", "consent_ref": "ok", "rights": "own", "license": "MIT"}],
                    "dialogue": [{"speaker_id": "s1", "file": "sil.wav", "start_sample": 0}],
                },
                tb24,
            )
            rep_sil = master_mod.master_cues(m_sil, tdir, tdir / "master_sil.wav")
            self.assertEqual(rep_sil["loudnorm_mode"], "silence_or_short_fallback")
            self.assertEqual(rep_sil["pcm_check"]["drift_samples"], 0)
            sil_data, _ = sf.read(tdir / "master_sil.wav")
            self.assertLess(float(np.max(np.abs(sil_data))), 1e-6)

            # 4) Short < 3 s clip fallback
            short_wav = tdir / "short.wav"
            sf.write(short_wav, vo_sig[:48000], 48000)
            tb_short = TimebaseContract(fps_num=24, fps_den=1, total_frames=24)
            m_short = cues_mod.compile_cues(
                {
                    "voice_consent_manifest": [{"speaker_id": "s1", "source_type": "synthetic", "consent_ref": "ok", "rights": "own", "license": "MIT"}],
                    "dialogue": [{"speaker_id": "s1", "file": "short.wav", "start_sample": 0}],
                },
                tb_short,
            )
            rep_short = master_mod.master_cues(m_short, tdir, tdir / "master_short.wav")
            self.assertEqual(rep_short["loudnorm_mode"], "silence_or_short_fallback")
            self.assertEqual(rep_short["pcm_check"]["decoded_samples"], 48000)
            self.assertEqual(rep_short["pcm_check"]["drift_samples"], 0)

            # 5) Deliberate silence span attenuates interior samples to near zero
            m_span = cues_mod.compile_cues(
                {
                    "voice_consent_manifest": [{"speaker_id": "s1", "source_type": "synthetic", "consent_ref": "ok", "rights": "own", "license": "MIT"}],
                    "dialogue": [{"speaker_id": "s1", "file": "vo.wav", "start_sample": 0}],
                    "silence_spans": [{"start_sample": 48000, "end_sample": 96000, "reason": "pause", "fade_ms": 5.0}],
                },
                tb24,
            )
            master_mod.render_pre_master(m_span, tdir, tdir / "pre_span.wav")
            span_data, _ = sf.read(tdir / "pre_span.wav")
            self.assertLess(float(np.max(np.abs(span_data[60000:84000]))), 1e-4)

            # 6) Configurable sidechain ducking lowers music bed during loud VO
            mus_wav = tdir / "mus.wav"
            sf.write(mus_wav, (0.2 * np.sin(2 * np.pi * 330 * t4)).astype(np.float32), 48000)
            half_vo = np.concatenate([np.full(n4 // 2, 0.3, dtype=np.float32) * np.sin(2 * np.pi * 220 * t4[: n4 // 2]), np.zeros(n4 // 2, dtype=np.float32)])
            sf.write(tdir / "half_vo.wav", half_vo, 48000)
            m_duck = cues_mod.compile_cues(
                {
                    "voice_consent_manifest": [{"speaker_id": "s1", "source_type": "synthetic", "consent_ref": "ok", "rights": "own", "license": "MIT"}],
                    "dialogue": [{"speaker_id": "s1", "file": "half_vo.wav", "start_sample": 0, "gain_db": -60.0}],
                    "music": {"file": "mus.wav", "gain_db": 0.0, "loop": False},
                    "sidechain_ducking": {"attack_ms": 10.0, "release_ms": 100.0, "depth_db": -18.0, "threshold_db": -40.0},
                },
                tb24,
            )
            # Test _SidechainState directly for exact ducking depth verification
            sc = master_mod._SidechainState(m_duck["sidechain_ducking"], 48000)
            v_blk = np.stack([half_vo, half_vo], axis=1)
            curve = sc.gain_curve(v_blk)
            self.assertLess(float(curve[n4 // 4]), 0.25)
            self.assertGreater(float(curve[-1000]), 0.9)

    def test_hardened_make_voice_offline(self) -> None:
        # 1) Explicit BCP-47 lang required
        for bad_lang in (None, "", "english", "123", "en_US"):
            with self.assertRaises(ValueError):
                make_voice.validate_bcp47_lang(bad_lang)
        for good_lang in ("en-US", "en-GB", "ja-JP", "es-ES"):
            self.assertEqual(make_voice.validate_bcp47_lang(good_lang), good_lang)

        with tempfile.TemporaryDirectory(prefix="p11_voice_") as td:
            kdir = Path(td) / "kokoro"

            # 2) Tampered Kokoro download unlinks .part and fails closed
            def bad_fetch(_url: str, dst: str) -> None:
                Path(dst).write_bytes(b"tampered-weights")

            with self.assertRaises(IntegrityError):
                make_voice.kokoro_download(kdir, downloader=bad_fetch)
            self.assertEqual(list(kdir.glob("*.part")), [])
            self.assertFalse((kdir / "kokoro-v1.0.onnx").exists())

            # Matching checksum succeeds
            import hashlib

            payloads = {
                "kokoro-v1.0.onnx": b"good-model",
                "voices-v1.0.bin": b"good-voices",
            }
            exp_hashes = {k: hashlib.sha256(v).hexdigest() for k, v in payloads.items()}

            def good_fetch(url: str, dst: str) -> None:
                name = url.rsplit("/", 1)[-1]
                Path(dst).write_bytes(payloads[name])

            got = make_voice.kokoro_download(kdir, downloader=good_fetch, expected_hashes=exp_hashes)
            self.assertEqual(got, exp_hashes)

            # 3) Zero silent provider fallback
            clip = Path(td) / "clip"
            clip.mkdir()
            (clip / "script.txt").write_text("Hello world", encoding="utf-8")
            with patch.object(make_voice, "kokoro", side_effect=RuntimeError("kokoro boom")), patch.object(
                make_voice, "edge", side_effect=AssertionError("silent fallback to edge!")
            ):
                with self.assertRaisesRegex(RuntimeError, "kokoro boom"):
                    make_voice.make(str(clip), provider="kokoro", lang="en-US")

            # 4) ElevenLabs consent_ref, idempotency_key, spend_cap, allow_external
            out_dir = str(clip / "audio")
            with self.assertRaises(ValueError):
                make_voice.elevenlabs("hello", "v1", 1.0, out_dir, allow_external=False, consent_ref="c", idempotency_key="k1", spend_cap=100)
            with self.assertRaises(ValueError):
                make_voice.elevenlabs("hello", "v1", 1.0, out_dir, allow_external=True, consent_ref="", idempotency_key="k1", spend_cap=100)
            with self.assertRaises(ValueError):
                make_voice.elevenlabs("hello", "v1", 1.0, out_dir, allow_external=True, consent_ref="c", idempotency_key="", spend_cap=100)
            with self.assertRaises(ValueError):
                make_voice.elevenlabs("hello world", "v1", 1.0, out_dir, allow_external=True, consent_ref="c", idempotency_key="k1", spend_cap=5)

            calls = {"n": 0}

            class _Resp:
                def read(self) -> bytes:
                    calls["n"] += 1
                    return b"ID3" + b"\x00" * 2048

            with patch.object(make_voice.settings, "key", return_value="dummy-key"), patch(
                "audio_tools.make_voice.urllib.request.urlopen", return_value=_Resp()
            ):
                p1 = make_voice.elevenlabs("hello", "v1", 1.0, out_dir, lang="en-US", allow_external=True, consent_ref="c1", idempotency_key="idem-1", spend_cap=50)
                p2 = make_voice.elevenlabs("hello", "v1", 1.0, out_dir, lang="en-US", allow_external=True, consent_ref="c1", idempotency_key="idem-1", spend_cap=50)
                self.assertEqual(p1, p2)
                self.assertEqual(calls["n"], 1)

    @unittest.skipUnless(os.environ.get("STUDIO_LIVE_NET") == "1", "live network opt-in")
    def test_live_network_edge_tts_smoke(self) -> None:
        with tempfile.TemporaryDirectory(prefix="p11_net_") as td:
            p = make_voice.edge("Test line.", "en-US-AndrewNeural", 1.0, td, lang="en-US", allow_external=True)
            self.assertTrue(Path(p).is_file())

    def test_lifted_streaming_caps_over_600s(self) -> None:
        # 1) neural.separate accepts > 300 s (305 s @ 8 kHz with 8192 window)
        sr = 8000
        sig_305 = np.zeros(305 * sr, dtype=np.float32)
        sep = neural.separate(sig_305, lambda blk: np.repeat(blk, 2, axis=1), window=8192, sources=2)
        self.assertEqual(sep.shape, (2, 305 * sr))

        # 2) expression.transform executes chunked crossfade cleanly across > 1 chunk
        t = np.arange(int(3.5 * 16000)) / 16000.0
        tone = (0.2 * np.sin(2 * np.pi * 220 * t)).astype(np.float32)
        y, cfg = expression.transform(tone, 16000, {"emotion": "calm", "intensity": 0.5}, chunk_seconds=1.0)
        self.assertEqual(len(y), len(tone))
        self.assertTrue(np.isfinite(y).all())

        # 3) diarization.file accepts > 600 s synthetic file without duration-cap rejection
        with tempfile.TemporaryDirectory(prefix="p11_stream_") as td:
            tdir = Path(td)
            long_wav = tdir / "long_610.wav"
            t_seg = np.arange(10 * sr) / float(sr)
            spk1 = (0.3 * np.sin(2 * np.pi * 180 * t_seg)).astype(np.float32)
            spk2 = (0.3 * np.sin(2 * np.pi * 620 * t_seg)).astype(np.float32)
            with sf.SoundFile(long_wav, "w", samplerate=sr, channels=1, subtype="PCM_16") as wf:
                for i in range(61):
                    wf.write(spk1 if i % 2 == 0 else spk2)
            d_rep = diarization.file(long_wav, speakers=2, window=1.0, hop=1.0, chunk_seconds=60.0)
            self.assertEqual(d_rep["schema"], "speaker-window-candidates/v1")
            self.assertGreater(len(d_rep["windows"]), 500)

            # 4) performance.render accepts duration > 600 s (memmap-backed)
            stem = tdir / "stem.wav"
            sf.write(stem, np.zeros(4800, dtype=np.float32), 48000)
            p_rep = performance.render(
                {"duration": 602.0, "segments": [{"actor": "hero", "file": "stem.wav", "at": 0.0}]},
                tdir,
                tdir / "perf_602.wav",
            )
            self.assertEqual(p_rep["samples"], 602 * 48000)


if __name__ == "__main__":
    unittest.main()
