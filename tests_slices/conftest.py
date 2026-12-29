"""Shared synthetic helpers for P12.3 unseen vertical slices and negative controls.

All outputs live inside caller-supplied ``tempfile.TemporaryDirectory`` paths so
no files inside the repository or frozen regression archives are ever modified.
"""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[1]


def has_blender() -> bool:
    return shutil.which("blender") is not None


def identity_4x4(tx: float = 0.0, ty: float = 0.0, tz: float = 0.0) -> list[list[float]]:
    return [
        [1.0, 0.0, 0.0, float(tx)],
        [0.0, 1.0, 0.0, float(ty)],
        [0.0, 0.0, 1.0, float(tz)],
        [0.0, 0.0, 0.0, 1.0],
    ]


def make_cube_mesh(half: float = 0.5) -> tuple[np.ndarray, np.ndarray]:
    s = float(half)
    verts = np.array(
        [
            [-s, -s, -s],
            [s, -s, -s],
            [s, s, -s],
            [-s, s, -s],
            [-s, -s, s],
            [s, -s, s],
            [s, s, s],
            [-s, s, s],
        ],
        dtype=np.float64,
    )
    faces = np.array(
        [
            [0, 2, 1], [0, 3, 2],
            [4, 5, 6], [4, 6, 7],
            [0, 1, 5], [0, 5, 4],
            [2, 3, 7], [2, 7, 6],
            [1, 2, 6], [1, 6, 5],
            [3, 0, 4], [3, 4, 7],
        ],
        dtype=np.int64,
    )
    return verts, faces


def make_uv_sphere(radius: float = 1.0, stacks: int = 12, slices: int = 16) -> tuple[np.ndarray, np.ndarray]:
    verts = []
    for i in range(stacks + 1):
        phi = np.pi * i / stacks
        for j in range(slices):
            theta = 2.0 * np.pi * j / slices
            verts.append(
                [
                    radius * np.sin(phi) * np.cos(theta),
                    radius * np.sin(phi) * np.sin(theta),
                    radius * np.cos(phi),
                ]
            )
    faces = []
    for i in range(stacks):
        for j in range(slices):
            jn = (j + 1) % slices
            a = i * slices + j
            b = i * slices + jn
            c = (i + 1) * slices + j
            d = (i + 1) * slices + jn
            if i > 0:
                faces.append([a, b, c])
            if i < stacks - 1:
                faces.append([b, d, c])
    return np.asarray(verts, dtype=np.float64), np.asarray(faces, dtype=np.int64)


def make_obb(lo: tuple[float, float, float], hi: tuple[float, float, float]) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    lo_a = np.asarray(lo, dtype=np.float64)
    hi_a = np.asarray(hi, dtype=np.float64)
    return 0.5 * (lo_a + hi_a), np.eye(3, dtype=np.float64), 0.5 * (hi_a - lo_a)


def make_subject_graph(subject_id: str = "slice_hero_01") -> dict[str, Any]:
    return {
        "schema": "studio-subject-graph/v1",
        "subject_id": subject_id,
        "identity_bible_sha256": "a" * 64,
        "nodes": [
            {
                "part_id": "torso",
                "geometry_role": "deforming_hero",
                "protected_asymmetry": ["scar_left_brow"],
                "sockets": {
                    "base": {"matrix_4x4": identity_4x4(0.0, 0.0, 0.9), "radius_m": 0.16, "axis_role": "Z"},
                    "neck": {"matrix_4x4": identity_4x4(0.0, 0.0, 1.45), "radius_m": 0.07, "axis_role": "Z"},
                },
            },
            {
                "part_id": "head",
                "geometry_role": "deforming_hero",
                "parent_id": "torso",
                "protected_asymmetry": ["scar_left_brow"],
                "sockets": {
                    "crown": {"matrix_4x4": identity_4x4(0.0, 0.0, 1.72), "radius_m": 0.11, "axis_role": "Z"},
                },
            },
        ],
        "edges": [{"src": "torso", "dst": "head", "relation": "part_of"}],
    }


def write_stub_wave(path: Path, *, freq_hz: float = 220.0, duration_s: float = 1.0, rate: int = 48000, amp: float = 0.2) -> Path:
    import soundfile as sf

    n = int(round(duration_s * rate))
    t = np.arange(n, dtype=np.float64) / float(rate)
    sig = amp * np.sin(2.0 * np.pi * freq_hz * t)
    stereo = np.column_stack([sig, sig]).astype(np.float32)
    path.parent.mkdir(parents=True, exist_ok=True)
    sf.write(str(path), stereo, rate, subtype="FLOAT")
    return path
