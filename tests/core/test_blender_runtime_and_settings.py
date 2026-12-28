"""Unit tests for blender_runtime, settings.blender_exe, and starter_profile tolerances."""

from __future__ import annotations

import copy
import json
import os
from pathlib import Path
import stat
import sys
import tempfile
import unittest
from unittest import mock

import blender_runtime
import settings
from roblox_adapter.rigging import starter_profile
from studio_core.io import SubprocessFailureError


class BlenderRuntimeAndSettingsTests(unittest.TestCase):
    def test_minimum_version_is_5_0_0_and_source_info_graceful(self) -> None:
        self.assertEqual(blender_runtime.MINIMUM, (5, 0, 0))
        self.assertEqual(blender_runtime.require_version((5, 0, 0)), (5, 0, 0))
        self.assertEqual(blender_runtime.require_version((5, 3, 1)), (5, 3, 1))
        with self.assertRaises(ValueError):
            blender_runtime.require_version((4, 2, 0))
        with mock.patch.object(blender_runtime, "SOURCE", Path("/nonexistent/blender-5.2.5.zip")):
            info = blender_runtime.source_info()
            self.assertFalse(info["present"])
            self.assertTrue(info["externalized"])
            self.assertEqual(info["minimum_version"], [5, 0, 0])

    def test_settings_skips_broken_candidate_and_finds_valid_blender(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            bad = root / "bad_blender"
            bad.write_text("#!/bin/sh\necho 'not blender'\nexit 0\n", encoding="utf-8")
            bad.chmod(bad.stat().st_mode | stat.S_IXUSR)

            old = root / "old_blender"
            old.write_text("#!/bin/sh\necho 'Blender 4.2.0'\nexit 0\n", encoding="utf-8")
            old.chmod(old.stat().st_mode | stat.S_IXUSR)

            good = root / "good_blender"
            good.write_text("#!/bin/sh\necho 'Blender 5.1.2'\nexit 0\n", encoding="utf-8")
            good.chmod(good.stat().st_mode | stat.S_IXUSR)

            with (
                mock.patch.object(settings, "load", return_value={"blender": str(bad)}),
                mock.patch.dict(os.environ, {"BLENDER": str(old)}, clear=False),
                mock.patch.object(blender_runtime, "application_candidates", return_value=[str(good)]),
                mock.patch("shutil.which", return_value=None),
            ):
                found = settings.blender_exe(required=False)
            self.assertEqual(found, str(good.resolve()))

    def test_run_managed_sanitizes_env_passes_flags_and_quarantines_failure(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            proj = base / "proj"
            proj.mkdir()
            cache = base / "cache"
            script = base / "dummy_script.py"
            script.write_text("print('hi')\n", encoding="utf-8")
            out_env = base / "env.json"
            fake_exe = base / "fake_blender"
            fake_exe.write_text(
                f"#!{sys.executable}\n"
                "import json, os, sys\n"
                "args = sys.argv[1:]\n"
                f"open({str(out_env)!r}, 'w').write(json.dumps({{'args': args, 'env': dict(os.environ)}}))\n"
                "if '--fail' in args:\n"
                "    sys.exit(2)\n"
                "print('OK')\n",
                encoding="utf-8",
            )
            fake_exe.chmod(fake_exe.stat().st_mode | stat.S_IXUSR)

            env_in = dict(os.environ)
            env_in["OPENAI_API_KEY"] = "secret-openai"
            env_in["STUDIO_DRIVE_API_KEY"] = "secret-drive"
            env_in["MY_CUSTOM_TOKEN"] = "secret-tok"
            env_in["KEEP_ME"] = "hello"

            receipt = blender_runtime.run_managed(
                script,
                ["arg1"],
                project_dir=proj,
                job_id="job_ok",
                executable=fake_exe,
                env=env_in,
                cache_dir=cache,
                capture_output=True,
                allow_network=False,
            )
            self.assertTrue(receipt["ok"])
            self.assertEqual(receipt["returncode"], 0)
            captured = json.loads(out_env.read_text(encoding="utf-8"))
            self.assertEqual(
                captured["args"][:5],
                ["--background", "--factory-startup", "--disable-autoexec", "--python-exit-code", "1"],
            )
            self.assertNotIn("OPENAI_API_KEY", captured["env"])
            self.assertNotIn("STUDIO_DRIVE_API_KEY", captured["env"])
            self.assertNotIn("MY_CUSTOM_TOKEN", captured["env"])
            self.assertEqual(captured["env"]["KEEP_ME"], "hello")
            self.assertEqual(captured["env"]["PYTHONNOUSERSITE"], "1")

            with self.assertRaises(SubprocessFailureError):
                blender_runtime.run_managed(
                    script,
                    ["--fail"],
                    project_dir=proj,
                    job_id="job_fail",
                    executable=fake_exe,
                    env=env_in,
                    cache_dir=cache,
                )
            failure_json = proj / ".quarantine" / "job_fail" / "failure.json"
            self.assertTrue(failure_json.is_file())
            doc = json.loads(failure_json.read_text(encoding="utf-8"))
            self.assertEqual(doc["job_id"], "job_fail")
            self.assertEqual(doc["exit_code"], 2)

    def test_starter_profile_tolerances_and_1e8_clock_preserved(self) -> None:
        self.assertTrue(starter_profile._close_equal({"a": [1.0, 2.0]}, {"a": [1.0005, 1.9995]}, tol=1e-3))
        self.assertFalse(starter_profile._close_equal({"a": [1.0]}, {"a": [1.002]}, tol=1e-3))
        self.assertFalse(starter_profile._close_equal({"k": "v1"}, {"k": "v2"}, tol=1e-3))
        self.assertFalse(starter_profile._close_equal(True, 1, tol=1e-3))

        # Check renderer_probe accepts 5e-4 drift on bounds/bones/anatomy_evidence/limb_landmarks/responses
        baseline_probe = {
            "blender": "5.2.0",
            "bounds": {"min": [0.0, 0.0, 0.0], "max": [1.0, 1.0, 2.0]},
            "bones": {"head": [0.0, 0.0, 1.5]},
            "fk_switches": ["arm_L"],
            "visible_meshes": ["Body"],
            "image_nodes": ["Face"],
            "anatomy_evidence": {"torso_h": 1.0},
            "limb_landmarks": {"hand_L": [0.5, 0.0, 1.0]},
            "control_responses": {"c1": [0.0, 1.0]},
            "mesh_responses": {"m1": [0.25, 0.5]},
        }
        drifted_probe = copy.deepcopy(baseline_probe)
        drifted_probe["blender"] = "5.3.0"
        drifted_probe["bounds"]["max"][2] += 5e-4
        drifted_probe["bones"]["head"][2] -= 5e-4
        drifted_probe["anatomy_evidence"]["torso_h"] += 5e-4
        drifted_probe["limb_landmarks"]["hand_L"][0] += 5e-4
        drifted_probe["control_responses"]["c1"][1] += 5e-4
        drifted_probe["mesh_responses"]["m1"][0] -= 5e-4

        with tempfile.TemporaryDirectory() as td:
            lib = Path(td)
            pdir = lib / "blender_profiles" / "5.3.0"
            pdir.mkdir(parents=True)
            rec = {"schema": "starter-blender-compatibility/v1", "profile_sha256": "abc", "probe": drifted_probe}
            (pdir / "hero_rig.json").write_text(json.dumps(rec), encoding="utf-8")
            profile = {"rig": "hero_rig", "probe": baseline_probe, "extra": []}
            with (
                mock.patch.object(starter_profile.L, "manifest", return_value=(lib, {})),
                mock.patch.object(starter_profile, "probe_contract", side_effect=lambda p, r, l: p),
                mock.patch.object(starter_profile, "extra_controls", return_value=[]),
            ):
                got = starter_profile.renderer_probe(profile, "abc", "5.3.0", library=lib)
                self.assertEqual(got["blender"], "5.3.0")

                # Drift beyond 1e-3 still fails
                bad_probe = copy.deepcopy(drifted_probe)
                bad_probe["bounds"]["max"][2] += 5e-3
                rec["probe"] = bad_probe
                (pdir / "hero_rig.json").write_text(json.dumps(rec), encoding="utf-8")
                with self.assertRaises(ValueError):
                    starter_profile.renderer_probe(profile, "abc", "5.3.0", library=lib)

        # Verify L148 & L162 keep strict 1e-8 timestamp epsilon
        src = Path(starter_profile.__file__).read_text(encoding="utf-8")
        self.assertIn("last<row[0]<=duration+1e-8", src)
        self.assertIn("a<=t+1e-8", src)


if __name__ == "__main__":
    unittest.main()
