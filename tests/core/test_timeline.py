"""Unit tests for motion_engine/timeline.py rational tracks, cadence quantization, SLERP, and FPS locks."""

from __future__ import annotations

import math
import unittest
from fractions import Fraction

from director_engine.creative.contracts import clock_check
from motion_engine.timeline import (
    QuatTrack,
    ScalarTrack,
    Vec3Track,
    quat_angle_rad,
    slerp,
    step_quantize,
)
from studio_core.io import SchemaError
from studio_core.types import parse_fps


class TimelineTests(unittest.TestCase):
    def test_step_quantize_100k_frames_ntsc_zero_drift(self) -> None:
        fps = parse_fps("24000/1001")
        fps_frac = fps.as_fraction()
        for idx in (0, 1, 2, 3, 1001, 24000, 99999, 100000):
            exact_t = Fraction(idx, 1) / fps_frac
            q1 = step_quantize(exact_t, fps, "on_1s")
            self.assertEqual(q1, exact_t)
            self.assertIsInstance(q1, Fraction)
            q2 = step_quantize(exact_t, fps, "on_2s")
            self.assertEqual(q2 * fps_frac, Fraction((idx // 2) * 2, 1))
            q3 = step_quantize(exact_t, fps, "on_3s")
            self.assertEqual(q3 * fps_frac, Fraction((idx // 3) * 3, 1))
        # Reject float time to avoid silent drift
        with self.assertRaises(SchemaError):
            step_quantize(1.5, fps, "on_1s")  # type: ignore[arg-type]

    def test_supported_and_custom_rational_fps(self) -> None:
        for raw in (24, "24000/1001", 25, 30, 60, "120000/1001", Fraction(48, 1)):
            fps = parse_fps(raw)
            t = step_quantize(Fraction(10, 1), fps, "on_1s")
            self.assertIsInstance(t, Fraction)
            clk = {"fps": raw if not isinstance(raw, Fraction) else f"{raw.numerator}/{raw.denominator}", "total_frames": 100, "segments": [{"shot_id": "s0", "start_frame": 0, "end_frame": 100}]}
            clock_check(clk)

    def test_slerp_hemisphere_alignment_and_non_unit_rejection(self) -> None:
        q = (math.cos(0.35), 0.0, math.sin(0.35), 0.0)
        neg_q = (-q[0], -q[1], -q[2], -q[3])
        for u in (0.0, 0.25, 0.5, 0.75, 1.0):
            mid = slerp(q, neg_q, u)
            delta = quat_angle_rad(q, mid)
            self.assertLess(delta, 1e-6, f"Hemisphere mismatch at u={u}: delta={delta}")
        with self.assertRaises(SchemaError):
            slerp((1.0, 1.0, 0.0, 0.0), (1.0, 0.0, 0.0, 0.0), 0.5)
        with self.assertRaises(SchemaError):
            QuatTrack([(Fraction(0, 1), (0.0, 0.0, 0.0, 0.0), "SLERP")])

    def test_scalar_vec3_quat_tracks_and_roundtrip(self) -> None:
        st = ScalarTrack(
            [
                (Fraction(0, 1), 0.0, "LINEAR"),
                (Fraction(1, 1), 10.0, "CONSTANT"),
                (Fraction(2, 1), 20.0, "BEZIER"),
                (Fraction(3, 1), 30.0, "LINEAR"),
            ]
        )
        self.assertAlmostEqual(st.evaluate(Fraction(1, 2)), 5.0)
        self.assertAlmostEqual(st.evaluate(Fraction(3, 2)), 10.0)
        self.assertAlmostEqual(st.evaluate(Fraction(5, 2)), 25.0)
        # Quantized on_2s at 24 fps: frame 1 -> frame 0
        self.assertAlmostEqual(st.evaluate(Fraction(1, 24), fps=24, cadence="on_2s"), 0.0)
        self.assertEqual(ScalarTrack.from_dict(st.to_dict()).keys, st.keys)

        vt = Vec3Track([(Fraction(0, 1), (0.0, 0.0, 0.0), "LINEAR"), (Fraction(2, 1), (2.0, 4.0, 6.0), "LINEAR")])
        self.assertEqual(vt.evaluate(Fraction(1, 1)), (1.0, 2.0, 3.0))
        self.assertEqual(Vec3Track.from_dict(vt.to_dict()).keys, vt.keys)

        q0 = (1.0, 0.0, 0.0, 0.0)
        q1 = (math.cos(math.pi / 4), 0.0, 0.0, math.sin(math.pi / 4))
        qt = QuatTrack([(Fraction(0, 1), q0, "SLERP"), (Fraction(1, 1), q1, "SLERP")])
        mid = qt.evaluate(Fraction(1, 2))
        self.assertAlmostEqual(quat_angle_rad(q0, mid), math.pi / 4, places=6)
        self.assertEqual(QuatTrack.from_dict(qt.to_dict()).to_dict(), qt.to_dict())

    def test_track_rejects_non_monotonic_keys(self) -> None:
        with self.assertRaises(SchemaError):
            ScalarTrack([(Fraction(1, 1), 0.0, "LINEAR"), (Fraction(1, 1), 1.0, "LINEAR")])


if __name__ == "__main__":
    unittest.main()
