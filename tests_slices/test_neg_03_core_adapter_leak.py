"""Negative Control 03: Core module importing roblox_adapter, bounce, or rbx rejected by live AST guard."""

from __future__ import annotations

import ast
import unittest

from tests_slices import conftest as C

FORBIDDEN_ADAPTERS = frozenset({"roblox_adapter", "bounce", "rbx"})


def _find_adapter_imports(source: str, label: str = "module.py") -> list[str]:
    tree = ast.parse(source, label)
    hits: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.split(".")[0] in FORBIDDEN_ADAPTERS:
                    hits.append(f"{label}:{node.lineno}:{alias.name}")
        elif isinstance(node, ast.ImportFrom) and node.level == 0:
            if (node.module or "").split(".")[0] in FORBIDDEN_ADAPTERS:
                hits.append(f"{label}:{node.lineno}:{node.module}")
    return hits


class Neg03CoreAdapterLeakTests(unittest.TestCase):
    def test_seeded_adapter_imports_rejected_and_repo_core_clean(self) -> None:
        for bad_src in (
            "import roblox_adapter.rigging.starter_profile\n",
            "from bounce.tools import plan_story\n",
            "import rbx\n",
        ):
            self.assertTrue(_find_adapter_imports(bad_src), f"False accept on forbidden import: {bad_src!r}")

        # Verify actual core repository packages remain leak-free
        core_hits: list[str] = []
        for p in sorted(C.REPO_ROOT.rglob("*.py")):
            rel = p.relative_to(C.REPO_ROOT)
            if rel.parts[0] in ("roblox_adapter", "bounce", "vendor", "dist", ".git", "wheelhouse", "__pycache__") or rel.parts[0].startswith("tests"):
                continue
            core_hits.extend(_find_adapter_imports(p.read_text(encoding="utf-8", errors="ignore"), rel.as_posix()))
        self.assertEqual(core_hits, [], f"Real core adapter leaks found: {core_hits}")


if __name__ == "__main__":
    unittest.main()
