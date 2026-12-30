"""Linked-gain stem mastering for wire bundles (``P13.1``).

Six 48 kHz stereo float64 buses are summed and one shared gain curve
``G[n] = g * a[n]`` is applied to the sum and to every stem, so
``sum(stems) == master`` holds by construction and
``dialogue / G == placed takes`` proves the approved takes were never altered.
``g`` is solved for -14 LUFS (BS.1770-4); ``a`` is a look-ahead true-peak
limiter with ``a[n] <= r[n]`` at every sample.

Takes are read-only: placed at their sample offset at unity gain, never
resampled, trimmed, stretched or re-voiced. Legacy projects keep
``audio_tools.master`` (two-pass ``loudnorm``).
"""
from __future__ import annotations

import contextlib
import ctypes
import hashlib
import importlib.abc
import math
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import numpy as np
from scipy.ndimage import maximum_filter1d, minimum_filter1d
from scipy.signal import lfilter, oaconvolve, resample_poly

from studio_core import wire
from studio_core.io import (GateFailureError, IntegrityError, SchemaError, ffprobe_json, read_json_strict,
                            safe_file, sha256_file, video_stream, write_json_atomic)

SCHEMA_MIX = "studio-linked-mix/v1"
SCHEMA_MASTER = "studio-linked-master/v1"
SR = 48_000
BUSES = ("dialogue", "vox", "music", "foley", "vfx", "ambience")
CUE_BUSES = ("vox", "music", "foley", "vfx", "ambience")

TARGET_LUFS = -14.0
LUFS_TOLERANCE = 0.05                  # solver; the delivery gate is +-0.5
CEIL_DBTP = -1.5
MAX_DBTP = -1.0
LOOKAHEAD = 240                        # 5 ms
RELEASE_SAMPLES = 80 * 48              # 80 ms one-pole
BISECTION_STEPS = 30
MIN_LOUDNESS_SAMPLES = 3 * SR
DIALOGUE_GR_DB = 3.0                   # 99.5th percentile while dialogue plays
MAX_GR_DB = 8.0
MAX_IR_SAMPLES = 96_000
MAX_SAMPLES = 90 * 60 * SR
FLOAT_RESIDUAL = 1e-6
PCM_RESIDUAL = 2e-6
TAKE_RESIDUAL = 1e-6
AAC_BITRATE = "320k"
MAX_LAG = 48
METER_TOLERANCE = 0.3
MAX_METER_OFFSET_LU = 1.5
END_FADE = 2_400          # 50 ms: wider than one AAC window, so a hard stop cannot ring past sample S


class TakeMutationError(GateFailureError, ImportError):
    """Something tried to re-voice, retime or otherwise rewrite an approved take."""

    default_code = "ERR_TAKE_MUTATION"
    default_exit_code = 3


# ---------------------------------------------------------------------------
# Take guard
# ---------------------------------------------------------------------------

# Every module that synthesises, aligns, trims, stretches or applies expression DSP to speech.
TAKE_MUTATORS = (
    "audio_tools.expression", "audio_tools.make_voice", "audio_tools.performance",
    "audio_tools.word_alignment", "audio_tools.construction_dialogue", "audio_tools.neural",
    "edge_tts", "kokoro_onnx", "faster_whisper", "whisper", "pocketsphinx", "pyrubberband",
)

_GUARD_LOCK = threading.RLock()
_GUARD_DEPTH = 0
_GUARD_FINDER: _Blocker | None = None
_GUARD_HIDDEN: dict[str, Any] = {}
_GUARD_ATTRS: dict[str, Any] = {}


class _Blocker(importlib.abc.MetaPathFinder):
    def find_spec(self, name: str, path: Any = None, target: Any = None) -> None:
        if any(name == m or name.startswith(m + ".") for m in TAKE_MUTATORS):
            raise TakeMutationError(f"{name} may not be imported while locked takes are in use",
                                    details={"module": name})
        return None


def assert_take_unlocked(action: str = "take_mutation") -> None:
    """Raise ``TakeMutationError`` while a ``take_guard()`` block is active."""
    with _GUARD_LOCK:
        if _GUARD_DEPTH > 0:
            raise TakeMutationError(f"{action} is forbidden while locked takes are in use",
                                    details={"action": action})


@contextlib.contextmanager
def take_guard() -> Iterator[None]:
    """Make every take-mutating module unimportable (already loaded ones too), then restore."""
    global _GUARD_DEPTH, _GUARD_FINDER
    with _GUARD_LOCK:
        if _GUARD_DEPTH == 0:
            _GUARD_HIDDEN.clear()
            _GUARD_ATTRS.clear()
            _GUARD_HIDDEN.update(
                {n: m for n, m in sys.modules.items() if any(n == t or n.startswith(t + ".") for t in TAKE_MUTATORS)}
            )
            package = sys.modules.get("audio_tools")
            for name in list(_GUARD_HIDDEN):
                del sys.modules[name]
                child = name.rpartition(".")[2]
                if name.startswith("audio_tools.") and package is not None and hasattr(package, child):
                    _GUARD_ATTRS[child] = getattr(package, child)
                    delattr(package, child)
            _GUARD_FINDER = _Blocker()
            sys.meta_path.insert(0, _GUARD_FINDER)
        _GUARD_DEPTH += 1
    try:
        yield
    finally:
        with _GUARD_LOCK:
            _GUARD_DEPTH -= 1
            if _GUARD_DEPTH == 0:
                if _GUARD_FINDER is not None:
                    while _GUARD_FINDER in sys.meta_path:
                        sys.meta_path.remove(_GUARD_FINDER)
                    _GUARD_FINDER = None
                sys.modules.update(_GUARD_HIDDEN)
                package = sys.modules.get("audio_tools")
                if package is not None:
                    for child, module in _GUARD_ATTRS.items():
                        setattr(package, child, module)
                _GUARD_HIDDEN.clear()
                _GUARD_ATTRS.clear()


