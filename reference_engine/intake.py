"""Full-resolution video/still intake, VFR/PTS tables, EXIF-first crop matrices, and offline REA contract.

Consolidates legacy reference_engine/{analyze,inspect_frames}.py, production_engine/evidence.py
cut-candidate/metric helpers, and director_engine/brief.py:pair().
"""

from __future__ import annotations

from fractions import Fraction
import hashlib
import math
import os
from pathlib import Path
import shutil
import statistics
import subprocess
import sys
import tempfile
from typing import Any

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageOps

from studio_core.io import (
    ExternalAccessError,
    IntegrityError,
    SchemaError,
    ffprobe_json,
    read_json_strict,
    run_checked,
    sha256_file,
    studio_root,
    write_json_atomic,
)
from studio_core.types import EpistemicTag, RationalFPS, ident, parse_fps

ROOT = studio_root()
REA_DIR = ROOT / "vendor" / "rea-video"

# Subprocesses get only these variables. Everything else, secrets included, stays in the parent.
_ENV_ALLOWLIST = frozenset((
    "PATH", "PATHEXT", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "TEMP", "TMP", "TMPDIR",
    "LANG", "LC_ALL", "LC_CTYPE", "TZ", "LD_LIBRARY_PATH", "DYLD_LIBRARY_PATH", "NUMBER_OF_PROCESSORS",
))
_VLM_ENV = ("STUDIO_ALLOW_EGRESS", "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "SSL_CERT_FILE")

# Refuses network connections inside the REA Python process when running offline.
_OFFLINE_BOOTSTRAP = """
import runpy, socket, sys
def _blocked(*a, **k):
    raise OSError('network access is blocked for offline intake')
socket.socket.connect = socket.socket.connect_ex = socket.socket.sendto = _blocked
socket.create_connection = socket.getaddrinfo = _blocked
sys.argv = ['rea_video'] + sys.argv[1:]
runpy.run_module('rea_video', run_name='__main__', alter_sys=True)
"""

_STANDARD_RATIONAL_FPS: tuple[RationalFPS, ...] = (
    RationalFPS(24000, 1001),
    RationalFPS(24, 1),
    RationalFPS(25, 1),
    RationalFPS(30000, 1001),
    RationalFPS(30, 1),
    RationalFPS(48, 1),
    RationalFPS(50, 1),
    RationalFPS(60000, 1001),
    RationalFPS(60, 1),
    RationalFPS(120, 1),
)


def _add_rea() -> None:
    if str(REA_DIR) not in sys.path:
        sys.path.insert(0, str(REA_DIR))


def _sanitized_env(*, extra: dict[str, str] | None = None, allow: tuple[str, ...] = ()) -> dict[str, str]:
    """Build a subprocess environment from an explicit allowlist. ``allow`` adds named variables."""
    wanted = _ENV_ALLOWLIST | {name.upper() for name in allow}
    env = {k: v for k, v in os.environ.items() if k.upper() in wanted}
    env["PYTHONNOUSERSITE"] = "1"
    if extra:
        env.update(extra)
    return env


def _network_isolation_prefix() -> list[str]:
    """OS-level network namespace for offline runs, where the system permits one (Linux)."""
    tool = shutil.which("unshare")
    if tool and subprocess.run([tool, "-rn", "true"], capture_output=True).returncode == 0:
        return [tool, "-rn"]
    return []


def _parse_fraction(raw: str | None) -> Fraction | None:
    if not raw or raw in ("0/0", "N/A", ""):
        return None
    s = str(raw).strip()
    try:
        if "/" in s:
            num_s, den_s = s.split("/", 1)
            den = int(den_s)
            if den <= 0:
                return None
            return Fraction(int(num_s), den)
        return Fraction(s)
    except (ValueError, ZeroDivisionError):
        return None


def _rational_fps_from_duration(median_dur: Fraction) -> RationalFPS:
    if median_dur <= 0:
        return RationalFPS(24, 1)
    inv = Fraction(1, 1) / median_dur
    inv_f = float(inv)
    if inv_f < 1.0:
        return RationalFPS(1, 1)
    if inv_f > 240.0:
        return RationalFPS(240, 1)
    for std in _STANDARD_RATIONAL_FPS:
        sf = std.to_float()
        if abs(inv_f - sf) / sf <= 1e-4:
            return std
    limited = inv.limit_denominator(1001)
    return RationalFPS(limited.numerator, limited.denominator)


def extract_vfr_pts(source: Path | str) -> dict[str, Any]:
    """Extract exact rational per-frame VFR/PTS timing via ffprobe -show_frames.

    Returns dict with:
      - ``vfr_pts``: ``[[frame_idx, pts_num, pts_den, duration_num, duration_den], ...]``
      - ``is_vfr``: bool (True if duration spread > 1e-6 s)
      - ``duration_spread_s``: float
      - ``nominal_fps``: ``RationalFPS`` string (e.g. ``"24000/1001"`` or ``"30/1"``)
      - ``time_base``: str
      - ``epistemic_tag``: ``"observed"``
    """
    src = Path(source).resolve(strict=True)
    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-select_streams",
        "v:0",
        "-show_entries",
        "stream=time_base,r_frame_rate,avg_frame_rate,duration",
        "-show_entries",
        "frame=pts,pts_time,duration,duration_time,best_effort_timestamp,best_effort_timestamp_time",
        "-of",
        "json",
        str(src),
    ]
    res = run_checked(cmd, capture_output=True, text=True)
    import json

    data = json.loads(res.stdout or "{}")
    streams = data.get("streams") or []
    if not streams:
        raise SchemaError(f"No video stream found in {src}")
    vstream = streams[0]
    tb = _parse_fraction(vstream.get("time_base")) or Fraction(1, 1000)
    frames = data.get("frames") or []
    if not frames:
        raise SchemaError(f"No video frames decoded by ffprobe from {src}")

    raw_pts: list[Fraction] = []
    raw_durs: list[Fraction | None] = []
    for f in frames:
        pts_int = f.get("pts")
        if pts_int is None:
            pts_int = f.get("best_effort_timestamp")
        if pts_int is not None:
            pts_frac = Fraction(int(pts_int), 1) * tb
        else:
            pts_time = _parse_fraction(f.get("pts_time") or f.get("best_effort_timestamp_time"))
            if pts_time is None:
                raise SchemaError("Video frame missing PTS metadata")
            pts_frac = pts_time
        dur_int = f.get("duration")
        if dur_int is not None and int(dur_int) > 0:
            dur_frac: Fraction | None = Fraction(int(dur_int), 1) * tb
        else:
            dur_time = _parse_fraction(f.get("duration_time"))
            dur_frac = dur_time if (dur_time is not None and dur_time > 0) else None
        raw_pts.append(pts_frac)
        raw_durs.append(dur_frac)

    # Shift origin to 0 if stream starts at a non-zero offset while preserving relative monotonicity.
    origin = raw_pts[0]
    shifted_pts = [p - origin for p in raw_pts]
    for i in range(1, len(shifted_pts)):
        if shifted_pts[i] <= shifted_pts[i - 1]:
            raise IntegrityError(
                f"Non-monotonic PTS at frame {i}: {shifted_pts[i]} <= {shifted_pts[i - 1]}"
            )

    # Fill missing frame durations strictly from adjacent PTS deltas or median.
    computed_durs: list[Fraction] = []
    for i in range(len(shifted_pts)):
        d = raw_durs[i]
        if d is None or d <= 0:
            if i + 1 < len(shifted_pts):
                d = shifted_pts[i + 1] - shifted_pts[i]
            elif computed_durs:
                d = computed_durs[-1]
            else:
                rfps = _parse_fraction(vstream.get("avg_frame_rate")) or _parse_fraction(
                    vstream.get("r_frame_rate")
                )
                d = (Fraction(1, 1) / rfps) if (rfps and rfps > 0) else Fraction(1, 24)
        computed_durs.append(d)

    # Exact integer rational tuple rows: [frame_idx, pts_num, pts_den, duration_num, duration_den]
    vfr_pts: list[list[int]] = []
    for idx, (p, d) in enumerate(zip(shifted_pts, computed_durs)):
        vfr_pts.append([idx, int(p.numerator), int(p.denominator), int(d.numerator), int(d.denominator)])

    # Check duration spread strictly in seconds.
    dur_floats = [float(d) for d in computed_durs]
    if len(dur_floats) >= 2:
        spread_s = max(dur_floats) - min(dur_floats)
    else:
        spread_s = 0.0
    is_vfr = spread_s > 1e-6

    median_dur_f = statistics.median(dur_floats)
    # Use the closest actual exact Fraction duration to the median for exact ratio.
    median_dur = min(computed_durs, key=lambda d: abs(float(d) - median_dur_f))
    nominal = _rational_fps_from_duration(median_dur)

    return {
        "vfr_pts": vfr_pts,
        "frame_count": len(vfr_pts),
        "is_vfr": bool(is_vfr),
        "duration_spread_s": round(spread_s, 9),
        "nominal_fps": nominal.as_str(),
        "time_base": f"{tb.numerator}/{tb.denominator}",
        "epistemic_tag": EpistemicTag.OBSERVED.value,
    }


