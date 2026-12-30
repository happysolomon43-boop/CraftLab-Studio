"""P13.5: Channel A scalar profiles from synthetic clips with known answers."""
import hashlib
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import numpy as np

from reference_engine import ref_a
from studio_core.io import GateFailureError


def drawing(x: int, soft: int = 0) -> np.ndarray:
    """Three flat bands, a dark stroke and a small square that moves with ``x``."""
    frame = np.full((270, 480), 0.35, np.float32)
    frame[:, 160:320] = 0.55
    frame[:, 320:] = 0.75
    if soft:
        for edge, low, high in ((160, 0.35, 0.55), (320, 0.55, 0.75)):
            frame[:, edge - soft:edge + soft] = np.linspace(low, high, 2 * soft)
    frame[40:230, 80:84] = 0.02
    frame[200:230, x:x + 30] = 0.6
    return frame


def animation(step: int, drawings: int = 12) -> np.ndarray:
    return np.stack([drawing(20 + 16 * i) for i in range(drawings) for _ in range(step)])


class MeasureTests(unittest.TestCase):
    def test_cadence_names_a_dominant_hold_or_says_mixed(self):
        for step in (1, 2, 3):
            self.assertEqual(ref_a.cadence(ref_a.hold_runs(animation(step))), step)
        uneven = np.stack([drawing(20 + 16 * i) for i in range(12) for _ in range(1 + i % 3)])
        self.assertEqual(ref_a.cadence(ref_a.hold_runs(uneven)), "mixed")
        self.assertEqual(ref_a.cadence(ref_a.hold_runs(np.stack([drawing(20)] * 30))), "mixed")

    def test_bands_line_width_and_softness(self):
        frame = drawing(20)
        self.assertEqual(ref_a.shade_bands(frame), 3)
        self.assertLess(ref_a.terminator_softness(frame), 5.0)
        self.assertGreater(ref_a.terminator_softness(drawing(20, soft=12)), 3 * ref_a.terminator_softness(frame))

    def test_thin_contour_width_is_scaled_to_1080(self):
        frame = np.full((1080, 1920), 0.6, np.float32)
        frame[100:900, 500:506] = 0.02
        frame[300:700, 900:1400] = 0.02          # a dark fill must not count as a line
        self.assertAlmostEqual(ref_a.line_width_px(frame), 6.0, delta=0.5)

    def test_bloom_only_when_a_highlight_glows(self):
        hard = np.full((270, 480), 0.2, np.float32)
        hard[100:130, 200:230] = 1.0
        glow = hard.copy()
        glow[94:136, 194:236] = np.maximum(glow[94:136, 194:236], 0.45)
        self.assertEqual(ref_a.bloom(hard), 0.0)
        self.assertGreater(ref_a.bloom(glow), 0.2)


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "ffmpeg not available")
class ClipTests(unittest.TestCase):
    def test_encoded_clip_profile_and_wrong_digest(self):
        with tempfile.TemporaryDirectory() as temp:
            clip = Path(temp) / "ref.mp4"
            raw = (animation(2) * 255).astype(np.uint8).tobytes()
            subprocess.run(["ffmpeg", "-v", "error", "-f", "rawvideo", "-pix_fmt", "gray", "-s", "480x270", "-r",
                            "24", "-i", "-", "-c:v", "libx264", "-crf", "12", "-pix_fmt", "yuv420p", str(clip)],
                           input=raw, check=True)
            digest = hashlib.sha256(clip.read_bytes()).hexdigest()
            profile = ref_a.profile_clip(clip, ref_id="r1", expected_sha256=digest)
            self.assertEqual((profile["cadence"], profile["shade_bands"]), (2, 3))
            with self.assertRaises(GateFailureError):
                ref_a.profile_clip(clip, ref_id="r1", expected_sha256="0" * 64)


if __name__ == "__main__":
    unittest.main()
