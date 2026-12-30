"""P13.6 Studio-RSI gates: T08 (null rate), T10 (variety), T11 (signatures), T13 (governance)."""
from __future__ import annotations

import hashlib
import random
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from production_engine.memory import champions as C
from production_engine.memory import ed25519, variety
from production_engine.memory import governance as G
from production_engine.memory import trials as T
from production_engine.memory.ledger import Ledger
from studio_core.io import SchemaError

SCOPE = {"medium": "cel", "show": "s1", "department": "lighting", "engine": "CYCLES"}
CHANGE = {"lighting.rim_gain": 1.1}


def sha(text):
    return hashlib.sha256(text.encode()).hexdigest()


def reel(spread=1.0, seed=7):
    rng = random.Random(seed)
    return {sha(f"reel{i}"): {"mood": ("calm", "tense")[i % 2],
                              "features": [spread * (rng.gauss(0, 1) + 3 * (i % 2)) for _ in range(4)]}
            for i in range(24)}


def units(count=16, **measure):
    good = {"intents": ["I1"], "clipped_frac": 0.001, "t_frame_s": 10.0}
    return [{"id": f"u{i}", "setup_sha256": sha(f"setup{i}"), "kind": "still", "tier": "final",
             "champion": {"sha256": sha(f"champ{i}"), "measure": good},
             "challenger": {"sha256": sha(f"chal{i}"), "measure": {**good, **measure}}} for i in range(count)]


CATCHES = [{"clean_sha256": sha(f"clean{i}"), "damaged_sha256": sha(f"damaged{i}")} for i in range(6)]


class OfficeCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name)
        self.lock = self.tmp / "governance.lock"
        G.write_lock(self.lock)
        C.keygen(self.tmp / "owner.key", lock_path=self.lock)
        self.key = C.load_key(self.tmp / "owner.key")
        self.ledger = Ledger(self.tmp / "memory")
        self.office = C.Office(self.ledger, lock_path=self.lock)

    def trial(self, scope=SCOPE, **kw):
        self.office.open_trial(scope, kw.pop("change", CHANGE), units=kw.pop("units", units()),
                               catches=CATCHES, reel=kw.pop("reel", reel()), seed="fixed", **kw)

    def answer(self, scope=SCOPE, *, wrong_catch=False, prefer_good=True, session="one"):
        trial = self.office.current_trial(scope)[1]
        for item in T.build_sheet(trial["seed"], trial["units"], trial["catches"]):
            good = item["good_side"] if prefer_good else "ab".replace(item["good_side"], "")
            if item["catch"]:
                good = "ab".replace(item["good_side"], "") if wrong_catch else item["good_side"]
            self.office.pick(scope, item["item"], good, session=session)


class SequentialTests(unittest.TestCase):
    def test_null_challengers_promote_at_most_five_percent_of_the_time(self):
        rng = random.Random(13)
        runs = 10_000
        promoted = sum(T.sequential([rng.random() < 0.5 for _ in range(40)])["decision"] == "promote"
                       for _ in range(runs))
        self.assertLessEqual(promoted / runs, 0.05)

    def test_the_sheet_hides_sides_and_has_a_catch_in_every_block(self):
        key = T.build_sheet("s", units(16), CATCHES)
        self.assertEqual(sum(i["catch"] for i in key), 3)
        self.assertEqual([i["item"] for i in key], [f"q{n:03d}" for n in range(1, 20)])
        self.assertEqual({k for row in T.public_sheet(key) for k in row}, {"item", "a_sha256", "b_sha256"})
        self.assertEqual({i["good_side"] for i in key}, {"a", "b"})

    def test_conflicting_picks_are_not_a_win(self):
        key = T.build_sheet("s", units(8), CATCHES)
        picks = [{"session": s, "item": i["item"], "choice": i["good_side"]} for s in "xy" for i in key]
        first = next(i for i in key if not i["catch"])
        for row in picks:
            if row["session"] == "y" and row["item"] == first["item"]:
                row["choice"] = "none"
        self.assertEqual(T.evaluate(key, picks)["wins"], 7)


class UnitLockTests(unittest.TestCase):
    def test_each_lock_rejects_on_one_unit_and_unmeasured_is_a_miss(self):
        for measure, name in (({"clipped_frac": 0.006}, "clipped_frac"), ({"t_frame_s": 11.6}, "t_frame_s"),
                              ({"intents": []}, "intents:lost"), ({"vram_gb": 14.0}, "vram_gb"),
                              ({"clipped_frac": None}, "clipped_frac:unmeasured"),
                              ({"contact_gap_mm": 2.1}, "contact_gap_mm"),
                              ({"overlay_contrast": 4.4}, "overlay_contrast")):
            with self.subTest(name=name):
                self.assertEqual(T.unit_lock_failures(units(1, **measure)[0], "lighting"), [name])

    def test_brightness_is_matched_or_the_challenger_is_refused(self):
        self.assertEqual(T.solve_exposure(0.2, 0.203), 0.0)
        self.assertAlmostEqual(T.solve_exposure(0.2, 0.25), -0.3219, places=4)
        with self.assertRaises(T.TrialError):
            T.solve_exposure(0.2, 0.4)


