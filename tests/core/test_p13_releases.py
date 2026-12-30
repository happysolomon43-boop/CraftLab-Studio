"""Pinned ``studio-release/v1`` application: signed, in scope, applied, or the run stops."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from production_engine.memory import champions as C
from production_engine.memory import governance as G
from production_engine.memory.ledger import Ledger
from production_engine.verify.refinement_loop import graduate_house_anchor
from studio_core.io import read_json_strict
from studio_pipeline import bundle_runner, releases as R
from studio_registry import params as P
from tests.core import p13_runner_fixtures as F
from tests.core.test_p13_rsi import reel

VIEW = {"medium": "realistic_3d"}
SHOW = "invented_show"


def code_of(call) -> str:
    try:
        call()
    except Exception as exc:
        return getattr(exc, "code", type(exc).__name__)
    return "NO_ERROR"


class Memory(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.lock = self.root / "governance.lock"
        G.write_lock(self.lock)
        C.keygen(self.root / "owner.key", lock_path=self.lock)
        self.key = C.load_key(self.root / "owner.key")
        self.ledger = Ledger(self.root / "memory")
        self.office = C.Office(self.ledger, lock_path=self.lock)

    def release(self, params, department="audio", engine="EEVEE", show=SHOW, sign=True):
        scope = {"medium": "realistic_3d", "show": show, "department": department, "engine": engine}
        doc = P.validate_release({"schema": P.RELEASE_SCHEMA, "release_id": f"{department}-test", "scope": scope,
                                  "params": params, "parent": None})
        sha = C.put_json(self.ledger, doc)
        if sign:
            name = C.stream("champion", scope)
            if not self.ledger.heads(name):
                self.office.baseline(scope, self.key, reel())
            head = self.office.champion(scope)
            v0 = head.v0_sha
            self.office._sign_and_append(name, self.key, {"type": "champion.set", "action": "promote", "release": sha,
                                                          "v0": v0, "reel": v0}, [head.event])
        return {department: "sha256:" + sha}

    def load(self, lock, view=None):
        return R.load(lock, {"show": SHOW, **VIEW} if view is None else view, self.ledger.root, lock_path=self.lock)


class Loading(Memory):
    def test_nothing_pinned_needs_no_memory(self):
        self.assertEqual(R.load({}, None, self.root / "absent").rows, [])
        self.assertFalse((self.root / "absent").exists())

    def test_refusals(self):
        duck = {"audio.music_duck_db": 1.2}
        cases = {
            "ERR_UNSIGNED_RELEASE": self.release({"audio.duck_release_ms": 1.5}, sign=False),
            "ERR_SCOPE_CONTAMINATION": self.release(duck, show="another_show"),
        }
        for code, lock in cases.items():
            self.assertEqual(code_of(lambda: self.load(lock)), code)
        good = self.release(duck)
        self.assertEqual(code_of(lambda: self.load({"motion": good["audio"]})), "ERR_SCOPE_CONTAMINATION")
        self.assertEqual(code_of(lambda: self.load(good, view={"show": SHOW})), "ERR_SCOPE_CONTAMINATION")
        # All 16 finish parameters are now supported by live hooks.
        rim = self.release({"lighting.rim_gain": 1.2}, department="lighting")
        self.assertEqual(self.load(rim).rows[0]["params"]["lighting.rim_gain"], 1.2)

    def test_rolled_back_release_stays_usable_and_engine_is_checked(self):
        lock = self.release({"audio.music_duck_db": 1.2}, engine="CYCLES")
        scope = {"medium": "realistic_3d", "show": SHOW, "department": "audio", "engine": "CYCLES"}
        self.office.rollback(scope, self.key, None)
        loaded = self.load(lock)
        loaded.check_engines([{"engine": "CYCLES"}])
        self.assertEqual(code_of(lambda: loaded.check_engines([{"engine": "BLENDER_EEVEE"}])),
                         "ERR_SCOPE_CONTAMINATION")

    def test_apply(self):
        loaded = self.load({
            **self.release({"audio.music_duck_db": 1.25, "audio.duck_release_ms": 2.0}),
            **self.release({"motion.breath_amp": 0.5, "motion.overshoot": 1.2, "motion.settle_damping": 0.9,
                            "compensation.exposure_ev": 0.1}, department="motion"),
            **self.release({"lighting.rim_gain": 1.2, "lighting.fill_ratio_mult": 0.85}, department="lighting"),
            **self.release({"look_comp.bloom_thresh": 1.1, "look_comp.terminator_softness": 1.2}, department="look_comp"),
            **self.release({"linework.width_mult": 1.15, "linework.crease_deg": 0.95}, department="linework"),
            **self.release({"camera.headroom_bias": 1.05, "camera.ease_curve": 1.1}, department="camera"),
            **self.release({"vfx.dust_density_mult": 0.8, "vfx.flash_gain": 1.1}, department="vfx"),
        })
        spec = {"ducking": {"duck_db": -40.0}, "takes": []}
        self.assertEqual(loaded.apply_mix(spec)["ducking"], {"duck_db": -48.0, "release_ms": 500.0})
        self.assertEqual(spec["ducking"], {"duck_db": -40.0})
        shots = [{"engine": "BLENDER_EEVEE", "world": True, "acting": {"step": 1}},
                 {"engine": "CYCLES", "world": True, "acting": {"step": 1}}]
        self.assertEqual(loaded.apply_acting(shots), [])
        self.assertEqual(
            [g["id"] for g in loaded.apply_acting([{"engine": "EEVEE", "acting": {"step": 1}}])],
            ["release:motion.breath_amp", "release:motion.overshoot", "release:motion.settle_damping"],
        )
        self.assertEqual([s["acting"].get("breath_amp") for s in shots], [0.5, None])
        self.assertEqual([s["acting"].get("motion_overshoot") for s in shots], [1.2, None])
        self.assertEqual([s["acting"].get("settle_damping_mult") for s in shots], [0.9, None])
        records = [{"engine": "EEVEE", "color": {"exposure": 0.2}}, {"engine": "CYCLES"}]
        loaded.apply_records(records)
        self.assertEqual((records[0]["color"]["exposure"], records[1].get("color")), (0.3, None))
        self.assertEqual(records[0]["finish"]["lighting.rim_gain"], 1.2)
        self.assertEqual(records[0]["finish"]["vfx.flash_gain"], 1.1)
        self.assertNotIn("finish", records[1])


class InARun(Memory):
    def run_bundle(self, lock, name):
        bundle = F.build_bundle(self.root / name / "bundle", releases=lock, view=VIEW)
        options = F.run_options(self.root / name, F.PillowBackend(), memory_root=self.ledger.root,
                                governance_lock=self.lock)
        result = bundle_runner.run_bundle(bundle, **options)
        return Path(result["packages"]) / "build"

    def test_pinned_releases_reach_the_build(self):
        plain = self.run_bundle({}, "plain")
        engine = read_json_strict(plain / "build.json")["shots"][0]["engine"]
        base = read_json_strict(plain / "audio" / "mix.json")
        lock = self.release({"audio.music_duck_db": 1.2, "compensation.exposure_ev": 0.1}, engine=engine)
        build = self.run_bundle(lock, "pinned")
        record = read_json_strict(build / "build.json")
        for before, after in zip(read_json_strict(plain / "build.json")["shots"], record["shots"]):
            moved = after.get("color", {}).get("exposure", 0.0) - before.get("color", {}).get("exposure", 0.0)
            self.assertAlmostEqual(moved, 0.1 if after["engine"] == engine else 0.0)
        mix = read_json_strict(build / "audio" / "mix.json")
        if "ducking" in base:
            self.assertAlmostEqual(mix["ducking"]["duck_db"], base["ducking"]["duck_db"] * 1.2)
        ledger = read_json_strict(build / "execution_ledger.json")
        won = {r["param"] for r in ledger["parameters"] if r["winning_source"] == "studio_release"}
        self.assertEqual(won, {"audio.music_duck_db", "compensation.exposure_ev"})


class Graduation(unittest.TestCase):
    def test_bundle_mode_keeps_evidence_but_never_graduates(self):
        row = {"shot_sha256": "a" * 64, "channel": "A", "replaced_slot": "slot_1", "blind_verdict": "win",
               "q_min": 3, "h3_score": 4, "identity_clean": True}
        with tempfile.TemporaryDirectory() as temp:
            with patch.dict(os.environ, {"STUDIO_BUNDLE_MODE": "1"}):
                for _ in range(3):
                    self.assertFalse(graduate_house_anchor(row, cache_root=temp)["graduated"])
            with patch.dict(os.environ, {"STUDIO_BUNDLE_MODE": ""}):
                first = graduate_house_anchor(row, cache_root=temp)
        self.assertEqual((first["qualifying_wins"], first["graduated"]), (1, False))


if __name__ == "__main__":
    unittest.main()
