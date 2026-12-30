"""Channel A kit proof: measure a cited clip into ``studio-ref-a-profile/v1`` scalars.

Only numbers about *finish* leave this module: how long drawings are held, how
many shade bands a surface has, how wide contours are, how soft the terminator
is and how much highlights bloom. No pixel, texture, design or palette is kept,
and the owner confirms the numbers before they lock into ``show_view``.
"""
from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import numpy as np
from scipy import ndimage

from studio_core import wire
from studio_core.io import GateFailureError, SchemaError, sha256_file

CADENCE_SHARE = 0.70
MAX_HOLD_FRAMES = 6          # longer stillness is a held shot, not an animation cadence
MIN_RUNS = 6
MAX_CLIP_S = 30.0
DARK = 0.16
MAX_LINE_FRACTION = 0.012    # of frame height; wider dark areas are fills, not contours


def hold_runs(frames: np.ndarray, threshold: float = 0.004) -> list[int]:
    """Lengths of runs of near-identical frames, excluding the two cut-off ends.

    A change is judged by the most-changed 0.2% of pixels, so a small moving hand
    on a large still background still counts as a new drawing.
    """
    changed = [float(np.quantile(np.abs(b - a), 0.998)) > threshold * 10 for a, b in zip(frames, frames[1:])]
    runs, length = [], 1
    for new in changed:
        if new:
            runs.append(length)
            length = 1
        else:
            length += 1
    return runs[1:]


def cadence(runs: list[int]) -> int | str:
    moving = [r for r in runs if r <= MAX_HOLD_FRAMES]
    if len(moving) < MIN_RUNS:
        return "mixed"
    values, counts = np.unique(moving, return_counts=True)
    best = int(counts.argmax())
    return int(values[best]) if counts[best] / len(moving) >= CADENCE_SHARE else "mixed"


def _flat(frame: np.ndarray) -> np.ndarray:
    """Pixels inside a flat area: the surfaces whose levels are the shade bands."""
    spread = ndimage.maximum_filter(frame, 3) - ndimage.minimum_filter(frame, 3)
    return (spread < 0.02) & (frame >= DARK)


def shade_bands(frame: np.ndarray) -> int:
    values = frame[_flat(frame)]
    if values.size < 64:
        return 0
    histogram = ndimage.gaussian_filter1d(np.histogram(values, bins=64, range=(0, 1))[0].astype(float), 0.8)
    histogram /= histogram.sum()
    peaks = (histogram == ndimage.maximum_filter1d(histogram, 5)) & (histogram > 0.03)
    return int(ndimage.label(peaks)[1])


def line_width_px(frame: np.ndarray) -> float:
    """Median thickness of thin dark strokes, scaled to a 1080-line frame."""
    height = frame.shape[0]
    dark = frame < DARK
    if not dark.any():
        return 0.0
    limit = max(2, int(round(height * MAX_LINE_FRACTION)))
    opened = ndimage.binary_opening(dark, np.ones((limit + 1, limit + 1)))
    thin = dark & ~ndimage.binary_dilation(opened, iterations=1)
    if not thin.any():
        return 0.0
    across = []
    for mask in (thin, thin.T):
        padded = np.pad(mask, ((0, 0), (1, 1)))
        steps = np.diff(padded.astype(np.int8), axis=1)
        lengths = np.nonzero(steps == -1)[1] - np.nonzero(steps == 1)[1]
        across.append(lengths[lengths <= limit])
    joined = np.concatenate(across)
    return float(np.median(joined)) * 1080.0 / height if joined.size else 0.0


