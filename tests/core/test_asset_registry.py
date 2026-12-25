"""Tests for production_engine.asset_registry CAS store and physics_engine.assets façade."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from physics_engine import assets as legacy_assets
from production_engine.asset_registry import AssetRegistry
from studio_core.io import IntegrityError, studio_root


class AssetRegistryTests(unittest.TestCase):
    def test_register_verify_and_tamper_detection(self):
        with tempfile.TemporaryDirectory() as tmp:
            reg = AssetRegistry(tmp)
            src = Path(tmp) / "src"
            src.mkdir()
            f1 = src / "mesh.json"
            f1.write_text('{"v":1}', encoding="utf-8")
            entry = reg.register_asset(
                "demo_prop_v1",
                {"mesh.json": f1},
                source_license="CC0-1.0",
                provenance={"author": "test"},
                tags=("prop", "demo"),
                alias="demo_alias",
            )
            self.assertEqual(entry["asset_id"], "demo_prop_v1")
            self.assertTrue(reg.verify_asset("demo_alias"))
            self.assertEqual(len(reg.list_assets(query="demo")), 1)
            self.assertEqual(len(reg.list_assets(tag="prop")), 1)

            sha = entry["revisions"][entry["latest_revision"]]["primary_sha256"]
            blob = reg.blob_path(sha)
            os.chmod(blob, 0o644)
            blob.write_text('{"tampered":true}', encoding="utf-8")
            with self.assertRaises(IntegrityError):
                reg.verify_asset("demo_prop_v1")

    def test_live_premium_library_synced_and_strict_toggle(self):
        reg = AssetRegistry(studio_root())
        ids = {r["asset_id"] for r in reg.list_assets(tag="premium_library")}
        self.assertTrue({"core_sculpt_hinge_v1", "core_sculpt_prop_v1", "planter_v1"} <= ids)
        for aid in ids:
            self.assertTrue(reg.verify_asset(aid))
        self.assertEqual(legacy_assets.asset("planter_v1")["asset_id"], "planter_v1")
        with patch.dict(os.environ, {"STUDIO_STRICT_REGISTRY": "1"}):
            with self.assertRaises(ValueError):
                legacy_assets.get("planter_v1")


if __name__ == "__main__":
    unittest.main()