# ---------------------------------------------------------------------------
# Spec
# ---------------------------------------------------------------------------

def _int(value: Any, label: str, low: int = 0, high: int = MAX_SAMPLES) -> int:
    if type(value) is not int or not low <= value <= high:
        raise SchemaError(f"{label} must be an integer in [{low}, {high}]")
    return value


def _num(value: Any, label: str, low: float, high: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) \
            or not low <= value <= high:
        raise SchemaError(f"{label} must be a number in [{low}, {high}]")
    return float(value)


def _closed(obj: Any, required: tuple[str, ...], optional: tuple[str, ...], label: str) -> dict[str, Any]:
    if not isinstance(obj, dict) or not set(required) <= set(obj) or not set(obj) <= set(required) | set(optional):
        raise SchemaError(f"{label}: fields are {sorted(required)} with optional {sorted(optional)}")
    return obj


def validate_mix(spec: dict[str, Any]) -> dict[str, Any]:
    """``studio-linked-mix/v1``: closed schema; every referenced file is digest-pinned."""
    _closed(spec, ("schema", "fps", "frames", "takes"), ("cues", "ducking", "dropouts", "bleeps", "room"), "mix")
    if spec["schema"] != SCHEMA_MIX:
        raise SchemaError(f"mix schema must be {SCHEMA_MIX}")
    fps = spec["fps"]
    if not (isinstance(fps, list) and len(fps) == 2):
        raise SchemaError("fps is [numerator, denominator]")
    num, den = _int(fps[0], "fps numerator", 1, 1_000_000), _int(fps[1], "fps denominator", 1, 1_000_000)
    frames = _int(spec["frames"], "frames", 1, 10_000_000)
    samples = wire.samples_for(frames, (num, den))
    _int(samples, "samples", 1)

    seen: set[str] = set()

    def identity(row: dict[str, Any], label: str) -> None:
        key = row["id"]
        if not isinstance(key, str) or not key or key in seen:
            raise SchemaError(f"{label}: ids must be unique non-empty strings")
        seen.add(key)

    for row in spec["takes"]:
        _closed(row, ("id", "path", "sha256", "start_sample"), (), "take")
        identity(row, "take")
        _int(row["start_sample"], "take start_sample", 0, samples - 1)
    for row in spec.get("cues", []):
        _closed(row, ("id", "bus", "path", "sha256", "start_sample"),
                ("gain_db", "pan", "fade_in_ms", "fade_out_ms"), "cue")
        identity(row, "cue")
        if row["bus"] not in CUE_BUSES:
            raise SchemaError(f"cue {row['id']}: bus is one of {', '.join(CUE_BUSES)}")
        _int(row["start_sample"], "cue start_sample", 0, samples - 1)
        _num(row.get("gain_db", 0.0), "gain_db", -96, 24)
        _num(row.get("pan", 0.0), "pan", -1, 1)
        _num(row.get("fade_in_ms", 0.0), "fade_in_ms", 0, 60_000)
        _num(row.get("fade_out_ms", 0.0), "fade_out_ms", 0, 60_000)
    if spec.get("ducking") is not None:
        duck = _closed(spec["ducking"], ("duck_db",), ("attack_ms", "release_ms"), "ducking")
        _num(duck["duck_db"], "duck_db", -48, 0)
        _num(duck.get("attack_ms", 20.0), "attack_ms", 0, 2000)
        _num(duck.get("release_ms", 250.0), "release_ms", 0, 5000)
    for row in spec.get("dropouts", []):
        _closed(row, ("start_sample", "end_sample"), ("fade_ms",), "dropout")
        _int(row["end_sample"], "dropout end_sample", _int(row["start_sample"], "dropout start_sample") + 1, samples)
        _num(row.get("fade_ms", 5.0), "dropout fade_ms", 0, 15)
    for row in spec.get("bleeps", []):
        _closed(row, ("start_sample", "end_sample"), ("level_dbfs",), "bleep")
        _int(row["end_sample"], "bleep end_sample", _int(row["start_sample"], "bleep start_sample") + 1, samples)
        _num(row.get("level_dbfs", -18.0), "bleep level_dbfs", -60, -6)
    if spec.get("room") is not None:
        room = _closed(spec["room"], ("ir_path", "sha256"), ("wet_db",), "room")
        _num(room.get("wet_db", -18.0), "room wet_db", -60, 0)
    return spec


def _verified(base: Path, rel: str, sha: str) -> Path:
    path = safe_file(base, rel)
    if sha256_file(path) != sha:
        raise IntegrityError(f"{rel}: SHA-256 differs from the mix spec", code="ERR_PACKAGE_INTEGRITY")
    return path


def _read(path: Path) -> tuple[np.ndarray, int]:
    import soundfile as sf

    data, rate = sf.read(str(path), dtype="float64", always_2d=True)
    if data.shape[1] > 2:
        raise SchemaError(f"{path.name}: only mono or stereo sources are supported")
    if not np.isfinite(data).all():
        raise SchemaError(f"{path.name}: contains NaN or infinite samples")
    return data, int(rate)


def _stereo(data: np.ndarray) -> np.ndarray:
    return np.repeat(data, 2, axis=1) if data.shape[1] == 1 else data


def load_take(base: Path, row: dict[str, Any]) -> np.ndarray:
    """An approved take exactly as recorded, as a read-only stereo array."""
    data, rate = _read(_verified(base, row["path"], row["sha256"]))
    if rate != SR:
        raise SchemaError(f"take {row['id']} is {rate} Hz (48,000 Hz required; never resampled)", code="ERR_TAKE_RATE")
    out = _stereo(data).copy()
    out.setflags(write=False)
    return out


