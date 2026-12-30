"""P13.4: tar chunks, seam proof, fencing, stall watchdog and the OOM ladder (T19, T20, T21, T24)."""
from __future__ import annotations

import json
import shutil
import sys
import tarfile
import tempfile
import types
import unittest
from pathlib import Path
from typing import Any

from production_engine import editions
from production_engine.runtime import chunk_ledger as CL
from production_engine.runtime import heartbeat as HB
from production_engine.runtime import job_state
from production_engine.runtime.resource_broker import ResourceBroker
from studio_core.io import GateFailureError, IntegrityError, ResourceLimitError, sha256_file

HAVE_MEDIA = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))
try:
    import numpy  # noqa: F401
    import soundfile  # noqa: F401
    from PIL import Image
    from studio_pipeline import bundle_runner
    from tests.core import p13_runner_fixtures as R
except ImportError:                                                  # pragma: no cover
    bundle_runner = None

SECONDS_PER_FRAME = 40.0          # floor(600 / 40) = 15 frames per chunk


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


class SessionDeath(RuntimeError):
    pass


def make_backend(clock: Clock, **faults: Any) -> Any:
    """Pillow backend that advances the fake clock and can die, drift, run out of memory or lose its epoch."""

    class Backend(R.PillowBackend):
        def __init__(self) -> None:
            super().__init__()
            self.chunk_calls = 0
            self.overrides_seen: list[tuple[str, dict]] = []

        def render(self, record, *, build_dir, frames, out_dir, resolution, quality, overrides=None,
                   cancel_check=None):
            clock.now += SECONDS_PER_FRAME * (frames[1] - frames[0])
            is_chunk = quality == "final" and frames[1] - frames[0] > 1
            if quality == "final":
                self.overrides_seen.append((record["id"], dict(overrides or {})))
            oom = faults.get("oom")
            if quality == "final" and oom and oom(record, overrides or {}):
                raise CL.OutOfMemory("CUDA_ERROR_OUT_OF_MEMORY")
            if is_chunk:
                if faults.get("die_after") is not None and self.chunk_calls >= faults["die_after"]:
                    raise SessionDeath("simulated SIGKILL")
                self.chunk_calls += 1
                if faults.get("on_chunk"):
                    faults["on_chunk"](self.chunk_calls)
            info = super().render(record, build_dir=build_dir, frames=frames, out_dir=out_dir,
                                  resolution=resolution, quality=quality)
            if faults.get("drift") and Path(out_dir).name == "seam":
                for frame in range(*frames):
                    path = Path(out_dir) / f"frame_{frame:06d}.png"
                    Image.new("RGB", resolution, (0, 255, 0)).save(path)
            return info

    return Backend()


