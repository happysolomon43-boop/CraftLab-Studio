"""Rational Fraction animation tracks, hemisphere-aligned SLERP, and cadence quantization.

Zero floating-point timeline drift across multi-hour 24000/1001 productions.
Pure stdlib + studio_core (zero Blender/Roblox/upward imports).
"""

from __future__ import annotations

import bisect
import dataclasses
import math
from enum import StrEnum
from fractions import Fraction
from typing import Any, Literal

import numpy as np

from studio_core.io import SchemaError
from studio_core.types import RationalFPS, finite, need, parse_fps

CADENCE_STEPS: dict[str, int] = {
    "on_1s": 1,
    "on_2s": 2,
    "on_3s": 3,
}

_SCALAR_VEC_MODES = frozenset({"CONSTANT", "LINEAR", "BEZIER"})
_QUAT_MODES = frozenset({"CONSTANT", "LINEAR", "BEZIER", "SLERP"})
_QUAT_NORM_TOL = 1e-4


class InterpMode(StrEnum):
    """Supported interpolation modes for rational timeline tracks."""

    CONSTANT = "CONSTANT"
    LINEAR = "LINEAR"
    BEZIER = "BEZIER"
    SLERP = "SLERP"


def _parse_fraction_time(value: Fraction | int | str, *, label: str = "time") -> Fraction:
    if isinstance(value, bool):
        raise SchemaError(f"{label}: boolean is not a valid Fraction time")
    if isinstance(value, float):
        raise SchemaError(f"{label}: float time rejected to prevent drift; use Fraction or 'num/den'")
    if isinstance(value, Fraction):
        return value
    if isinstance(value, int):
        return Fraction(value, 1)
    if isinstance(value, str):
        raw = value.strip()
        try:
            return Fraction(raw)
        except (ValueError, ZeroDivisionError) as exc:
            raise SchemaError(f"{label}: invalid rational time {value!r}") from exc
    raise SchemaError(f"{label}: unsupported time type {type(value).__name__}")


def _format_fraction(value: Fraction) -> str:
    return f"{value.numerator}/{value.denominator}"


def _hermite_ease(u: float) -> float:
    return u * u * (3.0 - 2.0 * u)


