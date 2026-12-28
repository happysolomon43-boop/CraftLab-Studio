"""Fail when something that must have one owner is defined or done anywhere else.

    python3 -m tools.check_single_owner --targets srgb_to_linear,view_transform,apply_turntable_rig

The Roblox compatibility layer keeps its own stud-look code and is not scanned;
neither are tests or vendored packages.
"""
from __future__ import annotations

import argparse
import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKIPPED = {'roblox_adapter', 'tests', 'tests_contact_craft', 'tests_starter', 'vendor', '.git', 'node_modules',
           'assets', 'projects', '.venv', 'venv'}
COLOR = 'look_engine/color.py'
# target -> (the module that owns it, names that may only be defined there)
DEFINITIONS = {
    'srgb_to_linear': (COLOR, ('srgb_to_linear', 'hex_to_linear', 'kelvin_to_linear_rgb', 'linear_to_srgb')),
    'apply_turntable_rig': ('look_engine/lighting.py', ('apply_turntable_rig',)),
}
TARGETS = (*DEFINITIONS, 'view_transform')


def sources(root: Path = ROOT):
    for path in sorted(root.rglob('*.py')):
        if not SKIPPED.intersection(path.relative_to(root).parts[:-1]):
            yield path


def _sets_view_transform(node: ast.AST) -> bool:
    if isinstance(node, (ast.Assign, ast.AugAssign, ast.AnnAssign)):
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        return any(isinstance(part, ast.Attribute) and part.attr == 'view_transform'
                   for target in targets for part in ast.walk(target))
    return (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == 'setattr'
            and len(node.args) > 1 and isinstance(node.args[1], ast.Constant) and node.args[1].value == 'view_transform')


def violations(targets=TARGETS, root: Path = ROOT) -> list[str]:
    found: list[str] = []
    owners = {target: {name: [] for name in DEFINITIONS[target][1]} for target in targets if target in DEFINITIONS}
    for path in sources(root):
        relative = path.relative_to(root).as_posix()
        tree = ast.parse(path.read_text(encoding='utf-8-sig'), filename=relative)
        for node in ast.walk(tree):
            where = f'{relative}:{getattr(node, "lineno", 0)}'
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for target, names in owners.items():
                    if node.name in names:
                        names[node.name].append(where)
                        if relative != DEFINITIONS[target][0]:
                            found.append(f'{where}: defines {node.name}; only {DEFINITIONS[target][0]} may')
            # the sRGB curve rewritten under another name still carries its constant
            if ('srgb_to_linear' in targets and relative not in (COLOR, 'tools/check_single_owner.py') and isinstance(node, ast.Constant)
                    and node.value == 1.055):
                found.append(f'{where}: reimplements the sRGB transfer curve')
            if 'view_transform' in targets and relative != COLOR and _sets_view_transform(node):
                found.append(f'{where}: sets view_transform; call look_engine.color.apply_color_management')
    for target, names in owners.items():
        for name, places in names.items():
            owned = [place for place in places if place.startswith(DEFINITIONS[target][0] + ':')]
            if len(owned) != 1:
                found.append(f'{DEFINITIONS[target][0]}: expected exactly one {name}, found {len(owned)}')
    return found


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--targets', default=','.join(TARGETS))
    parser.add_argument('--root', type=Path, default=ROOT)
    args = parser.parse_args(argv)
    targets = [t.strip() for t in args.targets.split(',') if t.strip()]
    unknown = sorted(set(targets) - set(TARGETS))
    if unknown:
        parser.error('unknown target(s): ' + ', '.join(unknown))
    found = violations(targets, args.root)
    for line in found:
        print(line)
    print(f'check_single_owner: {len(found)} violation(s)')
    return 1 if found else 0


if __name__ == '__main__':
    sys.exit(main())
