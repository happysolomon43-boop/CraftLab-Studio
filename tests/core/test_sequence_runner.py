"""Phase P11.4 tests: ShotRenderBundle packaging, relocation, SIGKILL resume, split equivalence, EXR->Rec.709 MP4, RemoteGPUTransport."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest

import numpy as np
from PIL import Image
import soundfile as sf

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import blender_runtime
from production_engine import project_state
from production_engine.runtime import sequence_runner as sr
from studio_core.io import PathSafetyError, SubprocessFailureError, ffprobe_json, read_json_strict, sha256_file, video_stream


def _blender_exe() -> str | None:
    return shutil.which("blender")


def _build_fixture_blend(target_blend: Path, *, external_img: Path | None = None, cam_name: str = "CAM_PROD_01") -> None:
    exe = blender_runtime.executable_identity(_blender_exe())["executable"]
    target_blend.parent.mkdir(parents=True, exist_ok=True)
    builder = target_blend.parent / "_build_fixture.py"
    img_block = ""
    if external_img is not None:
        img_block = f"""
im = bpy.data.images.load({str(external_img)!r}, check_existing=False)
im.filepath = {str(external_img)!r}
im.use_fake_user = True
"""
    save_kw = "relative_remap=False" if external_img is not None else "relative_remap=True"
    builder.write_text(
        f"""import bpy, math
bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
scene.render.engine = 'CYCLES'
scene.cycles.device = 'CPU'
scene.cycles.samples = 4
scene.cycles.use_denoising = False
scene.render.resolution_x = 160
scene.render.resolution_y = 90
scene.render.resolution_percentage = 100
scene.frame_start = 0
scene.frame_end = 5

world = bpy.data.worlds.new('World')
scene.world = world
world.color = (0.15, 0.25, 0.45)

cam_data = bpy.data.cameras.new({cam_name!r})
cam_obj = bpy.data.objects.new({cam_name!r}, cam_data)
cam_obj.location = (0.0, -5.0, 1.8)
cam_obj.rotation_euler = (math.radians(78.0), 0.0, 0.0)
scene.collection.objects.link(cam_obj)
scene.camera = cam_obj

bpy.ops.mesh.primitive_cube_add(size=1.2, location=(0.0, 0.0, 0.6))
cube = bpy.context.active_object
mat = bpy.data.materials.new('CubeMat')
bsdf = mat.node_tree.nodes.get('Principled BSDF')
if bsdf:
    bsdf.inputs['Base Color'].default_value = (0.7, 0.2, 0.15, 1.0)
cube.data.materials.append(mat)
# Simple motion so frames differ cleanly
for fr, x in ((0, -0.4), (5, 0.4)):
    cube.location.x = x
    cube.keyframe_insert('location', frame=fr)

