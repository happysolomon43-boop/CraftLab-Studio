"""Tests for production_engine.runtime.resource_broker."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

from production_engine.runtime.resource_broker import ResourceBroker, probe_memory
from studio_core.io import ResourceLimitError, read_json_strict

MIB = 1024 * 1024


class ResourceBrokerTests(unittest.TestCase):
    def test_probe_priority_cgroup_v2_over_v1(self):
        with tempfile.TemporaryDirectory() as tmp:
            cg = Path(tmp) / "cg"
            (cg / "memory").mkdir(parents=True)
            (cg / "memory.max").write_text(str(256 * MIB), encoding="utf-8")
            (cg / "memory.current").write_text(str(64 * MIB), encoding="utf-8")
            (cg / "memory" / "memory.limit_in_bytes").write_text(str(512 * MIB), encoding="utf-8")
            (cg / "memory" / "memory.usage_in_bytes").write_text(str(16 * MIB), encoding="utf-8")
            p = probe_memory(cgroup_root=cg)
            self.assertEqual(p.source, "cgroup_v2")
            self.assertEqual(p.limit_bytes, 256 * MIB)

    def test_child_exceeding_85_pct_mock_cgroup_killed_and_quarantined(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cg = root / "cg"
            cg.mkdir()
            (cg / "memory.max").write_text(str(256 * MIB), encoding="utf-8")
            (cg / "memory.current").write_text(str(64 * MIB), encoding="utf-8")

            proj = root / "proj"
            scratch = root / "scratch"
            proj.mkdir()
            scratch.mkdir()
            (scratch / "partial.txt").write_text("partial", encoding="utf-8")

            broker = ResourceBroker(
                cache_dir=root / "cache",
                cgroup_root=cg,
                poll_interval_s=0.05,
                grace_s=0.5,
                cooldown_seconds=0.1,
            )
            self.assertEqual(broker.max_workers(), 1)

            # Child flips mock cgroup memory.current above 85% (225 MiB / 256 MiB) and sleeps.
            child_code = (
                "import pathlib, time; "
                f"pathlib.Path({str(cg / 'memory.current')!r}).write_text('{225 * MIB}'); "
                "time.sleep(30)"
            )
            with self.assertRaises(ResourceLimitError) as ctx:
                broker.run_subprocess(
                    [sys.executable, "-c", child_code],
                    project_dir=proj,
                    job_id="job_oom_test",
                    est_bytes=32 * MIB,
                    timeout_s=10.0,
                    scratch_dir=scratch,
                )
            self.assertEqual(ctx.exception.exit_code, 4)
            failure_json = proj / ".quarantine" / "job_oom_test" / "failure.json"
            self.assertTrue(failure_json.is_file())
            data = read_json_strict(failure_json)
            self.assertEqual(data["exit_code"], 4)
            self.assertEqual(data["error_code"], "OOM_HARD_CEILING")
            self.assertTrue((proj / ".quarantine" / "job_oom_test" / "scratch" / "partial.txt").is_file())

    def test_stale_pid_reaped_on_acquire(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cg = root / "cg"
            cg.mkdir()
            (cg / "memory.max").write_text(str(1024 * MIB), encoding="utf-8")
            (cg / "memory.current").write_text(str(10 * MIB), encoding="utf-8")
            broker = ResourceBroker(cache_dir=root / "cache", cgroup_root=cg, poll_interval_s=0.05)
            broker.broker_dir.mkdir(parents=True)
            (broker.table_path).write_text(
                '{"leases":{"stale":{"pid":999999,"start_time_ticks":123,"job_id":"stale","est_bytes":500000000}}}',
                encoding="utf-8",
            )
            with broker.acquire_lease("fresh", 1024, project_dir=root, wait_s=1.0) as lease:
                self.assertEqual(lease["pid"], os.getpid())
                doc = read_json_strict(broker.table_path)
                self.assertNotIn("stale", doc["leases"])


if __name__ == "__main__":
    unittest.main()
