"""Tests for multi-format profiles, EGL/Cycles negotiation, audio-optional gate_render, and roblox_adapter isolation."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import wave

import numpy as np

import blender_runtime
from cinematic_engine import config as cine_config
from production_engine import inventory, time_contracts, workflow
from studio_core.io import EGLUnavailableError, StudioError, write_json_atomic
from studio_core.types import FORMAT_PROFILES, parse_resolution, resolve_format_profile

ROOT = Path(__file__).resolve().parents[2]


def _write_wav(path: Path, samples: int, rate: int = 48000, channels: int = 2) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    pcm = np.zeros((samples, channels), dtype=np.int16)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(pcm.tobytes())


class FormatAndAdapterTests(unittest.TestCase):
    def test_multiformat_profiles_and_4k_8k_resolution(self) -> None:
        for name in ("16:9", "9:16", "1:1", "4:5", "2.39:1"):
            self.assertIn(name, FORMAT_PROFILES)
            prof = resolve_format_profile(name, quality="final")
            self.assertEqual(prof["width"] % 2, 0)
            self.assertEqual(prof["height"] % 2, 0)
            self.assertEqual(prof["pixel_aspect"], [1, 1])
            self.assertIn("title_safe", prof)
            self.assertIn("action_safe", prof)
        self.assertEqual(parse_resolution("3840x2160"), (3840, 2160))
        self.assertEqual(parse_resolution("7680x4320"), (7680, 4320))
        self.assertEqual(cine_config.resolution("3840x2160"), "3840x2160")
        self.assertEqual(cine_config.resolution("7680x4320"), "7680x4320")
        cfg = cine_config.resolve({"final_resolution": "3840x2160"})
        self.assertEqual(cine_config.production_resolution(cfg, "final"), "3840x2160")

    def test_egl_and_cycles_device_negotiation(self) -> None:
        no_egl = {"egl_available": False, "devices": ["CUDA", "CPU"]}
        with self.assertRaises(EGLUnavailableError):
            blender_runtime.negotiate_render_backend("BLENDER_EEVEE_NEXT", host_profile=no_egl)
        ok_egl = blender_runtime.negotiate_render_backend(
            "BLENDER_EEVEE_NEXT",
            host_profile={"egl_available": True, "devices": ["CPU"]},
        )
        self.assertEqual(ok_egl["actual_engine"], "BLENDER_EEVEE_NEXT")
        self.assertEqual(ok_egl["actual_device"], "GPU_EGL")
        cy = blender_runtime.negotiate_render_backend(
            "CYCLES",
            host_profile={"egl_available": False, "devices": ["CPU", "HIP", "OPTIX"]},
        )
        self.assertEqual(cy["actual_engine"], "CYCLES")
        self.assertEqual(cy["actual_device"], "OPTIX")
        with self.assertRaises(RuntimeError):
            blender_runtime.negotiate_render_backend(
                "CYCLES",
                host_profile={"egl_available": False, "devices": ["CPU"]},
                allow_cpu_fallback=False,
            )
        cy_cpu = blender_runtime.negotiate_render_backend(
            "CYCLES",
            host_profile={"egl_available": False, "devices": ["CPU"]},
            allow_cpu_fallback=True,
        )
        self.assertEqual(cy_cpu["actual_device"], "CPU")
        self.assertTrue(cy_cpu["warnings"])

    def test_silent_and_dialogue_gate_render_and_pcm_drift(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            silent_proj = root / "silent"
            silent_proj.mkdir()
            write_json_atomic(
                silent_proj / "production.json",
                {"schema": 1, "mode": "script", "audio_mode": "silent"},
            )
            write_json_atomic(
                silent_proj / "plan.json",
                {"fps": "24/1", "audio_mode": "silent", "audio": None, "duration_frames": 12, "beats": [{"text": ""}]},
            )
            frames = silent_proj / "frames"
            frames.mkdir()
            from PIL import Image

            for i in range(12):
                Image.new("RGB", (160, 90), (20, 40, 60)).save(frames / f"frame_{i:06d}.png")
            silent_clock = time_contracts.FrameClock(fps="24/1", start=0, end=12, audio=None)
            silent_mp4 = silent_proj / "silent.mp4"
            time_contracts.encode_movie(silent_clock, frames, silent_proj, silent_mp4)
            gate_silent = workflow.gate_render(
                silent_proj,
                quality="preview",
                clock=silent_clock,
                media_path=silent_mp4,
                verify_pcm=False,
            )
            self.assertEqual(gate_silent["status"], "passed")

            dlg_proj = root / "dialogue"
            dlg_proj.mkdir()
            write_json_atomic(
                dlg_proj / "production.json",
                {"schema": 1, "mode": "script", "audio_mode": "dialogue"},
            )
            _write_wav(dlg_proj / "audio" / "vo.wav", 24000, rate=48000, channels=2)
            dlg_clock = time_contracts.FrameClock(
                fps="24/1",
                start=0,
                end=12,
                audio={"path": "audio/vo.wav", "start_frame": 0},
            )
            dlg_mp4 = dlg_proj / "dialogue.mp4"
            time_contracts.encode_movie(dlg_clock, frames, dlg_proj, dlg_mp4)
            gate_dlg = workflow.gate_render(
                dlg_proj,
                quality="preview",
                clock=dlg_clock,
                media_path=dlg_mp4,
                verify_pcm=True,
            )
            self.assertEqual(gate_dlg["status"], "passed")
            # Dropped audio stream must fail closed
            gate_dropped = workflow.gate_render(
                dlg_proj,
                quality="preview",
                clock=dlg_clock,
                media_path=silent_mp4,
                verify_pcm=False,
            )
            self.assertEqual(gate_dropped["status"], "failed")

    def test_core_runs_with_roblox_adapter_blocked_by_meta_path(self) -> None:
        script = r"""
