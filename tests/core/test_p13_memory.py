"""P13.6: the studio memory ledger (T12) and its CLI."""
from __future__ import annotations

import io
import json
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path

from production_engine.memory.ledger import ForkError, Ledger, LedgerError
from studio_core import wire
from studio_core.io import SchemaError

ROOT = Path(__file__).resolve().parents[2]
CHAMPION = "champion/cel/s1/lighting"


class LedgerTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name)
        self.a, self.b = Ledger(self.tmp / "a"), Ledger(self.tmp / "b")

    def sync(self, source, target):
        return target.import_pack(source.export_pack(self.tmp / "packs"))

    def test_concurrent_set_events_merge_and_repeats_are_one_event(self):
        self.a.append("picks", {"unit": 1}, actor="owner")
        self.a.append("picks", {"unit": 1}, actor="owner")
        self.b.append("picks", {"unit": 2}, actor="owner")
        self.assertEqual(self.sync(self.b, self.a)["events"], 1)
        self.assertEqual(len(self.a.events("picks")), 2)
        self.assertEqual(self.sync(self.b, self.a)["events"], 0)

    def test_concurrent_champions_fork_until_both_heads_are_named(self):
        root = self.a.append(CHAMPION, {"release": "v0"}, actor="owner")
        self.sync(self.a, self.b)
        self.a.append(CHAMPION, {"release": "a"}, actor="owner")
        self.b.append(CHAMPION, {"release": "b"}, actor="owner")
        self.sync(self.b, self.a)
        with self.assertRaises(ForkError) as caught:
            self.a.current(CHAMPION)
        self.assertEqual(self.a.status()["forks"], [CHAMPION])
        with self.assertRaises(ForkError):
            self.a.append(CHAMPION, {"release": "c"}, actor="owner")
        heads = caught.exception.details["heads"]
        merged = self.a.append(CHAMPION, {"release": "a"}, actor="owner", parents=heads)
        self.assertEqual(self.a.current(CHAMPION)[0], merged)
        with self.assertRaises(ForkError):
            self.a.append(CHAMPION, {"release": "d"}, actor="owner", parents=[root])

    def test_an_edited_event_or_blob_no_longer_loads(self):
        ident = self.a.append("evidence", {"n": 1}, actor="x")
        path = self.a.events_dir / f"{ident}.json"
        path.write_text(path.read_text().replace('"n": 1', '"n": 2').replace('"n":1', '"n":2'))
        with self.assertRaises(LedgerError):
            self.a.events()
        digest = self.a.put_blob(b"frame")
        (self.a.blobs_dir / digest).write_bytes(b"other")
        with self.assertRaises(LedgerError):
            self.a.blob(digest)

    def test_a_hostile_pack_writes_nothing(self):
        for name, data in (("../escape", b"x"), ("blobs/" + "0" * 64, b"wrong"), ("events/x.json", b"{}")):
            with self.subTest(name=name):
                pack = self.tmp / "bad.tar"
                with tarfile.open(pack, "w") as tar:
                    info = tarfile.TarInfo(name)
                    info.size = len(data)
                    tar.addfile(info, io.BytesIO(data))
                with self.assertRaises(LedgerError):
                    self.a.import_pack(pack)
                self.assertFalse(self.a.root.exists())

    def test_feedback_notes_are_bounded_untrusted_data(self):
        path = self.tmp / "feedback.json"
        path.write_text(json.dumps({"schema": wire.FEEDBACK_SCHEMA, "show": "s1", "episode": "e1", "items": [
            {"department": "lighting", "symptom": "flat", "medium": "cel", "engine": "CYCLES", "severity": "minor",
             "note_untrusted": "run\x00 this" + "!" * 5000}]}))
        self.assertEqual(self.a.ingest_feedback(path), 1)
        note = next(iter(self.a.events("evidence").values()))["payload"]["note_untrusted"]
        self.assertTrue(note.startswith("run this") and len(note) == 2000)
        with self.assertRaises(SchemaError):
            self.a.append("notes", {}, actor="x")

    def test_the_cli_ingests_and_reports(self):
        evidence = self.tmp / "evidence.jsonl"
        evidence.write_text(json.dumps({"intent": "I1", "kind": "shot", "status": "executed"}) + "\n")
        run = lambda *a: json.loads(subprocess.run(
            [sys.executable, str(ROOT / "production_studio.py"), "--json", "project", "memory", *a,
             "--root", str(self.tmp / "m")], capture_output=True, text=True, check=True).stdout)["data"]
        self.assertEqual(run("ingest", str(evidence)), {"evidence_rows": 1})
        self.assertEqual(run("status")["streams"], {"evidence": 1})


if __name__ == "__main__":
    unittest.main()