@unittest.skipUnless(bundle_runner and HAVE_MEDIA, "needs numpy, soundfile and ffmpeg")
class ChunkedRunTests(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.bundle = R.build_bundle(self.root / "bundle")
        self.clock = Clock()

    def run_once(self, backend: Any, **extra: Any) -> dict[str, Any]:
        return bundle_runner.run_bundle(
            self.bundle, **R.run_options(self.root, backend, clock=self.clock, **extra))

    def approve(self, **extra: Any) -> Path:
        """Build and previs, then write the owner's go."""
        result = self.run_once(make_backend(self.clock), **extra)
        self.assertEqual(result["state"], "WAITING_GO")
        R.write_go(self.root, result)
        return Path(result["packages"])

    def receipt(self, packages: Path) -> dict[str, Any]:
        return json.loads((packages / "final/receipt.json").read_text())

    def test_chunks_are_three_files_with_a_complete_listing(self):
        packages = self.approve()
        self.run_once(make_backend(self.clock))
        folders = sorted(p for p in (packages / "chunks/sh_a").iterdir() if p.is_dir())
        self.assertEqual([p.name for p in folders],
                         ["000000-000014", "000015-000029", "000030-000044", "000045-000047"])
        chunk = folders[0] / "e1"
        self.assertEqual(sorted(p.name for p in chunk.iterdir()), ["COMPLETE.json", "chunk.json", "frames.tar"])
        with tarfile.open(chunk / "frames.tar") as tar:
            self.assertEqual(len(tar.getnames()), 15)

    def test_t19_killed_session_resumes_from_chunks(self):
        packages = self.approve()
        with self.assertRaises(SessionDeath):
            self.run_once(make_backend(self.clock, die_after=2))
        second = make_backend(self.clock)
        self.assertEqual(self.run_once(second, epoch=2)["state"], "DONE")
        shot_a = [(a, b) for sid, q, a, b in second.renders if sid == "sh_a" and q == "final"]
        self.assertNotIn((0, 15), shot_a)
        self.assertNotIn((15, 30), shot_a)
        self.assertIn((14, 15), shot_a)                      # the seam proof of the foreign chunk
        self.assertIn((30, 45), shot_a)
        self.assertEqual(list((packages / "chunks/sh_a").glob("void_e*.json")), [])

    def test_t20_seam_mismatch_voids_and_stays_void_after_a_second_kill(self):
        packages = self.approve()
        with self.assertRaises(SessionDeath):
            self.run_once(make_backend(self.clock, die_after=2))
        with self.assertRaises(SessionDeath):                # voids, re-renders one chunk, dies again
            self.run_once(make_backend(self.clock, drift=True, die_after=1), epoch=2)
        void = json.loads((packages / "chunks/sh_a/void_e1.json").read_text())
        self.assertEqual(void["reason"], "seam_mismatch")
        third = make_backend(self.clock)
        self.assertEqual(self.run_once(third, epoch=3)["state"], "DONE")
        shot_a = [(a, b) for sid, q, a, b in third.renders if sid == "sh_a" and q == "final"]
        self.assertIn((15, 30), shot_a)                      # the voided epoch-1 chunk is not revived
        self.assertNotIn((0, 15), shot_a)                    # epoch 2 replaced this one and it is kept

    def test_t21_zombie_is_fenced_without_overwriting(self):
        packages = self.approve()
        seen: dict[str, str] = {}

        def takeover(call: int) -> None:
            if call == 2:
                seen.update({str(p): sha256_file(p) for p in (packages / "chunks").rglob("frames.tar")})
                job_state.claim_epoch(packages, 2, "another-session")

        with self.assertRaises(GateFailureError) as caught:
            self.run_once(make_backend(self.clock, on_chunk=takeover))
        self.assertEqual(caught.exception.code, "ERR_FENCED")
        after = {str(p): sha256_file(p) for p in (packages / "chunks").rglob("frames.tar")}
        self.assertEqual(after, seen)
        self.assertFalse((packages / "final").exists())

    def test_t24_oom_walks_the_ladder_and_is_logged(self):
        packages = self.approve()

        def oom(record, overrides):
            return record["engine"] == "CYCLES" and overrides.get("device") != "CPU"

        # the thumbnail comes from sh_b and was already built, so only the final render climbs
        self.assertEqual(self.run_once(make_backend(self.clock, oom=oom))["state"], "DONE")
        rows = self.receipt(packages)["degradations"]
        self.assertEqual([r["action"] for r in rows], ["fresh_process", "tiled_no_persistent", "cpu_render"])
        ladder = json.loads((packages / "chunks/sh_b/ladder.json").read_text())
        self.assertEqual(ladder["step"], 4)

    def test_t24_texture_clamp_only_when_permitted(self):
        packages = self.approve()

        def oom(record, overrides):
            return record["engine"] == "CYCLES" and "texture_limit" not in overrides

        self.run_once(make_backend(self.clock, oom=oom), allow_texture_clamp=True)
        self.assertEqual(self.receipt(packages)["degradations"][-1]["action"], "texture_clamp_owner_review")

    def test_t24_exhausted_ladder_is_a_declared_failure(self):
        packages = self.approve()
        with self.assertRaises(GateFailureError) as caught:
            self.run_once(make_backend(self.clock, oom=lambda record, o: record["engine"] == "CYCLES"))
        self.assertEqual(caught.exception.code, "ERR_VRAM_EXCEEDED")
        self.assertEqual(caught.exception.details["degradations"][-1]["action"], "vram_exceeded")
        self.assertFalse((packages / "final").exists())

    def test_thumbnail_oom_during_build_is_recovered_and_receipted(self):
        def oom(record, overrides):
            return record["engine"] == "CYCLES" and "tile_size" not in overrides

        result = self.run_once(make_backend(self.clock, oom=oom))
        R.write_go(self.root, result)
        self.run_once(make_backend(self.clock, oom=oom))
        actions = [r["action"] for r in self.receipt(Path(result["packages"]))["degradations"]]
        self.assertEqual(actions.count("tiled_no_persistent"), 2)        # thumbnail and final render

    def test_stalled_render_is_restarted_once(self):
        stalls = {"left": 1}

        class Stalling(R.PillowBackend):
            def render(self, record, **kw):
                if kw["quality"] == "final" and stalls["left"]:
                    stalls["left"] -= 1
                    raise ResourceLimitError("cancelled", details={"cancelled": f"{HB.STALL_CODE}: test"})
                return super().render(record, **kw)

        self.assertEqual(self.run_once(Stalling())["state"], "WAITING_GO")
        stalls["left"] = 99
        shutil.rmtree(self.root / "jobs")
        with self.assertRaises(GateFailureError) as caught:
            self.run_once(Stalling())
        self.assertEqual(caught.exception.code, HB.STALL_CODE)


class LedgerTests(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_partition_clamps(self):
        self.assertEqual(CL.partition(0, 500, 0.001), [(0, 240), (240, 480), (480, 500)])
        self.assertEqual(CL.partition(3, 5, 10_000.0), [(3, 4), (4, 5)])

    def test_tar_with_an_extra_member_is_refused(self):
        frames = self.root / "f"
        frames.mkdir()
        (frames / "frame_000000.png").write_bytes(b"x")
        chunk = CL.publish_chunk(self.root / "shot", (0, 1), epoch=1, session="s", fingerprint="fp",
                                 frames_dir=frames, staging=self.root / "stage", evidence={"device": "CPU"})
        with tarfile.open(chunk.path / "frames.tar", "a") as tar:
            tar.add(frames / "frame_000000.png", arcname="../escape.png")
        with self.assertRaises(IntegrityError):
            CL.unpack(chunk, self.root / "out")
        self.assertFalse((self.root / "escape.png").exists())
        self.assertEqual(CL.live_chunks(self.root / "shot", [(0, 1)], "fp"), {})

    def test_disk_budget(self):
        free = lambda _p: types.SimpleNamespace(free=1024)
        with self.assertRaises(GateFailureError) as caught:
            CL.check_disk(self.root, 100, 1920, 1080, disk_usage=free)
        self.assertEqual(caught.exception.code, "ERR_DISK_BUDGET")

    def test_heartbeat_reports_a_stall_only_without_progress(self):
        clock, made = Clock(), [0]
        beat = HB.Heartbeat(self.root / "hb.json", session="s", epoch=1, clock=clock,
                            vram_probe=lambda: 0, rss_probe=lambda: 0)
        beat.task("render", "sh", progress=lambda: made[0], stall_after_s=600)
        clock.now = 599
        self.assertIsNone(beat.stall_reason())
        made[0] = 1
        clock.now = 700
        self.assertIsNone(beat.stall_reason())
        clock.now = 1400
        self.assertIn(HB.STALL_CODE, beat.stall_reason())
        self.assertGreaterEqual(beat.beat()["progress_seq"], 2)

    @unittest.skipUnless(sys.platform.startswith("linux"), "process groups")
    def test_broker_cancels_a_running_job(self):
        broker = ResourceBroker(cache_dir=self.root / "cache", poll_interval_s=0.05)
        with self.assertRaises(ResourceLimitError) as caught:
            broker.run_subprocess(["sleep", "30"], project_dir=self.root, job_id="stall", est_bytes=1,
                                  timeout_s=20, cancel_check=lambda: f"{HB.STALL_CODE}: test")
        self.assertIn(HB.STALL_CODE, caught.exception.details["cancelled"])
        self.assertFalse(CL.is_oom(caught.exception))

    @unittest.skipUnless(sys.platform.startswith("linux"), "shell stand-in for Blender")
    def test_run_managed_accepts_the_watchdog(self):
        import blender_runtime

        fake = self.root / "blender"
        fake.write_text("#!/bin/sh\nexec sleep 30\n")
        fake.chmod(0o755)
        with self.assertRaises(ResourceLimitError) as caught:
            blender_runtime.run_managed(__file__, [], executable=fake, project_dir=self.root / "p",
                                        cache_dir=self.root / "cache", timeout_s=20, est_bytes=1,
                                        log_path=self.root / "log", cancel_check=lambda: "stop now")
        self.assertEqual(caught.exception.details["cancelled"], "stop now")

    def test_jobs_and_memory_never_ship_in_an_edition(self):
        for path in ("jobs/run_01/job.json", "studio_memory/blobs/aa"):
            self.assertEqual(editions.classify_path(path), "private_excluded")


class WorkerSettingTests(unittest.TestCase):
    """What the OOM ladder and png16 ask for must actually reach the scene."""

    def test_resource_settings_reach_cycles(self):
        from blender import studio_scene_render_worker as W

        scene = types.SimpleNamespace(render=types.SimpleNamespace(image_settings=types.SimpleNamespace()),
                                      cycles=types.SimpleNamespace())
        W._apply_resource_settings(scene, {"color_depth": "16", "tile_size": 512, "persistent_data": False,
                                           "texture_limit": "2048"}, "CYCLES")
        self.assertEqual(scene.render.image_settings.color_depth, "16")
        self.assertEqual((scene.cycles.use_auto_tile, scene.cycles.tile_size), (True, 512))
        self.assertEqual(scene.cycles.texture_limit_render, "2048")
        self.assertFalse(scene.render.use_persistent_data)

    def test_live_solver_is_refused_at_render_time(self):
        from blender import studio_scene_render_worker as W

        cloth = types.SimpleNamespace(type="CLOTH", name="Cloth",
                                      point_cache=types.SimpleNamespace(is_baked=False))
        scene = types.SimpleNamespace(objects=[types.SimpleNamespace(name="cape", modifiers=[cloth])])
        with self.assertRaises(Exception) as caught:
            W._require_baked_sims(scene)
        self.assertIn("ERR_UNBAKED_SIM", str(caught.exception))
        cloth.point_cache.is_baked = True
        W._require_baked_sims(scene)


if __name__ == "__main__":
    unittest.main()