def step_quantize(
    t: Fraction | int,
    fps: RationalFPS | str | int | Fraction,
    cadence: Literal["on_1s", "on_2s", "on_3s"] = "on_1s",
) -> Fraction:
    """Snap exact rational time ``t`` onto integer frame cadence grid without float drift."""
    if isinstance(t, bool) or not isinstance(t, (Fraction, int)):
        raise SchemaError(f"step_quantize requires exact Fraction or int time, got {type(t).__name__}")
    need(cadence in CADENCE_STEPS, f"Unsupported cadence {cadence!r}; expected one of {sorted(CADENCE_STEPS)}")
    fps_val = parse_fps(fps)
    fps_frac = fps_val.as_fraction()
    t_frac = Fraction(t, 1) if isinstance(t, int) else t
    frame_exact = t_frac * fps_frac
    frame_idx = math.floor(frame_exact)
    step = CADENCE_STEPS[cadence]
    snapped_idx = (frame_idx // step) * step
    return Fraction(snapped_idx, 1) / fps_frac


def quat_dot(
    q0: tuple[float, float, float, float],
    q1: tuple[float, float, float, float],
) -> float:
    return q0[0] * q1[0] + q0[1] * q1[1] + q0[2] * q1[2] + q0[3] * q1[3]


def _validate_unit_quat(q: Any, *, label: str = "quaternion") -> tuple[float, float, float, float]:
    need(isinstance(q, (tuple, list)) and len(q) == 4, f"{label}: expected 4-element (w, x, y, z) quaternion")
    vals = []
    for item in q:
        need(finite(item), f"{label}: nonfinite component {item!r}")
        vals.append(float(item))
    norm = math.sqrt(sum(v * v for v in vals))
    need(
        abs(norm - 1.0) <= _QUAT_NORM_TOL,
        f"{label}: non-unit quaternion (norm={norm:.6f}, tol={_QUAT_NORM_TOL})",
    )
    return (vals[0], vals[1], vals[2], vals[3])


def quat_normalize(q: tuple[float, float, float, float]) -> tuple[float, float, float, float]:
    w, x, y, z = q
    norm = math.sqrt(w * w + x * x + y * y + z * z)
    need(norm > 1e-12 and math.isfinite(norm), "Cannot normalize zero or nonfinite quaternion")
    return (w / norm, x / norm, y / norm, z / norm)


def quat_angle_rad(
    q0: tuple[float, float, float, float],
    q1: tuple[float, float, float, float],
) -> float:
    """Return shortest unsigned geodesic angle in radians between two unit quaternions."""
    a = _validate_unit_quat(q0, label="q0")
    b = _validate_unit_quat(q1, label="q1")
    d = min(1.0, abs(quat_dot(quat_normalize(a), quat_normalize(b))))
    return 2.0 * math.acos(d)


def slerp(
    q0: tuple[float, float, float, float],
    q1: tuple[float, float, float, float],
    u: float,
) -> tuple[float, float, float, float]:
    """Hemisphere-aligned spherical linear interpolation for unit quaternions (w, x, y, z)."""
    need(finite(u), f"slerp factor must be finite, got {u!r}")
    a = quat_normalize(_validate_unit_quat(q0, label="q0"))
    b = quat_normalize(_validate_unit_quat(q1, label="q1"))
    d = quat_dot(a, b)
    if d < 0.0:
        b = (-b[0], -b[1], -b[2], -b[3])
        d = -d
    d = min(1.0, max(-1.0, d))
    if d > 1.0 - 1e-8:
        return quat_normalize(
            (
                a[0] + (b[0] - a[0]) * u,
                a[1] + (b[1] - a[1]) * u,
                a[2] + (b[2] - a[2]) * u,
                a[3] + (b[3] - a[3]) * u,
            )
        )
    theta_0 = math.acos(d)
    sin_theta_0 = math.sin(theta_0)
    theta = theta_0 * u
    s0 = math.sin(theta_0 - theta) / sin_theta_0
    s1 = math.sin(theta) / sin_theta_0
    return quat_normalize(
        (
            s0 * a[0] + s1 * b[0],
            s0 * a[1] + s1 * b[1],
            s0 * a[2] + s1 * b[2],
            s0 * a[3] + s1 * b[3],
        )
    )


def _norm_mode(mode: Any, allowed: frozenset[str], label: str) -> str:
    if isinstance(mode, InterpMode):
        name = mode.value
    elif isinstance(mode, str):
        name = mode.strip().upper()
    else:
        raise SchemaError(f"{label}: invalid interpolation mode {mode!r}")
    need(name in allowed, f"{label}: unsupported interpolation mode {name!r}; allowed={sorted(allowed)}")
    return name


def _resolve_eval_time(
    t: Fraction | int,
    fps: RationalFPS | str | int | Fraction | None,
    cadence: Literal["on_1s", "on_2s", "on_3s"] | None,
) -> Fraction:
    t_frac = _parse_fraction_time(t, label="eval_time")
    if cadence is not None:
        need(fps is not None, "fps is required when cadence quantization is requested")
        return step_quantize(t_frac, fps, cadence)
    return t_frac


@dataclasses.dataclass
class ScalarTrack:
    """Exact rational-time scalar animation track."""

    keys: list[tuple[Fraction, float, str]]

    def __post_init__(self) -> None:
        need(isinstance(self.keys, list) and len(self.keys) >= 1, "ScalarTrack requires at least one key")
        norm: list[tuple[Fraction, float, str]] = []
        prev: Fraction | None = None
        for idx, row in enumerate(self.keys):
            need(isinstance(row, (tuple, list)) and len(row) == 3, f"ScalarTrack key {idx} must be (time, value, mode)")
            t = _parse_fraction_time(row[0], label=f"ScalarTrack.keys[{idx}].time")
            need(prev is None or t > prev, f"ScalarTrack keys must be strictly increasing at index {idx}")
            prev = t
            need(finite(row[1]), f"ScalarTrack.keys[{idx}].value must be finite")
            mode = _norm_mode(row[2], _SCALAR_VEC_MODES, f"ScalarTrack.keys[{idx}].mode")
            norm.append((t, float(row[1]), mode))
        self.keys = norm
        self._times = [k[0] for k in self.keys]

    def evaluate(
        self,
        t: Fraction | int,
        *,
        fps: RationalFPS | str | int | Fraction | None = None,
        cadence: Literal["on_1s", "on_2s", "on_3s"] | None = None,
    ) -> float:
        tq = _resolve_eval_time(t, fps, cadence)
        if tq <= self._times[0]:
            return self.keys[0][1]
        if tq >= self._times[-1]:
            return self.keys[-1][1]
        i = bisect.bisect_right(self._times, tq) - 1
        t0, v0, mode = self.keys[i]
        t1, v1, _ = self.keys[i + 1]
        if mode == InterpMode.CONSTANT.value:
            return v0
        u = float((tq - t0) / (t1 - t0))
        if mode == InterpMode.BEZIER.value:
            u = _hermite_ease(u)
        return v0 + (v1 - v0) * u

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": "scalar",
            "keys": [[_format_fraction(t), v, m] for t, v, m in self.keys],
        }

    @classmethod
    def from_dict(cls, doc: dict[str, Any]) -> "ScalarTrack":
        need(isinstance(doc, dict) and doc.get("kind") == "scalar", "Expected scalar track dict")
        raw_keys = doc.get("keys")
        need(isinstance(raw_keys, list), "ScalarTrack keys must be a list")
        return cls([(_parse_fraction_time(k[0]), k[1], k[2]) for k in raw_keys])


