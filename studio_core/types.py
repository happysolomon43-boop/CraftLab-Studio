"""Shared validation helpers, units, rational FPS, epistemic tags, asset revisions, and logging.

Layer-0 module: standard library only. Zero domain imports.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import logging
import math
import re
import sys
from enum import StrEnum
from fractions import Fraction
from typing import Any

from .io import SchemaError

_IDENT_RE = re.compile(r"[a-z][a-z0-9_]{0,63}\Z")
_SHA256_RE = re.compile(r"[0-9a-f]{64}\Z")
_FPS_STR_RE = re.compile(r"^\s*(\d+)(?:\s*/\s*(\d+))?\s*$")
_LOGGER = logging.getLogger("studio_core.types")


def need(cond: Any, msg: str, *, exc: type[Exception] = SchemaError) -> None:
    """Assert ``cond`` is truthy or raise ``exc(msg)``."""
    if not cond:
        raise exc(msg)


require = need


def ident(value: Any, label: str = "identifier") -> str:
    """Validate lowercase studio identifier matching ``[a-z][a-z0-9_]{0,63}``."""
    if not isinstance(value, str) or not _IDENT_RE.fullmatch(value):
        raise SchemaError(
            f"Use a lowercase identifier (letters, digits, underscores) for {label}: {value!r}"
        )
    return value


def nonempty_text(value: Any, label: str = "text", limit: int = 32768) -> str:
    """Validate non-empty bounded string."""
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise SchemaError(f"{label}: expected nonempty string (max {limit} chars)")
    return value


def text(value: Any, label: str = "text", limit: int = 4000) -> str:
    """Validate nonempty bounded text (migrated from director_engine.creative.contracts)."""
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise SchemaError(f"{label} must be nonempty bounded text")
    return value


def integer(value: Any, lo: int, hi: int, label: str = "integer") -> int:
    """Validate strict int (excluding bool) within inclusive bounds [lo, hi]."""
    if type(value) is not int or not (lo <= value <= hi):
        raise SchemaError(f"{label} outside integer range")
    return value


def number(value: Any, lo: float, hi: float, label: str = "number") -> int | float:
    """Validate finite int/float (excluding bool) within inclusive bounds [lo, hi]."""
    if type(value) not in (int, float) or not math.isfinite(value) or not (lo <= value <= hi):
        raise SchemaError(f"{label} outside numeric range")
    return value


def array(value: Any, limit: int = 512, label: str = "array") -> list[Any]:
    """Validate list with length <= limit."""
    if not isinstance(value, list) or len(value) > limit:
        raise SchemaError(f"{label} invalid or too long")
    return value


def token(value: Any) -> str:
    """Compute canonical SHA-256 hex digest over strict JSON serialization."""
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")
    ).hexdigest()


def clock_check(clock: Any) -> dict[str, Any]:
    """Validate contiguous 0-based half-open [start_frame, end_frame) frame clock."""
    fields(clock, ("fps", "total_frames", "segments"), label="clock")
    fps_val = parse_fps(clock["fps"])
    integer(clock["total_frames"], 1, math.ceil(fps_val.to_float() * 3600), "total frames")
    last = 0
    ids: set[Any] = set()
    for row in array(clock["segments"], 10000, "segments"):
        fields(row, ("shot_id", "start_frame", "end_frame"), label="segment")
        need(type(row["shot_id"]) in (str, int) and row["shot_id"] not in ids, "duplicate or invalid segment ID")
        ids.add(row["shot_id"])
        integer(row["start_frame"], 0, clock["total_frames"], "segment start")
        integer(row["end_frame"], 1, clock["total_frames"], "segment end")
        need(row["start_frame"] == last < row["end_frame"], "noncontiguous segment clock")
        last = row["end_frame"]
    need(last == clock["total_frames"], "incomplete clock")
    return clock


def finite(value: Any) -> bool:
    """Return True iff ``value`` is a finite int/float (excluding bool)."""
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def fields(
    obj: Any,
    required: tuple[str, ...] = (),
    optional: tuple[str, ...] = (),
    label: str = "object",
) -> dict[str, Any]:
    """Validate ``obj`` is a dict containing all ``required`` keys and no unknown keys."""
    if not isinstance(obj, dict):
        raise SchemaError(f"{label}: expected object")
    req_set = set(required)
    allowed = req_set | set(optional)
    keys = set(obj)
    missing = sorted(req_set - keys)
    unknown = sorted(keys - allowed)
    if missing or unknown:
        raise SchemaError(f"{label}: missing {missing}; unknown {unknown}")
    return obj


def vec(
    value: Any,
    dims: int,
    *,
    finite_only: bool = True,
    lo: float | None = None,
    hi: float | None = None,
    label: str = "vec",
) -> tuple[float, ...]:
    """Validate numeric sequence of length ``dims`` and return tuple of floats."""
    if not isinstance(value, (list, tuple)) or len(value) != dims:
        raise SchemaError(f"{label}: expected {dims}-element numeric sequence")
    out: list[float] = []
    for item in value:
        if isinstance(item, bool) or not isinstance(item, (int, float)):
            raise SchemaError(f"{label}: non-numeric element {item!r}")
        if finite_only and not math.isfinite(item):
            raise SchemaError(f"{label}: nonfinite element {item!r}")
        f = float(item)
        if lo is not None and f < lo:
            raise SchemaError(f"{label}: value {f} below minimum {lo}")
        if hi is not None and f > hi:
            raise SchemaError(f"{label}: value {f} above maximum {hi}")
        out.append(f)
    return tuple(out)


vector = vec


@dataclasses.dataclass(frozen=True)
class MetreBounds:
    """Axis-aligned 3D bounding box in canonical right-handed +Z-up metres."""

    min_xyz: tuple[float, float, float]
    max_xyz: tuple[float, float, float]
    units: str = "m"

    def __post_init__(self) -> None:
        if self.units != "m":
            raise SchemaError(f"MetreBounds requires units='m', got {self.units!r}")
        object.__setattr__(self, "min_xyz", vec(self.min_xyz, 3, label="min_xyz"))
        object.__setattr__(self, "max_xyz", vec(self.max_xyz, 3, label="max_xyz"))

    @property
    def size(self) -> tuple[float, float, float]:
        return (
            self.max_xyz[0] - self.min_xyz[0],
            self.max_xyz[1] - self.min_xyz[1],
            self.max_xyz[2] - self.min_xyz[2],
        )

    @property
    def center(self) -> tuple[float, float, float]:
        return (
            (self.min_xyz[0] + self.max_xyz[0]) * 0.5,
            (self.min_xyz[1] + self.max_xyz[1]) * 0.5,
            (self.min_xyz[2] + self.max_xyz[2]) * 0.5,
        )

    def is_valid(self) -> bool:
        return all(lo <= hi for lo, hi in zip(self.min_xyz, self.max_xyz))

    @classmethod
    def from_studs(
        cls,
        bounds: tuple[tuple[float, float, float], tuple[float, float, float]] | dict[str, Any],
        scale: float = 0.28,
    ) -> "MetreBounds":
        """Explicit adapter-only conversion from studs to metres."""
        if not finite(scale) or scale <= 0:
            raise SchemaError(f"Invalid studs-to-metres scale: {scale!r}")
        if isinstance(bounds, dict):
            lo = vec(bounds["min"], 3, label="stud_bounds.min")
            hi = vec(bounds["max"], 3, label="stud_bounds.max")
        else:
            lo = vec(bounds[0], 3, label="stud_bounds[0]")
            hi = vec(bounds[1], 3, label="stud_bounds[1]")
        return cls(
            min_xyz=(lo[0] * scale, lo[1] * scale, lo[2] * scale),
            max_xyz=(hi[0] * scale, hi[1] * scale, hi[2] * scale),
            units="m",
        )


@dataclasses.dataclass(frozen=True)
class RationalFPS:
    """Exact reduced rational frame rate (1 <= num/den <= 240)."""

    num: int
    den: int = 1

    def __post_init__(self) -> None:
        if isinstance(self.num, bool) or not isinstance(self.num, int):
            raise SchemaError(f"FPS numerator must be int, got {self.num!r}")
        if isinstance(self.den, bool) or not isinstance(self.den, int):
            raise SchemaError(f"FPS denominator must be int, got {self.den!r}")
        if self.den <= 0 or self.num <= 0:
            raise SchemaError(f"FPS must be strictly positive: {self.num}/{self.den}")
        g = math.gcd(self.num, self.den)
        rn, rd = self.num // g, self.den // g
        ratio = rn / rd
        if not (1.0 <= ratio <= 240.0):
            raise SchemaError(f"FPS out of supported range [1, 240]: {rn}/{rd}")
        object.__setattr__(self, "num", rn)
        object.__setattr__(self, "den", rd)

    def as_fraction(self) -> Fraction:
        return Fraction(self.num, self.den)

    def as_str(self) -> str:
        return f"{self.num}/{self.den}"

    def to_float(self) -> float:
        return self.num / self.den

    def __str__(self) -> str:
        return self.as_str()


def parse_fps(value: str | int | Fraction | RationalFPS) -> RationalFPS:
    """Parse rational frame rate from ``RationalFPS``, ``Fraction``, ``int``, or ``'num/den'`` string."""
    if isinstance(value, RationalFPS):
        return value
    if isinstance(value, Fraction):
        return RationalFPS(value.numerator, value.denominator)
    if isinstance(value, bool):
        raise SchemaError(f"Boolean is not a valid FPS: {value!r}")
    if isinstance(value, int):
        return RationalFPS(value, 1)
    if isinstance(value, str):
        m = _FPS_STR_RE.fullmatch(value)
        if not m:
            raise SchemaError(f"Invalid rational FPS string: {value!r}")
        num = int(m.group(1))
        den = int(m.group(2)) if m.group(2) is not None else 1
        return RationalFPS(num, den)
    raise SchemaError(f"Unsupported FPS type ({type(value).__name__}): {value!r}")


_RES_STR_RE = re.compile(r"^([0-9]{2,4})x([0-9]{2,4})\Z")

FORMAT_PROFILES: dict[str, dict[str, Any]] = {
    "16:9": {
        "presets": ("1280x720", "1920x1080", "3840x2160", "7680x4320"),
        "preview": "1280x720",
        "final": "1920x1080",
        "title_safe": 0.8,
        "action_safe": 0.9,
        "pixel_aspect": [1, 1],
    },
    "9:16": {
        "presets": ("720x1280", "1080x1920", "2160x3840"),
        "preview": "720x1280",
        "final": "1080x1920",
        "title_safe": 0.8,
        "action_safe": 0.9,
        "pixel_aspect": [1, 1],
    },
    "1:1": {
        "presets": ("1080x1080", "2048x2048"),
        "preview": "1080x1080",
        "final": "1080x1080",
        "title_safe": 0.8,
        "action_safe": 0.9,
        "pixel_aspect": [1, 1],
    },
    "4:5": {
        "presets": ("1080x1350",),
        "preview": "1080x1350",
        "final": "1080x1350",
        "title_safe": 0.8,
        "action_safe": 0.9,
        "pixel_aspect": [1, 1],
    },
    "2.39:1": {
        "presets": ("2048x858", "4096x1716"),
        "preview": "2048x858",
        "final": "4096x1716",
        "title_safe": 0.8,
        "action_safe": 0.9,
        "pixel_aspect": [1, 1],
    },
}


def aspect_label(width: int, height: int) -> str:
    """Return canonical aspect-ratio label for positive pixel dimensions."""
    if width <= 0 or height <= 0:
        raise SchemaError(f"Invalid dimensions for aspect ratio: {width}x{height}")
    if width * 9 == height * 16:
        return "16:9"
    if width * 16 == height * 9:
        return "9:16"
    if width == height:
        return "1:1"
    if width * 5 == height * 4:
        return "4:5"
    if abs((width / height) - 2.39) < 0.02:
        return "2.39:1"
    g = math.gcd(width, height)
    return f"{width // g}:{height // g}"


def parse_resolution(value: str) -> tuple[int, int]:
    """Parse even WIDTHxHEIGHT resolution supporting portrait/landscape up to 7680x4320."""
    if not isinstance(value, str):
        raise SchemaError(f"resolution must be WIDTHxHEIGHT string, got {value!r}")
    m = _RES_STR_RE.fullmatch(value.strip())
    if not m:
        raise SchemaError(f"resolution must be WIDTHxHEIGHT: {value!r}")
    w, h = int(m.group(1)), int(m.group(2))
    if w % 2 != 0 or h % 2 != 0:
        raise SchemaError(f"resolution dimensions must be even: {value!r}")
    if min(w, h) < 90 or max(w, h) < 160:
        raise SchemaError(f"resolution too small (min short side 90, long side 160): {value!r}")
    if max(w, h) > 7680 or min(w, h) > 4320:
        raise SchemaError(f"resolution exceeds 8K bounds (7680x4320): {value!r}")
    return w, h


def resolve_format_profile(
    spec: str | dict[str, Any] | None = None,
    *,
    quality: str = "final",
) -> dict[str, Any]:
    """Resolve named aspect profile, WIDTHxHEIGHT string, or format dict into canonical metadata."""
    if quality not in ("preview", "final", "proxy", "production_native"):
        raise SchemaError(f"Unsupported format quality: {quality!r}")
    tier_key = "preview" if quality in ("preview", "proxy") else "final"
    if spec is None:
        prof = FORMAT_PROFILES["16:9"]
        w, h = parse_resolution(prof[tier_key])
        return {
            "width": w,
            "height": h,
            "aspect": "16:9",
            "title_safe": prof["title_safe"],
            "action_safe": prof["action_safe"],
            "pixel_aspect": list(prof["pixel_aspect"]),
        }
    if isinstance(spec, str):
        key = spec.strip()
        if key in FORMAT_PROFILES:
            prof = FORMAT_PROFILES[key]
            w, h = parse_resolution(prof[tier_key])
            return {
                "width": w,
                "height": h,
                "aspect": key,
                "title_safe": prof["title_safe"],
                "action_safe": prof["action_safe"],
                "pixel_aspect": list(prof["pixel_aspect"]),
            }
        w, h = parse_resolution(key)
        return {
            "width": w,
            "height": h,
            "aspect": aspect_label(w, h),
            "title_safe": 0.8,
            "action_safe": 0.9,
            "pixel_aspect": [1, 1],
        }
    if isinstance(spec, dict):
        w = spec.get("width")
        h = spec.get("height")
        if isinstance(w, bool) or isinstance(h, bool) or not isinstance(w, int) or not isinstance(h, int):
            raise SchemaError(f"format dict requires integer width and height: {spec!r}")
        parse_resolution(f"{w}x{h}")
        aspect = str(spec.get("aspect") or aspect_label(w, h))
        title_safe = float(spec.get("title_safe", 0.8))
        action_safe = float(spec.get("action_safe", 0.9))
        pa = spec.get("pixel_aspect", [1, 1])
        if not isinstance(pa, (list, tuple)) or len(pa) != 2 or not all(finite(v) and v > 0 for v in pa):
            raise SchemaError(f"Invalid pixel_aspect: {pa!r}")
        if not (0.0 < title_safe <= 1.0 and 0.0 < action_safe <= 1.0):
            raise SchemaError("title_safe and action_safe must be in (0, 1]")
        return {
            "width": w,
            "height": h,
            "aspect": aspect,
            "title_safe": title_safe,
            "action_safe": action_safe,
            "pixel_aspect": [int(pa[0]) if float(pa[0]).is_integer() else float(pa[0]), int(pa[1]) if float(pa[1]).is_integer() else float(pa[1])],
        }
    raise SchemaError(f"Unsupported format profile spec: {spec!r}")


class EpistemicTag(StrEnum):
    """Canonical provenance tags on breakdown and asset claims."""

    OBSERVED = "observed"
    STATED = "stated"
    INFERRED = "inferred"
    AUTHORED = "authored"


def migrate_epistemic_tag(tag: str) -> EpistemicTag:
    """Normalize epistemic tag, migrating legacy ``'estimated'`` to ``INFERRED`` with warning."""
    if not isinstance(tag, str):
        raise SchemaError(f"Epistemic tag must be a string, got {type(tag).__name__}")
    norm = tag.strip().lower()
    if norm == "estimated":
        _LOGGER.warning("deprecated_epistemic_tag old=estimated new=inferred")
        return EpistemicTag.INFERRED
    try:
        return EpistemicTag(norm)
    except ValueError as exc:
        raise SchemaError(f"Unknown epistemic tag: {tag!r}") from exc


@dataclasses.dataclass(frozen=True)
class AssetRevision:
    """Canonical content-addressed blob descriptor (cas-blob/v1)."""

    sha256: str
    size_bytes: int
    media_type: str
    schema: str = "cas-blob/v1"
    producer_id: str = "studio@1.0.0"

    def __post_init__(self) -> None:
        if not isinstance(self.sha256, str) or not _SHA256_RE.fullmatch(self.sha256):
            raise SchemaError(f"Invalid CAS sha256 digest: {self.sha256!r}")
        if isinstance(self.size_bytes, bool) or not isinstance(self.size_bytes, int) or self.size_bytes < 0:
            raise SchemaError(f"Invalid CAS size_bytes: {self.size_bytes!r}")
        nonempty_text(self.media_type, "media_type", limit=256)
        nonempty_text(self.schema, "schema", limit=128)
        nonempty_text(self.producer_id, "producer_id", limit=256)

    def to_dict(self) -> dict[str, Any]:
        return {
            "sha256": self.sha256,
            "size_bytes": self.size_bytes,
            "media_type": self.media_type,
            "schema": self.schema,
            "producer_id": self.producer_id,
        }

    @classmethod
    def from_dict(cls, doc: dict[str, Any]) -> "AssetRevision":
        fields(doc, ("sha256", "size_bytes", "media_type", "schema", "producer_id"), label="AssetRevision")
        return cls(
            sha256=doc["sha256"],
            size_bytes=doc["size_bytes"],
            media_type=doc["media_type"],
            schema=doc["schema"],
            producer_id=doc["producer_id"],
        )


class _StructuredFormatter(logging.Formatter):
    def __init__(self, *, json_stream: bool) -> None:
        super().__init__()
        self._json_stream = json_stream

    def format(self, record: logging.LogRecord) -> str:
        msg = record.getMessage()
        if self._json_stream:
            return json.dumps(
                {"level": record.levelname, "logger": record.name, "message": msg},
                ensure_ascii=False,
                allow_nan=False,
            )
        return f"level={record.levelname} logger={record.name} msg={msg}"


def configure_logging(level: str = "INFO", *, json_stream: bool = False) -> logging.Logger:
    """Configure single-line structured logging on stderr so stdout stays JSON-clean."""
    logger = logging.getLogger("studio")
    logger.setLevel(getattr(logging, str(level).upper(), logging.INFO))
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(_StructuredFormatter(json_stream=json_stream))
    logger.handlers = [handler]
    logger.propagate = False
    return logger


# ---------------------------------------------------------------------------
# Rotation primitives (stdlib only; row-major 3x3 lists, quaternions [w, x, y, z])
# ---------------------------------------------------------------------------

_EULER_ORDERS = ("XYZ", "XZY")


def _unit3(v: Any, label: str) -> tuple[float, float, float]:
    x, y, z = (float(c) for c in v)
    n = math.sqrt(x * x + y * y + z * z)
    need(math.isfinite(n) and n > 1e-12, f"{label}: zero or nonfinite direction")
    return (x / n, y / n, z / n)


def rotation_between(a: Any, b: Any) -> list[list[float]]:
    """Smallest rotation matrix taking direction ``a`` onto direction ``b``.

    Anti-parallel inputs rotate half a turn about a stable axis perpendicular
    to ``a`` so the result never depends on floating-point noise.
    """
    a = _unit3(a, "rotation_between a")
    b = _unit3(b, "rotation_between b")
    c = max(-1.0, min(1.0, a[0] * b[0] + a[1] * b[1] + a[2] * b[2]))
    v = (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])
    s2 = v[0] * v[0] + v[1] * v[1] + v[2] * v[2]
    eye = [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]]
    if math.sqrt(s2) < 1e-10:
        if c > 0:
            return eye
        k = min(range(3), key=lambda i: abs(a[i]))
        e = [1.0 if i == k else 0.0 for i in range(3)]
        axis = _unit3(
            (a[1] * e[2] - a[2] * e[1], a[2] * e[0] - a[0] * e[2], a[0] * e[1] - a[1] * e[0]),
            "rotation_between axis",
        )
        return [[2 * axis[i] * axis[j] - eye[i][j] for j in range(3)] for i in range(3)]
    K = [[0.0, -v[2], v[1]], [v[2], 0.0, -v[0]], [-v[1], v[0], 0.0]]
    f = (1 - c) / s2
    K2 = [[sum(K[i][m] * K[m][j] for m in range(3)) for j in range(3)] for i in range(3)]
    return [[eye[i][j] + K[i][j] + K2[i][j] * f for j in range(3)] for i in range(3)]


def quaternion(M: Any) -> list[float]:
    """Unit quaternion ``[w, x, y, z]`` of a proper rotation matrix (Blender order).

    Shepperd's method: pivot on the largest diagonal term for stability.
    The sign is chosen so that ``w >= 0``.
    """
    m = [[float(M[i][j]) for j in range(3)] for i in range(3)]
    need(all(math.isfinite(x) for row in m for x in row), "quaternion: nonfinite matrix")
    t = m[0][0] + m[1][1] + m[2][2]
    choices = (t, m[0][0], m[1][1], m[2][2])
    k = max(range(4), key=lambda i: choices[i])
    if k == 0:
        s = math.sqrt(max(0.0, 1.0 + t)) * 2
        q = [s / 4, (m[2][1] - m[1][2]) / s, (m[0][2] - m[2][0]) / s, (m[1][0] - m[0][1]) / s]
    elif k == 1:
        s = math.sqrt(max(0.0, 1.0 + m[0][0] - m[1][1] - m[2][2])) * 2
        q = [(m[2][1] - m[1][2]) / s, s / 4, (m[0][1] + m[1][0]) / s, (m[0][2] + m[2][0]) / s]
    elif k == 2:
        s = math.sqrt(max(0.0, 1.0 + m[1][1] - m[0][0] - m[2][2])) * 2
        q = [(m[0][2] - m[2][0]) / s, (m[0][1] + m[1][0]) / s, s / 4, (m[1][2] + m[2][1]) / s]
    else:
        s = math.sqrt(max(0.0, 1.0 + m[2][2] - m[0][0] - m[1][1])) * 2
        q = [(m[1][0] - m[0][1]) / s, (m[0][2] + m[2][0]) / s, (m[1][2] + m[2][1]) / s, s / 4]
    n = math.sqrt(sum(x * x for x in q))
    need(n > 1e-12, "quaternion: degenerate rotation matrix")
    if q[0] < 0:
        n = -n
    return [x / n for x in q]


# Quaternions are [w, x, y, z] (Blender order) throughout the studio.
QUAT_IDENTITY = (1.0, 0.0, 0.0, 0.0)


def quat_normalize(q: Any) -> list[float]:
    w, x, y, z = (float(c) for c in q)
    n = math.sqrt(w * w + x * x + y * y + z * z)
    need(math.isfinite(n) and n > 1e-12, "quaternion: zero or nonfinite")
    return [w / n, x / n, y / n, z / n]


def quat_mul(a: Any, b: Any) -> list[float]:
    """Hamilton product: applying the result rotates by ``b`` first, then ``a``."""
    aw, ax, ay, az = a
    bw, bx, by, bz = b
    return [aw * bw - ax * bx - ay * by - az * bz,
            aw * bx + ax * bw + ay * bz - az * by,
            aw * by - ax * bz + ay * bw + az * bx,
            aw * bz + ax * by - ay * bx + az * bw]


def quat_conj(q: Any) -> list[float]:
    return [q[0], -q[1], -q[2], -q[3]]


def quat_dot(a: Any, b: Any) -> float:
    return sum(x * y for x, y in zip(a, b))


def quat_slerp(a: Any, b: Any, t: float) -> list[float]:
    """Shortest-arc interpolation; ``b`` is flipped into ``a``'s hemisphere first."""
    a, b = quat_normalize(a), quat_normalize(b)
    d = quat_dot(a, b)
    if d < 0:
        b, d = [-c for c in b], -d
    if d > 0.9995:
        return quat_normalize([x + (y - x) * t for x, y in zip(a, b)])
    theta = math.acos(min(1.0, d))
    s = math.sin(theta)
    u, v = math.sin((1 - t) * theta) / s, math.sin(t * theta) / s
    return quat_normalize([u * x + v * y for x, y in zip(a, b)])


