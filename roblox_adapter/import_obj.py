"""Roblox R6 rigid-attachment OBJ import wrapper isolated under roblox_adapter/."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from studio_core.obj_import import load_obj_mesh


def convert(path: str | Path, axes: str = "blender") -> dict[str, Any]:
    """Convert fitted triangulated OBJ geometry into a native rigid R6 attachment."""
    if axes not in ("blender", "roblox"):
        raise ValueError("axes must be blender or roblox")
    return load_obj_mesh(path, unit_scale=1.0, axis_map=axes, flip_v=True, validate=True)