@dataclasses.dataclass
class Vec3Track:
    """Exact rational-time 3-vector animation track."""

    keys: list[tuple[Fraction, tuple[float, float, float], str]]

    def __post_init__(self) -> None:
        need(isinstance(self.keys, list) and len(self.keys) >= 1, "Vec3Track requires at least one key")
        norm: list[tuple[Fraction, tuple[float, float, float], str]] = []
        prev: Fraction | None = None
        for idx, row in enumerate(self.keys):
            need(isinstance(row, (tuple, list)) and len(row) == 3, f"Vec3Track key {idx} must be (time, vec3, mode)")
            t = _parse_fraction_time(row[0], label=f"Vec3Track.keys[{idx}].time")
            need(prev is None or t > prev, f"Vec3Track keys must be strictly increasing at index {idx}")
            prev = t
            vec_val = row[1]
            need(isinstance(vec_val, (tuple, list)) and len(vec_val) == 3, f"Vec3Track.keys[{idx}].value must be length 3")
            need(all(finite(x) for x in vec_val), f"Vec3Track.keys[{idx}].value must be finite")
            mode = _norm_mode(row[2], _SCALAR_VEC_MODES, f"Vec3Track.keys[{idx}].mode")
            norm.append((t, (float(vec_val[0]), float(vec_val[1]), float(vec_val[2])), mode))
        self.keys = norm
        self._times = [k[0] for k in self.keys]

    def evaluate(
        self,
        t: Fraction | int,
        *,
        fps: RationalFPS | str | int | Fraction | None = None,
        cadence: Literal["on_1s", "on_2s", "on_3s"] | None = None,
    ) -> tuple[float, float, float]:
        tq = _resolve_eval_time(t, fps, cadence)
        if tq <= self._times[0]:
            return self.keys[0][1]
        if tq >= self._times[-1]:
            return self.keys[-1][1]
        i = bisect.bisect_right(self._times, tq) - 1
        t0, v0, mode = self.keys[i]
        t1, v1, _ = self.keys[i + 1]
        if mode == InterpMode.CONSTANT.value:
            return v0
        u = float((tq - t0) / (t1 - t0))
        if mode == InterpMode.BEZIER.value:
            u = _hermite_ease(u)
        return (
            v0[0] + (v1[0] - v0[0]) * u,
            v0[1] + (v1[1] - v0[1]) * u,
            v0[2] + (v1[2] - v0[2]) * u,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": "vec3",
            "keys": [[_format_fraction(t), list(v), m] for t, v, m in self.keys],
        }

    @classmethod
    def from_dict(cls, doc: dict[str, Any]) -> "Vec3Track":
        need(isinstance(doc, dict) and doc.get("kind") == "vec3", "Expected vec3 track dict")
        raw_keys = doc.get("keys")
        need(isinstance(raw_keys, list), "Vec3Track keys must be a list")
        return cls([(_parse_fraction_time(k[0]), tuple(k[1]), k[2]) for k in raw_keys])