def apply_exif_orientation(image: Image.Image) -> tuple[Image.Image, int]:
    """Apply EXIF orientation tag (1..8) first to establish canonical coordinates."""
    exif = image.getexif()
    orientation = int(exif.get(274, 1) or 1)
    if orientation not in range(1, 9):
        orientation = 1
    if orientation == 1:
        return image, 1
    transposed = ImageOps.exif_transpose(image)
    return transposed, orientation


def build_crop_transform(
    src_size: tuple[int, int] | list[int],
    dst_size: tuple[int, int] | list[int],
    *,
    crop_box: tuple[float, float, float, float] | list[float] | None = None,
    exif_applied: int = 1,
) -> dict[str, Any]:
    """Construct an invertible 3x3 crop/scale transform using pixel-center coordinates.

    ``crop_box`` is ``(x0, y0, x1, y1)`` in canonical EXIF-applied source pixels
    (where integer pixel ``i`` spans ``[i - 0.5, i + 0.5]`` around center ``i``).
    When ``crop_box`` is None, covers the full source frame ``(-0.5, -0.5, w - 0.5, h - 0.5)``.
    """
    sw, sh = int(src_size[0]), int(src_size[1])
    dw, dh = int(dst_size[0]), int(dst_size[1])
    if sw <= 0 or sh <= 0 or dw <= 0 or dh <= 0:
        raise SchemaError(f"Invalid transform dimensions src={src_size} dst={dst_size}")
    if exif_applied not in range(1, 9):
        raise SchemaError(f"Invalid EXIF orientation tag: {exif_applied}")

    if crop_box is None:
        x0, y0, x1, y1 = -0.5, -0.5, sw - 0.5, sh - 0.5
    else:
        x0, y0, x1, y1 = (float(v) for v in crop_box)
    cw = x1 - x0
    ch = y1 - y0
    if cw <= 0 or ch <= 0:
        raise SchemaError(f"Invalid crop_box (non-positive span): {crop_box}")

    s_x = dw / cw
    s_y = dh / ch
    t_x = -0.5 - s_x * x0
    t_y = -0.5 - s_y * y0

    m = [
        [float(s_x), 0.0, float(t_x)],
        [0.0, float(s_y), float(t_y)],
        [0.0, 0.0, 1.0],
    ]
    m_inv = [
        [float(1.0 / s_x), 0.0, float(-t_x / s_x)],
        [0.0, float(1.0 / s_y), float(-t_y / s_y)],
        [0.0, 0.0, 1.0],
    ]
    doc = {
        "pixel_origin": "center",
        "exif_applied": int(exif_applied),
        "src_size": [sw, sh],
        "dst_size": [dw, dh],
        "src_to_dst": m,
        "dst_to_src": m_inv,
    }
    validate_crop_transform(doc)
    return doc


