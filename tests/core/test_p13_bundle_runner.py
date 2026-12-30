"""P13.3: two-phase bundle runner (T01, T03, T04, T06, T07, T18 and resume/tamper behaviour)."""
from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

import production_studio
from production_engine.runtime import package_store, scene_compiler as sc
from studio_core import wire
from studio_core.io import GateFailureError, IntegrityError, SchemaError, sha256_file
from tests.core import p13_runner_fixtures as R

HAVE_MEDIA = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))
try:
    import numpy  # noqa: F401
    import soundfile  # noqa: F401
    from studio_pipeline import backends, bundle_plan, bundle_runner
except ImportError:                                                  # pragma: no cover
    bundle_runner = None


def error_code(fn) -> str:
    try:
        fn()
    except Exception as exc:                                          # noqa: BLE001 - asserting the code
        return getattr(exc, "code", type(exc).__name__)
    return "ok"


@unittest.skipUnless(bundle_runner and HAVE_MEDIA, "needs numpy, soundfile and ffmpeg")
class TwoPhaseTests(unittest.TestCase):
    """One finished run, shared by the read-only assertions."""

    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.temp.name)
        cls.bundle = R.build_bundle(cls.root / "bundle")
        cls.backend = R.PillowBackend()
        cls.first = cls.run_once(cls.backend)
        cls.builds_after_previs = list(cls.backend.builds)
        R.write_go(cls.root, cls.first)
        cls.second = cls.run_once(cls.backend)
        cls.packages = Path(cls.second["packages"])

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    @classmethod
    def run_once(cls, backend, **extra):
        return bundle_runner.run_bundle(cls.bundle, **R.run_options(cls.root, backend, **extra))

    def read(self, rel: str) -> Any:
        return json.loads((self.packages / rel).read_text())

    def test_first_launch_stops_at_waiting_go_without_a_film(self):
        self.assertEqual((self.first["state"], self.first["exit_code"]), ("WAITING_GO", 0))

    def test_go_completes_without_rebuilding(self):
        self.assertEqual((self.second["state"], self.second["exit_code"]), ("DONE", 0))
        self.assertEqual(self.backend.builds, self.builds_after_previs)          # build once, render many

    def test_every_package_is_complete_and_chained(self):
        build, previs = self.read("build/build.json"), self.read("previs/previs.json")
        receipt = self.read("final/receipt.json")
        refs = {n: package_store.package_ref(package_store.open_package(self.packages / n))
                for n in ("build", "previs", "final")}
        self.assertEqual(build["bundle"], self.second["bundle"])
        self.assertEqual(previs["build"], refs["build"])
        self.assertEqual((receipt["build"], receipt["previs"]), (refs["build"], refs["previs"]))
        self.assertEqual(receipt["go"], "sha256:" + sha256_file(self.root / "control" / "go.json"))
        wire.validate(wire.RECEIPT_SCHEMA, receipt)
        for entry in receipt["files"]:
            self.assertEqual(sha256_file(self.packages / "final" / entry["path"]), entry["sha256"])

    def test_final_deliverables_and_parity(self):
        final = self.packages / "final"
        for rel in ("film.mp4", "master.wav", "still.png", "execution_ledger.json", "capability_gaps.json",
                    "av_parity.json", "studio/beat_timing_report.json", "studio/studio_postmortem.json",
                    "studio/master_gain.f32", "studio/hold_regions.json", "studio/evidence.jsonl",
                    "stems/dialogue.wav", "stems/ambience.wav"):
            self.assertTrue((final / rel).is_file(), rel)
        parity = self.read("final/av_parity.json")
        self.assertTrue(parity["ok"])
        self.assertEqual((parity["frames_decoded"], parity["samples_expected"]), (R.FRAMES, R.SAMPLES))

    def test_every_intent_is_verified_and_producer_gate_is_deferred(self):
        ledger = self.read("final/execution_ledger.json")
        self.assertEqual({r["id"] for r in ledger["rows"]}, {i["id"] for i in R.intents()})
        self.assertTrue(all(r["verified"] for r in ledger["rows"]))
        self.assertEqual(ledger["gates"]["ST-G4"], "deferred_to_producer")

    def test_previs_measures_the_heaviest_frame_of_each_shot(self):
        previs = self.read("previs/previs.json")
        self.assertEqual(set(previs["t_frame_s"]), {"sh_a", "sh_b"})
        self.assertTrue((self.packages / "previs/probe_frames/sh_b/frame_000060.png").is_file())
        self.assertFalse(list((self.packages / "previs").rglob("*.job.json")))

    def test_relaunch_after_done_does_nothing(self):
        before = list(self.backend.renders)
        again = self.run_once(self.backend)
        self.assertEqual(again["state"], "DONE")
        self.assertEqual(self.backend.renders, before)

    def test_run_id_cannot_be_reused_for_another_bundle(self):
        other = R.build_bundle(self.root / "other", extra_assets={"assets/unused_note.wav": R.wav_bytes(0.1, 300)})
        options = R.run_options(self.root, R.PillowBackend())
        self.assertEqual(error_code(lambda: bundle_runner.run_bundle(other, **options)), "ERR_RUN_CONFLICT")


