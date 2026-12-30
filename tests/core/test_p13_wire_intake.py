"""P13.0 — wire protocol lock, package store, dual-schema intake, frame map & forbidden-transfer guards."""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(Path(__file__).parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).parent))

import p13_fixtures as fx  # noqa: E402
from production_engine import handoff_intake  # noqa: E402
from production_engine.runtime import package_store  # noqa: E402
from studio_core import wire  # noqa: E402
from studio_core.io import GateFailureError, IntegrityError, PathSafetyError, SchemaError  # noqa: E402
from studio_core.shot_style import held_frame_anchored  # noqa: E402


class _Tmp(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.tmp = Path(self._td.name)
        self.addCleanup(self._td.cleanup)


class ProtocolLockTests(_Tmp):
    def test_lock_verifies_and_pins_all_twelve_wire_schemas(self) -> None:
        sha = wire.verify_protocol_lock()
        self.assertRegex(sha, r"^[0-9a-f]{64}$")
        lock = json.loads((ROOT / "studio_core/wire/protocol.lock").read_text())
        self.assertEqual(lock["protocol_version"], "craftlab-wire/v4")
        for name in (
            wire.BUNDLE_SCHEMA, wire.INTENT_LEDGER_SCHEMA, wire.CAPABILITY_SCHEMA, wire.GO_SCHEMA,
            wire.STOP_SCHEMA, wire.RECEIPT_SCHEMA, wire.AV_PARITY_SCHEMA, wire.FEEDBACK_SCHEMA,
            wire.SHOW_MASTERS_SCHEMA, wire.REF_A_PROFILE_SCHEMA, wire.ACTION_PORT_SCHEMA, wire.ANCHOR_PACK_SCHEMA,
        ):
            self.assertIn(name, lock["schemas_sha256"])

    def test_edited_lock_or_spec_raises_protocol_drift(self) -> None:
        bad = self.tmp / "protocol.lock"
        doc = json.loads((ROOT / "studio_core/wire/protocol.lock").read_text())
        doc["schemas_sha256"][wire.GO_SCHEMA] = "0" * 64
        bad.write_text(json.dumps(doc))
        with self.assertRaises(IntegrityError) as cm:
            wire.verify_protocol_lock(bad)
        self.assertEqual(cm.exception.code, "ERR_PROTOCOL_DRIFT")
        self.assertIn(wire.GO_SCHEMA, cm.exception.details["drifted"])
        with self.assertRaises(IntegrityError):
            wire.verify_protocol_lock(self.tmp / "missing.lock")

    def test_schema_validation_is_closed_and_typed(self) -> None:
        go = {"schema": wire.GO_SCHEMA, "bundle": "sha256:" + "a" * 64, "run": "run_01", "previs": "sha256:" + "b" * 64, "decision": "d1", "by": "owner"}
        wire.validate(wire.GO_SCHEMA, go)
        with self.assertRaises(SchemaError):
            wire.validate(wire.GO_SCHEMA, {**go, "extra": 1})
        with self.assertRaises(SchemaError):
            wire.validate(wire.GO_SCHEMA, {**go, "by": "agent"})
        with self.assertRaises(SchemaError):
            wire.validate(wire.GO_SCHEMA, {**go, "bundle": "nothex"})

    def test_clock_samples_formula(self) -> None:
        self.assertEqual(wire.samples_for(1630, (24000, 1001)), 3_263_260)
        self.assertEqual(wire.samples_for(24, (24, 1)), 48_000)
        with self.assertRaises(SchemaError):
            wire.samples_for(10, (0, 1))


class PackageStoreTests(_Tmp):
    def test_t02_missing_complete_is_none_mutation_and_extra_fail_closed(self) -> None:
        pkg = self.tmp / "pkg"
        pkg.mkdir()
        (pkg / "a.txt").write_bytes(b"alpha")
        self.assertIsNone(package_store.open_package(pkg))  # no COMPLETE.json yet
        shutil.rmtree(pkg)
        doc = package_store.publish_package(pkg, {"a.txt": b"alpha", "sub/b.bin": b"\x00\x01\x02"})
        self.assertFalse(doc["idempotent"])
        self.assertEqual(package_store.open_package(pkg)["package_sha256"], doc["package_sha256"])
        (pkg / "sub/b.bin").write_bytes(b"\x00\x01\x03")  # 1-byte mutation
        with self.assertRaises(IntegrityError):
            package_store.open_package(pkg)
        (pkg / "sub/b.bin").write_bytes(b"\x00\x01\x02")
        package_store.open_package(pkg)
        (pkg / "extra.txt").write_bytes(b"x")  # extra file
        with self.assertRaises(IntegrityError) as cm:
            package_store.open_package(pkg)
        self.assertEqual(cm.exception.code, "ERR_PACKAGE_EXTRA")

    def test_complete_is_written_last_and_publish_is_idempotent_and_immutable(self) -> None:
        pkg = self.tmp / "pkg"
        first = package_store.publish_package(pkg, {"a.txt": b"alpha"})
        again = package_store.publish_package(pkg, {"a.txt": b"alpha"})
        self.assertTrue(again["idempotent"])
        self.assertEqual(first["package_sha256"], again["package_sha256"])
        with self.assertRaises(IntegrityError) as cm:
            package_store.publish_package(pkg, {"a.txt": b"different"})
        self.assertEqual(cm.exception.code, "ERR_PACKAGE_CONFLICT")
        self.assertTrue((pkg / "COMPLETE.json").stat().st_mtime_ns >= (pkg / "a.txt").stat().st_mtime_ns)

    def test_partial_publish_is_replaced_and_unsafe_paths_rejected(self) -> None:
        pkg = self.tmp / "pkg"
        pkg.mkdir()
        (pkg / "orphan.part").write_bytes(b"half")
        package_store.publish_package(pkg, {"a.txt": b"alpha"})
        self.assertFalse((pkg / "orphan.part").exists())
        for bad in ("../x", "/abs", "a/../b", "COMPLETE.json"):
            with self.assertRaises(PathSafetyError):
                package_store.publish_package(self.tmp / "p2", {bad: b"x"})

    def test_symlink_inside_package_refused(self) -> None:
        pkg = self.tmp / "pkg"
        package_store.publish_package(pkg, {"a.txt": b"alpha"})
        (pkg / "link").symlink_to(pkg / "a.txt")
        with self.assertRaises(PathSafetyError):
            package_store.open_package(pkg)

    def test_drive_store_requires_root(self) -> None:
        import os
        old = os.environ.pop("STUDIO_DRIVE_ROOT", None)
        try:
            with self.assertRaises(SchemaError):
                package_store.store_root("drive")
            self.assertEqual(package_store.store_root("drive", self.tmp), self.tmp)
        finally:
            if old is not None:
                os.environ["STUDIO_DRIVE_ROOT"] = old


class WireBundleIntakeTests(_Tmp):
    def _ok(self, name: str = "b", **kw):
        d = fx.build_bundle(self.tmp / name, **kw)
        return d, handoff_intake.validate_wire_bundle(d, **fx.validate_kwargs())

    def test_valid_bundle_accepts_and_reports_clock(self) -> None:
        _d, v = self._ok()
        self.assertEqual(v["samples"], wire.samples_for(fx.FRAMES, fx.FPS))
        self.assertEqual(v["frame_offset"], 240)
        self.assertEqual(v["takes"]["stems/L001.wav"]["sample_rate"], 48000)
        self.assertTrue(v["bundle_ref"].startswith("sha256:"))

    def test_incomplete_package_rejected(self) -> None:
        d = fx.build_bundle(self.tmp / "b", publish=False)
        with self.assertRaises(SchemaError) as cm:
            handoff_intake.validate_wire_bundle(d, **fx.validate_kwargs())
        self.assertEqual(cm.exception.code, "ERR_PACKAGE_INCOMPLETE")

    def test_protocol_drift_clock_and_must_gap(self) -> None:
        d = fx.build_bundle(self.tmp / "p", protocol="f" * 64)
        with self.assertRaises(IntegrityError) as cm:
            handoff_intake.validate_wire_bundle(d, **fx.validate_kwargs())
        self.assertEqual(cm.exception.code, "ERR_PROTOCOL_DRIFT")
        d = fx.build_bundle(self.tmp / "c", samples_delta=1)
        with self.assertRaises(SchemaError) as cm2:
            handoff_intake.validate_wire_bundle(d, **fx.validate_kwargs())
        self.assertEqual(cm2.exception.code, "ERR_CLOCK")
        d = fx.build_bundle(self.tmp / "g", intents=[fx.intent(1, fate="gap", priority="must")])
        with self.assertRaises(GateFailureError) as cm3:
            handoff_intake.validate_wire_bundle(d, **fx.validate_kwargs())
        self.assertEqual(cm3.exception.code, "ERR_MUST_GAP")
        d = fx.build_bundle(self.tmp / "s", intents=[fx.intent(1, fate="gap", priority="should")])
        handoff_intake.validate_wire_bundle(d, **fx.validate_kwargs())  # should-gap is allowed

    def test_studio_and_blender_drift(self) -> None:
        d = fx.build_bundle(self.tmp / "e", engine_sha="9" * 64)
        with self.assertRaises(IntegrityError) as cm:
            handoff_intake.validate_wire_bundle(d, **fx.validate_kwargs())
        self.assertEqual(cm.exception.code, "ERR_STUDIO_DRIFT")
        d = fx.build_bundle(self.tmp / "k")
        with self.assertRaises(IntegrityError) as cm2:
            handoff_intake.validate_wire_bundle(d, engine_subtree_fn=lambda: fx.ENGINE_SHA, blender_digest_fn=lambda: "other:5.3.1")
        self.assertEqual(cm2.exception.code, "ERR_BLENDER_DRIFT")

    def test_take_stem_wrong_rate_fails_closed_never_resampled(self) -> None:
        d = fx.build_bundle(self.tmp / "r", take_rate=44100)
        with self.assertRaises(SchemaError) as cm:
            handoff_intake.validate_wire_bundle(d, **fx.validate_kwargs())
        self.assertEqual(cm.exception.code, "ERR_TAKE_RATE")

    def test_code_files_and_companion_imports_blocked(self) -> None:
        d = fx.build_bundle(self.tmp / "x", extra_files={"evil.py": b"import craftlab.core\n"})
        with self.assertRaises(GateFailureError) as cm:
            handoff_intake.validate_wire_bundle(d, **fx.validate_kwargs())
        self.assertEqual(cm.exception.code, "ERR_FORBIDDEN_TRANSFER")

    def test_one_byte_mutation_after_publish_fails(self) -> None:
        d, _ = self._ok("m")
        with open(d / "stems/L001.wav", "r+b") as fh:
            fh.seek(-1, 2)
            fh.write(b"\x7f")
        with self.assertRaises(IntegrityError):
            handoff_intake.validate_wire_bundle(d, **fx.validate_kwargs())

    def test_dispatch_on_schema_legacy_vs_wire(self) -> None:
        d, _ = self._ok("w")
        self.assertEqual(handoff_intake.detect_handoff_schema(d), wire.BUNDLE_SCHEMA)
        legacy = self.tmp / "legacy"
        legacy.mkdir()
        (legacy / "handoff_manifest.json").write_text(json.dumps({"schema": "studio-handoff/v1", "files": {}}))
        self.assertEqual(handoff_intake.detect_handoff_schema(legacy), handoff_intake.HANDOFF_SCHEMA)
        both = self.tmp / "both"
        both.mkdir()
        (both / "handoff_manifest.json").write_text("{}")
        (both / "manifest.json").write_text("{}")
        with self.assertRaises(SchemaError):
            handoff_intake.detect_handoff_schema(both)
        registered = list(handoff_intake._BUNDLE_ACCEPTOR)     # other modules may have registered the runner
        self.addCleanup(lambda: handoff_intake._BUNDLE_ACCEPTOR.__setitem__(slice(None), registered))
        handoff_intake._BUNDLE_ACCEPTOR.clear()
        res = handoff_intake.intake(d, None, **fx.validate_kwargs())
        self.assertFalse(res["accepted"])                       # nothing registered
        seen = {}
        handoff_intake.register_bundle_acceptor(lambda v, project_dir=None, **kw: seen.setdefault("ok", {"bundle_ref": v["bundle_ref"]}))
        res = handoff_intake.intake(d, None, **fx.validate_kwargs())
        self.assertTrue(res["accepted"])
        self.assertEqual(res["bundle_ref"], seen["ok"]["bundle_ref"])


class ForbiddenTransferGuardTests(_Tmp):
    def test_static_scan_and_runtime_blocker(self) -> None:
        self.assertTrue(wire.scan_python_source("import craftlab.x\n", "f.py"))
        self.assertTrue(wire.scan_python_source("from craftlab import y\n", "f.py"))
        self.assertEqual(wire.scan_python_source("import os\nfrom . import craftlab\n", "f.py"), [])
        installed = wire.install_import_blocker()
        try:
            with self.assertRaises(wire.ForbiddenTransferError):
                __import__("craftlab")
            with self.assertRaises(wire.ForbiddenTransferError):
                __import__("craftlab.core.schema_defs")
            self.assertFalse(wire.install_import_blocker())  # idempotent
        finally:
            if installed:
                wire.uninstall_import_blocker()

    def test_t07_no_companion_references_outside_wire(self) -> None:
        import re
        rx = re.compile(r"(^|\W)(import|from)\s+craftlab\b", re.I)
        for top in ("studio_core", "studio_registry", "production_engine", "director_engine", "reference_engine", "motion_engine", "audio_tools", "studio_pipeline", "blender"):
            for p in (ROOT / top).rglob("*.py"):
                if "wire" in p.relative_to(ROOT).parts:
                    continue
                self.assertIsNone(rx.search(p.read_text(encoding="utf-8", errors="ignore")), str(p))


class AnchoredCadenceTests(unittest.TestCase):
    def test_grid_resets_at_anchors_so_contact_lands_exact(self) -> None:
        anchors = [0, 7]
        self.assertEqual([held_frame_anchored(f, anchors, 2) for f in range(0, 7)], [0, 0, 2, 2, 4, 4, 6])
        self.assertEqual(held_frame_anchored(7, anchors, 2), 7)  # contact frame shown exactly (plain grid would show 6)
        self.assertEqual(held_frame_anchored(8, anchors, 2), 7)
        self.assertEqual(held_frame_anchored(9, anchors, 2), 9)
        self.assertEqual(held_frame_anchored(3, [5], 3), 3)  # before first anchor: untouched
        with self.assertRaises(ValueError):
            held_frame_anchored(1, [0], 0)


if __name__ == "__main__":
    unittest.main()
