"""AST architectural invariants: stdlib-only studio_core, zero retired imports, no upward inversions, managed Blender."""

from __future__ import annotations

import ast
from pathlib import Path
import re
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
STDLIB = sys.stdlib_module_names
RETIRED_PRODUCTION = frozenset(
    {
        "art_direction",
        "coordination",
        "coordination_worker",
        "craftsmanship",
        "design_exploration",
        "design_selection",
        "elevation",
        "methodology",
        "progressive",
        "progressive_design",
        "reference_landmarks",
        "surface_comparison",
        "surface_studies",
        "visual_quality",
        "construction_timing",
        "acceptance",
        "review",
        "progressive_native",
        "tool_selection",
        "capability_utilization",
    }
)
FORBIDDEN_UPWARD = frozenset(
    {
        "reference_engine",
        "director_engine",
        "bounce",
        "world_engine",
        "cinematic_engine",
        "visual_asset_engine",
        "fabrication_engine",
        "character_engine",
        "rigging_engine",
        "motion_engine",
        "physics_engine",
        "audio_tools",
        "studio_pipeline",
    }
)
P01_CORE_MODULES = (
    "production_engine/time_contracts.py",
    "production_engine/asset_registry.py",
    "production_engine/project_state.py",
    "production_engine/cache.py",
    "production_engine/workspace.py",
    "production_engine/inventory.py",
    "production_engine/editions.py",
    "production_engine/runtime/resource_broker.py",
    "production_engine/runtime/scene_compiler.py",
    "production_engine/runtime/native_scene_blender.py",
    "production_engine/runtime/progressive_previs.py",
    "production_engine/runtime/sequence_runner.py",
    "production_engine/runtime/package_store.py",
    "production_engine/verify/audit.py",
    "production_engine/verify/metrics.py",
    "production_engine/verify/smart_verify.py",
    "production_engine/verify/refinement_loop.py",
)


def _iter_prod_py():
    for p in sorted(ROOT.rglob("*.py")):
        rel = p.relative_to(ROOT)
        if rel.parts[0].startswith("tests") or rel.parts[0] in ("vendor", "__pycache__", ".git", "wheelhouse"):
            continue
        yield rel, p


