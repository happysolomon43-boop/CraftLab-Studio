"""P13.5: pinned Show Masters (T16). Script stripping uses a small stand-in for ``bpy``."""
import hashlib
import tempfile
import types
import unittest
from pathlib import Path

from studio_core import wire
from studio_pipeline import masters


class MasterTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.digest = hashlib.sha256(b"master").hexdigest()
        self.path = f"{self.digest}.blend"
        (self.root / self.path).write_bytes(b"master")
        self.shots = [{"id": "s1", "masters": [{"subject_id": "mia", "path": self.path, "sha256": self.digest}]}]

    def test_pinned_master_is_reported_and_any_change_is_drift(self):
        pins = masters.pin(self.root, self.shots * 2)
        self.assertEqual(masters.check(self.root, pins), {"mia": "sha256:" + self.digest})
        (self.root / self.path).write_bytes(b"mastes")
        with self.assertRaises(masters.MasterDriftError) as caught:
            masters.check(self.root, pins)
        self.assertEqual(caught.exception.code, "ERR_MASTER_DRIFT")
        (self.root / self.path).unlink()
        with self.assertRaises(masters.MasterDriftError):
            masters.check(self.root, pins)

    def test_one_subject_cannot_have_two_masters(self):
        other = {"masters": [{"subject_id": "mia", "path": self.path, "sha256": "0" * 64}]}
        with self.assertRaises(masters.MasterDriftError):
            masters.pin(self.root, self.shots + [other])

    def test_show_manifest_checks_digest_names_and_actor_height(self):
        manifest = {"schema": wire.SHOW_MASTERS_SCHEMA, "show": "s", "masters": [
            {"id": "mia", "kind": "actor", "path": self.path, "sha256": self.digest, "height_m": 1.62}]}
        masters.verify_show(self.root, manifest, {"mia": 1.625})
        with self.assertRaises(masters.MasterDriftError):
            masters.verify_show(self.root, manifest, {"mia": 1.65})
        manifest["masters"][0]["path"] = "mia.blend"
        with self.assertRaises(masters.MasterDriftError):
            masters.verify_show(self.root, manifest)

    def test_script_bearing_file_is_refused(self):
        clean = types.SimpleNamespace(data=types.SimpleNamespace(texts=[]))
        masters.audit(clean)
        curve = types.SimpleNamespace(data_path="value", driver=types.SimpleNamespace(type="SCRIPTED"))
        owner = types.SimpleNamespace(name="rig", animation_data=types.SimpleNamespace(drivers=[curve]))
        for data in (types.SimpleNamespace(texts=[types.SimpleNamespace(name="run.py")]),
                     types.SimpleNamespace(texts=[], objects={"rig": owner})):
            with self.assertRaises(masters.MasterDriftError):
                masters.audit(types.SimpleNamespace(data=data))


class PackShowTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root, self.stage = Path(temp.name), Path(temp.name) / "stage"
        (self.root / "hero.blend").write_bytes(b"hero")
        (self.root / "room.blend").write_bytes(b"room")
        source = lambda name: {"path": f"{name}.blend", "sha256": hashlib.sha256(name.encode()).hexdigest()}
        self.shots = [{"masters": [{"subject_id": "hero", **source("hero")}],
                       "world": {"collection": "WORLD_room", **source("room")}}] * 2
        self.calls = []

    def pack_one(self, source, sha256, out_dir):
        self.calls.append(source.name)
        data = b"packed " + source.read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / f"{digest}.blend").write_bytes(data)
        return {"sha256": digest, "height_m": 1.8, "removed_texts": [], "removed_drivers": []}

    def test_each_master_is_packed_once_under_its_digest(self):
        packed = masters.pack_show(self.root, self.shots, {"show": "s"}, self.stage, self.pack_one)
        self.assertEqual(sorted(self.calls), ["hero.blend", "room.blend"])
        rows = {r["id"]: r for r in packed["manifest"]["masters"]}
        self.assertEqual((rows["hero"]["height_m"], rows["WORLD_room"]["height_m"]), (1.8, None))
        self.assertFalse(packed["notes"][1]["height_declared"])

    def test_an_actor_of_the_wrong_height_is_refused(self):
        for declared, ok in ((1.805, True), (1.82, False)):
            view = {"identity.height_m.hero": declared}
            with self.subTest(declared=declared):
                run = lambda: masters.pack_show(self.root, self.shots, view, self.stage, self.pack_one)
                if ok:
                    run()
                else:
                    self.assertRaises(masters.MasterDriftError, run)


if __name__ == "__main__":
    unittest.main()
