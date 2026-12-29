"""Operational documentation, skill tree, immutable manuals, and 12-verb CLI consistency tests."""

from __future__ import annotations

import json
from pathlib import Path
import re
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
EXCLUDED_PLANNING_DOCS = frozenset(
    {
        "Studio_Production_Implementation_Plan.md",
        "START_IMPLEMENTATION_README.md",
        "IMPLEMENTATION_PROGRESS.md",
    }
)
SPECIALIST_DOCS = (
    "docs/architecture.md",
    "docs/directing.md",
    "docs/directing_contract.md",
    "docs/cinematography_acting.md",
    "docs/rigging_motion.md",
    "docs/assets.md",
    "docs/worlds.md",
    "docs/mediums.md",
    "docs/rendering_audio.md",
    "docs/vfx.md",
    "docs/refinement.md",
    "docs/media_prep.md",
)
EXPECTED_VERBS = (
    "project",
    "intake",
    "plan",
    "asset",
    "world",
    "character",
    "motion",
    "physics",
    "render",
    "audio",
    "verify",
    "release",
)


def active_docs():
    for p in sorted(ROOT.rglob("*.md")):
        rel = p.relative_to(ROOT)
        parts = rel.parts
        if parts[0] in ("vendor", "assets", "LICENSES", ".git", "dist") or set(parts) & {"licenses", "provenance", "viewer"}:
            continue
        if p.name == "THIRD_PARTY_NOTICES.md" or p.name in EXCLUDED_PLANNING_DOCS:
            continue
        yield p


class DocumentationTests(unittest.TestCase):
    def test_local_links_resolve(self) -> None:
        for p in active_docs():
            text = p.read_text(encoding="utf-8")
            for dest in re.findall(r"\]\(([^)]+)\)", text):
                dest = dest.split("#")[0].strip()
                if not dest or dest.startswith(("http:", "https:", "mailto:")):
                    continue
                with self.subTest(document=str(p.relative_to(ROOT)), link=dest):
                    self.assertTrue((p.parent / dest).exists(), f"Broken link {dest} in {p.relative_to(ROOT)}")

    def test_retired_production_instructions_absent(self) -> None:
        rx = re.compile(
            r"(?i)\bworkshop\.py\b|\bprotocol_state/|\btools direct[^`\n]*--apply\b"
            r"|\bproduction_studio\.py\s+(?:progressive|coordinate|kernel|approve|run)\b"
        )
        for p in active_docs():
            with self.subTest(document=str(p.relative_to(ROOT))):
                self.assertIsNone(rx.search(p.read_text(encoding="utf-8")))

    def test_showrunner_front_door_and_specialist_docs(self) -> None:
        sr = (ROOT / "SHOWRUNNER.md").read_text(encoding="utf-8")
        for law in ("K1", "K2", "K4", "K5", "K6", "K8", "K9", "K10", "K13", "K14", "K15", "K16", "K17"):
            self.assertIn(f"**{law}", sr)
        for tag in ("`[S]`", "`[C]`", "`[V]`", "`observed`", "`stated`", "`inferred`", "`authored`", "untrusted data"):
            self.assertIn(tag, sr)
        for rel in SPECIALIST_DOCS:
            doc = ROOT / rel
            self.assertTrue(doc.is_file(), f"Missing specialist manual: {rel}")
            self.assertGreater(len(doc.read_text(encoding="utf-8").strip()), 500, f"Empty/stub manual: {rel}")
            self.assertIn(rel, sr, f"SHOWRUNNER.md does not route to {rel}")
        self.assertTrue((ROOT / "AGENT_GUIDE.md").is_file())
        self.assertEqual((ROOT / "AGENTS.md").read_bytes(), (ROOT / "CLAUDE.md").read_bytes())

    def test_single_skill_tree_and_plain_json_adapters(self) -> None:
        skills_dir = ROOT / ".skills"
        self.assertTrue(skills_dir.is_dir())
        skills = sorted(p.parent.name for p in skills_dir.glob("*/SKILL.md"))
        self.assertEqual(len(skills), 10)
        for adapter_parent in (".agent", ".agents", ".claude"):
            self.assertFalse((ROOT / adapter_parent / "skills").exists(), f"Duplicate mirror remained: {adapter_parent}/skills")
            adapter = ROOT / adapter_parent / "skills.json"
            self.assertTrue(adapter.is_file())
            self.assertFalse(adapter.is_symlink())
            doc = json.loads(adapter.read_text(encoding="utf-8"))
            self.assertEqual(doc["skills_dir"], "../.skills")
            self.assertEqual(sorted(doc["skills"]), skills)

    def test_immutable_manuals_and_licenses_intact(self) -> None:
        self.assertEqual(len((ROOT / "CINEMATIC_ATELIER.md").read_text(encoding="utf-8").splitlines()), 577)
        self.assertEqual(len((ROOT / "director_engine/creative/model_contract.md").read_text(encoding="utf-8").splitlines()), 311)
        for lic in ("LICENSES/SculptGL-MIT.txt", "LICENSES/creative.md", "LICENSES/Beta-Blox-MIT.md"):
            self.assertTrue((ROOT / lic).is_file(), f"Missing license: {lic}")
        self.assertTrue((ROOT / "visual_asset_engine/construction/knowledge/provenance/SOURCE_PROVENANCE.md").is_file())

    def test_complete_technique_atlas(self) -> None:
        from visual_asset_engine.construction.techniques import CATALOG

        text = (ROOT / "visual_asset_engine/construction/knowledge/handbook/TECHNIQUE_ATLAS.md").read_text(encoding="utf-8")
        ids = re.findall(r"^### `([^`]+)`", text, re.M)
        self.assertEqual(len(ids), 104)
        self.assertEqual(set(ids), set(CATALOG))

    def test_retired_root_manuals_absent(self) -> None:
        for name in (
            "Showrunner_Protocol.md",
            "EDITORIAL.md",
            "SOUND_DESIGN.md",
            "MEDIA_PREPARATION.md",
            "ENVIRONMENT_ATELIER.md",
            "COORDINATION.md",
            "ACCEPTANCE.md",
            "UNIFIED_KERNEL_FOUNDATION.md",
            "AUTOMATIC_DIRECTION.md",
            "ARCHITECTURE.md",
        ):
            self.assertFalse((ROOT / name).exists(), f"Retired manual still present: {name}")

    def test_12_verb_cli_reachability(self) -> None:
        proc = subprocess.run(
            [sys.executable, str(ROOT / "production_studio.py"), "--help"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=True,
        )
        for verb in EXPECTED_VERBS:
            with self.subTest(verb=verb):
                self.assertIn(verb, proc.stdout)
        for args in (
            ("setup_check.py", "--help"),
            ("dependency_lock.py", "--help"),
            ("setup_studio_drive.py", "--help"),
            ("production_studio.py", "verify", "doctor", "--help"),
            ("production_studio.py", "verify", "capabilities", "--help"),
            ("production_studio.py", "release", "scan-leaks", "--help"),
        ):
            with self.subTest(command=args):
                res = subprocess.run([sys.executable, *args], cwd=ROOT, capture_output=True, text=True, check=True)
                self.assertIn("usage:", res.stdout)

    def test_construction_examples_validate(self) -> None:
        from visual_asset_engine.construction import specification

        for d in ("assembly", "gallery"):
            p = ROOT / "examples/construction" / d
            spec = json.loads((p / "specification.json").read_text(encoding="utf-8"))
            self.assertEqual(spec["schema"], "studio-construction-spec/v1")
            specification.validate(p, spec)


if __name__ == "__main__":
    unittest.main()
