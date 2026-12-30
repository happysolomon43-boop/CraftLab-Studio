"""P13.1 (P13-T22/T23): locked takes, linked-gain mastering, limiter proof and A/V parity."""
from __future__ import annotations

import hashlib
import json
import math
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from studio_core import wire  # noqa: E402
from studio_core.io import GateFailureError, IntegrityError, SchemaError  # noqa: E402

try:
    import soundfile as sf

    from audio_tools import linked_master as LM
except ImportError:  # pragma: no cover
    sf = LM = None

SR = 48_000
FPS = (24000, 1001)
HAVE_FFMPEG = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))


def _tone(seconds, freqs, amp, *, seed=0, syllables=0.0):
    """Invented material: harmonics with an optional syllable-like envelope and a little noise."""
    t = np.arange(int(seconds * SR)) / SR
    x = sum(np.sin(2 * np.pi * f * t + i) / (i + 1) for i, f in enumerate(freqs))
    x += 0.03 * np.random.default_rng(seed).standard_normal(len(t))
    if syllables:
        x *= 0.15 + 0.85 * np.clip(np.sin(2 * np.pi * syllables * t), 0, 1) ** 0.5
    ramp = min(len(t) // 2, 240)
    x[:ramp] *= np.linspace(0, 1, ramp)
    x[-ramp:] *= np.linspace(1, 0, ramp)
    return amp * x / np.max(np.abs(x))


def _write(base, name, data, rate=SR):
    path = base / name
    path.parent.mkdir(parents=True, exist_ok=True)
    sf.write(str(path), data, rate, subtype="PCM_24")
    return {"path": name, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}


def _mix(base, kind="dialogue", frames=120):
    samples = wire.samples_for(frames, FPS)
    spec = {"schema": LM.SCHEMA_MIX, "fps": list(FPS), "frames": frames, "takes": [], "cues": []}

    def cue(cid, bus, data, at, **extra):
        spec["cues"].append({"id": cid, "bus": bus, **_write(base, f"sfx/{cid}.wav", data), "start_sample": at, **extra})

    if kind == "dialogue":
        for i, at in enumerate((0.3, 2.4)):
            spec["takes"].append({"id": f"take{i}", **_write(base, f"takes/{i}.wav", _tone(
                1.6, (180 + 40 * i, 360, 540), 0.5, seed=i, syllables=4.0)), "start_sample": int(at * SR)})
        cue("bed", "music", _tone(samples / SR, (220, 277, 330), 0.25, seed=5), 0, fade_in_ms=200, fade_out_ms=300)
        cue("step", "foley", _tone(0.05, (900, 1700), 0.3, seed=7), int(1.1 * SR))
        cue("air", "ambience", _tone(samples / SR, (90,), 0.02, seed=8), 0)
        spec["ducking"] = {"duck_db": -9, "attack_ms": 30, "release_ms": 250}
        spec["dropouts"] = [{"start_sample": int(2.0 * SR), "end_sample": int(2.2 * SR), "fade_ms": 10}]
        ir = np.zeros(4800)
        ir[[0, 700, 1900, 4100]] = (0.0, 0.5, 0.3, 0.15)
        room = _write(base, "ir/room.wav", ir)
        spec["room"] = {"ir_path": room["path"], "sha256": room["sha256"], "wet_db": -14}
    elif kind == "wordless":
        cue("wind", "ambience", _tone(samples / SR, (70, 140), 0.1, seed=2), 0)
        for i in range(6):
            cue(f"hit{i}", "vfx", _tone(0.12, (120, 2400), 0.6, seed=i), int((0.4 + 0.7 * i) * SR))
    else:  # music heavy, stereo and 44.1 kHz sources
        stereo = np.stack([_tone(samples / SR, (110, 220, 440, 880), 0.9, seed=3),
                           _tone(samples / SR, (165, 330, 660), 0.9, seed=4)], axis=1)
        cue("score", "music", stereo, 0)
        spec["cues"].append({"id": "crash", "bus": "vfx", "start_sample": SR, "pan": 0.5,
                             **_write(base, "sfx/crash.wav", _tone(0.5, (3000,), 0.5, seed=9)[::1], 44100)})
    return spec


def _frames(folder, count, cut, size=(64, 36)):
    from PIL import Image

    folder.mkdir(parents=True, exist_ok=True)
    yy, xx = np.mgrid[0:size[1], 0:size[0]]
    for i in range(count):
        base = np.array((200, 80, 40) if i < cut else (30, 90, 200), np.float64)
        shade = (xx / size[0] * 40 + yy / size[1] * 20 + i % 7)[..., None]
        Image.fromarray(np.clip(base + shade, 0, 255).astype(np.uint8)).save(folder / f"frame_{i:06d}.png")


@unittest.skipUnless(LM, "needs soundfile and scipy")
class _Case(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name)


class LimiterTests(_Case):
    def test_gain_never_exceeds_the_ceiling_ratio_and_backends_agree(self):
        rng = np.random.default_rng(1)
        ratio = np.ones(40_000)
        spikes = rng.integers(0, len(ratio), 300)
        ratio[spikes] = rng.uniform(0.05, 0.99, len(spikes))
        ratio[0], ratio[-1], ratio[20_000:20_010] = 0.3, 0.2, 0.0
        fallback = LM.limiter(ratio, backend="numpy")
        self.assertTrue(np.all(fallback <= ratio))
        self.assertTrue(np.all(fallback >= 0))
        # released gain recovers slowly and never jumps up
        self.assertLess(np.max(np.diff(fallback[spikes.max() + 1:-300]), initial=0.0), 1e-3)
        if LM._compiled() is None:
            self.skipTest("no C compiler")
        native = LM.limiter(ratio, backend="c")
        self.assertTrue(np.all(native <= ratio))
        np.testing.assert_allclose(native, fallback, atol=1e-9)

    def test_loudness_matches_ffmpeg(self):
        if not HAVE_FFMPEG:
            self.skipTest("ffmpeg missing")
        from audio_tools.master import audit_loudness_ebur128

        signal = np.repeat(_tone(5, (300, 1000, 4000), 0.4, syllables=1.5)[:, None], 2, axis=1)
        LM.write_pcm24(self.tmp / "a.wav", signal)
        measured = audit_loudness_ebur128(self.tmp / "a.wav")["integrated_lufs"]
        self.assertAlmostEqual(LM.integrated_loudness(signal), measured, delta=0.1)


class TakeGuardTests(_Case):
    def test_mutating_modules_are_unimportable_even_when_already_loaded(self):
        import audio_tools.expression as before

        with LM.take_guard():
            for statement in ("import audio_tools.expression", "from audio_tools import expression",
                              "import audio_tools.make_voice", "import edge_tts"):
                with self.assertRaises(LM.TakeMutationError) as caught:
                    exec(statement, {})
                self.assertEqual(caught.exception.code, "ERR_TAKE_MUTATION")
        import audio_tools.expression as after

        self.assertIs(before, after)

    def test_takes_are_rate_digest_and_length_locked(self):
        spec = _mix(self.tmp)
        wrong = dict(spec, takes=[{**spec["takes"][0], **_write(self.tmp, "takes/r.wav", _tone(1, (200,), 0.3), 44100)}])
        with self.assertRaises(SchemaError) as caught:
            LM.build_buses(wrong, self.tmp)
        self.assertEqual(caught.exception.code, "ERR_TAKE_RATE")
        late = dict(spec, takes=[{**spec["takes"][0], "start_sample": wire.samples_for(120, FPS) - 100}])
        with self.assertRaises(SchemaError) as caught:
            LM.build_buses(late, self.tmp)
        self.assertEqual(caught.exception.code, "ERR_TAKE_OVERRUN")
        (self.tmp / "takes/0.wav").write_bytes((self.tmp / "takes/1.wav").read_bytes())
        with self.assertRaises(IntegrityError):
            LM.build_buses(spec, self.tmp)

    def test_closed_schema(self):
        spec = _mix(self.tmp)
        for bad in ({**spec, "extra": 1}, {**spec, "cues": [{**spec["cues"][0], "bus": "dialogue"}]},
                    {**spec, "dropouts": [{"start_sample": 0, "end_sample": 10, "fade_ms": 50}]}):
            with self.assertRaises(SchemaError):
                LM.validate_mix(bad)

    def test_buses_duck_drop_and_keep_room_off_dialogue(self):
        spec = _mix(self.tmp)
        buses, takes, _ = LM.build_buses(spec, self.tmp)
        np.testing.assert_array_equal(buses["dialogue"], takes)
        drop = spec["dropouts"][0]
        self.assertEqual(np.abs(buses["music"][drop["start_sample"]:drop["end_sample"]]).max(), 0.0)
        speaking = np.sqrt(np.mean(buses["music"][int(1.0 * SR):int(1.5 * SR)] ** 2))
        between = np.sqrt(np.mean(buses["music"][int(4.3 * SR):int(4.6 * SR)] ** 2))
        self.assertAlmostEqual(20 * math.log10(speaking / between), -9, delta=1.0)
        dry = LM.build_buses({k: v for k, v in spec.items() if k != "room"}, self.tmp)[0]
        self.assertGreater(np.abs(buses["ambience"] - dry["ambience"]).max(), 1e-3)


@unittest.skipUnless(HAVE_FFMPEG, "needs ffmpeg")
class MasterTests(_Case):
    def render(self, kind="dialogue", **kwargs):
        spec = _mix(self.tmp, kind)
        return spec, LM.render_linked_master(spec, self.tmp, self.tmp / "out", **kwargs)

    def test_t22_stems_sum_to_master_and_takes_are_recoverable(self):
        spec, report = self.render()
        check = report["verification"]
        self.assertTrue(check["ok"], check)
        self.assertLessEqual(check["pcm_residual"], 2e-6)
        self.assertLessEqual(check["float_residual"], 1e-6)
        self.assertLessEqual(check["take_residual"], 1e-6)

        foley = self.tmp / "out/stems/foley.wav"
        data, _ = sf.read(str(foley), dtype="float64")
        quiet = data * 0.0
        quiet[SR:SR + 2400] = 10 ** (-45 / 20)
        for tampered in (data * 0.0, data + quiet):  # drop, or add, a -45 dBFS foley element
            LM.write_float32(foley, tampered)
            broken = LM.verify_linked_master(spec, self.tmp, self.tmp / "out")
            self.assertFalse(broken["ok"])
            self.assertGreater(broken["pcm_residual"], 2e-6)

    def test_deterministic_bytes_across_runs_and_backends(self):
        spec, first = self.render()
        second = LM.render_linked_master(spec, self.tmp, self.tmp / "again")
        self.assertEqual(first["files"], second["files"])
        if first["limiter_backend"] == "c99":
            third = LM.render_linked_master(spec, self.tmp, self.tmp / "numpy", backend="numpy")
            a, _ = sf.read(str(self.tmp / "out/master.wav"))
            b, _ = sf.read(str(self.tmp / "numpy/master.wav"))
            self.assertLess(np.abs(a - b).max(), 3e-7)
            self.assertEqual(third["limiter_backend"], "numpy")

    def test_short_material_is_limited_but_not_normalised(self):
        spec = _mix(self.tmp, "wordless", frames=48)
        spec["cues"] = [c for c in spec["cues"] if c["start_sample"] < wire.samples_for(48, FPS)]
        report = LM.render_linked_master(spec, self.tmp, self.tmp / "out")
        self.assertEqual(report["loudness_flag"], "short_or_silent")
        self.assertLessEqual(report["verification"]["true_peak_dbtp"], -1.0)

    def test_excessive_limiting_names_the_time_and_stem(self):
        spec = _mix(self.tmp, "wordless")
        spec["cues"].append({"id": "bang", "bus": "vfx", "start_sample": 2 * SR, "gain_db": 18,
                             **_write(self.tmp, "sfx/bang.wav", _tone(0.01, (1500,), 0.99))})
        with self.assertRaises(GateFailureError) as caught:
            LM.render_linked_master(spec, self.tmp, self.tmp / "out")
        self.assertEqual(caught.exception.code, "ERR_LIMITER_GR")
        failure = caught.exception.details["failures"][-1]
        self.assertEqual(failure["loudest_stem"], "vfx")
        self.assertTrue(failure["at"].startswith("00:02."), failure)

    def test_t23_dialogue_wordless_and_music_fixtures_pass_delivery_and_parity(self):
        for kind in ("dialogue", "wordless", "music"):
            with self.subTest(kind=kind):
                base = self.tmp / kind
                spec = _mix(base, kind)
                report = LM.render_linked_master(spec, base, base / "out")
                check = report["verification"]
                self.assertAlmostEqual(check["lufs"], -14.0, delta=0.5)
                self.assertLessEqual(check["true_peak_dbtp"], -1.0)
                self.assertEqual(check["samples"], wire.samples_for(spec["frames"], FPS))
                _frames(base / "frames", spec["frames"], cut=60)
                film = LM.mux_film(base / "frames", base / "out/master.wav", base / "film.mp4",
                                   fps=FPS, frames=spec["frames"])
                parity = LM.verify_av_parity(film, base / "frames", base / "out/master.wav", fps=FPS,
                                             frames=spec["frames"], cuts=[60])
                self.assertTrue(parity["ok"], parity)
                self.assertLessEqual(abs(parity["lag_samples"]), 48)
                self.assertEqual(parity["frames_decoded"], spec["frames"])

    def test_parity_catches_wrong_picture_and_late_audio(self):
        spec, _ = self.render()
        out = self.tmp / "out"
        _frames(self.tmp / "frames", spec["frames"], cut=60)
        film = LM.mux_film(self.tmp / "frames", out / "master.wav", self.tmp / "film.mp4", fps=FPS,
                           frames=spec["frames"])
        _frames(self.tmp / "other", spec["frames"], cut=61)
        wrong = LM.verify_av_parity(film, self.tmp / "other", out / "master.wav", fps=FPS, frames=spec["frames"],
                                    cuts=[60])
        self.assertEqual(wrong["cut_frames_mismatched"], [60])
        self.assertFalse(wrong["ok"])
        late = self.tmp / "late.mp4"
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", str(film), "-itsoffset", "0.01", "-i",
                        str(out / "master.wav"), "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-af",
                        "adelay=480S:all=1", "-c:a", "aac", "-b:a", "320k", str(late)], check=True)
        shifted = LM.verify_av_parity(late, self.tmp / "frames", out / "master.wav", fps=FPS, frames=spec["frames"])
        self.assertGreater(abs(shifted["lag_samples"]), 48)
        self.assertFalse(shifted["ok"])

    def test_cli_audio_mix_linked_gain(self):
        spec = _mix(self.tmp)
        (self.tmp / "mix.json").write_text(json.dumps(spec))
        run = subprocess.run([sys.executable, str(ROOT / "production_studio.py"), "audio", "mix", "--linked-gain",
                              "--cues", str(self.tmp / "mix.json"), "--base-dir", str(self.tmp),
                              "--out", str(self.tmp / "cli"), "--json"], capture_output=True, text=True, cwd=ROOT)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertTrue((self.tmp / "cli/stems/dialogue.wav").is_file())

    def test_empty_ratio_returns_empty_array(self):
        empty = np.empty(0, dtype=np.float64)
        self.assertEqual(len(LM.limiter(empty, backend="numpy")), 0)
        if LM._compiled() is not None:
            self.assertEqual(len(LM.limiter(empty, backend="c")), 0)

    def test_nested_take_guard_and_assert_unlocked(self):
        LM.assert_take_unlocked("outside")
        with LM.take_guard():
            with LM.take_guard():
                with self.assertRaises(LM.TakeMutationError):
                    LM.assert_take_unlocked("nested")
            # Outer guard is still active after inner exits.
            with self.assertRaises(LM.TakeMutationError):
                LM.assert_take_unlocked("outer")
        LM.assert_take_unlocked("after")
        self.assertFalse(any(isinstance(f, LM._Blocker) for f in sys.meta_path))

    def test_verify_without_ffmpeg_and_accurate_failure_message(self):
        spec, _ = self.render()
        out = self.tmp / "out"
        no_ff = LM.verify_linked_master(spec, self.tmp, out, ffmpeg=None)
        self.assertTrue(no_ff["ok"], no_ff)
        self.assertIsNone(no_ff["lufs"])
        self.assertIsNone(no_ff["true_peak_dbtp"])
        # Corrupt stem length while keeping master_gain.f32 exact length.
        stem = out / "stems/foley.wav"
        data, _ = sf.read(str(stem), dtype="float64")
        LM.write_float32(stem, data[:-10])
        bad = LM.verify_linked_master(spec, self.tmp, out, ffmpeg=None)
        self.assertFalse(bad["ok"])
        self.assertFalse(any("master gain curve length" in msg for msg in bad["failures"]), bad["failures"])

    def test_master_buses_pure_entrypoint(self):
        n = 4 * SR
        buses = {name: np.zeros((n, 2), dtype=np.float64) for name in LM.BUSES}
        buses["music"] = np.repeat(_tone(4.0, (220, 440), 0.15)[:, None], 2, axis=1)
        result = LM.master_buses(buses, backend="numpy")
        summed = sum(result["stems"][name] for name in LM.BUSES)
        np.testing.assert_allclose(summed, result["master"], atol=1e-12)
        self.assertEqual(result["curve"].shape, (n,))


if __name__ == "__main__":
    unittest.main()