@dataclasses.dataclass
class QuatTrack:
    """Exact rational-time unit-quaternion (w, x, y, z) track with hemisphere-aligned SLERP."""

    keys: list[tuple[Fraction, tuple[float, float, float, float], str]]

    def __post_init__(self) -> None:
        need(isinstance(self.keys, list) and len(self.keys) >= 1, "QuatTrack requires at least one key")
        norm: list[tuple[Fraction, tuple[float, float, float, float], str]] = []
        prev: Fraction | None = None
        for idx, row in enumerate(self.keys):
            need(isinstance(row, (tuple, list)) and len(row) == 3, f"QuatTrack key {idx} must be (time, quat_wxyz, mode)")
            t = _parse_fraction_time(row[0], label=f"QuatTrack.keys[{idx}].time")
            need(prev is None or t > prev, f"QuatTrack keys must be strictly increasing at index {idx}")
            prev = t
            q = _validate_unit_quat(row[1], label=f"QuatTrack.keys[{idx}].value")
            mode = _norm_mode(row[2], _QUAT_MODES, f"QuatTrack.keys[{idx}].mode")
            norm.append((t, q, mode))
        self.keys = norm
        self._times = [k[0] for k in self.keys]

    def evaluate(
        self,
        t: Fraction | int,
        *,
        fps: RationalFPS | str | int | Fraction | None = None,
        cadence: Literal["on_1s", "on_2s", "on_3s"] | None = None,
    ) -> tuple[float, float, float, float]:
        tq = _resolve_eval_time(t, fps, cadence)
        if tq <= self._times[0]:
            return self.keys[0][1]
        if tq >= self._times[-1]:
            return self.keys[-1][1]
        i = bisect.bisect_right(self._times, tq) - 1
        t0, q0, mode = self.keys[i]
        t1, q1, _ = self.keys[i + 1]
        if mode == InterpMode.CONSTANT.value:
            return q0
        u = float((tq - t0) / (t1 - t0))
        if mode == InterpMode.BEZIER.value:
            u = _hermite_ease(u)
            return slerp(q0, q1, u)
        if mode == InterpMode.LINEAR.value:
            a = quat_normalize(q0)
            b = quat_normalize(q1)
            if quat_dot(a, b) < 0.0:
                b = (-b[0], -b[1], -b[2], -b[3])
            return quat_normalize(
                (
                    a[0] + (b[0] - a[0]) * u,
                    a[1] + (b[1] - a[1]) * u,
                    a[2] + (b[2] - a[2]) * u,
                    a[3] + (b[3] - a[3]) * u,
                )
            )
        return slerp(q0, q1, u)

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": "quat",
            "keys": [[_format_fraction(t), list(q), m] for t, q, m in self.keys],
        }

    @classmethod
    def from_dict(cls, doc: dict[str, Any]) -> "QuatTrack":
        need(isinstance(doc, dict) and doc.get("kind") == "quat", "Expected quat track dict")
        raw_keys = doc.get("keys")
        need(isinstance(raw_keys, list), "QuatTrack keys must be a list")
        return cls([(_parse_fraction_time(k[0]), tuple(k[1]), k[2]) for k in raw_keys])


def path_transform(prop: dict[str, Any], t: float):
    """(position, yaw, scale, pitch) of a prop on its authored path at ``t`` seconds.

    Path keys are ``[t, x, y, yaw, z?, pitch?, scale?]``; values hold before the
    first key and after the last. Without a path the prop's own placement is used.
    """
    keys = prop.get("path") or []
    if not keys:
        return np.asarray(prop["pos"], dtype=float), prop.get("yaw", 0.0), prop.get("scale", 1.0), 0.0

    def point(k):
        return np.array([k[1], k[2], k[4] if len(k) > 4 else prop["pos"][2], k[3],
                         k[6] if len(k) > 6 else prop.get("scale", 1.0), k[5] if len(k) > 5 else 0.0])

    if t <= keys[0][0]:
        q = point(keys[0])
    elif t >= keys[-1][0]:
        q = point(keys[-1])
    else:
        for a, b in zip(keys, keys[1:]):
            if t <= b[0]:
                q = point(a) + (point(b) - point(a)) * (t - a[0]) / max(1e-9, b[0] - a[0])
                break
    return q[:3], q[3], q[4], q[5]


def path_position(prop: dict[str, Any], t: float):
    return path_transform(prop, t)[0]


__all__ = [
    "CADENCE_STEPS",
    "InterpMode",
    "QuatTrack",
    "ScalarTrack",
    "Vec3Track",
    "path_position",
    "path_transform",
    "quat_angle_rad",
    "quat_dot",
    "quat_normalize",
    "slerp",
    "step_quantize",
]