def quat_matrix(q: Any) -> list[list[float]]:
    w, x, y, z = quat_normalize(q)
    return [[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
            [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
            [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]]


def quat_rotate(q: Any, v: Any) -> list[float]:
    M = quat_matrix(q)
    return [sum(M[i][j] * v[j] for j in range(3)) for i in range(3)]


def quat_axis_angle(axis: Any, angle: float) -> list[float]:
    """Rotation of ``angle`` radians about ``axis``."""
    x, y, z = _unit3(axis, "rotation axis")
    s = math.sin(angle / 2)
    return [math.cos(angle / 2), x * s, y * s, z * s]


def xzy(M: Any) -> list[float]:
    """XZY Euler angles in degrees, returned as ``[x, y, z]``."""
    z = math.asin(max(-1.0, min(1.0, float(M[1][0]))))
    if abs(math.cos(z)) < 1e-7:
        x = 0.0
        y = math.atan2(M[0][2], M[2][2])
    else:
        x = math.atan2(-M[1][2], M[1][1])
        y = math.atan2(-M[2][0], M[0][0])
    return [math.degrees(x), math.degrees(y), math.degrees(z)]


def continuous_euler(current: Any, previous: Any, order: str) -> list[float]:
    """Equivalent Euler branch (radians) closest to ``previous``; orientation is unchanged."""
    need(order in _EULER_ORDERS, f"continuous_euler: unsupported order {order!r}")
    x, y, z = current
    branches = [(x, y, z)]
    if order == "XYZ":
        branches.append((x + math.pi, math.pi - y, z + math.pi))
    else:
        branches.append((x + math.pi, y + math.pi, math.pi - z))

    def unwrap(p: tuple[float, float, float]) -> list[float]:
        return [a + (b - a + math.pi) % (2 * math.pi) - math.pi for a, b in zip(previous, p)]

    return min((unwrap(p) for p in branches), key=lambda p: sum((a - b) ** 2 for a, b in zip(p, previous)))
