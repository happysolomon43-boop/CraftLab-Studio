"""Negative Control 04: Corrupt video, black/frozen frames & >=1-sample PCM drift rejected."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import cv2
import numpy as np
import soundfile as sf

from production_engine import time_contracts
from production_engine.verify import audit


class Neg04CorruptMediaClockTests(unittest.TestCase):
    def test_corrupt_video_black_frozen_and_pcm_drift_rejected(self) -> None:
        with tempfile.TemporaryDirectory(prefix="neg04_") as td:
            d = Path(td)

            # 1. Corrupt video bytes rejected by audit.video_report
            corrupt = d / "corrupt.mp4"
            corrupt.write_bytes(b"not-a-valid-mp4-stream")
            with self.assertRaises(Exception):
                audit.video_report(corrupt)

            # 2. All-black static clip flagged by visual_flags_for_video
            black_mp4 = d / "black.mp4"
            writer = cv2.VideoWriter(str(black_mp4), cv2.VideoWriter_fourcc(*"mp4v"), 24.0, (160, 120))
            for _ in range(24):
                writer.write(np.zeros((120, 160, 3), dtype=np.uint8))
            writer.release()
            flags = audit.visual_flags_for_video(
                black_mp4,
                [{"shot_id": "s0", "start_frame": 0, "end_frame": 24}],
                24,
                d / "black_flags.json",
            )
            reasons = {r for row in flags for r in row["reasons"]}
            self.assertTrue(any("black" in r or "static" in r for r in reasons), f"False accept on black/frozen clip: {flags}")

            # 3. 1-sample PCM drift rejected by verify_decoded_pcm
            wav = d / "drift.wav"
            data = np.zeros((48001, 2), dtype=np.float32)  # +1 sample off from 48000
            sf.write(str(wav), data, 48000, subtype="PCM_24")
            pcm = time_contracts.verify_decoded_pcm(wav, 48000, 2, expected_samples=48000, tolerance_samples=0)
            self.assertFalse(pcm["passed"], f"False accept on 1-sample PCM drift: {pcm}")
            self.assertEqual(abs(pcm["drift_samples"]), 1)


if __name__ == "__main__":
    unittest.main()