class VarietyTests(unittest.TestCase):
    def test_a_flattening_challenger_fails_the_reel_guard(self):
        report = variety.check(reel(), reel(spread=0.4))
        self.assertFalse(report["ok"])
        self.assertIn("diversity", {f["part"] for f in report["failures"]})
        self.assertTrue(variety.check(reel(), reel())["ok"])

    def test_drifting_onto_another_show_fails(self):
        other = {k: {**v, "features": [x + 5 for x in v["features"]]} for k, v in reel(seed=9).items()}
        report = variety.check(reel(), other, others={"champion/cel/s2/lighting": (other, other)})
        self.assertIn("show_separation", {f["part"] for f in report["failures"]})


class PromotionTests(OfficeCase):
    CONTINUITY = {"look_frozen": True}

    def test_a_proven_owner_signed_challenger_becomes_champion_and_rolls_back(self):
        self.office.baseline(SCOPE, self.key, reel())
        self.trial()
        self.answer()
        self.assertEqual(self.office.evaluate(SCOPE)["decision"], "promote")
        self.office.promote(SCOPE, self.key, continuity=self.CONTINUITY)
        champion = self.office.champion(SCOPE)
        self.assertEqual(champion.release["params"], CHANGE)
        with self.assertRaises(C.ChampionError) as again:
            self.office.open_trial(SCOPE, CHANGE, units=units(), catches=CATCHES, reel=reel())
        self.assertEqual(again.exception.code, "ERR_NO_EFFECT")
        self.office.rollback(SCOPE, self.key, None)
        self.assertIsNone(self.office.champion(SCOPE).release)

    def test_unsigned_or_agent_champion_set_is_refused(self):
        self.office.baseline(SCOPE, self.key, reel())
        head = self.office.champion(SCOPE)
        for actor, signature in (("agent", "00" * 64), ("owner", "00" * 64), ("owner", "")):
            with self.subTest(actor=actor, signature=signature[:2]):
                ledger = Ledger(self.tmp / f"forged-{actor}-{len(signature)}")
                ledger.import_pack(self.ledger.export_pack(self.tmp / "packs"))
                ledger.append("champion/cel/s1/lighting", {"type": "champion.set", "action": "promote",
                              "release": None, "v0": head.v0_sha, "reel": head.reel_sha,
                              "owner_signature": signature}, actor=actor)
                with self.assertRaises(C.ChampionError):
                    C.Office(ledger, lock_path=self.lock).champion(SCOPE)

    def test_another_key_cannot_sign(self):
        with self.assertRaises(C.ChampionError) as caught:
            self.office.baseline(SCOPE, bytes(32), reel())
        self.assertEqual(caught.exception.code, "ERR_NOT_OWNER")

    def test_a_missed_catch_voids_the_session(self):
        self.office.baseline(SCOPE, self.key, reel())
        self.trial()
        self.answer(wrong_catch=True)
        result = self.office.evaluate(SCOPE)
        self.assertEqual((result["decision"], result["wins"], len(result["void_sessions"])), ("open", 0, 1))
        with self.assertRaises(C.ChampionError):
            self.office.promote(SCOPE, self.key, continuity=self.CONTINUITY)

    def test_a_losing_challenger_cannot_be_retried(self):
        self.office.baseline(SCOPE, self.key, reel())
        self.trial()
        self.answer(prefer_good=False)
        self.assertEqual(self.office.evaluate(SCOPE)["decision"], "reject")
        with self.assertRaises(C.ChampionError) as caught:
            self.trial()
        self.assertEqual(caught.exception.code, "ERR_TRIAL_REPEAT")

    def test_lock_and_shape_failures_reject_before_picking(self):
        self.office.baseline(SCOPE, self.key, reel())
        for kw, code in (({"units": units(clipped_frac=0.5)}, "ERR_UNIT_LOCK"),
                         ({"reel": reel(spread=0.4), "change": {"lighting.rim_gain": 1.2}}, "ERR_VARIETY"),
                         ({"change": {**CHANGE, "lighting.fill_ratio_mult": 1.1}}, "ERR_MULTI_VARIABLE")):
            with self.subTest(code=code):
                with self.assertRaises(C.ChampionError) as caught:
                    self.trial(**kw)
                self.assertEqual(caught.exception.code, code)
        with self.assertRaises(SchemaError):
            self.trial(change={"lighting.rim_gain": 1.3}, units=units(7))

    def test_an_edited_threshold_is_governance_drift(self):
        with mock.patch.object(G, "E_TARGET", 2.0):
            with self.assertRaises(G.GovernanceError) as caught:
                self.office.baseline(SCOPE, self.key, reel())
        self.assertEqual(caught.exception.code, "ERR_GOVERNANCE_DRIFT")

    def test_the_committed_lock_matches_the_thresholds(self):
        G.verify_lock()

    def test_ed25519_matches_rfc_8032_vector_one(self):
        seed = bytes.fromhex("9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60")
        self.assertEqual(ed25519.public_key(seed).hex(),
                         "d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a")


if __name__ == "__main__":
    unittest.main()
