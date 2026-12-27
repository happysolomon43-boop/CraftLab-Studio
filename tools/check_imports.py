"""Fail when a scoped package imports a forbidden one.

    python3 -m tools.check_imports --forbid bounce,roblox_adapter,rbx \
        --scope world_engine,director_engine,production_engine,fabrication_engine

Reads source with ``ast``, so nothing is imported or executed. Function-local
imports count, as do ``importlib.import_module`` and ``__import__`` calls with a
literal name. Exit status: 0 clean, 1 violations, 2 usage or unreadable source.
"""
from __future__ import annotations

import argparse
import ast
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
DYNAMIC = ('import_module', '__import__')


def _names(node: ast.AST):
    """Absolute module names a single node imports. Relative imports stay in their package."""
    if isinstance(node, ast.Import):
        yield from (alias.name for alias in node.names)
    elif isinstance(node, ast.ImportFrom):
        if not node.level and node.module:
            yield node.module
    elif isinstance(node, ast.Call):
        func = node.func
        name = func.attr if isinstance(func, ast.Attribute) else getattr(func, 'id', None)
        if name in DYNAMIC and node.args:
            first = node.args[0]
            if isinstance(first, ast.Constant) and isinstance(first.value, str):
                yield first.value


def violations(scope, forbid, root: Path = ROOT) -> list[str]:
    found = []
    for package in scope:
        base = root / package
        if not base.is_dir():
            raise ValueError(f'No such package: {package}')
        for path in sorted(base.rglob('*.py')):
            tree = ast.parse(path.read_text(encoding='utf-8'), str(path))
            for node in ast.walk(tree):
                for name in _names(node):
                    if name.split('.')[0] in forbid:
                        found.append(f'{path.relative_to(root).as_posix()}:{node.lineno}: imports {name}')
    return sorted(found)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--forbid', required=True, help='comma-separated top-level module names')
    parser.add_argument('--scope', required=True, help='comma-separated package folders to scan')
    parser.add_argument('--root', type=Path, default=ROOT)
    args = parser.parse_args(argv)
    split = lambda value: [part for part in value.split(',') if part]
    try:
        found = violations(split(args.scope), set(split(args.forbid)), args.root)
    except (OSError, SyntaxError, ValueError) as exc:
        print(f'check_imports: {exc}', file=sys.stderr)
        return 2
    for line in found:
        print(line)
    print(f'check_imports: {len(found)} violation(s)')
    return 1 if found else 0


if __name__ == '__main__':
    sys.exit(main())
