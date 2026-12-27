"""Stdlib-only, coordinate-neutral triangulated OBJ loader and mesh validator."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

DEFAULT_MAX_VERTS = 200_000
DEFAULT_MAX_TRIS = 400_000


def _norm(v: list[float]) -> list[float]:
    length = math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2])
    if length <= 1e-12:
        raise ValueError("Zero-length normal vector")
    return [v[0] / length, v[1] / length, v[2] / length]


def safe_mesh(
    g: dict[str, Any],
    *,
    max_verts: int = DEFAULT_MAX_VERTS,
    max_tris: int = DEFAULT_MAX_TRIS,
    max_coord: float = 100.0,
) -> dict[str, Any]:
    """Validate a triangulated mesh dictionary (verts, normals, uvs, faces)."""
    if not isinstance(g, dict) or not {"verts", "normals", "uvs", "faces"} <= set(g):
        raise ValueError("Mesh needs verts/normals/uvs/faces")
    n = len(g["verts"])
    if not (3 <= n <= max_verts) or len(g["normals"]) != n or len(g["uvs"]) != n:
        raise ValueError("Invalid mesh vertex/UV/normal count")
    for key, width in (("verts", 3), ("normals", 3), ("uvs", 2)):
        for row in g[key]:
            if (
                not isinstance(row, (list, tuple))
                or len(row) != width
                or not all(
                    isinstance(x, (int, float))
                    and not isinstance(x, bool)
                    and math.isfinite(x)
                    and abs(x) <= max_coord
                    for x in row
                )
            ):
                raise ValueError(f"Invalid {key}")
    faces = g["faces"]
    if not faces:
        raise ValueError("Empty mesh")
    if len(faces) > max_tris or not all(
        len(f) == 3 and len(set(f)) == 3 and all(type(x) is int and 0 <= x < n for x in f)
        for f in faces
    ):
        raise ValueError("Invalid triangle faces")
    return {k: g[k] for k in ("verts", "normals", "uvs", "faces")}


def _axis_convert(axis_map: str):
    if axis_map == "blender":
        return lambda v: [v[0], v[2], -v[1]]
    if axis_map in ("roblox", "identity"):
        return lambda v: [v[0], v[1], v[2]]
    raise ValueError("axis_map must be 'blender', 'roblox', or 'identity'")


def load_obj_mesh(
    path: str | Path,
    *,
    unit_scale: float = 1.0,
    axis_map: str = "blender",
    flip_v: bool = True,
    validate: bool = True,
    max_verts: int = DEFAULT_MAX_VERTS,
    max_tris: int = DEFAULT_MAX_TRIS,
    max_coord: float = 100.0,
) -> dict[str, Any]:
    """Parse a triangulated OBJ file into a normalized mesh dict.

    Uses only the Python standard library so generic hard-surface props and
    runtime layers never depend on ``character_engine``.
    """
    if isinstance(unit_scale, bool) or not isinstance(unit_scale, (int, float)) or not math.isfinite(unit_scale) or unit_scale <= 0:
        raise ValueError("unit_scale must be a positive finite number")
    conv = _axis_convert(axis_map)
    scale = float(unit_scale)

    verts: list[list[float]] = []
    uvs: list[list[float]] = []
    normals: list[list[float]] = []
    mesh: dict[str, list[Any]] = {"verts": [], "uvs": [], "normals": [], "faces": []}
    lookup: dict[tuple[Any, ...], int] = {}

    def resolve_index(token_str: str, count: int) -> int | None:
        if not token_str:
            return None
        idx = int(token_str)
        idx = idx - 1 if idx > 0 else count + idx if idx < 0 else -1
        if not 0 <= idx < count:
            raise ValueError("OBJ index out of range")
        return idx

    for line_no, raw_line in enumerate(Path(path).read_text(encoding="utf-8-sig").splitlines(), 1):
        parts = raw_line.partition("#")[0].split()
        if not parts:
            continue
        tag, *values = parts
        if tag == "v":
            if len(values) < 3:
                raise ValueError(f"OBJ line {line_no}: missing vertex coordinates")
            raw_v = [float(x) * scale for x in values[:3]]
            verts.append(conv(raw_v))
        elif tag == "vt":
            if len(values) < 2:
                raise ValueError(f"OBJ line {line_no}: missing UV coordinates")
            u, v = map(float, values[:2])
            uvs.append([u, 1.0 - v if flip_v else v])
        elif tag == "vn":
            if len(values) != 3:
                raise ValueError(f"OBJ line {line_no}: missing normal coordinates")
            normals.append(_norm(conv(list(map(float, values)))))
        elif tag == "f":
            if len(values) != 3:
                raise ValueError(f"OBJ line {line_no}: triangulate the model before exporting")
            corners: list[tuple[int, int | None, int | None]] = []
            for val in values:
                segs = (val.split("/") + ["", ""])[:3]
                vi = resolve_index(segs[0], len(verts))
                ti = resolve_index(segs[1], len(uvs))
                ni = resolve_index(segs[2], len(normals))
                if vi is None:
                    raise ValueError(f"OBJ line {line_no}: missing vertex index")
                corners.append((vi, ti, ni))
            va, vb, vc = (verts[c[0]] for c in corners)
            u_vec = [b - a for a, b in zip(va, vb)]
            v_vec = [c - a for a, c in zip(va, vc)]
            cross = [
                u_vec[1] * v_vec[2] - u_vec[2] * v_vec[1],
                u_vec[2] * v_vec[0] - u_vec[0] * v_vec[2],
                u_vec[0] * v_vec[1] - u_vec[1] * v_vec[0],
            ]
            if sum(x * x for x in cross) < 1e-16:
                raise ValueError(f"OBJ line {line_no}: degenerate triangle")
            face_indices: list[int] = []
            for vi, ti, ni in corners:
                key = (vi, ti, ni, line_no if ni is None else None)
                if key not in lookup:
                    lookup[key] = len(mesh["verts"])
                    mesh["verts"].append(verts[vi])
                    mesh["uvs"].append(uvs[ti] if ti is not None else [0.0, 0.0])
                    mesh["normals"].append(normals[ni] if ni is not None else _norm(cross))
                face_indices.append(lookup[key])
            mesh["faces"].append(face_indices)

    if validate:
        return safe_mesh(mesh, max_verts=max_verts, max_tris=max_tris, max_coord=max_coord)
    return mesh