import sys, tempfile, json
from pathlib import Path

class _Blocker:
    BLOCKED = ("roblox_adapter", "rbx", "bounce.tools.plan_story", "plan_story")
    def find_spec(self, fullname, path=None, target=None):
        if any(fullname == b or fullname.startswith(b + ".") for b in self.BLOCKED):
            raise ImportError(f"roblox_adapter blocked: {fullname}")
        return None

sys.meta_path.insert(0, _Blocker())
import production_studio
from production_engine import inventory, workflow
from production_engine.runtime import scene_compiler
from reference_engine.runtime import load_scene_plan
from director_engine.creative import atelier
from studio_core.io import write_json_atomic

assert inventory.ADAPTER_REGISTRY.list_adapters() == []
with tempfile.TemporaryDirectory() as td:
    proj = Path(td)
    write_json_atomic(proj / "production.json", {"schema": 1, "mode": "script", "audio_mode": "silent"})
    write_json_atomic(proj / "plan.json", {
        "fps": "24000/1001",
        "audio_mode": "silent",
        "audio": None,
        "duration_frames": 720,
        "beats": [{"text": "", "start_frame": 0, "end_frame": 720}],
    })
    for fmt in ("16:9", "9:16"):
        rev = scene_compiler.compile_scene_revision(
            proj, "sh010", tier="proxy", fps="24000/1001", format_spec=fmt, frame_range=[0, 720]
        )
        assert rev.fps == "24000/1001" and rev.frame_count == 720
    sp = load_scene_plan(proj)
    assert sp.frame_count == 720
    ctx = atelier.source_context(proj)
    assert ctx["clock"]["total_frames"] == 720
    assert workflow.script_clock(proj)[1][0]["end_frame"] == 720
rc = production_studio.main(["asset", "list", "--json"])
assert rc == 0
"""
        env = dict(os.environ)
        env["STUDIO_ADAPTERS"] = ""
        proc = subprocess.run(
            [sys.executable, "-c", script],
            cwd=ROOT,
            env=env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 0, f"stdout:\n{proc.stdout}\nstderr:\n{proc.stderr}")

    def test_positive_studio_adapters_loads_roblox_adapter(self) -> None:
        env = dict(os.environ)
        env["STUDIO_ADAPTERS"] = "roblox_adapter"
        code = """
import json
from production_engine import inventory
loaded = inventory.discover_adapters()
names = [h.name for h in loaded]
h = inventory.ADAPTER_REGISTRY.get("roblox_adapter")
assert h is not None
print(json.dumps({
    "names": names,
    "namespaces": list(h.namespaces),
    "importers": sorted(h.importers.keys()),
    "cli_commands": sorted(h.cli_commands.keys()),
    "metre_per_stud": h.unit_converters["studs_to_metres"](1.0),
}))
"""
        proc = subprocess.run(
            [sys.executable, "-c", code],
            cwd=ROOT,
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        info = json.loads(proc.stdout.strip())
        self.assertEqual(info["names"], ["roblox_adapter"])
        self.assertEqual(info["namespaces"], ["rbx_rig", "rbx_avatar", "rbx_prop"])
        self.assertEqual(info["importers"], ["classic_face", "rbxlx", "rbxm"])
        self.assertEqual(info["cli_commands"], ["build-avatar", "new-character"])
        self.assertAlmostEqual(info["metre_per_stud"], 0.28, places=6)

        help_proc = subprocess.run(
            [sys.executable, str(ROOT / "production_studio.py"), "--help"],
            cwd=ROOT,
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertIn("build-avatar", help_proc.stdout)
        self.assertIn("new-character", help_proc.stdout)


if __name__ == "__main__":
    unittest.main()
