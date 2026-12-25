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
        self.assertEqual(editions.classify_path("vendor/forma/foo.py"), "latest")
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


if __name__ == "__main__":
    unittest.main()