def validate_crop_transform(doc: dict[str, Any], *, tol: float = 1e-6) -> dict[str, Any]:
    """Validate crop_transform schema and assert ||M @ M_inv - I||_F < 1e-6."""
    if not isinstance(doc, dict):
        raise SchemaError("crop_transform must be a dict")
    if doc.get("pixel_origin") != "center":
        raise SchemaError(f"crop_transform.pixel_origin must be 'center', got {doc.get('pixel_origin')!r}")
    exif_val = doc.get("exif_applied", 1)
    if type(exif_val) is not int or exif_val not in range(1, 9):
        raise SchemaError(f"crop_transform.exif_applied must be int in 1..8, got {exif_val!r}")
    for dim_key in ("src_size", "dst_size"):
        if dim_key in doc:
            dims = doc[dim_key]
            if (
                not isinstance(dims, (list, tuple))
                or len(dims) != 2
                or any(type(v) is not int or v <= 0 for v in dims)
            ):
                raise SchemaError(f"crop_transform.{dim_key} must be [int>0, int>0], got {dims!r}")
    try:
        m = np.asarray(doc["src_to_dst"], dtype=np.float64)
        m_inv = np.asarray(doc["dst_to_src"], dtype=np.float64)
    except (KeyError, TypeError, ValueError) as exc:
        raise SchemaError(f"Invalid crop_transform matrices: {exc}") from exc
    if m.shape != (3, 3) or m_inv.shape != (3, 3):
        raise SchemaError("crop_transform matrices must be 3x3")
    if not (np.isfinite(m).all() and np.isfinite(m_inv).all()):
        raise IntegrityError("crop_transform matrices contain non-finite values")
    err_fwd = float(np.linalg.norm(m @ m_inv - np.eye(3), ord="fro"))
    err_rev = float(np.linalg.norm(m_inv @ m - np.eye(3), ord="fro"))
    if max(err_fwd, err_rev) >= tol:
        raise IntegrityError(
            f"crop_transform invertibility failed: ||M@M_inv - I||_F={err_fwd:.3e}, "
            f"||M_inv@M - I||_F={err_rev:.3e} (limit {tol:.1e})"
        )
    return doc


def map_points(matrix: list[list[float]] | np.ndarray, pts: Any) -> np.ndarray:
    """Apply a 3x3 homogeneous matrix to (N, 2) or (2,) pixel coordinates."""
    m = np.asarray(matrix, dtype=np.float64)
    if m.shape != (3, 3) or not np.isfinite(m).all():
        raise SchemaError("map_points requires a finite 3x3 matrix")
    arr = np.asarray(pts, dtype=np.float64)
    single = arr.ndim == 1
    if single:
        if arr.shape != (2,):
            raise SchemaError(f"Expected (2,) or (N,2) points, got {arr.shape}")
        arr = arr.reshape(1, 2)
    elif arr.ndim != 2 or arr.shape[1] != 2:
        raise SchemaError(f"Expected (2,) or (N,2) points, got {arr.shape}")
    hom = np.concatenate([arr, np.ones((len(arr), 1), dtype=np.float64)], axis=1)
    out = hom @ m.T
    w = out[:, 2:3]
    if np.any(np.abs(w) < 1e-12):
        raise IntegrityError("Homogeneous projection denominator near zero")
    xy = out[:, :2] / w
    return xy[0] if single else xy


def _balanced_select_expr(frames: list[int]) -> str:
    if len(frames) == 1:
        return f"eq(n\\,{frames[0]})"
    mid = len(frames) // 2
    return f"({_balanced_select_expr(frames[:mid])}+{_balanced_select_expr(frames[mid:])})"


def _passthrough_args() -> list[str]:
    _add_rea()
    from rea_video.media import passthrough_args

    return passthrough_args()


def extract_frames_lossless(
    source: Path | str,
    picks: list[tuple[int, Path | str]],
    *,
    preserve_full_res: bool = True,
) -> list[Path]:
    """Decode requested frame indices (decode order) to lossless PNGs at native resolution.

    Zero downscaling is performed when ``preserve_full_res=True``.
    """
    if not picks:
        return []
    if not preserve_full_res:
        raise SchemaError("Geometry/evidence extraction forbids downscaling (preserve_full_res must be True)")
    src = Path(source).resolve(strict=True)
    by_frame: dict[int, list[Path]] = {}
    for idx, out in picks:
        by_frame.setdefault(max(0, int(idx)), []).append(Path(out))
    order = sorted(by_frame)
    tmp = Path(tempfile.mkdtemp(prefix="intake_png_"))
    try:
        sel = _balanced_select_expr(order)
        cmd = [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-i",
            str(src),
            "-vf",
            f"select='{sel}'",
            *_passthrough_args(),
            "-compression_level",
            "3",
            str(tmp / "f_%06d.png"),
        ]
        run_checked(cmd, capture_output=True)
        got = sorted(tmp.glob("f_*.png"))
        if len(got) != len(order):
            raise RuntimeError(
                f"ffmpeg extracted {len(got)} lossless PNG frames, expected {len(order)} from {src}"
            )
        written: list[Path] = []
        for k, n in enumerate(order):
            src_png = got[k]
            for dest in by_frame[n]:
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(src_png, dest)
                written.append(dest)
        return written
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def verify_no_downscaled_geometry_frames(
    frames_dir: Path | str,
    expected_size: tuple[int, int] | list[int],
) -> dict[str, Any]:
    """Assert every geometry frame image in ``frames_dir`` matches native canonical (W, H)."""
    fdir = Path(frames_dir)
    ew, eh = int(expected_size[0]), int(expected_size[1])
    checked = 0
    for p in sorted(fdir.iterdir()):
        if not p.is_file() or p.suffix.lower() not in (".png", ".tif", ".tiff"):
            continue
        with Image.open(p) as im:
            w, h = im.size
        if (w, h) != (ew, eh):
            raise IntegrityError(
                f"Geometry frame {p.name} downscaled/mismatched: got {w}x{h}, expected {ew}x{eh}"
            )
        checked += 1
    return {"checked": checked, "expected_size": [ew, eh], "ok": True}


