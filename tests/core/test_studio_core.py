"""Unit tests and negative controls for Layer-0 studio_core primitives."""

from __future__ import annotations

import http.server
import json
import os
import tempfile
import threading
import unittest
from fractions import Fraction
from pathlib import Path
from unittest.mock import patch

from studio_core.io import (
    ExternalAccessError,
    PathSafetyError,
    ResourceLimitError,
    SchemaError,
    StudioError,
    canonical_json_bytes,
    canonical_sha256,
    copy_chunked,
    read_json_strict,
    safe_file,
    sha256_file,
    write_json_atomic,
)
from studio_core.model_client import request_model
from studio_core.types import (
    AssetRevision,
    EpistemicTag,
    MetreBounds,
    RationalFPS,
    configure_logging,
    fields,
    finite,
    ident,
    migrate_epistemic_tag,
    need,
    parse_fps,
    vec,
)


class StrictJsonAndAtomicIOTests(unittest.TestCase):
    def test_duplicate_keys_and_nonfinite_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "bad.json"
            for raw in ('{"a":1,"a":2}', '{"x":NaN}', '{"x":Infinity}', '{"x":-Infinity}'):
                p.write_text(raw, encoding="utf-8")
                with self.assertRaises(SchemaError):
                    read_json_strict(p)
                with self.assertRaises(ValueError):
                    read_json_strict(p)

    def test_max_bytes_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "big.json"
            p.write_text('{"k":"' + "a" * 100 + '"}', encoding="utf-8")
            with self.assertRaises(SchemaError):
                read_json_strict(p, max_bytes=32)

    def test_atomic_write_and_error_cleanup(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            target = d / "sub" / "out.json"
            digest = write_json_atomic(target, {"b": 2, "a": 1}, sort_keys=True)
            self.assertEqual(digest, canonical_sha256({"a": 1, "b": 2}))
            self.assertEqual(canonical_json_bytes({"b": 2, "a": 1}), b'{"a":1,"b":2}')
            self.assertEqual(read_json_strict(target), {"a": 1, "b": 2})

            with self.assertRaises(SchemaError):
                write_json_atomic(target, {"bad": float("nan")})
            self.assertEqual(read_json_strict(target), {"a": 1, "b": 2})
            self.assertEqual(list(target.parent.glob("*.tmp")), [])

    def test_safe_file_rejects_traversal_absolute_and_symlinks(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "root"
            root.mkdir()
            (root / "ok.txt").write_text("hello", encoding="utf-8")
            outside = Path(tmp) / "secret.txt"
            outside.write_text("nope", encoding="utf-8")
            link = root / "link.txt"
            link.symlink_to(outside)
            dirlink = root / "sublink"
            dirlink.symlink_to(Path(tmp))

            self.assertEqual(safe_file(root, "ok.txt").read_text(encoding="utf-8"), "hello")
            for bad in ("../secret.txt", "a/../../secret.txt", "/etc/passwd", "a\\b", "a:b", "ok.txt\x00", "link.txt", "sublink/secret.txt"):
                with self.assertRaises(PathSafetyError):
                    safe_file(root, bad)

    def test_copy_chunked_and_sha256_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "src.bin"
            dst = Path(tmp) / "nested" / "dst.bin"
            payload = b"0123456789abcdef" * 2048
            src.write_bytes(payload)
            digest, size = copy_chunked(src, dst, chunk_bytes=1024)
            self.assertEqual(size, len(payload))
            self.assertEqual(digest, sha256_file(src))
            self.assertEqual(digest, sha256_file(dst))
            with self.assertRaises(ResourceLimitError):
                copy_chunked(src, Path(tmp) / "capped.bin", chunk_bytes=1024, max_bytes=100)
            self.assertFalse((Path(tmp) / "capped.bin").exists())

    def test_error_hierarchy_metadata(self):
        err = ResourceLimitError("oom", details={"peak": 100})
        self.assertIsInstance(err, StudioError)
        self.assertIsInstance(err, RuntimeError)
        self.assertEqual(err.exit_code, 4)
        self.assertEqual(err.details, {"peak": 100})


class TypesTests(unittest.TestCase):
    def test_helpers(self):
        self.assertEqual(ident("valid_id_1"), "valid_id_1")
        with self.assertRaises(SchemaError):
            ident("Invalid-ID")
        self.assertTrue(finite(3.5))
        self.assertFalse(finite(True))
        self.assertFalse(finite(float("inf")))
        need(True, "ok")
        with self.assertRaises(SchemaError):
            need(False, "fail")
        self.assertEqual(fields({"a": 1, "b": 2}, ("a",), ("b",)), {"a": 1, "b": 2})
        with self.assertRaises(SchemaError):
            fields({"a": 1, "c": 3}, ("a",), ("b",))
        self.assertEqual(vec([1, 2, 3], 3, lo=0, hi=5), (1.0, 2.0, 3.0))
        with self.assertRaises(SchemaError):
            vec([1, True, 3], 3)

    def test_metre_bounds_and_studs(self):
        b = MetreBounds.from_studs(((0, 0, 0), (10, 20, 5)))
        self.assertTrue(b.is_valid())
        self.assertAlmostEqual(b.size[0], 2.8)
        self.assertAlmostEqual(b.center[1], 2.8)

    def test_rational_fps(self):
        f = parse_fps("24000/1001")
        self.assertEqual(f.as_str(), "24000/1001")
        self.assertEqual(f.as_fraction(), Fraction(24000, 1001))
        self.assertAlmostEqual(f.to_float(), 23.976023976, places=6)
        self.assertEqual(parse_fps("48/2"), RationalFPS(24, 1))
        self.assertEqual(parse_fps(30).as_str(), "30/1")
        for bad in (0, -24, 300, "24/0", "abc", True):
            with self.assertRaises(SchemaError):
                parse_fps(bad)

    def test_epistemic_tag_migration_warning(self):
        self.assertEqual(migrate_epistemic_tag("observed"), EpistemicTag.OBSERVED)
        with self.assertLogs("studio_core.types", level="WARNING") as cm:
            migrated = migrate_epistemic_tag("estimated")
        self.assertEqual(migrated, EpistemicTag.INFERRED)
        self.assertIn("deprecated_epistemic_tag", "\n".join(cm.output))
        with self.assertRaises(SchemaError):
            migrate_epistemic_tag("made_up")

    def test_asset_revision_and_logging(self):
        rev = AssetRevision(sha256="a" * 64, size_bytes=12, media_type="model/gltf-binary")
        self.assertEqual(AssetRevision.from_dict(rev.to_dict()), rev)
        with self.assertRaises(SchemaError):
            AssetRevision(sha256="short", size_bytes=1, media_type="application/json")
        logger = configure_logging("INFO", json_stream=True)
        self.assertEqual(logger.name, "studio")


class _MockModelHandler(http.server.BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:
        return

    def do_POST(self) -> None:
        if self.path == "/redirect":
            self.send_response(302)
            self.send_header("Location", "http://127.0.0.1/other")
            self.end_headers()
            return
        if self.path == "/oversize":
            body = b"x" * 2048
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        length = int(self.headers.get("Content-Length", "0"))
        _ = self.rfile.read(length)
        idem = self.headers.get("Idempotency-Key")
        payload = {
            "choices": [
                {"message": {"content": json.dumps({"ok": True, "idem": idem})}}
            ]
        }
        raw = json.dumps(payload).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


class ModelClientTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _MockModelHandler)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()

    def test_rejects_plaintext_non_loopback_and_unconsented_egress(self):
        with self.assertRaises(ExternalAccessError):
            request_model("http://example.com/v1/chat", "m", None, [])
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(ExternalAccessError):
                request_model("https://example.com/v1/chat", "m", None, [])
        with self.assertRaises(ExternalAccessError):
            request_model("https://user:pass@example.com/v1/chat", "m", None, [], allow_egress=True)
        with self.assertRaises(ExternalAccessError):
            request_model("https://example.com/v1/chat#frag", "m", None, [], allow_egress=True)

    def test_rejects_redirect_and_oversize(self):
        with self.assertRaises(ExternalAccessError):
            request_model(f"http://127.0.0.1:{self.port}/redirect", "m", None, [])
        with self.assertRaises(ResourceLimitError):
            request_model(f"http://127.0.0.1:{self.port}/oversize", "m", None, [], max_bytes=256)

    def test_loopback_success_with_idempotency_key(self):
        out = request_model(
            f"http://127.0.0.1:{self.port}/ok",
            "test-model",
            None,
            [{"role": "user", "content": "hi"}],
            idempotency_key="idem-123",
        )
        self.assertEqual(out, {"ok": True, "idem": "idem-123"})

        auto = request_model(
            f"http://127.0.0.1:{self.port}/ok",
            "test-model",
            None,
            [{"role": "user", "content": "hi"}],
        )
        self.assertEqual(len(auto["idem"]), 64)


if __name__ == "__main__":
    unittest.main()
