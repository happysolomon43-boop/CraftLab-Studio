"""P12 addendum tests for additive expressive audio craft polish (Assertion #6)."""

from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

import numpy as np
import soundfile as sf

from audio_tools import cues as cues_mod
from audio_tools import expression
from audio_tools import master
from production_engine.verify import smart_verify
from rigging_engine.facial import VOCAL_CHANNELS


class P12ExpressiveAudioTests(unittest.TestCase):
    def test_procedural_stings_deterministic_and_bounded(self) -> None:
        for kind in cues_mod.PROCEDURAL_STING_KINDS:
            with self.subTest(kind=kind):
                a = cues_mod.synthesize_procedural_sting(kind, duration_s=0.25, seed=7)
                b = cues_mod.synthesize_procedural_sting(kind, duration_s=0.25, seed=7)
                self.assertEqual(a.dtype, np.float32)
                self.assertEqual(a.shape, (12000, 2))
                self.assertTrue(np.all(np.isfinite(a)))
                self.assertTrue(np.array_equal(a, b))
                self.assertLessEqual(float(np.max(np.abs(a))), 1.0)
                self.assertGreater(float(np.max(np.abs(a))), 0.0)

    def test_vocal_fx_maps_to_rigging_vocal_channels(self) -> None:
        for fx_kind in cues_mod.VOCAL_FX_KINDS:
            with self.subTest(fx_kind=fx_kind):
                ch = cues_mod.map_vocal_fx_to_facial(fx_kind)
                self.assertIn(ch, VOCAL_CHANNELS)

    def test_vocal_registers_provider_params_and_dsp_transform(self) -> None:
        self.assertEqual(set(cues_mod.VOCAL_REGISTERS), set(expression.VOCAL_REGISTERS.keys()))
        for reg in cues_mod.VOCAL_REGISTERS:
            el = expression.provider_params(reg, "elevenlabs")
            ed = expression.provider_params(reg, "edge")
            self.assertIn("stability", el)
            self.assertIn("style", el)
            self.assertIn("rate", ed)
            self.assertIn("pitch", ed)

        sr = 48000
        t = np.arange(sr // 2, dtype=np.float32) / sr
        tone = 0.25 * np.sin(2.0 * np.pi * 240.0 * t).astype(np.float32)
        for reg in ("deadpan", "whisper", "unhinged_shout"):
            out, cfg = expression.transform(tone, sr, {"emotion": "neutral", "intensity": 0.0, "vocal_register": reg})
            self.assertEqual(len(out), len(tone))
            self.assertEqual(cfg["vocal_register"], reg)
            self.assertTrue(np.all(np.isfinite(out)))
            self.assertLessEqual(float(np.max(np.abs(out))), 0.99)

    def test_offscreen_lpf_attenuates_high_frequencies_and_hard_dropout_zeroes_bed(self) -> None:
        sr = 48000
        dur_s = 2.0
        n = int(dur_s * sr)
        t = np.arange(n, dtype=np.float64) / sr
        # Bright 4 kHz tone for offscreen occlusion LPF test + steady 220 Hz music bed for dropout test
        high_sig = (0.4 * np.sin(2.0 * np.pi * 4000.0 * t)).astype(np.float32)
        bed_sig = (0.3 * np.sin(2.0 * np.pi * 220.0 * t)).astype(np.float32)

        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            sf.write(base / "bright.wav", np.column_stack([high_sig, high_sig]), sr)
            sf.write(base / "bed.wav", np.column_stack([bed_sig, bed_sig]), sr)

            doc_dry = {
                "schema": cues_mod.SCHEMA,
                "fps": 24,
                "sample_rate": sr,
                "duration_frames": 48,
                "voice_consent_manifest": [],
                "sfx_cues": [
                    {
                        "cue_id": "s1",
                        "category": "offscreen_storytelling",
                        "file": "bright.wav",
                        "motivation": "doorway gag",
                        "start_sample": 0,
                        "offscreen": False,
                    }
                ],
                "music_cues": [
                    {
                        "cue_id": "m1",
                        "file": "bed.wav",
                        "start_sample": 0,
                        "end_sample": n,
                        "fade_in_ms": 0.0,
                        "fade_out_ms": 0.0,
                        "gain_db": 0.0,
                        "contrast_mode": "ironic_counterpoint",
                    }
                ],
                "dropout_events": [
                    {"at_sample": 24000, "cut_ms": 5.0, "resume_sample": 48000}
                ],
            }
            doc_occ = dict(doc_dry)
            doc_occ["sfx_cues"] = [
                {
                    "cue_id": "s1",
                    "category": "offscreen_storytelling",
                    "file": "bright.wav",
                    "motivation": "doorway gag",
                    "start_sample": 0,
                    "offscreen": True,
                    "occlusion_lpf_hz": 700.0,
                }
            ]
            from production_engine.time_contracts import TimebaseContract

            clock = TimebaseContract(fps_num=24, fps_den=1, total_frames=48, sample_rate=sr)
            compiled_dry = cues_mod.compile_cues(doc_dry, clock)
            compiled_occ = cues_mod.compile_cues(doc_occ, clock)

            dry_wav = base / "dry.wav"
            occ_wav = base / "occ.wav"
            master.render_pre_master(compiled_dry, base, dry_wav)
            master.render_pre_master(compiled_occ, base, occ_wav)

            y_dry, _ = sf.read(dry_wav, dtype="float32")
            y_occ, _ = sf.read(occ_wav, dtype="float32")

            # Verify high-frequency 4 kHz energy dropped strongly with occlusion_lpf_hz=700 Hz
            seg_dry = y_dry[4800:14400, 0]
            seg_occ = y_occ[4800:14400, 0]
            f_idx = np.argmin(np.abs(np.fft.rfftfreq(len(seg_dry), 1.0 / sr) - 4000.0))
            mag_dry = float(np.abs(np.fft.rfft(seg_dry)[f_idx]))
            mag_occ = float(np.abs(np.fft.rfft(seg_occ)[f_idx]))
            self.assertLess(mag_occ, mag_dry * 0.25)

            # Verify hard dropout zeroed bed inside [24000 + cut, 48000)
            drop_slice = y_occ[26000:46000, 0]
            f_bed = np.argmin(np.abs(np.fft.rfftfreq(len(drop_slice), 1.0 / sr) - 220.0))
            mag_bed_drop = float(np.abs(np.fft.rfft(drop_slice)[f_bed]))
            live_slice = y_occ[56000:76000, 0]
            mag_bed_live = float(np.abs(np.fft.rfft(live_slice)[f_bed]))
            self.assertLess(mag_bed_drop, mag_bed_live * 0.02)

    def test_verify_expressive_audio_honors_ironic_counterpoint_and_catches_defects(self) -> None:
        good_cues = {
            "fps": 24,
            "sample_rate": 48000,
            "duration_s": 60.0,
            "sfx_cues": [
                {
                    "cue_id": "bleep_1",
                    "category": "censor_bleep",
                    "motivation": "comic bleep",
                    "start_sample": 48000,
                    "target_frame": 24,
                    "offscreen": False,
                },
                {
                    "cue_id": "thump_bg",
                    "category": "offscreen_storytelling",
                    "motivation": "behind door",
                    "start_sample": 96000,
                    "offscreen": True,
                    "occlusion_lpf_hz": 800.0,
                },
            ],
            "music_cues": [{"cue_id": "waltz", "contrast_mode": "ironic_counterpoint"}],
            "dropout_events": [{"at_sample": 144000, "cut_ms": 8.0}],
            "sfx_restraint_budget": {"max_per_min": 10.0, "max_non_diegetic_ratio": 0.6},
        }
        res_ok = smart_verify.verify_expressive_audio(
            good_cues,
            master_report={"true_peak_dbfs": -1.2},
            cut_frames=(24,),
        )
        self.assertTrue(res_ok["ok"], msg=str(res_ok))
        self.assertFalse(res_ok["tone_mismatch_flagged"])
        self.assertIn("ironic_counterpoint", res_ok["honored_contrast_modes"])

        bad_cues = {
            "fps": 24,
            "sample_rate": 48000,
            "duration_s": 10.0,
            "sfx_cues": [
                {"cue_id": "late_sting", "category": "comic_sting", "start_sample": 20000, "target_frame": 24},
                {"cue_id": "bad_occ", "category": "offscreen_storytelling", "offscreen": True},
                {"cue_id": "spam_1", "category": "censor_bleep", "start_sample": 0},
            ],
            "dropout_events": [{"at_sample": 48000, "cut_ms": 40.0}],
            "sfx_restraint_budget": {"max_per_min": 6.0, "max_non_diegetic_ratio": 0.4},
        }
        res_bad = smart_verify.verify_expressive_audio(bad_cues, master_report={"true_peak_dbfs": 0.4})
        self.assertFalse(res_bad["ok"])
        checks = {v["check"] for v in res_bad["violations"]}
        self.assertTrue(
            {"frame_lock", "offscreen_occlusion_lpf", "dropout_cut_ms", "shout_peak_clip", "sfx_restraint_budget"}.issubset(checks),
            msg=str(checks),
        )


if __name__ == "__main__":
    unittest.main()
