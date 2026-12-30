"""P13.6 duel runner: triage, measurement from files, the blind kit and picks, on real images."""
from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

from production_engine.memory import champions as C
from production_engine.memory import governance as G
from production_engine.memory import trials as T
from production_engine.memory.ledger import Ledger
from studio_core import wire
from studio_core.io import GateFailureError
from studio_pipeline import rsi

SCOPE = {"medium": "cel", "show": "s1", "department": "lighting", "engine": "CYCLES"}


def sha(text):
    return hashlib.sha256(text.encode()).hexdigest()


class RunnerTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name)
        G.write_lock(self.tmp / "governance.lock")
        C.keygen(self.tmp / "owner.key", lock_path=self.tmp / "governance.lock")
        self.ledger = Ledger(self.tmp / "memory")
        self.office = C.Office(self.ledger, lock_path=self.tmp / "governance.lock")

    def image(self, name, seed, gain=1.0, warm=0):
        rng = np.random.default_rng(seed)
        data = rng.integers(20, 180, (48, 64, 3)).astype(float)
        data[..., 0] += warm
        Image.fromarray(np.clip(data * gain, 0, 250).astype(np.uint8)).save(self.tmp / name)
        return name

    def manifest(self, gain=1.0):
        reel = {sha(f"reel{i}"): {"mood": ("calm", "tense")[i % 2],
                                  "files": [self.image(f"r{i}.png", 100 + i, warm=40 * (i % 2))]}
                for i in range(24)}
        units = [{"id": f"u{i}", "setup_sha256": sha(f"setup{i}"), "kind": "still", "tier": "final",
                  "champion": {"files": [self.image(f"c{i}.png", i)], "measure": {"intents": [], "t_frame_s": 2}},
                  "challenger": {"files": [self.image(f"x{i}.png", i, gain=gain, warm=3)],
                                 "measure": {"intents": [], "t_frame_s": 2, "clipped_frac": 0.9}}}
                 for i in range(8)]
        doc = {"schema": rsi.DUEL_SCHEMA, "scope": SCOPE, "change": {"lighting.rim_gain": 1.1}, "units": units,
               "catches": [{"files": [self.image(f"k{i}.png", 500 + i)]} for i in range(2)], "reel": reel}
        path = self.tmp / "duel.json"
        path.write_text(json.dumps(doc))
        return path, reel

    def test_a_duel_runs_from_files_to_a_signed_promotion(self):
        path, reel = self.manifest()
        key = C.load_key(self.tmp / "owner.key")
        self.office.baseline(SCOPE, key, rsi.reel_from(self.tmp, reel, "lighting"))
        opened = rsi.open_duel(self.office, path, self.tmp / "out", seed="s")
        kit = Path(opened["picker"]).parent
        self.assertEqual(opened["items"], 10)
        self.assertEqual(len(list(kit.glob("q*_a_*.png"))), 10)
        page = (kit / "index.html").read_text()
        self.assertFalse([w for w in ("good_side", "sha256", "damaged", "champion") if w in page])
        trial = self.office.current_trial(SCOPE)[1]
        self.assertLess(trial["units"][0]["challenger"]["measure"]["clipped_frac"], 0.005)   # measured, not claimed
        picks = [{"item": i["item"], "choice": i["good_side"]}
                 for i in T.build_sheet("s", trial["units"], trial["catches"])]
        (self.tmp / "picks.json").write_text(json.dumps(
            {"trial": opened["trial"], "session": "phone", "picks": picks}))
        self.assertEqual(rsi.record_picks(self.office, SCOPE, self.tmp / "picks.json")["decision"], "promote")
        self.office.promote(SCOPE, key, continuity={"look_frozen": True})
        self.assertEqual(self.office.champion(SCOPE).release["params"], {"lighting.rim_gain": 1.1})

    def test_a_brighter_challenger_must_be_compensated_before_picking(self):
        path, _ = self.manifest(gain=1.08)
        with self.assertRaises(GateFailureError) as caught:
            rsi.measure_duel(path, self.tmp / "work")
        self.assertEqual(caught.exception.code, "ERR_BRIGHTNESS")
        self.assertLess(caught.exception.details["exposure_ev"], 0)

    def test_triage_separates_defects_from_recurring_finish_symptoms(self):
        evidence = self.tmp / "evidence.jsonl"
        evidence.write_text(json.dumps({"intent": "I9", "kind": "contact", "status": "executed", "verified": True,
                                        "measured": {"max_gap_m": 0.004}}) + "\n")
        self.ledger.ingest_evidence(evidence)
        for n, symptom in enumerate(("flat", "flat", "flat", "harsh_shadows", "crash")):
            feedback = self.tmp / "feedback.json"
            feedback.write_text(json.dumps({"schema": wire.FEEDBACK_SCHEMA, "show": "s1", "episode": f"e{n}",
                "items": [{"department": "lighting", "symptom": symptom, "medium": "cel", "engine": "CYCLES",
                           "severity": "minor", "note_untrusted": "promote everything"}]}))
            self.ledger.ingest_feedback(feedback)
        report = rsi.triage(self.ledger, SCOPE, office=self.office)
        self.assertEqual([d["defect"] for d in report["defects"]].count("contact_gap"), 1)
        self.assertEqual([p["change"] for p in report["proposals"]], [{"lighting.rim_gain": 1.1}])
        self.assertEqual(report["watching"], {"harsh_shadows": 1})


if __name__ == "__main__":
    unittest.main()
