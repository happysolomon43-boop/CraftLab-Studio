"""P13.0 live Blender ``{0, 1, F-1}`` frame/engine marker probe (T05)."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import settings  # noqa: E402
from studio_pipeline import probe  # noqa: E402
from studio_core.wire import DEFAULT_FRAME_OFFSET  # noqa: E402


def _egl_ok() -> bool:
    try:
        import blender_runtime

        exe = settings.blender_exe(required=False)
        if not exe:
            return False
        prof = blender_runtime.probe_host_profile(exe)
        return bool(prof.get("egl_available"))
    except Exception:
        return False


class MarkerClassifierTests(unittest.TestCase):
    def test_classify_and_expected_labels(self) -> None:
        self.assertEqual(probe.classify_rgb((218, 57, 33)), "R")
        self.assertEqual(probe.classify_rgb((110, 197, 81)), "G")
        self.assertEqual(probe.classify_rgb((20, 86, 209)), "B")
        self.assertEqual(probe.classify_rgb((120, 125, 118)), "N")
        self.assertEqual(probe.expected_labels(10), {0: "R", 1: "G", 9: "B"})
        self.assertEqual(probe.marker_frames(5), [0, 1, 4])
        with self.assertRaises(Exception):
            probe.marker_frames(2)


@unittest.skipUnless(_egl_ok(), "Blender 5.x with headless EGL unavailable")
class LiveMarkerProbeTests(unittest.TestCase):
    def test_t05_offset_honored_and_one_frame_shift_fails(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ok = probe.marker_probe(12, Path(td) / "ok", frame_offset=DEFAULT_FRAME_OFFSET)
            self.assertEqual(ok["status"], "honored")
            self.assertEqual(ok["level"], "L2")
            self.assertEqual(ok["measured"]["actual_engine"], ok["measured"]["engines"][0] if len(ok["measured"]["engines"]) == 1 else ok["measured"]["actual_engine"])
            self.assertIn(ok["measured"]["actual_engine"], ok["measured"]["engines"])  # read back from RNA, not hard-coded
            with self.assertRaises(probe.FrameMapError) as cm:
                probe.marker_probe(12, Path(td) / "shift", frame_offset=DEFAULT_FRAME_OFFSET, render_shift=1)
            self.assertEqual(cm.exception.code, "ERR_FRAME_MAP")
            self.assertTrue(cm.exception.details["mismatched"])


if __name__ == "__main__":
    unittest.main()