def pair(a: np.ndarray, b: np.ndarray) -> dict[str, Any]:
    """Robust image-plane ORB similarity transform; not a recovered 3D camera."""
    if a.shape != b.shape or a.ndim != 2:
        raise ValueError("Reference evidence images must share grayscale dimensions")
    if np.array_equal(a, b):
        return {
            "status": "identical",
            "inliers": 0,
            "matches": 0,
            "translation_fraction": [0.0, 0.0],
            "scale": 1.0,
            "rotation_deg": 0.0,
        }
    orb = cv2.ORB_create(nfeatures=900)
    ka, da = orb.detectAndCompute(a, None)
    kb, db = orb.detectAndCompute(b, None)
    if da is None or db is None or len(da) < 2 or len(db) < 2:
        return {"status": "insufficient_features", "inliers": 0, "matches": 0}
    matches = cv2.BFMatcher(cv2.NORM_HAMMING, crossCheck=True).match(da, db)
    matches = sorted(matches, key=lambda m: m.distance)[:400]
    matches = [m for m in matches if m.distance <= 55]
    n = len(matches)
    if n < 8:
        return {"status": "insufficient_matches", "inliers": 0, "matches": n}
    p = np.array([ka[m.queryIdx].pt for m in matches])
    q = np.array([kb[m.trainIdx].pt for m in matches])
    cv2.setRNGSeed(0)
    matrix, mask = cv2.estimateAffinePartial2D(
        p, q, method=cv2.RANSAC, ransacReprojThreshold=2.5, maxIters=1000, confidence=0.99, refineIters=10
    )
    if matrix is None or mask is None:
        return {"status": "unresolved", "inliers": 0, "matches": n}
    good = mask.ravel().astype(bool)
    count = int(good.sum())
    h, w = a.shape
    coverage = float(np.prod(np.ptp(p[good], axis=0)) / (w * h)) if count else 0.0
    if count < 8 or count / n < 0.5 or coverage < 0.06:
        return {"status": "weak_spatial_support", "inliers": count, "matches": n, "coverage": coverage}
    scale = math.hypot(matrix[0, 0], matrix[1, 0])
    rot = math.degrees(math.atan2(matrix[1, 0], matrix[0, 0]))
    center = np.array([w / 2, h / 2])
    shift = matrix[:, :2] @ center + matrix[:, 2] - center
    residual = np.linalg.norm((p[good] @ matrix[:, :2].T + matrix[:, 2]) - q[good], axis=1)
    return {
        "status": "apparent_similarity",
        "inliers": count,
        "matches": n,
        "coverage": coverage,
        "translation_fraction": [float(shift[0] / w), float(shift[1] / h)],
        "scale": scale,
        "rotation_deg": rot,
        "median_residual_px": float(np.median(residual)),
    }


def detect_evidence_frames(source: Path | str, shots: list[Any], *, width: int = 320) -> dict[str, Any]:
    """Heuristic motion evidence from optical flow on small analysis copies (never used as geometry).

    Action boundaries: where median flow starts or stops. Occlusion transitions: where the share
    of tracked corners that fail a forward-backward check jumps. Motion: median flow per frame.
    """
    cap = cv2.VideoCapture(str(source))
    motion, lost, prev = [], [], None
    while True:
        ok, bgr = cap.read()
        if not ok:
            break
        gray = cv2.cvtColor(cv2.resize(bgr, (width, max(2, round(bgr.shape[0] * width / bgr.shape[1])))),
                            cv2.COLOR_BGR2GRAY)
        flow_px, lost_share = 0.0, 0.0
        if prev is not None:
            pts = cv2.goodFeaturesToTrack(prev, maxCorners=200, qualityLevel=0.01, minDistance=5)
            if pts is not None:
                nxt, st, _ = cv2.calcOpticalFlowPyrLK(prev, gray, pts, None)
                back, st2, _ = cv2.calcOpticalFlowPyrLK(gray, prev, nxt, None)
                good = (st.ravel() == 1) & (st2.ravel() == 1) & (np.linalg.norm(pts - back, axis=2).ravel() < 1.0)
                lost_share = 1.0 - float(good.mean())
                if good.any():
                    flow_px = float(np.median(np.linalg.norm(nxt - pts, axis=2).ravel()[good]))
        motion.append(flow_px)
        lost.append(lost_share)
        prev = gray
    cap.release()
    motion_a, lost_a = np.asarray(motion), np.asarray(lost)
    cut = np.zeros(len(motion_a), bool)
    starts = np.array([int(s.start_frame) for s in shots], int)
    cut[starts[starts < len(cut)]] = True
    motion_a[cut], lost_a[cut] = 0.0, 0.0      # flow across a cut is meaningless
    moving = motion_a > 0.5
    action = np.flatnonzero((np.diff(moving.astype(int), prepend=moving[:1].astype(int)) != 0) & ~cut)
    occlusion = np.flatnonzero((np.diff(lost_a, prepend=lost_a[:1]) > 0.2) & ~cut)
    return {"action_frames": action.tolist(), "occlusion_frames": occlusion.tolist(), "motion": motion_a}


