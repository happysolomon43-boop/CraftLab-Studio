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
    "production_engine/verify/audit.py",
)


def _iter_prod_py():
    for p in sorted(ROOT.rglob("*.py")):
        rel = p.relative_to(ROOT)
        if rel.parts[0].startswith("tests") or rel.parts[0] in ("vendor", "__pycache__", ".git", "wheelhouse"):
            continue
        yield rel, p


class LayerDagTests(unittest.TestCase):
    def test_studio_core_imports_stdlib_only(self) -> None:
        for p in sorted((ROOT / "studio_core").glob("*.py")):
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


if __name__ == "__main__":
    unittest.main()