@unittest.skipUnless(bundle_runner and HAVE_MEDIA, "needs numpy, soundfile and ffmpeg")
class ControlTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.bundle = R.build_bundle(self.root / "bundle")
        self.backend = R.PillowBackend()

    def go(self, **extra):
        return bundle_runner.run_bundle(self.bundle, **R.run_options(self.root, self.backend, **extra))

    def test_older_epoch_is_fenced_out(self):
        self.go(epoch=3)
        self.assertEqual(error_code(lambda: self.go(epoch=2)), "ERR_FENCED")

    def test_t06_mismatched_go_is_ignored(self):
        waiting = self.go()
        for override in ({"previs": "sha256:" + "0" * 64}, {"run": "run_02"}, {"decision": "hold"}):
            R.write_go(self.root, waiting, **override)
            self.assertEqual(self.go()["state"], "WAITING_GO", override)
        job = json.loads((self.root / "jobs/run_01/job.json").read_text())
        self.assertEqual(len(job["ignored_go"]), 3)
        self.assertFalse((Path(waiting["packages"]) / "final").exists())

    def test_t06_stop_prevents_the_final_render(self):
        waiting = self.go()
        R.write_go(self.root, waiting)
        (self.root / "control" / "stop_run_01.json").write_text(json.dumps(
            {"schema": wire.STOP_SCHEMA, "bundle": waiting["bundle"], "run": "run_01", "reason": "recast",
             "by": "owner"}))
        stopped = self.go()
        self.assertEqual((stopped["state"], stopped["exit_code"]), ("STOPPED", 3))
        self.assertFalse((Path(waiting["packages"]) / "final").exists())
        self.assertFalse(any(q == "final" and e - s > 1 for _i, q, s, e in self.backend.renders))

    def test_malformed_go_is_waited_out_not_fatal(self):
        waiting = self.go()
        path = R.write_go(self.root, waiting)
        path.write_text('{"schema": "craftl')
        self.assertEqual(self.go()["state"], "WAITING_GO")

    def test_go_that_arrives_while_waiting(self):
        now = [0.0]
        waiting = self.go()

        def sleep(seconds):
            now[0] += seconds
            R.write_go(self.root, waiting)

        result = self.go(go_timeout=60, clock=lambda: now[0], sleep=sleep)
        self.assertEqual(result["state"], "DONE")

    def test_session_death_resumes_finished_shots(self):
        waiting = self.go()
        R.write_go(self.root, waiting)
        self.backend.fail_on_shot = "sh_b"
        with self.assertRaises(RuntimeError):
            self.go()
        self.backend = R.PillowBackend()
        self.assertEqual(self.go()["state"], "DONE")
        self.assertEqual(self.backend.builds, [])
        finals = [s for s, q, a, b in self.backend.renders if q == "final" and b - a > 1]
        self.assertEqual(finals, ["sh_b"])

    def test_damaged_frame_forces_that_shot_to_render_again(self):
        waiting = self.go()
        R.write_go(self.root, waiting)
        self.backend.fail_on_shot = "sh_b"
        with self.assertRaises(RuntimeError):
            self.go()
        next((self.root / "jobs/run_01/packages").rglob("chunks/sh_a/*/e1/frames.tar")).write_bytes(b"torn")
        self.backend = R.PillowBackend()
        self.assertEqual(self.go()["state"], "DONE")
        finals = [s for s, q, a, b in self.backend.renders if q == "final" and b - a > 1]
        self.assertEqual(finals, ["sh_a", "sh_b"])

    def test_tampered_build_package_fails_closed(self):
        waiting = self.go()
        target = Path(waiting["packages"]) / "build" / "audio" / "master.wav"
        data = bytearray(target.read_bytes())
        data[-1] ^= 1
        target.write_bytes(bytes(data))
        self.assertEqual(error_code(self.go), "ERR_PACKAGE_INTEGRITY")