def placed_takes(spec: dict[str, Any], base: Path, samples: int) -> tuple[np.ndarray, list[tuple[int, int]]]:
    out = np.zeros((samples, 2), dtype=np.float64)
    spans: list[tuple[int, int]] = []
    for row in spec["takes"]:
        take = load_take(base, row)
        start = row["start_sample"]
        end = start + len(take)
        if end > samples:
            raise SchemaError(f"take {row['id']} runs past the episode end; takes are never trimmed",
                              code="ERR_TAKE_OVERRUN")
        out[start:end] += take
        spans.append((start, end))
    return out, spans


def _ms(value: float) -> int:
    return int(round(value * SR / 1000.0))


def _fades(signal: np.ndarray, fade_in: int, fade_out: int) -> np.ndarray:
    n = len(signal)
    for length, ramp_in in ((min(fade_in, n), True), (min(fade_out, n), False)):
        if length:
            ramp = np.sin(0.5 * np.pi * (np.arange(length) + 0.5) / length) ** 2
            if ramp_in:
                signal[:length] *= ramp[:, None]
            else:
                signal[n - length:] *= ramp[::-1, None]
    return signal


def _duck_curve(spans: list[tuple[int, int]], samples: int, duck_db: float, attack: int, release: int) -> np.ndarray:
    """Gain for music: ``duck_db`` while a take plays, ramped in dB before and after."""
    level = np.zeros(samples, dtype=np.float64)
    for start, end in spans:
        lo, hi = max(0, start - attack), min(samples, end + release)
        n = np.arange(lo, hi)
        shape = np.ones(len(n), dtype=np.float64)
        if attack:
            shape = np.where(n < start, (n - (start - attack)) / attack, shape)
        if release:
            shape = np.where(n >= end, 1.0 - (n - end) / release, shape)
        level[lo:hi] = np.minimum(level[lo:hi], duck_db * np.clip(shape, 0.0, 1.0))
    return 10.0 ** (level / 20.0)


