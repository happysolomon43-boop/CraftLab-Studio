"""Read literal tables out of a Python file without importing or executing it."""
from __future__ import annotations

import ast
from pathlib import Path
from typing import Any


def _value(node: ast.expr) -> Any:
    """A literal, also allowing ``dict(key=literal)`` calls. Nothing is executed."""
    if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "dict"
            and not node.args and all(k.arg for k in node.keywords)):
        return {k.arg: _value(k.value) for k in node.keywords}
    if isinstance(node, ast.Dict) and all(k is not None for k in node.keys):
        return {ast.literal_eval(k): _value(v) for k, v in zip(node.keys, node.values)}
    return ast.literal_eval(node)


def read_static_dict(path: Path, name: str) -> dict[str, Any]:
    """The top-level dict assigned to ``name``, or ``{}`` when the file or literal is unavailable."""
    if not path.is_file():
        return {}
    try:
        for node in ast.parse(path.read_text(encoding="utf-8")).body:
            if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == name for t in node.targets):
                value = _value(node.value)
                if isinstance(value, dict):
                    return value
    except (OSError, SyntaxError, ValueError):
        return {}
    return {}
