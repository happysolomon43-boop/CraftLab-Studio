"""Tests for production_engine.cache and production_engine.workspace fixes."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from production_engine import cache, workspace
from studio_core.io import PathSafetyError, studio_root


class CacheAndWorkspaceTests(unittest.TestCase):
    def test_missing_path_recorded_and_strict_mode_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            a = root / "a.txt"
            a.write_text("hi", encoding="utf-8")
            missing = root / "missing.txt"
            fp_with_missing = cache.fingerprint([a, missing], root=root)
            fp_only_a = cache.fingerprint([a], root=root)
            self.assertNotEqual(fp_with_missing, fp_only_a)
            with self.assertRaises(PathSafetyError):
                cache.fingerprint([a, missing], root=root, strict_missing=True)

    def test_shared_inputs_cover_story_creature_art(self):
        from unittest import mock

        with mock.patch.dict(os.environ, {"STUDIO_ADAPTERS": "roblox_adapter"}):
            cache.clear_caches()
            try:
                names = {p.as_posix() for p in cache.shared_inputs()}
            finally:
                cache.clear_caches()
        for path in ("roblox_adapter/creatures.py", "roblox_adapter/blender/creature_rig.py"):
            self.assertIn((studio_root() / path).as_posix(), names)

    def test_warm_cache_check_under_50ms_and_excludes_assets(self):
        cache.clear_caches()
        inputs = cache.shared_inputs()
        self.assertFalse(any(p.is_relative_to(studio_root() / "assets") for p in inputs))
        # Warm cache
        first = cache.shared_signature()
        t0 = time.perf_counter()
        second = cache.shared_signature()
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        self.assertEqual(first, second)
        self.assertLess(elapsed_ms, 50.0, f"Warm cache check took {elapsed_ms:.1f} ms")

    def test_flock_reservation_auto_released_on_sigkill(self):
        with tempfile.TemporaryDirectory() as tmp:
            lock_target = Path(tmp) / ".res.lock"
            code = (
                "import sys, time; "
                f"sys.path.insert(0, {str(studio_root())!r}); "
                "from production_engine.workspace import reservation; "
                f"ctx = reservation({str(lock_target)!r}); "
                "ctx.__enter__(); "
                "print('LOCKED', flush=True); "
                "time.sleep(30)"
            )
            proc = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True)
            try:
                self.assertEqual(proc.stdout.readline().strip(), "LOCKED")
                with self.assertRaisesRegex(ValueError, "Resource reserved"):
                    with workspace.reservation(lock_target):
                        pass
                os.kill(proc.pid, signal.SIGKILL)
                proc.wait(timeout=5)
            finally:
                if proc.stdout:
                    proc.stdout.close()
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=5)
            with workspace.reservation(lock_target):
                pass

    def test_projects_root_env_override(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict(os.environ, {"STUDIO_PROJECTS_ROOT": tmp}):
                self.assertEqual(workspace.projects_root(), Path(tmp).resolve())
                self.assertEqual(workspace.project_dir("demo"), Path(tmp).resolve() / "demo")


if __name__ == "__main__":
    unittest.main()