light_data = bpy.data.lights.new('Key', type='AREA')
light_data.energy = 180.0
light_obj = bpy.data.objects.new('Key', light_data)
light_obj.location = (3.0, -3.0, 4.0)
scene.collection.objects.link(light_obj)
{img_block}
bpy.ops.wm.save_as_mainfile(filepath={str(target_blend)!r}, {save_kw})
""",
        encoding="utf-8",
    )
    try:
        blender_runtime.run_managed(
            builder,
            [],
            project_dir=target_blend.parent,
            job_id="build_seq_fixture",
            executable=exe,
            cwd=ROOT,
            log_path=target_blend.parent / "_build_fixture.log",
        )
    finally:
        builder.unlink(missing_ok=True)
        (target_blend.parent / "_build_fixture.log").unlink(missing_ok=True)


def _exrs_to_float_arrays(exr_files: list[Path], out_dir: Path) -> list[np.ndarray]:
    exe = blender_runtime.executable_identity(_blender_exe())["executable"]
    out_dir.mkdir(parents=True, exist_ok=True)
    job = out_dir / "_conv_job.json"
    rec = out_dir / "_conv_rec.json"
    job.write_text(
        json.dumps(
            {
                "mode": "exr_to_srgb_png",
                "exr_files": [str(p) for p in exr_files],
                "out_dir": str(out_dir / "pngs"),
                "view_transform": "AgX",
                "look": "None",
                "exposure": 0.0,
            }
        ),
        encoding="utf-8",
    )
    blender_runtime.run_managed(
        sr.BUNDLE_WORKER,
        [str(job), str(rec)],
        project_dir=out_dir,
        job_id="conv_split_equiv",
        executable=exe,
        cwd=ROOT,
        log_path=out_dir / "_conv.log",
    )
    arrs = []
    for idx in range(len(exr_files)):
        with Image.open(out_dir / "pngs" / f"frame_{idx:06d}.png") as im:
            arrs.append(np.asarray(im.convert("RGB"), dtype=np.float64) / 255.0)
    return arrs


class FakeRemoteTransport:
    """In-memory RemoteGPUTransport test double."""

    def __init__(self) -> None:
        self.uploads = 0
        self._jobs: dict[str, sr.JobStatus] = {}
        self._by_key: dict[str, str] = {}

    def upload_bundle(self, bundle_dir: Path, idempotency_key: str) -> str:
        self.uploads += 1
        jid = f"job-{self.uploads}"
        st = sr.JobStatus(job_id=jid, idempotency_key=idempotency_key, state="running", message="queued")
        self._jobs[jid] = st
        self._by_key[idempotency_key] = jid
        return jid

    def status(self, job_id: str) -> sr.JobStatus:
        return self._jobs[job_id]

    def download_outputs(self, job_id: str, dest_dir: Path) -> list[Path]:
        dest_dir.mkdir(parents=True, exist_ok=True)
        out = dest_dir / f"{job_id}_done.txt"
        out.write_text("ok", encoding="utf-8")
        return [out]

    def reconcile(self, idempotency_key: str) -> sr.JobStatus | None:
        jid = self._by_key.get(idempotency_key)
        return self._jobs.get(jid) if jid else None

    def mark_completed(self, job_id: str) -> None:
        old = self._jobs[job_id]
        self._jobs[job_id] = sr.JobStatus(job_id=job_id, idempotency_key=old.idempotency_key, state="completed", message="done")


class SequenceRunnerProtocolTests(unittest.TestCase):
    def test_remote_gpu_transport_protocol_and_reconciliation(self) -> None:
        transport = FakeRemoteTransport()
        self.assertIsInstance(transport, sr.RemoteGPUTransport)
        with tempfile.TemporaryDirectory(prefix="p11_remote_") as td:
            proj = Path(td) / "proj"
            bdir = Path(td) / "bundle"
            bdir.mkdir()
            snap = project_state.ProjectSnapshot(project_id="remote_test")
            project_state.save_snapshot(proj, snap)
            (bdir / "manifest.json").write_text(json.dumps({"idempotency_key": "idem-abc-123"}), encoding="utf-8")

            r1 = sr.submit_or_reconcile_remote(proj, bdir, transport)
            self.assertTrue(r1["uploaded"])
            self.assertEqual(transport.uploads, 1)
            self.assertEqual(r1["pending_remote_jobs"], 1)

            # Second submit reconciles without duplicate upload_bundle()
            r2 = sr.submit_or_reconcile_remote(proj, bdir, transport)
            self.assertFalse(r2["uploaded"])
            self.assertEqual(transport.uploads, 1)
            self.assertEqual(r2["pending_remote_jobs"], 1)

            transport.mark_completed(r1["job_id"])
            r3 = sr.submit_or_reconcile_remote(proj, bdir, transport, dest_dir=Path(td) / "dl")
            self.assertFalse(r3["uploaded"])
            self.assertEqual(transport.uploads, 1)
            self.assertEqual(r3["pending_remote_jobs"], 0)
            self.assertEqual(len(r3["downloaded"]), 1)

    def test_split_equivalence_requires_preroll_for_taa_blur(self) -> None:
        a = [np.zeros((10, 10, 3), dtype=np.float64)]
        with self.assertRaises(ValueError):
            sr.verify_split_equivalence(a, a, taa_or_blur=True, preroll_frames=1)
        ok = sr.verify_split_equivalence(a, a, taa_or_blur=True, preroll_frames=2)
        self.assertTrue(ok["passed"])


@unittest.skipUnless(_blender_exe() is not None, "Blender 5.3.1 required for live ShotRenderBundle tests")
class SequenceRunnerLiveBlenderTests(unittest.TestCase):
    def test_bundle_package_relocate_negative_audits_and_diag_rejection(self) -> None:
        with tempfile.TemporaryDirectory(prefix="p11_bundle_") as td:
            tdir = Path(td)
            src_dir = tdir / "src"
            src_dir.mkdir()
            tex = src_dir / "tex.png"
            Image.new("RGB", (16, 16), (90, 140, 200)).save(tex)
            blend = src_dir / "source.blend"
            _build_fixture_blend(blend, external_img=None)
            cache_file = src_dir / "frame_0001.vdb"
            cache_file.write_bytes(b"VDB-FIXTURE-DATA")

            # Diagnostic camera rejected
            with self.assertRaises(ValueError):
                sr.package_shot_bundle(
                    tdir / "bad_cam",
                    shot_id="sh_diag",
                    source_blend=blend,
                    frame_start=0,
                    frame_end=2,
                    fps="24/1",
                    resolution=[160, 90],
                    camera_ref="CAM_DIAG_TURNTABLE",
                    render_profile={"engine": "CYCLES", "samples": 4},
                )

            # Valid bundle packaging + relocation
            bdir = tdir / "orig_bundle"
            man = sr.package_shot_bundle(
                bdir,
                shot_id="sh01",
                source_blend=blend,
                frame_start=0,
                frame_end=2,
                fps="24/1",
                resolution=[160, 90],
                camera_ref="CAM_PROD_01",
                render_profile={"engine": "CYCLES", "samples": 4, "output_format": "OPEN_EXR_MULTILAYER", "exr_depth": "16", "exr_codec": "ZIP"},
                caches={"sim01": [cache_file]},
                shot_seed=101,
            )
            self.assertTrue((bdir / "shot.blend").is_file())
            self.assertTrue((bdir / "manifest.json").is_file())
            self.assertTrue((bdir / "resume.json").is_file())
            self.assertTrue((bdir / "caches" / "sim01" / "frame_0001.vdb").is_file())
            self.assertTrue((bdir / "masters" / "exr").is_dir())

            relocated = tdir / "relocated_bundle"
            shutil.copytree(bdir, relocated)
            shutil.rmtree(bdir)
            vrep = sr.verify_bundle_relocatable(relocated, run_blender_audit=True)
            self.assertTrue(vrep["ok"])
            self.assertEqual(vrep["absolute_or_escaping_paths"], 0)
            self.assertEqual(vrep["input_manifest_sha256"], man["input_manifest_sha256"])
            self.assertEqual(vrep["idempotency_key"], man["idempotency_key"])

            # Symlink inside bundle fails closed
            sym = relocated / "bad_link"
            sym.symlink_to(tex)
            with self.assertRaises(PathSafetyError):
                sr.verify_bundle_relocatable(relocated, run_blender_audit=False)
            sym.unlink()

            # Injected external absolute path datablock fails closed
            abs_blend = src_dir / "abs_path.blend"
            _build_fixture_blend(abs_blend, external_img=tex)
            # Copy directly into a temp bundle without make_paths_relative
            bad_bdir = tdir / "abs_bundle"
            bad_bdir.mkdir()
            shutil.copy2(abs_blend, bad_bdir / "shot.blend")
            b_digest, b_ver = sr.compute_blender_digest()
            b_sha = sha256_file(bad_bdir / "shot.blend")
            canon = {
                "blend_file": "shot.blend",
                "blend_sha256": b_sha,
                "blender_digest": b_digest,
                "caches": {},
                "camera_ref": "CAM_PROD_01",
                "edl_slice": None,
                "fps": "24/1",
                "frame_end": 2,
                "frame_start": 0,
                "render_profile": {"engine": "CYCLES", "samples": 4},
                "resolution": [160, 90],
                "shot_id": "sh_abs",
                "shot_seed": 0,
                "vfx_graph_sha256": None,
            }
            in_sha = sr.compute_input_manifest_sha256(canon)
            ikey = sr.compute_idempotency_key("sh_abs", 0, 2, in_sha)
            (bad_bdir / "manifest.json").write_text(
                json.dumps(
                    {
                        **canon,
                        "schema": sr.BUNDLE_MANIFEST_SCHEMA,
                        "blender_version": b_ver,
                        "input_manifest_sha256": in_sha,
                        "idempotency_key": ikey,
                    }
                ),
                encoding="utf-8",
            )
            with self.assertRaises((SubprocessFailureError, PathSafetyError)):
                sr.verify_bundle_relocatable(bad_bdir, run_blender_audit=True)

    def test_sigkill_resume_and_exr_to_bt709_mp4_encode(self) -> None:
        with tempfile.TemporaryDirectory(prefix="p11_sigkill_") as td:
            tdir = Path(td)
            blend = tdir / "source.blend"
            _build_fixture_blend(blend)
            bdir = tdir / "bundle"
            sr.package_shot_bundle(
                bdir,
                shot_id="sh_kill",
                source_blend=blend,
                frame_start=0,
                frame_end=6,
                fps="24/1",
                resolution=[160, 90],
                camera_ref="CAM_PROD_01",
                render_profile={"engine": "CYCLES", "samples": 8, "output_format": "OPEN_EXR_MULTILAYER", "exr_depth": "16", "exr_codec": "ZIP"},
                shot_seed=777,
            )

            # Spawn run_shot_bundle in its own process group so SIGKILL kills child + Blender worker
            code = f"import sys; sys.path.insert(0, {str(ROOT)!r}); from production_engine.runtime import sequence_runner as sr; sr.run_shot_bundle({str(bdir)!r}, allow_cpu_fallback=True, device_preference=['CPU'])"
            proc = subprocess.Popen(
                [sys.executable, "-c", code],
                start_new_session=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=dict(os.environ),
            )
            killed = False
            resume_path = bdir / "resume.json"
            deadline = time.monotonic() + 120.0
            try:
                while time.monotonic() < deadline:
                    if proc.poll() is not None:
                        break
                    if resume_path.is_file():
                        try:
                            rdoc = read_json_strict(resume_path)
                            done_count = sum(1 for v in (rdoc.get("frames") or {}).values() if v.get("state") == "done")
                            if done_count >= 3:
                                os.killpg(proc.pid, signal.SIGKILL)
                                killed = True
                                break
                        except Exception:
                            pass
                    time.sleep(0.05)
                proc.wait(timeout=15)
            finally:
                if proc.stdout is not None:
                    proc.stdout.close()
                if proc.stderr is not None:
                    proc.stderr.close()
            self.assertTrue(killed, "Failed to interrupt bundle render at 50% (3/6 frames) with SIGKILL")

            rdoc_mid = read_json_strict(resume_path)
            pre_shas = {k: v["sha256"] for k, v in (rdoc_mid.get("frames") or {}).items() if v.get("state") == "done"}
            self.assertGreaterEqual(len(pre_shas), 3)

            # Resume and assert byte-exact reuse of pre-SIGKILL completed frames
            res = sr.run_shot_bundle(bdir, allow_cpu_fallback=True, device_preference=["CPU"])
            self.assertEqual(res["total_frames"], 6)
            self.assertGreaterEqual(res["reused_frames"], len(pre_shas))
            self.assertLessEqual(res["rendered_frames"], 6 - len(pre_shas))
            for k, old_sha in pre_shas.items():
                self.assertEqual(res["frame_sha256"][k], old_sha, f"Frame {k} was not byte-exact reused")

            exrs = sorted((bdir / "masters" / "exr").glob("*.exr"))
            self.assertEqual(len(exrs), 6)
            for ep in exrs:
                hdr = sr.validate_exr_frame(ep, expected_size=[160, 90], check_finite=True)
                self.assertTrue(len(hdr["channels"]) >= 4)

            # Encode EXRs -> AgX sRGB -> Rec.709 MP4 with exact 6-frame 48 kHz WAV
            wav = tdir / "audio_6f.wav"
            n_samp = 6 * 48000 // 24
            t = np.arange(n_samp) / 48000.0
            sf.write(wav, np.c_[0.2 * np.sin(2 * np.pi * 440 * t), 0.2 * np.sin(2 * np.pi * 440 * t)], 48000)
            mp4 = bdir / "masters" / "preview.mp4"
            enc = sr.encode_exr_sequence_to_mp4(exrs, mp4, fps="24/1", audio_wav=wav)
            self.assertTrue(mp4.is_file())
            self.assertEqual(enc["frames"], 6)
            self.assertEqual(enc["color_space"], "bt709")
            self.assertEqual(enc["color_primaries"], "bt709")
            self.assertEqual(enc["color_transfer"], "bt709")
            self.assertLessEqual(enc["av_duration_delta_frames"], 0.5)
            # Confirm decoded video is non-black
            raw = subprocess.run(
                ["ffmpeg", "-v", "error", "-i", str(mp4), "-vframes", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                check=True,
                capture_output=True,
            ).stdout
            arr = np.frombuffer(raw, dtype=np.uint8).reshape(90, 160, 3)
            self.assertGreater(float(arr.mean()), 10.0)

            # CLI smoke: production_studio.py --json render sequence --bundle (reuses all 6 done frames)
            cli = subprocess.run(
                [sys.executable, str(ROOT / "production_studio.py"), "--json", "render", "sequence", "dummy", "--bundle", str(bdir), "--allow-cpu-fallback"],
                cwd=ROOT,
                check=True,
                capture_output=True,
                text=True,
            )
            payload = json.loads(cli.stdout)
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["data"]["reused_frames"], 6)

    def test_shot_split_vs_continuous_equivalence_and_audio_mix_cli(self) -> None:
        with tempfile.TemporaryDirectory(prefix="p11_split_") as td:
            tdir = Path(td)
            blend = tdir / "source.blend"
            _build_fixture_blend(blend)
            prof = {"engine": "CYCLES", "samples": 4, "output_format": "OPEN_EXR_MULTILAYER", "exr_depth": "16", "exr_codec": "ZIP"}

            b_cont = tdir / "cont"
            sr.package_shot_bundle(b_cont, shot_id="sh_eq", source_blend=blend, frame_start=0, frame_end=4, fps="24/1", resolution=[160, 90], camera_ref="CAM_PROD_01", render_profile=prof, shot_seed=1337)
            sr.run_shot_bundle(b_cont, allow_cpu_fallback=True, device_preference=["CPU"])

            b_s1 = tdir / "split_0_2"
            b_s2 = tdir / "split_2_4"
            sr.package_shot_bundle(b_s1, shot_id="sh_eq", source_blend=blend, frame_start=0, frame_end=2, fps="24/1", resolution=[160, 90], camera_ref="CAM_PROD_01", render_profile=prof, shot_seed=1337)
            sr.package_shot_bundle(b_s2, shot_id="sh_eq", source_blend=blend, frame_start=2, frame_end=4, fps="24/1", resolution=[160, 90], camera_ref="CAM_PROD_01", render_profile=prof, shot_seed=1337)
            sr.run_shot_bundle(b_s1, allow_cpu_fallback=True, device_preference=["CPU"])
            sr.run_shot_bundle(b_s2, allow_cpu_fallback=True, device_preference=["CPU"])

            cont_exrs = sorted((b_cont / "masters" / "exr").glob("*.exr"))
            split_exrs = sorted((b_s1 / "masters" / "exr").glob("*.exr")) + sorted((b_s2 / "masters" / "exr").glob("*.exr"))
            cont_arrs = _exrs_to_float_arrays(cont_exrs, tdir / "conv_c")
            split_arrs = _exrs_to_float_arrays(split_exrs, tdir / "conv_s")
            eq = sr.verify_split_equivalence(cont_arrs, split_arrs, taa_or_blur=False)
            self.assertTrue(eq["passed"], f"Split equivalence failed: {eq}")
            self.assertLessEqual(eq["max_mae"], 1e-4)

            # CLI smoke: production_studio.py --json audio mix --cues --out --base-dir
            vo = tdir / "vo.wav"
            rng = np.random.default_rng(1)
            n = 96000
            t = np.arange(n) / 48000.0
            sf.write(vo, (0.1 * np.sin(2 * np.pi * 300 * t) + 0.03 * rng.normal(size=n)).astype(np.float32), 48000)
            cues_path = tdir / "cues.json"
            cues_path.write_text(
                json.dumps(
                    {
                        "schema": "audio-cues/v1",
                        "clock": {"fps_num": 24, "fps_den": 1, "total_frames": 48, "sample_rate": 48000, "total_samples": 96000},
                        "voice_consent_manifest": [{"speaker_id": "s", "source_type": "synthetic", "consent_ref": "c", "rights": "r", "license": "MIT"}],
                        "dialogue": [{"speaker_id": "s", "file": "vo.wav", "start_sample": 0, "gain_db": 0.0, "pan": 0.0}],
                        "foley": [],
                        "vfx_cues": [],
                        "bridges": [],
                        "music": None,
                        "ambience": [],
                        "sidechain_ducking": {"attack_ms": 15.0, "release_ms": 220.0, "depth_db": -12.0, "threshold_db": -28.0},
                        "silence_spans": [],
                        "captions": {"format": "srt", "style_profile_ref": "sub_clean_v1", "cues": []},
                    }
                ),
                encoding="utf-8",
            )
            out_wav = tdir / "cli_master.wav"
            cli = subprocess.run(
                [sys.executable, str(ROOT / "production_studio.py"), "--json", "audio", "mix", "--cues", str(cues_path), "--out", str(out_wav), "--base-dir", str(tdir)],
                cwd=ROOT,
                check=True,
                capture_output=True,
                text=True,
            )
            payload = json.loads(cli.stdout)
            self.assertTrue(payload["ok"])
            self.assertTrue(out_wav.is_file())
            self.assertEqual(payload["data"]["pcm_check"]["drift_samples"], 0)


if __name__ == "__main__":
    unittest.main()