@unittest.skipUnless(bundle_runner and HAVE_MEDIA, "needs numpy, soundfile and ffmpeg")
class RefusalTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def refuse(self, *, docs=None, rows=None, backend=None, **kwargs) -> str:
        bundle = R.build_bundle(self.root / "bundle", docs=docs, rows=rows, **kwargs)
        backend = backend or R.PillowBackend()
        code = error_code(lambda: bundle_runner.run_bundle(bundle, **R.run_options(self.root, backend)))
        self.assertFalse(list(self.root.glob("jobs/run_01/packages/*/*/build/COMPLETE.json")), "nothing published")
        return code

    def test_t03_unknown_intent_kind(self):
        rows = R.intents()
        rows[0]["kind"] = "teleport"
        self.assertEqual(self.refuse(rows=rows), "ERR_UNKNOWN_INTENT")

    def test_t03_unread_contract_leaf(self):
        docs = R.contracts()
        docs["studio_contracts/shots.json"]["shots"][0]["mood"] = "tense"
        self.assertEqual(self.refuse(docs=docs), "ERR_UNCONSUMED_FIELD")

    def test_t03_blank_outside_the_whitelist(self):
        docs = R.contracts()
        docs["studio_contracts/still.json"]["still"]["overlay_text"] = {"$blank": "ctx.secret"}
        self.assertEqual(self.refuse(docs=docs), "ERR_BLANK")

    def test_whitelisted_blank_is_filled(self):
        docs = R.contracts()
        docs["studio_contracts/still.json"]["still"]["overlay_text"] = {"$blank": "ctx.timebase_ref"}
        bundle = R.build_bundle(self.root / "bundle", docs=docs)
        result = bundle_runner.run_bundle(bundle, **R.run_options(self.root, R.PillowBackend()))
        build = json.loads((Path(result["packages"]) / "build/build.json").read_text())
        self.assertEqual(build["still"]["overlay_text"], "24/1")

    def test_contract_row_no_intent_asks_for(self):
        rows = [r for r in R.intents() if r["id"] != "I004"]
        self.assertEqual(self.refuse(rows=rows), "ERR_UNCONSUMED_FIELD")

    def test_declared_should_gap_is_recorded_not_dropped(self):
        rows = R.intents()
        rows[3].update(fate="gap", priority="should")
        bundle = R.build_bundle(self.root / "bundle", rows=rows)
        result = bundle_runner.run_bundle(bundle, **R.run_options(self.root, R.PillowBackend()))
        gaps = json.loads((Path(result["packages"]) / "build/capability_gaps.json").read_text())
        self.assertEqual([g["id"] for g in gaps["gaps"]], ["I004"])

    def test_every_approved_take_must_be_placed(self):
        self.assertEqual(self.refuse(extra_takes={"stems/L002.wav": R.wav_bytes(0.3, 210)}), "ERR_INTENT_VANISHED")

    def test_shot_gap_is_refused(self):
        docs = R.contracts()
        docs["studio_contracts/shots.json"]["shots"][0]["end_frame"] = R.CUT - 1
        self.assertEqual(self.refuse(docs=docs), "ERR_SHOT_COVERAGE")

    def test_baked_cue_refuses_dsp(self):
        rows = R.intents()
        rows[2]["fate"] = "baked"
        self.assertEqual(self.refuse(rows=rows), "ERR_BAKED_DSP")

    def test_drop_must_sit_on_its_intent_sample(self):
        rows = R.intents()
        rows[5]["sample"] += 1
        self.assertEqual(self.refuse(rows=rows), "ERR_CLOCK")

    def test_net3_catches_a_build_that_did_not_happen(self):
        class Lying(R.PillowBackend):
            def verify(self, record, *, build_dir):
                return record["id"] != "sh_b", {"claimed": record["id"]}

        self.assertEqual(self.refuse(backend=Lying()), "ERR_INTENT_UNVERIFIED")

    def test_headless_prompt_fails_the_run(self):
        class Asking(R.PillowBackend):
            def build(self, shot, **kwargs):
                input("overwrite? ")

        self.assertEqual(self.refuse(backend=Asking()), "ERR_INTERACTIVE_PROMPT")

    def test_t04_speech_tools_and_companion_code_are_unimportable(self):
        seen = {}

        class Probing(R.PillowBackend):
            def build(self, shot, **kwargs):
                for name in ("audio_tools.make_voice", "audio_tools.expression", "audio_tools.word_alignment",
                             "craftlab"):
                    seen[name] = error_code(lambda n=name: __import__(n))
                seen["mode"] = os.environ.get("STUDIO_BUNDLE_MODE")
                seen["home"] = os.environ["HOME"]
                return super().build(shot, **kwargs)

        bundle = R.build_bundle(self.root / "bundle")
        home = os.environ.get("HOME")
        bundle_runner.run_bundle(bundle, **R.run_options(self.root, Probing()))
        self.assertEqual(seen["audio_tools.make_voice"], "ERR_TAKE_MUTATION")
        self.assertEqual(seen["audio_tools.expression"], "ERR_TAKE_MUTATION")
        self.assertEqual(seen["audio_tools.word_alignment"], "ERR_TAKE_MUTATION")
        self.assertEqual(seen["craftlab"], "ERR_FORBIDDEN_TRANSFER")
        self.assertEqual((seen["mode"], seen["home"]), ("1", str(self.root / "jobs/run_01/home")))
        self.assertEqual(os.environ.get("HOME"), home)                       # restored

    def test_t18_bundle_mode_never_discovers_the_shared_reference_library(self):
        from production_engine.verify import smart_verify

        planted = self.root / "cache" / "ref_library"
        planted.mkdir(parents=True)
        (planted / "planted.png").write_bytes(b"not a reference")
        scan = lambda: smart_verify._scan_channel_a(None, "realistic_3d", ("lighting",), None, planted)
        seen = {}

        class Scanning(R.PillowBackend):
            def build(self, shot, **kwargs):
                seen["inside"] = scan()
                return super().build(shot, **kwargs)

        bundle = R.build_bundle(self.root / "bundle")
        with mock.patch.object(Path, "rglob", autospec=True, side_effect=Path.rglob) as walk:
            with mock.patch.dict(os.environ, {"STUDIO_BUNDLE_MODE": "1"}):
                self.assertEqual(scan(), ("absent", []))
            self.assertFalse([c for c in walk.call_args_list if c.args[0] == planted.resolve()])
        bundle_runner.run_bundle(bundle, **R.run_options(self.root, Scanning()))
        self.assertEqual(seen["inside"], ("absent", []))


