"""Unit tests for the 12-verb production_studio.py CLI and 3-bucket editions/leak scanner."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from production_engine import editions
from studio_core.io import GateFailureError, studio_root

ROOT = studio_root()
CLI = [sys.executable, str(ROOT / "production_studio.py")]
EXPECTED_VERBS = (
    "project",
    "intake",
    "plan",
    "asset",
    "world",
    "character",
    "motion",
    "physics",
    "render",
    "audio",
    "verify",
    "release",
)


class CliAndEditionsTests(unittest.TestCase):
    def test_help_lists_all_12_verbs(self) -> None:
        proc = subprocess.run([*CLI, "--help"], cwd=ROOT, capture_output=True, text=True, check=True)
        for verb in EXPECTED_VERBS:
            with self.subTest(verb=verb):
                self.assertIn(verb, proc.stdout)
                sub = subprocess.run([*CLI, verb, "--help"], cwd=ROOT, capture_output=True, text=True, check=True)
                self.assertIn("usage:", sub.stdout)

    def test_verify_doctor_offline_core_json_envelope(self) -> None:
        proc = subprocess.run(
            [*CLI, "verify", "doctor", "--offline-core", "--json"],
            cwd=ROOT,
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stdout + proc.stderr)
        doc = json.loads(proc.stdout)
        self.assertEqual(doc["schema"], "studio-cli/v1")
        self.assertTrue(doc["ok"])
        self.assertEqual(doc["verb"], "verify doctor")
        self.assertIsNone(doc["error"])
        self.assertTrue(doc["data"]["offline_core_ok"])
        self.assertTrue(doc["data"]["python_ok"])
        self.assertTrue(all(doc["data"]["modules"].values()))

    def test_json_flag_before_verb_and_usage_exit_2(self) -> None:
        proc = subprocess.run(
            [*CLI, "--json", "project", "status", "/nonexistent/project_xyz"],
            cwd=ROOT,
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 2)
        doc = json.loads(proc.stdout)
        self.assertFalse(doc["ok"])
        self.assertEqual(doc["schema"], "studio-cli/v1")
        self.assertIsNotNone(doc["error"])

    def test_edition_classifier_and_leak_scanner_negative_control(self) -> None:
        self.assertEqual(editions.classify_path("LICENSES/creative.md"), "rrs")
        self.assertEqual(editions.classify_path("assets/sfx/bodyfall_0.wav"), "latest")
        self.assertEqual(editions.classify_path("assets/sfx/step_wood.wav"), "rrs")
        self.assertEqual(editions.classify_path("keys.env"), "private_excluded")
        self.assertEqual(editions.classify_path("assets/private_starter/rig.blend"), "private_excluded")
        self.assertEqual(editions.classify_path("wheelhouse/numpy.whl"), "private_excluded")

        with tempfile.TemporaryDirectory() as td:
            bad = Path(td)
            slug = "stu" + "pi" + "9"
            (bad / "leak.py").write_text(f"SOURCE = '{slug}'\n", encoding="utf-8")
            with self.assertRaises(GateFailureError):
                editions.package_edition(bad, "rrs")

            proc = subprocess.run(
                [*CLI, "release", "scan-leaks", "--bucket", "rrs", "--path", str(bad), "--json"],
                cwd=ROOT,
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc.returncode, 3, msg=proc.stdout + proc.stderr)
            doc = json.loads(proc.stdout)
            self.assertFalse(doc["ok"])
            self.assertGreater(len(doc["error"]["details"]["hits"]), 0)

    def test_setup_studio_drive_fails_closed_when_unset(self) -> None:
        env = {k: v for k, v in __import__("os").environ.items() if k not in ("STUDIO_DRIVE_SOURCE", "STUDIO_DRIVE_FOLDER_URL", "STUDIO_DRIVE_API_KEY")}
        proc = subprocess.run(
            [sys.executable, str(ROOT / "setup_studio_drive.py"), "--register-only"],
            cwd=ROOT,
            env=env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 2, msg=proc.stdout + proc.stderr)
        self.assertIn("STUDIO_DRIVE_SOURCE", proc.stderr)

    def test_dependency_lock_verify_offline(self) -> None:
        lock = ROOT / "requirements.lock"
        wheelhouse = ROOT / "wheelhouse"
        if not wheelhouse.is_dir():
            self.skipTest("Offline wheelhouse directory absent (gitignored)")
        proc = subprocess.run(
            [sys.executable, str(ROOT / "dependency_lock.py"), "verify", "--wheelhouse", str(wheelhouse), "--lock", str(lock)],
            cwd=ROOT,
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stdout + proc.stderr)
        doc = json.loads(proc.stdout)
        self.assertTrue(doc["ok"])
        self.assertGreaterEqual(doc["packages"], 10)

    def test_verify_regression_accepts_archive_flag(self) -> None:
        proc = subprocess.run(
            [*CLI, "verify", "regression", "--help"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertIn("--archive", proc.stdout)
        missing = subprocess.run(
            [*CLI, "verify", "regression", "--archive", "/nonexistent/archive.tar.gz", "--json"],
            cwd=ROOT,
            capture_output=True,
            text=True,
        )
        self.assertEqual(missing.returncode, 2, msg=missing.stdout + missing.stderr)

    def test_release_parity_and_cache_exclusion(self) -> None:
        self.assertEqual(editions.classify_path("assets/cache/ref_library/a.mp4"), "private_excluded")
        self.assertEqual(editions.classify_path("assets/cache/house_refs/a.json"), "private_excluded")
        self.assertEqual(editions.classify_path("assets/cache/house_anchors/b.json"), "private_excluded")
        self.assertEqual(editions.classify_path("assets/cache/reinforcement_ledger.jsonl"), "private_excluded")
        self.assertEqual(editions.classify_path("vendor/forma/x.py"), "private_excluded")
        self.assertEqual(editions.classify_path("vendor/rea-video/docs/a.md"), "private_excluded")

        with tempfile.TemporaryDirectory() as td:
            lat = Path(td) / "latest"
            rrs = Path(td) / "rrs"
            for root in (lat, rrs):
                (root / "LICENSES").mkdir(parents=True)
                (root / "LICENSES" / "SculptGL-MIT.txt").write_text("MIT\n", encoding="utf-8")
                (root / "LICENSES" / "creative.md").write_text("CC\n", encoding="utf-8")
                (root / "core.py").write_text("x = 1\n", encoding="utf-8")
            (lat / "assets" / "sfx").mkdir(parents=True)
            (lat / "assets" / "sfx" / "bodyfall_1.wav").write_bytes(b"wav")
            rep = editions.verify_release_parity(lat, rrs)
            self.assertTrue(rep["ok"])
            self.assertEqual(rep["latest_only"], ["assets/sfx/bodyfall_1.wav"])

            (rrs / "core.py").write_text("x = 2\n", encoding="utf-8")
            with self.assertRaises(GateFailureError):
                editions.verify_release_parity(lat, rrs)


if __name__ == "__main__":
    unittest.main()