def build_buses(spec: dict[str, Any], base_dir: Path | str) -> tuple[dict[str, np.ndarray], np.ndarray, list[str]]:
    """``({bus: (S, 2) float64}, placed takes, truncated cue ids)`` before any master gain."""
    validate_mix(spec)
    base = Path(base_dir).resolve()
    samples = wire.samples_for(spec["frames"], tuple(spec["fps"]))
    takes, spans = placed_takes(spec, base, samples)
    buses = {name: np.zeros((samples, 2), dtype=np.float64) for name in BUSES}
    buses["dialogue"] += takes
    truncated: list[str] = []

    for row in spec.get("cues", []):
        data, rate = _read(_verified(base, row["path"], row["sha256"]))
        if rate != SR:            # only takes are sample-locked; other cues may be converted
            step = math.gcd(rate, SR)
            data = resample_poly(data, SR // step, rate // step, axis=0)
        data = _stereo(data).copy()
        pan = row.get("pan", 0.0)
        if pan:                   # constant power, unity at centre
            angle = (pan + 1) * math.pi / 4
            data *= math.sqrt(2) * np.array([math.cos(angle), math.sin(angle)])
        data *= 10.0 ** (row.get("gain_db", 0.0) / 20.0)
        _fades(data, _ms(row.get("fade_in_ms", 0.0)), _ms(row.get("fade_out_ms", 0.0)))
        start = row["start_sample"]
        length = min(len(data), samples - start)
        if length < len(data):
            truncated.append(row["id"])
        buses[row["bus"]][start:start + length] += data[:length]

    duck = spec.get("ducking")
    if duck is not None:
        curve = _duck_curve(spans, samples, duck["duck_db"], _ms(duck.get("attack_ms", 20.0)),
                            _ms(duck.get("release_ms", 250.0)))
        buses["music"] *= curve[:, None]

    for row in spec.get("dropouts", []):
        start, end, fade = row["start_sample"], row["end_sample"], _ms(row.get("fade_ms", 5.0))
        gain = np.ones(samples, dtype=np.float64)
        gain[start:end] = 0.0
        down = min(fade, start)
        up = min(fade, samples - end)
        if down:                  # the window itself is completely silent; fades sit outside it
            gain[start - down:start] = np.cos(0.5 * np.pi * (np.arange(down) + 1) / down) ** 2
        if up:
            gain[end:end + up] = np.sin(0.5 * np.pi * (np.arange(up) + 0.5) / up) ** 2
        buses["music"] *= gain[:, None]

    room = spec.get("room")
    if room is not None:
        ir, rate = _read(_verified(base, room["ir_path"], room["sha256"]))
        if rate != SR or len(ir) > MAX_IR_SAMPLES:
            raise SchemaError("the room impulse response must be 48 kHz and at most 2 s")
        ir = _stereo(ir)
        wet = 10.0 ** (room.get("wet_db", -18.0) / 20.0)
        for channel in range(2):  # the returns go to ambience, so dialogue stays dry and provable
            buses["ambience"][:, channel] += wet * oaconvolve(takes[:, channel], ir[:, channel])[:samples]

    for row in spec.get("bleeps", []):
        start, end = row["start_sample"], row["end_sample"]
        tone = 10.0 ** (row.get("level_dbfs", -18.0) / 20.0) * np.sin(2 * np.pi * 1000 * np.arange(end - start) / SR)
        tone = _fades(np.repeat(tone[:, None], 2, axis=1), min(_ms(2), (end - start) // 2),
                      min(_ms(2), (end - start) // 2))
        buses["dialogue"][start:end] = tone
    return buses, takes, truncated


# ---------------------------------------------------------------------------
# Loudness and peaks
# ---------------------------------------------------------------------------

# BS.1770-4 K-weighting at 48 kHz: high shelf, then the RLB high-pass.
_SHELF = ([1.53512485958697, -2.69169618940638, 1.19839281085285], [1.0, -1.69065929318241, 0.73248077421585])
_HIGHPASS = ([1.0, -2.0, 1.0], [1.0, -1.99004745483398, 0.99007225036621])


def integrated_loudness(signal: np.ndarray) -> float:
    """Gated integrated loudness in LUFS of a 48 kHz stereo signal (``-inf`` if nothing passes)."""
    weighted = lfilter(*_HIGHPASS, lfilter(*_SHELF, signal, axis=0), axis=0)
    block, hop = int(0.4 * SR), int(0.1 * SR)
    if len(weighted) < block:
        return -math.inf
    energy = np.concatenate([[0.0], np.cumsum(np.sum(weighted * weighted, axis=1))])
    starts = np.arange(0, len(weighted) - block + 1, hop)
    power = (energy[starts + block] - energy[starts]) / block
    loud = -0.691 + 10 * np.log10(np.maximum(power, 1e-30))
    kept = power[loud > -70.0]
    if not len(kept):
        return -math.inf
    relative = -0.691 + 10 * math.log10(kept.mean()) - 10.0
    kept = power[(loud > -70.0) & (loud > relative)]
    return -0.691 + 10 * math.log10(kept.mean()) if len(kept) else -math.inf


def true_peak(signal: np.ndarray) -> np.ndarray:
    """Per-sample L/R-linked peak of the 4x oversampled signal around each sample."""
    n = len(signal)
    peak = np.zeros(n * 4)
    for channel in range(signal.shape[1]):
        np.maximum(peak, np.abs(resample_poly(signal[:, channel], 4, 1))[:n * 4], out=peak)
    peak = maximum_filter1d(peak, size=7, mode="constant")[::4]
    return np.maximum(peak, np.max(np.abs(signal), axis=1))


# ---------------------------------------------------------------------------
# Limiter: C99 through ctypes, NumPy otherwise; both guarantee a[n] <= r[n]
# ---------------------------------------------------------------------------

_C_SOURCE = r"""
#include <stdlib.h>
/* r: ceiling ratio; a: output gain. h = forward minimum over L, e = released, a = trailing mean. */
int linked_limiter(const double *r, long n, long L, double c, double *a) {
    if (n <= 0) return 0;
    double *e = (double *)malloc((size_t)n * sizeof(double));
    long *q = (long *)malloc((size_t)n * sizeof(long));
    if (!e || !q) { free(e); free(q); return 1; }
    long head = 0, tail = 0, next = 0;
    double prev = 1.0;
    for (long i = 0; i < n; i++) {
        long stop = i + L < n ? i + L : n;
        for (; next < stop; next++) {
            while (tail > head && r[q[tail - 1]] >= r[next]) tail--;
            q[tail++] = next;
        }
        while (q[head] < i) head++;
        double h = r[q[head]];
        double released = 1.0 - (1.0 - prev) * c;
        prev = e[i] = released < h ? released : h;
    }
    double sum = e[0] * (double)L;
    for (long i = 0; i < n; i++) {
        sum += e[i] - (i - L >= 0 ? e[i - L] : e[0]);
        double mean = sum / (double)L;
        a[i] = mean < r[i] ? mean : r[i];
    }
    free(e); free(q);
    return 0;
}
"""
_library: Any = None


def _compiled() -> Any:
    """Build the C limiter once per source digest; ``None`` when no compiler works."""
    global _library
    if _library is None:
        _library = False
        compiler = shutil.which("cc") or shutil.which("gcc") or shutil.which("clang")
        if compiler and os.name == "posix":
            digest = hashlib.sha256(_C_SOURCE.encode()).hexdigest()[:16]
            folder = Path(tempfile.gettempdir()) / f"studio-limiter-{os.getuid()}"
            target = folder / f"linked_limiter_{digest}.so"
            try:
                folder.mkdir(mode=0o700, exist_ok=True)
                if folder.stat().st_uid != os.getuid() or folder.stat().st_mode & 0o022:
                    return None   # never load a library another user could have planted
                if not target.is_file():
                    source = folder / f"linked_limiter_{digest}.{os.getpid()}.c"
                    built = source.with_suffix(".so")
                    source.write_text(_C_SOURCE)
                    subprocess.run([compiler, "-O2", "-std=c99", "-shared", "-fPIC", str(source), "-o", str(built)],
                                   check=True, capture_output=True, timeout=120)
                    os.replace(built, target)
                    source.unlink(missing_ok=True)
                library = ctypes.CDLL(str(target))
                array = np.ctypeslib.ndpointer(np.float64, flags="C_CONTIGUOUS")
                library.linked_limiter.argtypes = [array, ctypes.c_long, ctypes.c_long, ctypes.c_double, array]
                library.linked_limiter.restype = ctypes.c_int
                _library = library
            except (OSError, subprocess.SubprocessError):
                pass
    return _library or None


def _limiter_numpy(ratio: np.ndarray, lookahead: int, decay: float) -> np.ndarray:
    if len(ratio) == 0:
        return np.empty(0, dtype=np.float64)
    held = minimum_filter1d(ratio, size=lookahead, origin=-(lookahead // 2), mode="nearest")
    # Release in closed form: 1 - e[n] = max over k <= n of (1 - h[k]) * decay**(n - k).
    index = np.arange(len(ratio), dtype=np.float64)
    step = math.log(decay)
    with np.errstate(divide="ignore"):
        depth = np.exp(np.maximum.accumulate(np.log(1.0 - held) - index * step) + index * step)
    released = np.minimum(held, 1.0 - depth)
    total = np.concatenate([[0.0], np.cumsum(np.concatenate([np.full(lookahead - 1, released[0]), released]))])
    return np.minimum((total[lookahead:] - total[:-lookahead]) / lookahead, ratio)


def limiter(ratio: np.ndarray, *, backend: str = "auto") -> np.ndarray:
    """Gain ``a`` with ``a[n] <= ratio[n] <= 1`` everywhere."""
    ratio = np.ascontiguousarray(np.minimum(ratio, 1.0), dtype=np.float64)
    if len(ratio) == 0:
        return np.empty(0, dtype=np.float64)
    decay = math.exp(-1.0 / RELEASE_SAMPLES)
    library = _compiled() if backend in ("auto", "c") else None
    if library is not None:
        out = np.empty_like(ratio)
        if library.linked_limiter(ratio, len(ratio), LOOKAHEAD, decay, out):
            raise MemoryError("limiter could not allocate its work buffers")
        return out
    if backend == "c":
        raise GateFailureError("no C compiler is available for the limiter", code="ERR_LIMITER_BACKEND")
    return _limiter_numpy(ratio, LOOKAHEAD, decay)


def end_fade(samples: int) -> np.ndarray:
    """Unity, closing to zero over the last ``END_FADE`` samples; part of the shared gain."""
    out = np.ones(samples, dtype=np.float64)
    length = min(END_FADE, samples)
    if length:
        out[samples - length:] = np.cos(0.5 * np.pi * (np.arange(length) + 1) / length) ** 2
    return out


def solve_gain(mix: np.ndarray, *, ceil_db: float = CEIL_DBTP, target: float = TARGET_LUFS,
               backend: str = "auto") -> dict[str, Any]:
    """One shared ``G = g * a`` for the mix. Short or silent material gets the limiter only."""
    peak = true_peak(mix)
    closing = end_fade(len(mix))
    ceiling = 10.0 ** (ceil_db / 20.0)

    def apply(gain_db: float) -> tuple[float, np.ndarray, float]:
        g = 10.0 ** (gain_db / 20.0)
        a = limiter(ceiling / np.maximum(g * peak, 1e-12), backend=backend) * closing
        return g, a, integrated_loudness(mix * (g * a)[:, None])

    source = integrated_loudness(mix)
    if len(mix) < MIN_LOUDNESS_SAMPLES or not math.isfinite(source):
        g, a, loudness = apply(0.0)
        return {"g": g, "a": a, "lufs": loudness, "flag": "short_or_silent"}
    low, high = -60.0, 60.0
    best: tuple[float, np.ndarray, float, float] | None = None
    guess = target - source             # exact when the limiter is idle
    for step in range(BISECTION_STEPS):
        gain_db = guess if step == 0 else 0.5 * (low + high)
        g, a, loudness = apply(gain_db)
        error = loudness - target
        if best is None or abs(error) < abs(best[3]):
            best = (g, a, loudness, error)
        if abs(error) <= LUFS_TOLERANCE / 5:
            break
        if error < 0:
            low = gain_db
        else:
            high = gain_db
    assert best is not None
    g, a, loudness, error = best
    return {"g": g, "a": a, "lufs": loudness, "flag": None if abs(error) <= LUFS_TOLERANCE else "target_unreachable"}


def master_buses(buses: dict[str, np.ndarray], *, ceil_db: float = CEIL_DBTP, target: float = TARGET_LUFS,
                 backend: str = "auto") -> dict[str, Any]:
    """Pure in-memory linked-gain master over six stereo buses (no spec or filesystem I/O)."""
    missing = [name for name in BUSES if name not in buses]
    if missing:
        raise SchemaError(f"missing bus(es): {', '.join(missing)}")
    shapes = {buses[name].shape for name in BUSES}
    if len(shapes) != 1:
        raise SchemaError(f"all buses must share one (samples, 2) shape, got {sorted(shapes)}")
    shape = next(iter(shapes))
    if len(shape) != 2 or shape[1] != 2:
        raise SchemaError(f"buses must be 2-channel stereo arrays, got shape {shape}")
    mix = np.zeros(shape, dtype=np.float64)
    for name in BUSES:
        mix += buses[name]
    solved = solve_gain(mix, ceil_db=ceil_db, target=target, backend=backend)
    curve = solved["g"] * solved["a"]
    no_end = np.where(np.arange(len(mix)) < len(mix) - END_FADE, solved["a"], 1.0)
    reduction = gain_reduction(no_end, buses, solved["g"])
    stems = {name: buses[name] * curve[:, None] for name in BUSES}
    return {
        "master": mix * curve[:, None],
        "stems": stems,
        "curve": curve,
        "g": solved["g"],
        "a": solved["a"],
        "lufs": solved["lufs"],
        "flag": solved["flag"],
        "gain_reduction": reduction,
    }


# ---------------------------------------------------------------------------
# Deterministic WAV writers (no PEAK/timestamp chunks: outputs are digest-pinned)
# ---------------------------------------------------------------------------

def _write_bytes_atomic(path: Path, data: bytes) -> None:
    temp = path.with_name(path.name + ".tmp")
    try:
        with open(temp, "wb") as handle:
            handle.write(data)
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def _riff(path: Path, fmt: bytes, data: bytes, extra: bytes = b"") -> None:
    body = b"WAVE" + b"fmt " + struct.pack("<I", len(fmt)) + fmt + extra + b"data" + struct.pack("<I", len(data))
    pad = b"\x00" if len(data) % 2 else b""
    if len(body) + len(data) + len(pad) > 0xFFFFFFF0:
        raise SchemaError("audio too long for a RIFF container")
    temp = path.with_name(path.name + ".tmp")
    try:
        with open(temp, "wb") as handle:
            handle.write(b"RIFF" + struct.pack("<I", len(body) + len(data) + len(pad)) + body)
            handle.write(data)
            handle.write(pad)
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def write_float32(path: Path, signal: np.ndarray) -> None:
    fmt = struct.pack("<HHIIHHH", 3, 2, SR, SR * 8, 8, 32, 0)
    fact = b"fact" + struct.pack("<II", 4, len(signal))
    _riff(path, fmt, np.ascontiguousarray(signal, dtype="<f4").tobytes(), fact)


def write_pcm24(path: Path, signal: np.ndarray) -> None:
    """Dither-free 24-bit PCM: ``round(x * 2**23)``."""
    ints = np.clip(np.rint(signal * 8388608.0), -8388608, 8388607).astype("<i4")
    packed = np.ascontiguousarray(ints).reshape(-1, 1).view(np.uint8)[:, :3].tobytes()
    _riff(path, struct.pack("<HHIIHH", 1, 2, SR, SR * 6, 6, 24), packed)


# ---------------------------------------------------------------------------
# Master
# ---------------------------------------------------------------------------

def _timestamp(sample: int) -> str:
    seconds = sample / SR
    return f"{int(seconds // 60):02d}:{seconds % 60:06.3f}"


def _db(value: float) -> float:
    return 20.0 * math.log10(value) if value > 0 else -200.0


def gain_reduction(a: np.ndarray, buses: dict[str, np.ndarray], gain: float) -> dict[str, Any]:
    """Limiter depth, gated: <= 3 dB at the 99.5th percentile under dialogue, <= 8 dB anywhere."""
    reduction = -20.0 * np.log10(np.maximum(a, 1e-9))
    speaking = np.max(np.abs(buses["dialogue"]), axis=1) > 10 ** (-60 / 20)
    dialogue = float(np.percentile(reduction[speaking], 99.5)) if speaking.any() else 0.0
    at = int(np.argmax(reduction))
    worst = float(reduction[at])
    failures: list[tuple[str, float, int]] = []
    if dialogue > DIALOGUE_GR_DB:
        inside = np.where(speaking, reduction, -1.0)
        failures.append(("dialogue", dialogue, int(np.argmax(inside))))
    if worst > MAX_GR_DB:
        failures.append(("anywhere", worst, at))
    report: list[dict[str, Any]] = []
    for scope, depth, sample in failures:
        window = slice(max(0, sample - LOOKAHEAD), sample + LOOKAHEAD)
        loudest = max(BUSES, key=lambda b: float(np.max(np.abs(buses[b][window]), initial=0.0)))
        report.append({"scope": scope, "reduction_db": round(depth, 3), "at": _timestamp(sample),
                       "sample": sample, "loudest_stem": loudest})
    return {"dialogue_p995_db": round(dialogue, 4), "max_db": round(worst, 4), "failures": report,
            "input_gain_db": round(_db(gain), 4)}


def _aac_true_peak(master: Path, ffmpeg: str) -> float:
    from audio_tools.master import audit_loudness_ebur128

    with tempfile.TemporaryDirectory() as folder:
        encoded = Path(folder) / "probe.m4a"
        subprocess.run([ffmpeg, "-nostdin", "-v", "error", "-y", "-i", str(master), "-c:a", "aac",
                        "-b:a", AAC_BITRATE, str(encoded)], check=True, capture_output=True)
        return float(audit_loudness_ebur128(encoded)["true_peak_dbtp"])


def render_linked_master(spec: dict[str, Any], base_dir: Path | str, out_dir: Path | str, *, aac_check: bool = True,
                         backend: str = "auto", ffmpeg: str = "ffmpeg") -> dict[str, Any]:
    """Write ``master.wav``, ``stems/*.wav``, ``studio/master_gain.f32`` and the report.

    With ``aac_check`` the ceiling is lowered (at most three times) until the AAC
    encode of the master also stays at or below -1 dBTP, so the film reuses the
    identical ``master.wav``.
    """
    out = Path(out_dir)
    with take_guard():
        buses, takes, truncated = build_buses(spec, base_dir)
        mix = np.zeros_like(takes)
        for name in BUSES:
            mix += buses[name]
        (out / "stems").mkdir(parents=True, exist_ok=True)
        (out / "studio").mkdir(parents=True, exist_ok=True)

        from audio_tools.master import audit_loudness_ebur128

        # Solve on our BS.1770 meter, then hold the result to the delivery meters: FFmpeg's
        # loudness (which bins gating blocks, so it can differ on material sitting at the
        # relative gate) and the true peak after AAC encoding.
        ceil_db, target = CEIL_DBTP, TARGET_LUFS
        attempts: list[dict[str, Any]] = []
        for _ in range(5):
            solved = solve_gain(mix, ceil_db=ceil_db, target=target, backend=backend)
            curve = solved["g"] * solved["a"]
            write_pcm24(out / "master.wav", mix * curve[:, None])
            record: dict[str, Any] = {"ceil_db": round(ceil_db, 4), "target_lufs": round(target, 4)}
            attempts.append(record)
            retry = False
            if solved["flag"] is None:
                record["delivery_lufs"] = audit_loudness_ebur128(out / "master.wav")["integrated_lufs"]
                miss = TARGET_LUFS - record["delivery_lufs"]
                if abs(miss) > METER_TOLERANCE and abs(target + miss - TARGET_LUFS) <= MAX_METER_OFFSET_LU:
                    target, retry = target + miss, True
            if aac_check and not retry:
                record["aac_true_peak_dbtp"] = _aac_true_peak(out / "master.wav", ffmpeg)
                if record["aac_true_peak_dbtp"] > MAX_DBTP:
                    ceil_db -= (record["aac_true_peak_dbtp"] - MAX_DBTP) + 0.1
                    retry = True
            if not retry:
                break
        else:
            raise GateFailureError("the master did not meet the delivery meters in five passes",
                                   code="ERR_AAC_PEAK" if "aac_true_peak_dbtp" in attempts[-1] else "ERR_LOUDNESS",
                                   details={"attempts": attempts})

        # The closing fade is not limiting, so it is excluded from the reduction gates.
        reduction = gain_reduction(np.where(np.arange(len(mix)) < len(mix) - END_FADE, solved["a"], 1.0),
                                   buses, solved["g"])
        if reduction["failures"]:
            first = reduction["failures"][0]
            raise GateFailureError(
                f"limiter gain reduction {first['reduction_db']} dB at {first['at']} "
                f"(loudest stem: {first['loudest_stem']})", code="ERR_LIMITER_GR", details=reduction)
        if solved["flag"] == "target_unreachable":
            raise GateFailureError(f"cannot reach {TARGET_LUFS} LUFS under the peak ceiling "
                                   f"(got {solved['lufs']:.2f})", code="ERR_LOUDNESS", details=reduction)

        curve32 = curve.astype("<f4")
        _write_bytes_atomic(out / "studio" / "master_gain.f32", curve32.tobytes())
        for name in BUSES:
            write_float32(out / "stems" / f"{name}.wav", buses[name] * curve[:, None])

    files = ["master.wav", "studio/master_gain.f32"] + [f"stems/{name}.wav" for name in BUSES]
    report: dict[str, Any] = {
        "schema": SCHEMA_MASTER, "sample_rate": SR, "fps": list(spec["fps"]), "frames": spec["frames"],
        "samples": len(mix), "lufs": round(solved["lufs"], 4) if math.isfinite(solved["lufs"]) else None,
        "loudness_flag": solved["flag"], "ceil_db": round(ceil_db, 4), "attempts": attempts,
        "meter_offset_lu": round(target - TARGET_LUFS, 4),
        "limiter_backend": "numpy" if backend == "numpy" or _compiled() is None else "c99",
        "gain_reduction": reduction, "truncated_cues": truncated,
        "files": {rel: sha256_file(out / rel) for rel in files},
    }
    write_json_atomic(out / "linked_master.json", report, sort_keys=True)
    report["verification"] = verify_linked_master(spec, base_dir, out, ffmpeg=ffmpeg)
    if not report["verification"]["ok"]:
        failed = report["verification"]["failures"]
        code = ("ERR_LOUDNESS" if all(f.startswith("integrated loudness") for f in failed)
                else "ERR_TRUE_PEAK" if all(f.startswith("true peak") for f in failed) else "ERR_STEM_RESIDUAL")
        raise GateFailureError("linked master failed independent verification: " + "; ".join(failed), code=code,
                               details=report["verification"])
    return report


def verify_linked_master(spec: dict[str, Any], base_dir: Path | str, out_dir: Path | str, *,
                         ffmpeg: str | None = "ffmpeg") -> dict[str, Any]:
    """Re-read everything from disk and measure the gates; shares no state with the render."""
    import soundfile as sf

    from audio_tools.master import audit_loudness_ebur128

    out = Path(out_dir)
    samples = wire.samples_for(spec["frames"], tuple(spec["fps"]))
    failures: list[str] = []

    def load(rel: str) -> np.ndarray:
        data, rate = sf.read(str(safe_file(out, rel)), dtype="float64", always_2d=True)
        if rate != SR or data.shape != (samples, 2):
            failures.append(f"{rel}: expected {samples} stereo samples at {SR} Hz, got {data.shape} at {rate}")
        return data

    master = load("master.wav")
    stems = {name: load(f"stems/{name}.wav") for name in BUSES}
    curve = np.fromfile(safe_file(out, "studio/master_gain.f32"), dtype="<f4").astype(np.float64)
    if len(curve) != samples:
        failures.append(f"master gain curve length differs from the sample count ({len(curve)} != {samples})")
    if failures:
        return {"ok": False, "failures": failures}

    exact = np.zeros((samples, 2), dtype=np.float64)
    for name in BUSES:
        exact += stems[name]
    total = exact.astype(np.float32)
    pcm_residual = float(np.max(np.abs(master - exact)))
    if pcm_residual > PCM_RESIDUAL:
        failures.append(f"master.wav differs from the stem sum by {pcm_residual:.3g}")
    spread = float(np.std(exact))
    correlation = float(np.corrcoef(master.ravel(), exact.ravel())[0, 1]) if spread > 0 else 1.0
    if correlation < 0.99999:
        failures.append(f"master/stem correlation {correlation:.6f}")

    # Rebuild the pre-gain buses from the sources: the float master must be exactly their sum times G.
    buses, takes, _ = build_buses(spec, base_dir)
    mix = np.zeros((samples, 2), dtype=np.float64)
    for name in BUSES:
        mix += buses[name]
    float_residual = float(np.max(np.abs((mix * curve[:, None]).astype(np.float32) - total)))
    if float_residual > FLOAT_RESIDUAL:
        failures.append(f"float stems do not sum to the master ({float_residual:.3g})")

    outside = np.ones(samples, bool)
    for row in spec.get("bleeps", []):
        outside[row["start_sample"]:row["end_sample"]] = False
    audible = outside & (curve > 1e-6)
    recovered = stems["dialogue"][audible] / curve[audible, None]
    take_residual = float(np.max(np.abs(recovered - takes[audible]), initial=0.0))
    if take_residual > TAKE_RESIDUAL:
        failures.append(f"dialogue / G differs from the placed takes by {take_residual:.3g}")

    measured = audit_loudness_ebur128(out / "master.wav") if ffmpeg else None
    gated = samples >= MIN_LOUDNESS_SAMPLES and math.isfinite(integrated_loudness(mix))
    lufs: float | None = None
    peak_dbtp: float | None = None
    if measured is not None:
        lufs = measured["integrated_lufs"]
        peak_dbtp = measured["true_peak_dbtp"]
        if gated and not abs(lufs - TARGET_LUFS) <= 0.5:
            failures.append(f"integrated loudness {lufs} LUFS")
        if peak_dbtp > MAX_DBTP:
            failures.append(f"true peak {peak_dbtp} dBTP")
    return {"ok": not failures, "failures": failures, "float_residual": float_residual,
            "pcm_residual": pcm_residual, "take_residual": take_residual, "correlation": correlation,
            "lufs": lufs, "true_peak_dbtp": peak_dbtp,
            "loudness_gated": gated, "samples": samples}


# ---------------------------------------------------------------------------
# Mux and post-decode parity
# ---------------------------------------------------------------------------

def _frame_name(index: int) -> str:
    return f"frame_{index:06d}.png"


def mux_film(frames_dir: Path | str, master_wav: Path | str, output: Path | str, *, fps: tuple[int, int],
             frames: int, ffmpeg: str = "ffmpeg") -> Path:
    """Rational-rate BT.709 H.264 + 320k AAC. ``-shortest`` is never used."""
    folder, output = Path(frames_dir), Path(output)
    missing = [i for i in range(frames) if not (folder / _frame_name(i)).is_file()]
    if missing:
        raise GateFailureError(f"{len(missing)} frames missing, first {missing[0]}", code="ERR_FRAMES_MISSING")
    output.parent.mkdir(parents=True, exist_ok=True)
    partial = output.with_name(output.stem + ".partial.mp4")
    try:
        subprocess.run([
            ffmpeg, "-nostdin", "-v", "error", "-y", "-framerate", f"{fps[0]}/{fps[1]}", "-start_number", "0",
            "-i", str(folder / "frame_%06d.png"), "-i", str(master_wav), "-map", "0:v:0", "-map", "1:a:0",
            "-frames:v", str(frames), "-vf", "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p",
            "-c:v", "libx264", "-crf", "16", "-color_primaries", "bt709", "-color_trc", "bt709",
            "-colorspace", "bt709", "-color_range", "tv", "-c:a", "aac", "-b:a", AAC_BITRATE,
            "-movflags", "+faststart", str(partial),
        ], check=True, capture_output=True)
        os.replace(partial, output)
    finally:
        partial.unlink(missing_ok=True)
    return output


def _pipe(args: list[str]) -> bytes:
    return subprocess.run(args, check=True, capture_output=True).stdout


def _lag(reference: np.ndarray, decoded: np.ndarray, search: int = 4800) -> int:
    """Offset (samples, positive = late) maximising cross-correlation."""
    n = min(len(reference), len(decoded))
    a, b = reference[:n], decoded[:n]
    if not np.any(a) or not np.any(b):
        return 0
    size = 1 << int(math.ceil(math.log2(2 * n)))
    cross = np.fft.irfft(np.fft.rfft(b, size) * np.conj(np.fft.rfft(a, size)), size)
    search = min(search, n - 1)
    window = np.concatenate([cross[-search:], cross[:search + 1]])
    return int(np.argmax(window)) - search


def verify_av_parity(film: Path | str, frames_dir: Path | str, master_wav: Path | str, *, fps: tuple[int, int],
                     frames: int, cuts: list[int] | None = None, ffmpeg: str = "ffmpeg", ffprobe: str = "ffprobe",
                     max_frame_error: float = 6.0) -> dict[str, Any]:
    """Decode the delivered film and measure it against its sources (``studio-av-parity/v1``)."""
    import soundfile as sf
    from PIL import Image

    from audio_tools.master import audit_loudness_ebur128

    film = Path(film)
    if ffprobe == "ffprobe":
        vs = video_stream(ffprobe_json(film))
    else:
        import json

        data = json.loads(_pipe([ffprobe, "-v", "error", "-show_streams", "-show_format", "-of", "json", str(film)]))
        vs = video_stream(data)
    width, height = int(vs["width"]), int(vs["height"])
    raw_count = vs.get("nb_frames")
    if raw_count is not None and str(raw_count).isdigit():
        decoded_frames = int(raw_count)
    else:
        decoded_frames = int(_pipe([ffprobe, "-v", "error", "-count_frames", "-select_streams", "v:0",
                                    "-show_entries", "stream=nb_read_frames", "-of", "csv=p=0", str(film)]).strip())
    samples = wire.samples_for(frames, fps)

    checked = sorted({f for cut in (cuts or []) for f in (cut - 1, cut) if 0 <= f < frames} | {0, frames - 1})
    select = "+".join(f"eq(n\\,{f})" for f in checked)
    raw = _pipe([ffmpeg, "-nostdin", "-v", "error", "-i", str(film), "-vf",
                 f"select={select},scale=in_color_matrix=bt709:in_range=tv,format=rgb24", "-vsync", "0",
                 "-f", "rawvideo", "-"])
    size = width * height * 3
    mismatched: list[int] = []
    for position, frame in enumerate(checked):
        if (position + 1) * size > len(raw):
            mismatched.append(frame)
            continue
        got = np.frombuffer(raw, np.uint8, size, position * size).astype(np.float64)
        want = np.asarray(Image.open(Path(frames_dir) / _frame_name(frame)).convert("RGB"), np.float64).ravel()
        if want.size != size or float(np.mean(np.abs(got - want))) > max_frame_error:
            mismatched.append(frame)

    audio = np.frombuffer(_pipe([ffmpeg, "-nostdin", "-v", "error", "-i", str(film), "-map", "0:a:0",
                                 "-f", "f32le", "-ac", "2", "-ar", str(SR), "-"]), "<f4").reshape(-1, 2)
    master, _ = sf.read(str(master_wav), dtype="float64", always_2d=True)
    tail = audio[samples:]
    tail_db = _db(float(np.max(np.abs(tail)))) if len(tail) else -200.0
    lag = _lag(master.mean(axis=1), audio.astype(np.float64).mean(axis=1))
    peak = audit_loudness_ebur128(film)["true_peak_dbtp"]
    peak = peak if math.isfinite(peak) else -200.0

    report: dict[str, Any] = {
        "schema": wire.AV_PARITY_SCHEMA, "fps": [int(fps[0]), int(fps[1])], "frames_expected": frames,
        "frames_decoded": decoded_frames, "samples_expected": samples, "samples_decoded": int(len(audio)),
        "audio_tail_dbfs": round(tail_db, 3), "lag_samples": lag, "decoded_true_peak_dbtp": peak,
        "cut_frames_checked": checked, "cut_frames_mismatched": mismatched,
        "ok": bool(decoded_frames == frames and not mismatched and len(audio) >= samples and tail_db < -60.0
                   and abs(lag) <= MAX_LAG and peak <= MAX_DBTP and len(master) == samples),
    }
    wire.validate(wire.AV_PARITY_SCHEMA, report)
    return report


def master_from_file(spec_path: Path | str, base_dir: Path | str, out_dir: Path | str) -> dict[str, Any]:
    """CLI entry: ``audio mix --linked-gain``."""
    return render_linked_master(read_json_strict(spec_path), base_dir, out_dir)