def terminator_softness(frame: np.ndarray) -> float:
    """Median width (1080p pixels) of light-to-shade transitions; ~1 is a hard cel edge."""
    widths = []
    for row in frame[::max(1, frame.shape[0] // 180)]:
        step = np.diff(row)
        labels, count = ndimage.label(np.abs(step) > 0.004)
        for index in range(1, count + 1):
            at = np.nonzero(labels == index)[0]
            a, b = row[at[0]], row[at[-1] + 1]
            if abs(b - a) < 0.08 or min(a, b) < DARK:       # noise, or a contour line
                continue
            widths.append(abs(b - a) / float(np.abs(step[at]).max()))
    return float(np.median(widths)) * 1080.0 / frame.shape[0] if widths else 0.0


def bloom(frame: np.ndarray) -> float:
    """How much brighter the surround of a highlight is than the rest of the frame."""
    bright = frame > 0.9
    if not bright.any() or bright.mean() > 0.25:
        return 0.0
    reach = max(2, frame.shape[0] // 60)
    ring = ndimage.binary_dilation(bright, iterations=reach) & ~ndimage.binary_dilation(bright, iterations=1)
    far = ~ndimage.binary_dilation(bright, iterations=reach * 2)
    if not ring.any() or not far.any():
        return 0.0
    return float(max(0.0, np.median(frame[ring]) - np.median(frame[far])))


def decode_gray(path: Path, *, ffmpeg: str = "ffmpeg", ffprobe: str = "ffprobe") -> np.ndarray:
    """``(frames, height, width)`` luma in ``0..1``, every source frame, at most 30 s."""
    probe = subprocess.run([ffprobe, "-v", "error", "-select_streams", "v:0", "-show_entries",
                            "stream=width,height:format=duration", "-of", "csv=p=0", str(path)],
                           capture_output=True, text=True, timeout=60)
    fields = probe.stdout.replace("\n", ",").strip(",").split(",")
    if probe.returncode or len(fields) < 3:
        raise SchemaError(f"cannot read reference clip: {path.name}")
    width, height, duration = int(fields[0]), int(fields[1]), float(fields[2])
    if not 0 < duration <= MAX_CLIP_S or min(width, height) < 64 or max(width, height) > 4096:
        raise SchemaError(f"reference clip must be under {MAX_CLIP_S:.0f} s and 64..4096 px: {path.name}")
    out = subprocess.run([ffmpeg, "-v", "error", "-nostdin", "-i", str(path), "-map", "0:v:0", "-fps_mode",
                          "passthrough", "-f", "rawvideo", "-pix_fmt", "gray", "-"],
                         capture_output=True, timeout=300)
    size = width * height
    if out.returncode or not out.stdout or len(out.stdout) % size:
        raise SchemaError(f"cannot decode reference clip: {path.name}")
    return np.frombuffer(out.stdout, np.uint8).reshape(-1, height, width).astype(np.float32) / 255.0


def profile_frames(frames: np.ndarray, *, ref_id: str, sha256: str) -> dict[str, Any]:
    if frames.ndim != 3 or len(frames) < 2:
        raise SchemaError("a reference profile needs at least two frames")
    samples = frames[np.linspace(0, len(frames) - 1, min(9, len(frames))).astype(int)]
    median = lambda measure: float(np.median([measure(f) for f in samples]))
    profile = {"schema": wire.REF_A_PROFILE_SCHEMA, "id": ref_id, "sha256": sha256,
               "cadence": cadence(hold_runs(frames)), "shade_bands": int(round(median(shade_bands))),
               "line_px_at_1080": round(median(line_width_px), 2),
               "terminator_softness": round(median(terminator_softness), 2), "bloom": round(median(bloom), 4)}
    wire.validate(wire.REF_A_PROFILE_SCHEMA, profile)
    return profile


def profile_clip(path: Path | str, *, ref_id: str, expected_sha256: str, ffmpeg: str = "ffmpeg",
                 ffprobe: str = "ffprobe") -> dict[str, Any]:
    """Profile the exact cited clip; a different file is refused before it is opened."""
    path = Path(path)
    digest = sha256_file(path)
    if digest != expected_sha256:
        raise GateFailureError(f"reference {ref_id!r} is not the cited clip", code="ERR_REF_DRIFT")
    return profile_frames(decode_gray(path, ffmpeg=ffmpeg, ffprobe=ffprobe), ref_id=ref_id, sha256=digest)
