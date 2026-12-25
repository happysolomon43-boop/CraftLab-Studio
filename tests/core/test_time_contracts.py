"""Tests for production_engine.time_contracts."""

from __future__ import annotations

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from production_engine.time_contracts import (
    FrameClock,
    camera_at,
    dialogue_evidence,
    encode_movie,
    validate_clock,
    verify_decoded_pcm,
)
from studio_core.io import SchemaError, sha256_file, write_json_atomic
from studio_core.types import parse_fps


class TimeContractsTests(unittest.TestCase):
    def test_half_open_clock_and_cuts(self):
        with tempfile.TemporaryDirectory() as tmp:
            fc = validate_clock(
                {
                    "fps": "24000/1001",
                    "start": 0,
                    "end": 24,
                    "cuts": [{"frame": 0, "camera": "a"}, {"frame": 12, "camera": "b"}],
                },
                {"a": 1, "b": 1},
                tmp,
            )
            self.assertIsInstance(fc, FrameClock)
            self.assertEqual(fc.frame_count, 24)
            self.assertEqual(fc.fps, parse_fps("24000/1001"))
            self.assertEqual(camera_at(fc, {"a": 1, "b": 1}, 11), "a")
            self.assertEqual(camera_at(fc, {"a": 1, "b": 1}, 12), "b")
            self.assertEqual(camera_at(fc, {"a": 1, "b": 1}, 23), "b")
            with self.assertRaises(SchemaError):
                camera_at(fc, {"a": 1, "b": 1}, 24)

    def test_empty_or_invalid_bounds_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            for bad in (
                {"fps": 24, "start": 1, "end": 1},
                {"fps": 24, "start": -1, "end": 5},
                {"fps": 24, "start": 0, "end": 10, "cuts": [{"frame": 0, "camera": "a"}, {"frame": 10, "camera": "b"}]},
            ):
                with self.assertRaises(SchemaError):
                    validate_clock(bad, {"a": 1, "b": 1}, tmp)

    def test_dialogue_evidence_half_open(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "audio.wav").write_bytes(b"RIFFfake")
            doc = {
                "schema": "craft-dialogue/1",
                "audio_sha256": sha256_file(root / "audio.wav"),
                "segments": [{"start_seconds": 0.1, "end_seconds": 0.25, "text": "Hello."}],
            }
            write_json_atomic(root / "transcript.json", doc)
            fc = validate_clock(
                {"fps": 24, "start": 0, "end": 24, "audio": {"path": "audio.wav", "start_frame": 4, "transcript": "transcript.json"}},
                {"a": 1},
                root,
            )
            ev = dialogue_evidence(fc, root)
            self.assertEqual((ev["segments"][0]["start_frame"], ev["segments"][0]["end_frame_exclusive"]), (6, 10))

    @unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg required")
    def test_verify_decoded_pcm_and_encode(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wav = root / "tone.wav"
            subprocess.run(
                [
                    "ffmpeg", "-v", "error", "-f", "lavfi",
                    "-i", "sine=frequency=440:sample_rate=48000:duration=0.5",
                    "-ac", "2", "-c:a", "pcm_s16le", str(wav),
                ],
                check=True,
            )
            res = verify_decoded_pcm(wav, expected_rate=48000, expected_channels=2, expected_samples=24000, tolerance_samples=0)
            self.assertTrue(res["passed"])
            self.assertEqual(res["drift_samples"], 0)
            with self.assertRaises(SchemaError):
                verify_decoded_pcm(wav, expected_rate=44100, expected_channels=2)


if __name__ == "__main__":
    unittest.main()