@unittest.skipUnless(bundle_runner, "needs numpy and soundfile")
class CommandLineTests(unittest.TestCase):
    def run_cli(self, state: str, *extra: str):
        result = {"ok": state != "STOPPED", "state": state, "exit_code": 3 if state == "STOPPED" else 0}
        with tempfile.TemporaryDirectory() as temp, \
                mock.patch.object(bundle_runner, "run_bundle", return_value=result) as run, \
                contextlib.redirect_stdout(io.StringIO()) as out:
            code = production_studio.main(["render", "bundle", temp, "--run", "r1", *extra, "--json"])
        return code, run.call_args, json.loads(out.getvalue())

    def test_flags_reach_the_runner(self):
        code, call, envelope = self.run_cli(
            "WAITING_GO", "--epoch", "2", "--go-watch", "file:/tmp/go.json, drive", "--go-timeout", "5", "--headless")
        self.assertEqual((code, envelope["ok"], envelope["data"]["state"]), (0, True, "WAITING_GO"))
        self.assertEqual(call.kwargs["go_watch"], ("file:/tmp/go.json", "drive"))
        self.assertEqual((call.kwargs["run_id"], call.kwargs["epoch"], call.kwargs["go_timeout"]), ("r1", 2, 5.0))

    def test_stop_exits_3(self):
        code, _call, envelope = self.run_cli("STOPPED")
        self.assertEqual((code, envelope["error"]["code"]), (3, "ERR_STOPPED"))

    def test_unknown_digest_is_a_usage_failure(self):
        with tempfile.TemporaryDirectory() as temp, contextlib.redirect_stdout(io.StringIO()):
            code = production_studio.main(
                ["render", "bundle", "nope", "--run", "r1", "--store-root", temp, "--json"])
        self.assertEqual(code, 2)