def select_keyframes(
    shots: list[Any],
    track: Any | None = None,
    *,
    action_frames: list[int] | None = None,
    occlusion_frames: list[int] | None = None,
    max_keyframes: int = 64,
    motion: Any | None = None,
) -> list[tuple[int, str]]:
    """Select deduplicated keyframes: cut ±1, action boundaries, motion peaks, occlusion transitions."""
    if max_keyframes < 1:
        raise SchemaError("max_keyframes must be >= 1")
    total_n = int(track.n) if track is not None else max((int(s.end_frame) for s in shots), default=1)
    max_idx = max(0, total_n - 1)
    picked: dict[int, str] = {}

    def _add(idx: int, reason: str) -> None:
        if 0 <= idx <= max_idx and idx not in picked:
            picked[idx] = reason

    # 1. Shot cut ±1 frames (highest priority).
    for i, s in enumerate(shots):
        a = int(s.start_frame)
        z = int(s.end_frame) - 1
        _add(a, "cut_start" if i == 0 else "cut_in")
        if i > 0:
            _add(max(0, a - 1), "cut_prev")
        if i < len(shots) - 1:
            _add(min(max_idx, z + 1), "cut_next")
        _add(z, "cut_end")

    # 2. Action boundary frames.
    for idx in action_frames or ():
        _add(int(idx), "action_boundary")

    # 3. Occlusion transitions.
    for idx in occlusion_frames or ():
        _add(int(idx), "occlusion_transition")

    # 4. Optical-flow / frame-difference motion peaks per shot.
    signal = motion if motion is not None and len(motion) == total_n else getattr(track, "pix_diff", None)
    if signal is not None and len(signal) == total_n:
        diff = np.asarray(signal, dtype=float)
        peaks: list[tuple[float, int]] = []
        for s in shots:
            a, z = int(s.start_frame), int(s.end_frame)
            if z - a < 3:
                continue
            seg = diff[a + 1 : z]
            if seg.size == 0:
                continue
            local_i = int(np.argmax(seg)) + a + 1
            if float(diff[local_i]) > 0.01:
                peaks.append((float(diff[local_i]), local_i))
        for _, idx in sorted(peaks, reverse=True):
            _add(idx, "motion_peak")

    # 5. Midpoints for remaining budget so long shots always have interior coverage.
    for s in shots:
        mid = (int(s.start_frame) + int(s.end_frame) - 1) // 2
        _add(mid, "shot_mid")

    items = list(picked.items())[:max_keyframes]
    return sorted(items, key=lambda kv: kv[0])


def _align_words(wav: Path, transcript: str | None, model_dir: Path | str | None,
                 speech_energy: bool, requested: bool) -> dict[str, Any]:
    """Run real word alignment on a mono 48 kHz copy of the extracted PCM (same sample clock)."""
    model_dir = model_dir or os.environ.get("STUDIO_WHISPER_MODEL_DIR")
    reason = None
    if not (requested or speech_energy):
        reason = "no_speech_energy"
    elif not transcript:
        reason = "transcript_not_supplied"
    elif not model_dir:
        reason = "model_dir_not_supplied"
    if reason:
        if requested:
            raise SchemaError(f"Word alignment was requested but cannot run: {reason}")
        return {"status": "skipped", "reason": reason}
    mono = wav.with_name(wav.stem + "_mono.wav")
    run_checked(["ffmpeg", "-v", "error", "-y", "-i", str(wav), "-ac", "1", "-ar", "48000",
                 "-c:a", "pcm_s16le", str(mono)], capture_output=True)
    try:
        from audio_tools import word_alignment

        report = word_alignment.align(mono, transcript, model_dir)
    except Exception as exc:
        if requested:
            raise
        return {"status": "error", "reason": f"{type(exc).__name__}: {exc}"}
    path = wav.with_name("word_alignment.json")
    write_json_atomic(path, report)
    return {"status": "aligned" if report["ready"] else "needs_review", "report": path.name,
            "report_sha256": sha256_file(path), "audio": mono.name, "matched_words": report["matched_words"]}


def extract_audio_pcm(
    source: Path | str,
    out_wav: Path | str,
    *,
    sr: int = 48000,
    transcribe: bool = False,
    transcript: str | None = None,
    model_dir: Path | str | None = None,
) -> dict[str, Any]:
    """Extract 48 kHz mono/stereo PCM WAV, hash samples, and optionally trigger word alignment."""
    src = Path(source).resolve(strict=True)
    out = Path(out_wav)
    out.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "ffmpeg",
        "-v",
        "error",
        "-y",
        "-i",
        str(src),
        "-map",
        "0:a:0",
        "-vn",
        "-ar",
        str(int(sr)),
        "-c:a",
        "pcm_s16le",
        str(out),
    ]
    run_checked(cmd, capture_output=True)
    pcm_sha = sha256_file(out)

    # Measure RMS energy to avoid unnecessary speech alignment on silent/quiet tracks.
    raw_cmd = [
        "ffmpeg",
        "-v",
        "error",
        "-i",
        str(out),
        "-ac",
        "1",
        "-ar",
        "16000",
        "-f",
        "f32le",
        "-",
    ]
    pcm_bytes = run_checked(raw_cmd, capture_output=True).stdout
    samples = np.frombuffer(pcm_bytes, dtype="<f4") if pcm_bytes else np.zeros(0, dtype=np.float32)
    rms = float(np.sqrt(np.mean(samples**2))) if samples.size else 0.0
    rms_dbfs = round(20.0 * math.log10(max(1e-8, rms)), 2)
    speech_energy = rms_dbfs > -42.0

    alignment = _align_words(out, transcript, model_dir, speech_energy, transcribe)

    import wave

    with wave.open(str(out), "rb") as wf:
        wav_channels = int(wf.getnchannels())
        wav_frames = int(wf.getnframes())
        wav_rate = int(wf.getframerate())
        wav_raw = wf.readframes(wav_frames)
    sample_sha = hashlib.sha256(wav_raw).hexdigest()
    duration_s = round(wav_frames / float(max(1, wav_rate)), 6)

    return {
        "path": str(out),
        "sample_rate": wav_rate,
        "channels": wav_channels,
        "sample_count": wav_frames,
        "duration_s": duration_s,
        "pcm_sha256": pcm_sha,
        "pcm_sample_sha256": sample_sha,
        "rms_dbfs": rms_dbfs,
        "speech_energy_detected": speech_energy,
        "word_alignment": alignment,
        "epistemic_tag": EpistemicTag.OBSERVED.value,
    }


