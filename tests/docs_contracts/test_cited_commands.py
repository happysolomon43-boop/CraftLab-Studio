"""Every command a manual tells the reader to run must exist."""
import re
import subprocess
import sys
import unittest
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PLANNING = {'Studio_Production_Implementation_Plan.md', 'START_IMPLEMENTATION_README.md', 'IMPLEMENTATION_PROGRESS.md'}
CITED = re.compile(r'\b(production_studio|visual_asset_studio|studio_tools)\.py[ \t]+([a-z][a-z-]*)(?:[ \t]+([a-z][a-z-]*))?')

# Cited in manuals, but the code behind them has no command today. Do not add to this list:
# point new text at a real command. Remove entries as the manuals or the CLI catch up.
KNOWN_MISSING = {'apply-grade', 'blender-app', 'blender-source', 'evidence', 'init', 'propose-grade', 'source', 'template'}


def manuals():
    if (ROOT / '.git').exists():
        listed = subprocess.run(['git', 'ls-files', '*.md'], cwd=ROOT, capture_output=True, text=True, check=True).stdout
        return [ROOT / p for p in listed.splitlines() if Path(p).name not in PLANNING and not p.startswith('vendor/')]
    skip = {'.git', 'dist', 'vendor', 'wheelhouse', '__pycache__', '.quarantine'}
    return [
        p
        for p in sorted(ROOT.rglob('*.md'))
        if p.name not in PLANNING and not any(part in skip for part in p.relative_to(ROOT).parts)
    ]


@lru_cache(maxsize=None)
def choices(script, *verb):
    text = subprocess.run([sys.executable, str(ROOT / f'{script}.py'), *verb, '--help'], cwd=ROOT,
                          capture_output=True, text=True, timeout=120).stdout
    found = re.search(r'^\s*\{([^}]+)\}', text, re.M) or re.search(r'\{([a-z0-9,\n -]+)\}', text)
    return frozenset(x.strip() for x in found.group(1).split(',')) if found else frozenset()


class CitedCommandTests(unittest.TestCase):
    def test_manuals_cite_only_real_commands(self):
        wrong = []
        for path in manuals():
            for number, line in enumerate(path.read_text(encoding='utf-8', errors='replace').splitlines(), 1):
                for script, command, action in CITED.findall(line):
                    where = f'{path.relative_to(ROOT)}:{number}: {script}.py {command} {action}'.rstrip()
                    if command not in choices(script):
                        if not (script == 'production_studio' and command in KNOWN_MISSING):
                            wrong.append(where)
                    elif script == 'production_studio' and action and choices(script, command):
                        if action not in choices(script, command):
                            wrong.append(where)
        self.assertEqual(wrong, [])


if __name__ == '__main__':
    unittest.main()