class FakeBlender:
    """Stands in for ``run_managed``: answers each worker job the way the real workers document."""

    def __init__(self):
        self.jobs: list[dict[str, Any]] = []
        self.netns: list[bool] = []

    def __call__(self, script, args, **kwargs):
        job = json.loads(Path(args[0]).read_text())
        self.jobs.append(job)
        self.netns.append(kwargs["netns"])
        if job["schema"] == sc.SCENE_BUILD_JOB_SCHEMA:
            revision = json.loads(Path(job["scene_revision_path"]).read_text())
            blend = Path(job["out_blend_path"])
            blend.write_bytes(json.dumps(revision["frame_range"]).encode())
            receipt = {"schema": sc.SCENE_BUILD_RECEIPT_SCHEMA, "out_blend_sha256": sha256_file(blend),
                       "linked_masters": [f"//../masters/{m['sha256']}.blend" for m in revision["masters"]],
                       "frame_range": revision["frame_range"], "camera_matrix": [[1.0]]}
        elif job["schema"] == backends.ACTING_JOB_SCHEMA:
            receipt = {"schema": "studio-acting-receipt/v1", "keyed": [], "actions": [], "hold_regions": [],
                       "objects": [], "not_applied": [], "out_blend_sha256": sha256_file(job["blend_path"])}
        elif job["schema"] == backends.BAKE_JOB_SCHEMA:
            receipt = {"schema": "studio-sim-bake-receipt/v1", "baked": [],
                       "out_blend_sha256": sha256_file(job["blend_path"])}
        else:
            from PIL import Image

            out = Path(job["out_dir"])
            manifest = {}
            for f in range(*job["frames"]):
                Image.new("RGB", (job["format"]["width"], job["format"]["height"]), (90, 90, 90)).save(
                    out / f"frame_{f:06d}.png")
                manifest[f"frame_{f:06d}.png"] = sha256_file(out / f"frame_{f:06d}.png")
            receipt = {"schema": sc.SCENE_RENDER_RECEIPT_SCHEMA, "frames_written": sorted(manifest),
                       "sha256_manifest": manifest, "actual_engine": job["engine"], "actual_device": "CPU"}
        Path(args[1]).write_text(json.dumps(receipt))
        return {"ok": True}