class LayerDagTests(unittest.TestCase):
    def test_studio_core_imports_stdlib_only(self) -> None:
        for p in sorted((ROOT / "studio_core").rglob("*.py")):
            tree = ast.parse(p.read_text(encoding="utf-8"), str(p))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        top = alias.name.split(".")[0]
                        self.assertIn(top, STDLIB | {"studio_core"}, f"{p.name}:{node.lineno} imports {alias.name}")
                elif isinstance(node, ast.ImportFrom):
                    if node.level > 0:
                        continue
                    top = (node.module or "").split(".")[0]
                    self.assertIn(top, STDLIB | {"studio_core"}, f"{p.name}:{node.lineno} imports from {node.module}")

    def test_p01_core_modules_have_no_upward_inversions(self) -> None:
        for rel_str in P01_CORE_MODULES:
            p = ROOT / rel_str
            tree = ast.parse(p.read_text(encoding="utf-8"), rel_str)
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        top = alias.name.split(".")[0]
                        self.assertNotIn(top, FORBIDDEN_UPWARD, f"{rel_str}:{node.lineno} upward import {alias.name}")
                elif isinstance(node, ast.ImportFrom) and node.level == 0:
                    top = (node.module or "").split(".")[0]
                    self.assertNotIn(top, FORBIDDEN_UPWARD, f"{rel_str}:{node.lineno} upward import {node.module}")

    def test_zero_imports_of_17_retired_modules(self) -> None:
        hits = []
        for rel, p in _iter_prod_py():
            parts = rel.parts
            tree = ast.parse(p.read_text(encoding="utf-8", errors="ignore"), str(rel))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        segs = alias.name.split(".")
                        if segs[0] == "production_engine" and len(segs) > 1 and segs[1] in RETIRED_PRODUCTION:
                            hits.append(f"{rel}:{node.lineno} -> {alias.name}")
                elif isinstance(node, ast.ImportFrom):
                    mod = node.module or ""
                    if mod.startswith("production_engine."):
                        sub = mod.split(".")[1]
                        if sub in RETIRED_PRODUCTION:
                            hits.append(f"{rel}:{node.lineno} -> from {mod}")
                    elif mod == "production_engine":
                        for alias in node.names:
                            if alias.name in RETIRED_PRODUCTION:
                                hits.append(f"{rel}:{node.lineno} -> from production_engine import {alias.name}")
                    elif parts[0] == "production_engine":
                        # Relative imports strictly targeting sibling production_engine/<retired>.py
                        if (len(parts) == 2 and node.level == 1) or (len(parts) == 3 and node.level == 2):
                            if mod in RETIRED_PRODUCTION:
                                hits.append(f"{rel}:{node.lineno} -> relative from {mod}")
                            elif mod == "":
                                for alias in node.names:
                                    if alias.name in RETIRED_PRODUCTION:
                                        hits.append(f"{rel}:{node.lineno} -> relative import {alias.name}")
        self.assertEqual(hits, [], "Retired production_engine imports found:\n" + "\n".join(hits))

    def test_zero_raw_blender_subprocess_bypasses(self) -> None:
        skip = {
            "blender_runtime.py",
            "visual_asset_engine/modeling/native_host.py",
        }
        rx = re.compile(r"subprocess\.(?:run|Popen|call|check_output|check_call)\([^\n]*(?:blender|exe)", re.I)
        bad = []
        for rel, p in _iter_prod_py():
            rstr = rel.as_posix()
            if rstr in skip:
                continue
            for idx, line in enumerate(p.read_text(encoding="utf-8", errors="ignore").splitlines(), 1):
                if rx.search(line) and "sys.executable" not in line and "'-m'" not in line and '"-m"' not in line and "speech.wav" not in line:
                    bad.append(f"{rstr}:{idx}: {line.strip()}")
        self.assertEqual(bad, [], "Raw Blender subprocess calls found:\n" + "\n".join(bad))

    def test_zero_raw_bake_json_writes(self) -> None:
        rx = re.compile(r"\bwrite\([^)]*bake\.json|open\([^)]*bake\.json[^)]*[\"']w")
        bad = []
        for rel, p in _iter_prod_py():
            for idx, line in enumerate(p.read_text(encoding="utf-8", errors="ignore").splitlines(), 1):
                if rx.search(line):
                    bad.append(f"{rel.as_posix()}:{idx}: {line.strip()}")
        self.assertEqual(bad, [], "Non-atomic bake.json writes found:\n" + "\n".join(bad))

    def test_zero_roblox_adapter_imports_in_core(self) -> None:
        forbidden = frozenset({"roblox_adapter", "rbx", "plan_story"})
        hits = []
        for rel, p in _iter_prod_py():
            if rel.parts[0] in ("roblox_adapter", "bounce"):
                continue
            tree = ast.parse(p.read_text(encoding="utf-8", errors="ignore"), str(rel))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        top = alias.name.split(".")[0]
                        if top in forbidden:
                            hits.append(f"{rel.as_posix()}:{node.lineno} -> {alias.name}")
                elif isinstance(node, ast.ImportFrom) and node.level == 0:
                    top = (node.module or "").split(".")[0]
                    if top in forbidden:
                        hits.append(f"{rel.as_posix()}:{node.lineno} -> from {node.module}")
        self.assertEqual(hits, [], "Core imports of roblox_adapter/rbx/plan_story found:\n" + "\n".join(hits))

    def test_zero_p02_retired_anti_patterns(self) -> None:
        rx = re.compile(r"Plan\.__new__|def\s+town\(|FPS\s*=\s*30\b|MAX_FRAMES\s*=\s*600\b")
        hits = []
        for rel, p in _iter_prod_py():
            text = p.read_text(encoding="utf-8", errors="ignore")
            for idx, line in enumerate(text.splitlines(), 1):
                if rx.search(line):
                    hits.append(f"{rel.as_posix()}:{idx}: {line.strip()}")
        self.assertEqual(hits, [], "Retired P02 anti-patterns found:\n" + "\n".join(hits))

    def test_zero_p04_retired_director_imports(self) -> None:
        retired_dir = frozenset({"planner", "automatic", "staging", "brief"})
        hits = []
        for rel, p in _iter_prod_py():
            tree = ast.parse(p.read_text(encoding="utf-8", errors="ignore"), str(rel))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        if alias.name in ("director_engine.creative.contracts",) or any(
                            alias.name == f"director_engine.{m}" or alias.name.startswith(f"director_engine.{m}.")
                            for m in retired_dir
                        ):
                            hits.append(f"{rel}:{node.lineno} -> {alias.name}")
                elif isinstance(node, ast.ImportFrom):
                    mod = node.module or ""
                    if mod == "director_engine.creative.contracts" or (
                        mod == "director_engine.creative" and any(a.name == "contracts" for a in node.names)
                    ):
                        hits.append(f"{rel}:{node.lineno} -> from {mod}")
                    if any(mod == f"director_engine.{m}" or mod.startswith(f"director_engine.{m}.") for m in retired_dir):
                        hits.append(f"{rel}:{node.lineno} -> from {mod}")
                    if mod == "director_engine" and any(a.name in retired_dir for a in node.names):
                        hits.append(f"{rel}:{node.lineno} -> from director_engine import {[a.name for a in node.names]}")
                    if rel.parts[0] == "director_engine" and node.level == 1:
                        if mod in retired_dir or (mod == "" and any(a.name in retired_dir for a in node.names)):
                            hits.append(f"{rel}:{node.lineno} -> relative director_engine import {mod}")
                        if rel.parts[:2] == ("director_engine", "creative") and (
                            mod == "contracts" or (mod == "" and any(a.name == "contracts" for a in node.names))
                        ):
                            hits.append(f"{rel}:{node.lineno} -> relative contracts import")
        self.assertEqual(hits, [], "Retired P04 director imports found:\n" + "\n".join(hits))

    def test_audio_tools_zero_visual_asset_engine_imports(self) -> None:
        hits = []
        for p in sorted((ROOT / "audio_tools").rglob("*.py")):
            rel = p.relative_to(ROOT).as_posix()
            tree = ast.parse(p.read_text(encoding="utf-8", errors="ignore"), rel)
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        if alias.name == "visual_asset_engine" or alias.name.startswith("visual_asset_engine."):
                            hits.append(f"{rel}:{node.lineno} -> {alias.name}")
                elif isinstance(node, ast.ImportFrom) and node.level == 0:
                    mod = node.module or ""
                    if mod == "visual_asset_engine" or mod.startswith("visual_asset_engine."):
                        hits.append(f"{rel}:{node.lineno} -> from {mod}")
        self.assertEqual(hits, [], "audio_tools imports of visual_asset_engine found:\n" + "\n".join(hits))

    def test_zero_p11_retired_imports(self) -> None:
        retired_exact = frozenset(
            {
                "cinematic_engine.preflight",
                "director_engine.continuity",
                "director_engine.creative.sequence",
                "director_engine.creative.editorial",
                "director_engine.creative.media",
                "director_engine.creative.policy",
                "director_engine.creative.audio_edit",
                "director_engine.creative.compositing",
                "audio_tools.mix",
                "audio_tools.voice",
                "audio_tools.tts",
                "audio_tools.narrate",
            }
        )
        retired_creative = frozenset({"sequence", "editorial", "media", "policy", "audio_edit", "compositing"})
        retired_audio = frozenset({"mix", "voice", "tts", "narrate"})
        hits = []
        for rel, p in _iter_prod_py():
            parts = rel.parts
            rstr = rel.as_posix()
            tree = ast.parse(p.read_text(encoding="utf-8", errors="ignore"), rstr)
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        if any(alias.name == r or alias.name.startswith(r + ".") for r in retired_exact):
                            hits.append(f"{rstr}:{node.lineno} -> {alias.name}")
                elif isinstance(node, ast.ImportFrom):
                    mod = node.module or ""
                    if node.level == 0:
                        if any(mod == r or mod.startswith(r + ".") for r in retired_exact):
                            hits.append(f"{rstr}:{node.lineno} -> from {mod}")
                        if mod == "cinematic_engine" and any(a.name == "preflight" for a in node.names):
                            hits.append(f"{rstr}:{node.lineno} -> from cinematic_engine import preflight")
                        if mod == "director_engine" and any(a.name == "continuity" for a in node.names):
                            hits.append(f"{rstr}:{node.lineno} -> from director_engine import continuity")
                        if mod == "director_engine.creative":
                            for a in node.names:
                                if a.name in retired_creative:
                                    hits.append(f"{rstr}:{node.lineno} -> from director_engine.creative import {a.name}")
                        if mod == "audio_tools":
                            for a in node.names:
                                if a.name in retired_audio:
                                    hits.append(f"{rstr}:{node.lineno} -> from audio_tools import {a.name}")
                    else:
                        if parts[0] == "cinematic_engine" and len(parts) == 2 and node.level == 1:
                            if mod == "preflight" or (mod == "" and any(a.name == "preflight" for a in node.names)):
                                hits.append(f"{rstr}:{node.lineno} -> relative preflight")
                        if parts[0] == "director_engine":
                            if len(parts) == 2 and node.level == 1 and (
                                mod == "continuity" or (mod == "" and any(a.name == "continuity" for a in node.names))
                            ):
                                hits.append(f"{rstr}:{node.lineno} -> relative continuity")
                            if parts[:2] == ("director_engine", "creative") and node.level == 2 and (
                                mod == "continuity" or (mod == "" and any(a.name == "continuity" for a in node.names))
                            ):
                                hits.append(f"{rstr}:{node.lineno} -> relative continuity")
                            if parts[:2] == ("director_engine", "creative") and node.level == 1:
                                if mod in retired_creative or (mod == "" and any(a.name in retired_creative for a in node.names)):
                                    hits.append(f"{rstr}:{node.lineno} -> relative retired creative {mod}")
                        if parts[0] == "audio_tools" and len(parts) == 2 and node.level == 1:
                            if mod in retired_audio or (mod == "" and any(a.name in retired_audio for a in node.names)):
                                hits.append(f"{rstr}:{node.lineno} -> relative retired audio {mod}")
        self.assertEqual(hits, [], "Retired P11 imports found:\n" + "\n".join(hits))


if __name__ == "__main__":
    unittest.main()