def run_rea_decompose(
    source: Path | str,
    out_dir: Path | str,
    memory_dir: Path | str,
    *,
    vlm: bool = False,
    timeout_s: float = 300.0,
    vlm_env: tuple[str, ...] = (),
) -> dict[str, Any]:
    """Run upstream rea_video decompose strictly offline (--full) or egress-gated (--vlm)."""
    if vlm and os.environ.get("STUDIO_ALLOW_EGRESS") != "1":
        raise ExternalAccessError(
            "REA --vlm analysis requires explicit STUDIO_ALLOW_EGRESS=1",
            details={"flag": "--vlm"},
        )
    src = Path(source).resolve(strict=True)
    out = Path(out_dir)
    mem = Path(memory_dir)
    mem.mkdir(parents=True, exist_ok=True)
    out.mkdir(parents=True, exist_ok=True)
    models_dir = mem / "models"
    models_dir.mkdir(parents=True, exist_ok=True)
    env = _sanitized_env(
        extra={
            "PYTHONPATH": str(REA_DIR),
            "REA_VIDEO_HOME": str(mem),
            "REA_VIDEO_MODELS": str(models_dir),
            "XDG_CACHE_HOME": str(mem / "cache"),
            "HOME": str(mem),
        },
        # VLM mode passes only the credential variables the caller names (STUDIO_VLM_ENV).
        allow=(*_VLM_ENV, *vlm_env, *os.environ.get("STUDIO_VLM_ENV", "").split(",")) if vlm else (),
    )
    cmd = [
        sys.executable,
        *(["-m", "rea_video"] if vlm else ["-c", _OFFLINE_BOOTSTRAP]),
        "decompose",
        str(src),
        "-o",
        str(out),
        "--lang",
        "en",
        "--no-stems",
        "--no-ocr",
        "--no-asr",
        "--no-speakers",
        "--no-packaging",
        "--no-moments",
        "--vlm" if vlm else "--no-vlm",
    ]
    isolation = [] if vlm else _network_isolation_prefix()
    require_os_iso = os.environ.get("STUDIO_REQUIRE_OS_ISOLATION", "1") != "0"
    if not vlm and not isolation and require_os_iso:
        raise ExternalAccessError(
            "OS network isolation is required for offline REA execution but unavailable on this system; "
            "set STUDIO_REQUIRE_OS_ISOLATION=0 only for explicit socket-guard fallback"
        )
    run_checked(isolation + cmd, cwd=ROOT, env=env, capture_output=True, timeout=float(timeout_s))
    return {
        "status": "ok",
        "mode": "vlm" if vlm else "offline_full",
        "network_isolation": "none" if vlm else ("os_namespace" if isolation else "python_socket_guard"),
        "out_dir": str(out),
        "rea_video_home": str(mem),
        "epistemic_tag": EpistemicTag.INFERRED.value,
    }


def _write_contact_sheet_manifest(cs_dir: Path, sheets: list[str]) -> Path:
    manifest = {
        "schema": "contact-sheets/v1",
        "purpose": "visual_preview_only",
        "geometry_safe": False,
        "sheets": sheets,
    }
    path = cs_dir / "manifest.json"
    write_json_atomic(path, manifest)
    return path


def analyze_still(
    source: Path | str,
    out_dir: Path | str,
    *,
    crop_box: tuple[float, float, float, float] | None = None,
    dst_size: tuple[int, int] | None = None,
) -> dict[str, Any]:
    """Full-resolution still-image intake with EXIF orientation applied first."""
    src = Path(source).resolve(strict=True)
    out = Path(out_dir)
    frames_dir = out / "frames"
    frames_dir.mkdir(parents=True, exist_ok=True)
    with Image.open(src) as raw_im:
        im, exif_tag = apply_exif_orientation(raw_im)
        rgb = im.convert("RGBA" if "A" in im.getbands() else "RGB")
        w, h = rgb.size
        dest_png = frames_dir / "frame_000000.png"
        rgb.save(dest_png, format="PNG")
    target_size = (int(dst_size[0]), int(dst_size[1])) if dst_size is not None else (w, h)
    ct = build_crop_transform((w, h), target_size, crop_box=crop_box, exif_applied=exif_tag)
    manifest = {
        "schema": "intake-manifest/v1",
        "kind": "still",
        "source": str(src.name),
        "source_sha256": sha256_file(src),
        "exif_applied": exif_tag,
        "source_size": [w, h],
        "crop_transform": ct,
        "frames": [
            {
                "frame_idx": 0,
                "path": "frames/frame_000000.png",
                "sha256": sha256_file(dest_png),
                "size": [w, h],
                "reason": "still_source",
            }
        ],
        "contact_sheets_purpose": "visual_preview_only",
        "epistemic_tag": EpistemicTag.OBSERVED.value,
    }
    write_json_atomic(out / "intake_manifest.json", manifest)
    return manifest