@unittest.skipUnless(bundle_runner, "needs numpy and soundfile")
class BlenderBackendTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.fake = FakeBlender()
        self.backend = backends.BlenderBackend(self.root / "work", run_managed=self.fake, netns=False)
        (self.root / "bundle/assets").mkdir(parents=True)
        (self.root / "bundle/assets/hero.blend").write_bytes(b"BLENDER-master")
        (self.root / "bundle/assets/track.json").write_text(json.dumps({"frames": [{"frame": 2, "lens": 35}]}))

    def asset(self, rel):
        return {"path": rel, "sha256": sha256_file(self.root / "bundle" / rel)}

    def build(self):
        shot = {"id": "sh_a", "start_frame": 0, "end_frame": 4, "engine": "EEVEE", "samples": 16,
                "true_freeze": False, "heaviest_frame": 1, "world": None,
                "masters": [{"subject_id": "hero", **self.asset("assets/hero.blend")}],
                "cameras": [{"id": "CAM_PROD_main", "track": self.asset("assets/track.json")}]}
        return self.backend.build(shot, bundle_dir=self.root / "bundle", build_dir=self.root / "build",
                                  fps=(24, 1), resolution=(320, 180), frame_offset=240, bundle_ref="sha256:abc")

    def test_scene_frames_are_offset_and_assets_travel_with_the_package(self):
        record = self.build()
        revision = json.loads((self.root / "build/shots/sh_a.revision.json").read_text())
        self.assertEqual(revision["frame_range"], [240, 244])
        track = json.loads((self.root / "build/tracks/sh_a_0.json").read_text())
        self.assertEqual(track["frames"][0]["frame"], 242)
        self.assertEqual(len(list((self.root / "build/masters").glob("*.blend"))), 1)
        ok, measured = self.backend.verify(record, build_dir=self.root / "build")
        self.assertTrue(ok, measured)

    def test_acting_is_keyed_after_the_scene_and_before_the_bake(self):
        self.build()
        self.assertEqual([j["schema"] for j in self.fake.jobs],
                         [sc.SCENE_BUILD_JOB_SCHEMA, backends.ACTING_JOB_SCHEMA, backends.BAKE_JOB_SCHEMA])

    def test_render_jobs_stay_canonical(self):
        record = self.build()
        out = self.root / "out" / "frames"
        info = self.backend.render(record, build_dir=self.root / "build", frames=(1, 3), out_dir=out,
                                   resolution=(161, 91), quality="previs")
        job = self.fake.jobs[-1]
        self.assertEqual((job["frames"], job["frame_offset"], job["samples"]), ([1, 3], 240, 8))
        self.assertEqual(job["format"], {"width": 160, "height": 90})
        self.assertEqual(job["shot_seed"], backends.shot_seed("sha256:abc", "sh_a"))
        self.assertEqual(info["device"], "CPU")
        self.assertEqual(sorted(p.name for p in out.iterdir()), ["frame_000001.png", "frame_000002.png"])

    def test_render_outside_the_shot_is_refused(self):
        record = self.build()
        with self.assertRaises(GateFailureError):
            self.backend.render(record, build_dir=self.root / "build", frames=(3, 9), out_dir=self.root / "o",
                                resolution=(320, 180), quality="final")

    def test_changed_scene_fails_verification(self):
        record = self.build()
        (self.root / "build/shots/sh_a.blend").write_bytes(b"edited")
        self.assertFalse(self.backend.verify(record, build_dir=self.root / "build")[0])


if __name__ == "__main__":
    unittest.main()
