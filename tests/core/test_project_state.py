"""Tests for production_engine.project_state snapshot, resume, and RC2 migration."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from production_engine.project_state import (
    SNAPSHOT_SCHEMA,
    ProjectSnapshot,
    load_snapshot,
    migrate_rc2_project,
    resume_project,
    save_snapshot,
)
from studio_core.io import read_json_strict, sha256_file, write_json_atomic


class ProjectStateTests(unittest.TestCase):
    def test_save_load_and_resume_clears_dead_lock(self):
        with tempfile.TemporaryDirectory() as tmp:
            proj = Path(tmp) / "demo"
            proj.mkdir()
            (proj / "asset.bin").write_bytes(b"abc")
            digest = sha256_file(proj / "asset.bin")
            snap = ProjectSnapshot(
                project_id="demo_proj",
                active_fps="24000/1001",
                masters={"m1": {"path": "asset.bin", "revision_sha256": digest}},
                open_defects=[{"id": "d1", "severity": "minor"}],
            )
            save_snapshot(proj, snap)
            loaded = load_snapshot(proj)
            self.assertEqual(loaded.schema, SNAPSHOT_SCHEMA)
            self.assertEqual(loaded.active_fps, "24000/1001")

            dead_lock = proj / ".production_lock"
            dead_lock.mkdir()
            write_json_atomic(dead_lock / "owner.json", {"pid": 999999})
            resumed = resume_project(proj)
            self.assertTrue(resumed["resumable"])
            self.assertIn(".production_lock", resumed["cleared_stale_locks"])
            self.assertFalse(dead_lock.exists())

            (proj / "asset.bin").write_bytes(b"changed")
            resumed_bad = resume_project(proj)
            self.assertFalse(resumed_bad["resumable"])
            self.assertEqual(len(resumed_bad["digest_errors"]), 1)

    def test_migrate_rc2_non_mutating_and_rewrites_estimated(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "rc2_sample"
            dst = Path(tmp) / "migrated"
            src.mkdir()
            write_json_atomic(src / "production.json", {"schema": 1, "mode": "script"})
            write_json_atomic(
                src / "plan.json",
                {
                    "fps": 30,
                    "beats": [
                        {"shot_id": "s01", "start_frame": 0, "end_frame": 30, "basis": "estimated"},
                    ],
                },
            )
            before = sha256_file(src / "plan.json")
            res = migrate_rc2_project(src, dst)
            self.assertTrue(res["source_unmodified"])
            self.assertEqual(res["active_fps"], "30/1")
            self.assertEqual(res["epistemic_tags_migrated"], 1)
            self.assertEqual(sha256_file(src / "plan.json"), before)
            self.assertEqual(read_json_strict(src / "plan.json")["beats"][0]["basis"], "estimated")
            self.assertEqual(read_json_strict(dst / "plan.json")["beats"][0]["basis"], "inferred")
            snap = load_snapshot(dst)
            self.assertEqual(snap.shots["s01"]["frame_range"], [0, 30])

    def test_migrate_rc2_archive_copy_only_flags_raincloud_and_resumes(self):
        import tarfile

        with tempfile.TemporaryDirectory() as tmp:
            src_dir = Path(tmp) / "rc2_arch_src"
            src_dir.mkdir()
            write_json_atomic(src_dir / "production.json", {"schema": 1, "mode": "script"})
            write_json_atomic(
                src_dir / "plan.json",
                {
                    "fps": "24000/1001",
                    "beats": [{"shot_id": "sh01", "start_frame": 0, "end_frame": 24, "fx": "raincloud"}],
                    "requirements": [{"id": "r1"}],
                },
            )
            write_json_atomic(src_dir / "mesh_cache.json", {"schema": "legacy-mesh-cache", "frames": 24})
            archive = Path(tmp) / "rc2_sample.tar.gz"
            with tarfile.open(archive, "w:gz") as tf:
                tf.add(src_dir, arcname="rc2_sample")
            before_sha = sha256_file(archive)

            dst = Path(tmp) / "migrated_arch"
            res = migrate_rc2_project(archive, dst)
            self.assertTrue(res["source_unmodified"])
            self.assertEqual(sha256_file(archive), before_sha)
            self.assertIn("plan.json", res["legacy_raincloud_flagged"])
            self.assertIn("mesh_cache.json", res["mesh_caches_migrated"])
            self.assertEqual(read_json_strict(dst / "mesh_cache.json")["migrated_schema"], "vfx-cache/v1")
            resumed = resume_project(dst)
            self.assertTrue(resumed["resumable"])
            self.assertTrue(any("raincloud" in d["id"] for d in resumed["open_defects"]))


if __name__ == "__main__":
    unittest.main()