def analyze(
    source: Path | str,
    name: str,
    full: bool = False,
    vlm: bool = False,
    cuts: Path | str | None = None,
    *,
    fps: str | int | RationalFPS | None = None,
    project_root: Path | str | None = None,
    transcribe: bool = False,
    max_keyframes: int = 64,
    transcript: str | None = None,
    model_dir: Path | str | None = None,
) -> Path:
    """Full-resolution video intake: lossless PNG keyframes, VFR/PTS table, contact sheets, offline REA.

    Backward-compatible with RC2 ``reference.json`` / ``reference_plan.json`` layout while
    emitting full-res geometry frames under ``intake/frames/`` and segregating visual-only
    contact sheets under ``intake/contact_sheets/``.
    """
    if vlm and os.environ.get("STUDIO_ALLOW_EGRESS") != "1":
        raise ExternalAccessError(
            "VLM intake analysis requires explicit STUDIO_ALLOW_EGRESS=1",
            details={"flag": "--vlm"},
        )
    _add_rea()
    from rea_video.features import global_motion
    from rea_video.media import video_info
    from rea_video.shots import Shot, build_track, detect_shots

    source_path = Path(source).resolve(strict=True)
    proj_name = ident(name)
    if project_root is not None:
        d = Path(project_root).resolve() / proj_name
    else:
        from reference_engine.common import project as legacy_project

        d = legacy_project(proj_name)
    if d.exists():
        raise ValueError(f"{d} already exists; choose a new project name to protect prior work.")

    info = video_info(source_path)
    if info.duration <= 0:
        raise ValueError("Reference duration is unknown")

    d.mkdir(parents=True)
    src = d / ("reference" + source_path.suffix.lower())
    shutil.copy2(source_path, src)

    vfr_doc = extract_vfr_pts(src)
    if fps is not None:
        fps_val = parse_fps(fps)
    else:
        fps_val = parse_fps(vfr_doc["nominal_fps"])
    fps_f = fps_val.to_float()
    fps_out: int | str = fps_val.num if fps_val.den == 1 else fps_val.as_str()

    track = build_track(str(src), info)
    shots = detect_shots(track)
    detected = [s.to_dict() for s in shots]
    if cuts:
        cut_doc = read_json_strict(cuts)
        inner = cut_doc["cuts"]
        if (
            not isinstance(inner, list)
            or any(type(x) is not int for x in inner)
            or inner != sorted(set(inner))
            or any(not 0 < x < track.n for x in inner)
        ):
            raise ValueError("cuts must be strictly increasing source frame indices inside the video")
        bounds = [0] + inner + [track.n]
        shots = [
            Shot(
                i + 1,
                a,
                z,
                track.fps,
                transition_in="start" if i == 0 else "cut",
                times=track.times,
                media_end=info.duration if z == track.n else None,
            )
            for i, (a, z) in enumerate(zip(bounds, bounds[1:]))
        ]
    if not shots:
        raise ValueError("No decodable shots")

    total = round(info.duration * fps_f)
    boundaries = [0] + [round(s.start * fps_f) for s in shots[1:]] + [total]
    if any(b <= a for a, b in zip(boundaries, boundaries[1:])):
        raise ValueError(
            f"Shot boundary is below the {fps_out} FPS output grid; manually consolidate subframe shots."
        )

    intake_dir = d / "intake"
    frames_dir = intake_dir / "frames"
    cs_dir = intake_dir / "contact_sheets"
    frames_dir.mkdir(parents=True, exist_ok=True)
    cs_dir.mkdir(parents=True, exist_ok=True)

    # Full-resolution lossless PNG evidence frames (zero downscaling).
    records: list[dict[str, Any]] = []
    evidence_picks: list[tuple[int, Path]] = []
    frame_reasons: dict[int, str] = {}
    for i, s in enumerate(shots):
        a, z = boundaries[i : i + 2]
        span = s.end_frame - s.start_frame
        frames = sorted(set(s.start_frame + round((span - 1) * q) for q in (0, 0.25, 0.5, 0.75, 1)))
        paths = [f"evidence/shot_{i + 1:03d}_{k + 1:02d}.png" for k in range(len(frames))]
        evidence_picks.extend((f, d / p) for f, p in zip(frames, paths))
        for k, f in enumerate(frames):
            frame_reasons.setdefault(f, "cut_start" if (i == 0 and k == 0) else ("shot_edge" if k in (0, len(frames) - 1) else "shot_sample"))
        records.append(
            dict(
                id=f"shot_{i + 1:03d}",
                start_frame=a,
                end_frame=z,
                source=s.to_dict(),
                evidence=[
                    dict(path=p, source_frame=f, seconds=round(s.t(f), 6)) for p, f in zip(paths, frames)
                ],
            )
        )

    found = detect_evidence_frames(src, shots)
    keyframes = select_keyframes(shots, track, max_keyframes=max_keyframes, motion=found["motion"],
                                 action_frames=found["action_frames"], occlusion_frames=found["occlusion_frames"])
    for idx, reason in keyframes:
        frame_reasons.setdefault(idx, reason)
    kf_picks = [(idx, frames_dir / f"frame_{idx:06d}.png") for idx, _ in keyframes]
    extract_frames_lossless(src, evidence_picks + kf_picks, preserve_full_res=True)

    # Canonical display dimensions match the decoded full-res PNGs (rotation metadata applied by ffmpeg).
    disp_w, disp_h = info.display_size
    if kf_picks:
        with Image.open(kf_picks[0][1]) as probe_im:
            disp_w, disp_h = probe_im.size
    verify_no_downscaled_geometry_frames(frames_dir, (disp_w, disp_h))
    ct = build_crop_transform((disp_w, disp_h), (disp_w, disp_h), exif_applied=1)

    # Segregated contact sheets (visual preview only — never read by geometry/calibration).
    sheet_names: list[str] = []
    for r in records:
        imgs = [cv2.imread(str(d / e["path"])) for e in r["evidence"]]
        if any(x is None for x in imgs):
            raise RuntimeError("Missing extracted frame")
        motion = [
            global_motion(cv2.cvtColor(a, cv2.COLOR_BGR2GRAY), cv2.cvtColor(b, cv2.COLOR_BGR2GRAY))
            for a, b in zip(imgs, imgs[1:])
        ]
        r["motion_estimates"] = [m for m in motion if m is not None]
        tiles = [Image.open(d / e["path"]).convert("RGB") for e in r["evidence"]]
        tw = 240
        th = max(2, round(tiles[0].height * tw / tiles[0].width))
        sheet = Image.new("RGB", (tw * len(tiles), th + 28), "#111827")
        draw = ImageDraw.Draw(sheet)
        for k, (im, e) in enumerate(zip(tiles, r["evidence"])):
            sheet.paste(im.resize((tw, th)), (k * tw, 28))
            draw.text((k * tw + 6, 6), f"{e['seconds']:.3f}s / f{e['source_frame']}", fill="white")
        sname = f"{r['id']}_sheet.jpg"
        sheet.save(cs_dir / sname, quality=90)
        sheet_names.append(sname)

    # Overview contact sheets from keyframes under intake/contact_sheets/ (no downscaled geometry copies).
    for i in range(0, len(kf_picks), 20):
        page = kf_picks[i : i + 20]
        w, h = 160, 284
        canvas = Image.new("RGB", (5 * w, 4 * (h + 22)), "#101620")
        draw = ImageDraw.Draw(canvas)
        for j, (f, path) in enumerate(page):
            x = (j % 5) * w
            y = (j // 5) * (h + 22)
            with Image.open(path) as im:
                canvas.paste(ImageOps.contain(im.convert("RGB"), (w, h)), (x, y + 20))
            t = float(track.times[f]) if track.times is not None else f / track.fps
            draw.text((x + 3, y + 3), f"f{f} / {t:.2f}s", fill="white")
        pname = f"overview_page_{i // 20 + 1:03d}.jpg"
        canvas.save(cs_dir / pname, quality=90)
        sheet_names.append(pname)
    _write_contact_sheet_manifest(cs_dir, sheet_names)

    src_sha = sha256_file(src)
    meta = dict(
        schema="reference-analysis/v1",
        reference=src.name,
        sha256=src_sha,
        fps=fps_out,
        is_vfr=vfr_doc["is_vfr"],
        vfr_pts=vfr_doc["vfr_pts"],
        source_fps=info.fps,
        source_duration=info.duration,
        total_frames=total,
        has_audio=info.has_audio,
        source_size=[disp_w, disp_h],
        crop_transform=ct,
        contact_sheets_dir="intake/contact_sheets",
        contact_sheets_purpose="visual_preview_only",
        shots=records,
        auto_detected=detected,
        boundaries_reviewed=bool(cuts),
    )
    write_json_atomic(d / "reference.json", meta)

    plan = dict(
        schema="reference-plan/v1",
        source_sha256=src_sha,
        fps=fps_out,
        total_frames=total,
        cast={},
        characters={},
        timeline_review=dict(approved=False, notes=""),
        beats=[
            dict(
                shot_id=r["id"],
                start_frame=r["start_frame"],
                end_frame=r["end_frame"],
                description="",
                text="",
                set=None,
                place={},
                do=[],
                shots=[],
                life=[0, 0],
                review=dict(visual=False, notes=""),
            )
            for r in records
        ],
    )
    write_json_atomic(d / "reference_plan.json", plan)

    audio_meta: dict[str, Any] | None = None
    if info.has_audio:
        run_checked(["ffmpeg", "-v", "error", "-y", "-i", str(src), "-map", "0:a:0", "-vn", "-c:a", "copy", str(d / "original_audio.mka")])
        audio_meta = extract_audio_pcm(src, intake_dir / "audio_48k.wav", sr=48000, transcribe=transcribe,
                                       transcript=transcript, model_dir=model_dir)
        audio_meta["path"] = "intake/audio_48k.wav"

    rea_meta: dict[str, Any] | None = None
    if full or vlm:
        rea_meta = run_rea_decompose(src, intake_dir / "rea", intake_dir / "rea_memory", vlm=vlm)
        rea_meta["out_dir"] = "intake/rea"
        rea_meta["rea_video_home"] = "intake/rea_memory"

    intake_manifest = {
        "schema": "intake-manifest/v1",
        "kind": "video",
        "project_id": proj_name,
        "source": src.name,
        "source_sha256": src_sha,
        "fps": fps_val.as_str(),
        "is_vfr": vfr_doc["is_vfr"],
        "duration_spread_s": vfr_doc["duration_spread_s"],
        "vfr_pts": vfr_doc["vfr_pts"],
        "exif_applied": 1,
        "source_size": [disp_w, disp_h],
        "crop_transform": ct,
        "frames": [
            {
                "frame_idx": idx,
                "path": f"intake/frames/frame_{idx:06d}.png",
                "sha256": sha256_file(path),
                "size": [disp_w, disp_h],
                "reason": reason,
            }
            for (idx, reason), (_, path) in zip(keyframes, kf_picks)
        ],
        "contact_sheets": {
            "dir": "intake/contact_sheets",
            "purpose": "visual_preview_only",
            "geometry_safe": False,
            "files": sheet_names,
        },
        "audio": audio_meta,
        "rea_decompose": rea_meta,
        "epistemic_tag": EpistemicTag.OBSERVED.value,
    }
    write_json_atomic(intake_dir / "intake_manifest.json", intake_manifest)
    return d


def inspect_frames(source: Path | str, start: int, end: int, step: int, out: Path | str) -> list[Path]:
    """Export full-resolution lossless PNG frames in [start, end] with segregated contact sheets."""
    _add_rea()
    from rea_video.media import video_info

    src = Path(source).resolve(strict=True)
    out_dir = Path(out)
    info = video_info(src)
    if not (0 <= start <= end and step >= 1 and end < info.nb_frames and (end - start) // step <= 499):
        raise ValueError("Frame range is invalid or exceeds 500 samples")
    picks = [(i, out_dir / f"frame_{i:07d}.png") for i in range(start, end + 1, step)]
    written = extract_frames_lossless(src, picks, preserve_full_res=True)
    cs_dir = out_dir / "contact_sheets"
    cs_dir.mkdir(parents=True, exist_ok=True)
    sheets: list[str] = []
    for k in range(0, len(picks), 16):
        w, h = 240, 426
        sheet = Image.new("RGB", (4 * w, 4 * (h + 24)), "#101620")
        draw = ImageDraw.Draw(sheet)
        for j, (i, p) in enumerate(picks[k : k + 16]):
            x, y = (j % 4) * w, (j // 4) * (h + 24)
            with Image.open(p) as im:
                sheet.paste(ImageOps.contain(im.convert("RGB"), (w, h)), (x, y + 22))
            draw.text((x + 4, y + 4), f"source frame {i}", fill="white")
        sname = f"sheet_{k // 16 + 1:03d}.jpg"
        sheet.save(cs_dir / sname, quality=92)
        sheets.append(sname)
    _write_contact_sheet_manifest(cs_dir, sheets)
    return written


__all__ = [
    "ffprobe_json",
    "extract_vfr_pts",
    "apply_exif_orientation",
    "build_crop_transform",
    "validate_crop_transform",
    "map_points",
    "extract_frames_lossless",
    "verify_no_downscaled_geometry_frames",
    "pair",
    "select_keyframes",
    "detect_evidence_frames",
    "extract_audio_pcm",
    "run_rea_decompose",
    "analyze_still",
    "analyze",
    "inspect_frames",
]
