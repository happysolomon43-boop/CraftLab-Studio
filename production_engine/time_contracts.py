"""Rational frame clocks, half-open [start, end) timing, movie encoding, and PCM verification.

Absorbs coordination_worker.clock() and construction_timing.py with strict
0-indexed half-open [start, end) frame intervals (frame_count = end - start).
"""

from __future__ import annotations

import dataclasses
import hashlib
import math
import shutil
import subprocess
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR
from fractions import Fraction
from pathlib import Path
from typing import Any

from studio_core.io import (
    IntegrityError,
    SchemaError,
    audio_stream,
    ffprobe_json,
    read_json_strict,
    safe_file,
    sha256_file,
)
from studio_core.types import RationalFPS, fields, need, nonempty_text, parse_fps, token

MAX_CLOCK_FRAME = 1_000_000
MAX_CUTS = 1024


def validate_rational_fps(source: Any) -> RationalFPS:
    """Validate a rational FPS value or mapping containing an ``'fps'`` key."""
    raw = source["fps"] if isinstance(source, dict) and "fps" in source else source
    if isinstance(raw, bool):
        raise SchemaError(f"Boolean is not a valid FPS: {raw!r}")
    return parse_fps(raw)


@dataclasses.dataclass
class FrameClock:
    """Canonical 0-indexed half-open [start, end) timeline clock."""

    fps: RationalFPS
    start: int
    end: int
    cuts: list[dict[str, Any]] = dataclasses.field(default_factory=list)
    audio: dict[str, Any] | None = None
    vfr_pts: list[list[int]] | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.fps, RationalFPS):
            self.fps = parse_fps(self.fps)
        need(
            type(self.start) is int
            and type(self.end) is int
            and 0 <= self.start < self.end <= MAX_CLOCK_FRAME,
            f"Invalid half-open frame range [{self.start}, {self.end})",
        )

    @property
    def frame_count(self) -> int:
        return self.end - self.start

    @property
    def has_audio(self) -> bool:
        return self.audio is not None

    def _fps_compat(self) -> int | str:
        return self.fps.num if self.fps.den == 1 else self.fps.as_str()

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "fps": self._fps_compat(),
            "start": self.start,
            "end": self.end,
        }
        if self.cuts:
            out["cuts"] = list(self.cuts)
        if self.audio is not None:
            out["audio"] = dict(self.audio)
        if self.vfr_pts is not None:
            out["vfr_pts"] = [list(row) for row in self.vfr_pts]
        return out

    def __getitem__(self, key: str) -> Any:
        if key == "fps":
            return self._fps_compat()
        if key == "start":
            return self.start
        if key == "end":
            return self.end
        if key == "cuts":
            return self.cuts
        if key == "audio":
            if self.audio is None:
                raise KeyError("audio")
            return self.audio
        if key == "vfr_pts":
            if self.vfr_pts is None:
                raise KeyError("vfr_pts")
            return self.vfr_pts
        raise KeyError(key)

    def __contains__(self, key: object) -> bool:
        if key in ("fps", "start", "end"):
            return True
        if key == "cuts":
            return bool(self.cuts)
        if key == "audio":
            return self.audio is not None
        if key == "vfr_pts":
            return self.vfr_pts is not None
        return False

    def get(self, key: str, default: Any = None) -> Any:
        if key in self:
            return self[key]
        return default

    def __eq__(self, other: object) -> bool:
        if isinstance(other, FrameClock):
            return (
                self.fps == other.fps
                and self.start == other.start
                and self.end == other.end
                and self.cuts == other.cuts
                and self.audio == other.audio
                and self.vfr_pts == other.vfr_pts
            )
        if isinstance(other, dict):
            return self.to_dict() == other
        return NotImplemented


def _check_num(val: Any, lo: float, hi: float, label: str = "number") -> float:
    need(
        type(val) in (int, float) and math.isfinite(val) and lo <= val <= hi,
        f"{label}: number outside {lo}..{hi}: {val!r}",
    )
    return float(val)


def dialogue_evidence(clock: FrameClock | dict[str, Any], root: Path | str) -> dict[str, Any] | None:
    """Bind supplied, reviewed transcription segments to the half-open scene clock."""
    audio = clock["audio"] if "audio" in clock else None
    if not audio or "transcript" not in audio:
        return None
    root_path = Path(root)
    tpath = safe_file(root_path, audio["transcript"])
    doc = read_json_strict(tpath)
    fields(doc, ("schema", "audio_sha256", "segments"), ("provenance",), label="dialogue evidence")
    need(doc["schema"] == "craft-dialogue/1", "Unknown dialogue schema")
    apath = safe_file(root_path, audio["path"])
    actual = sha256_file(apath)
    need(actual == doc["audio_sha256"], "Dialogue transcript belongs to different audio bytes")
    segments = doc["segments"]
    need(isinstance(segments, list) and 1 <= len(segments) <= 10000, "Invalid dialogue segments")

    fps = parse_fps(clock["fps"]).as_fraction()
    start = clock["start"]
    end = clock["end"]
    origin = audio["start_frame"]
    prev = Decimal(0)
    out: list[dict[str, Any]] = []
    for i, seg in enumerate(segments):
        fields(seg, ("start_seconds", "end_seconds", "text"), label="dialogue segment")
        _check_num(seg["start_seconds"], 0, 100000, "start_seconds")
        _check_num(seg["end_seconds"], 0, 100000, "end_seconds")
        a = Decimal(str(seg["start_seconds"]))
        b = Decimal(str(seg["end_seconds"]))
        need(prev <= a < b, "Dialogue segments must be ordered and non-overlapping")
        prev = b
        a_frac = Fraction(a)
        b_frac = Fraction(b)
        lo = origin + math.floor(a_frac * fps)
        hi = origin + math.ceil(b_frac * fps)
        need(
            start <= lo < hi <= end,
            "Dialogue exceeds production clock; trim or extend deliberately",
        )
        out.append(
            {
                "index": i,
                "start_frame": lo,
                "end_frame_exclusive": hi,
                "text": nonempty_text(seg["text"], "dialogue text"),
                "start_seconds": seg["start_seconds"],
                "end_seconds": seg["end_seconds"],
            }
        )
    return {
        "audio_sha256": actual,
        "transcript_sha256": sha256_file(tpath),
        "segments": out,
        "basis": "supplied timestamped transcript; speech accuracy requires review",
    }


def validate_clock(raw: dict[str, Any], cameras: dict[str, Any] | set[str], root: Path | str) -> FrameClock:
    """Validate a raw timeline dictionary into a 0-indexed half-open FrameClock."""
    fields(raw, ("fps", "start", "end"), ("cuts", "audio", "vfr_pts"), label="timeline")
    fps = parse_fps(raw["fps"])
    f0, f1 = raw["start"], raw["end"]
    need(
        type(f0) is int and type(f1) is int and 0 <= f0 < f1 <= MAX_CLOCK_FRAME,
        f"Invalid half-open timeline [{f0}, {f1}); require 0 <= start < end <= {MAX_CLOCK_FRAME}",
    )
    cuts = raw.get("cuts", [])
    need(isinstance(cuts, list) and len(cuts) <= MAX_CUTS, "Invalid cuts")
    last = f0 - 1
    validated_cuts: list[dict[str, Any]] = []
    for cut in cuts:
        fields(cut, ("frame", "camera"), label="cut")
        frame = cut["frame"]
        need(
            type(frame) is int and f0 <= frame < f1 and frame > last and cut["camera"] in cameras,
            "Invalid camera cut",
        )
        last = frame
        validated_cuts.append({"frame": frame, "camera": cut["camera"]})
    if validated_cuts:
        need(validated_cuts[0]["frame"] == f0, "Cuts must start at the first frame")

    audio_val: dict[str, Any] | None = None
    if "audio" in raw and raw["audio"] is not None:
        a = fields(raw["audio"], ("path", "start_frame"), ("transcript",), label="audio")
        safe_file(root, a["path"])
        need(
            type(a["start_frame"]) is int and f0 <= a["start_frame"] < f1,
            "Audio starts outside scene clock",
        )
        audio_val = dict(a)

    vfr_val: list[list[int]] | None = None
    if "vfr_pts" in raw and raw["vfr_pts"] is not None:
        pts_rows = raw["vfr_pts"]
        need(isinstance(pts_rows, list) and len(pts_rows) <= MAX_CLOCK_FRAME, "Invalid vfr_pts")
        vfr_val = []
        for row in pts_rows:
            need(
                isinstance(row, list)
                and len(row) in (3, 5)
                and all(type(v) is int for v in row)
                and row[2] > 0,
                "vfr_pts entries must be [frame_idx, pts_num, pts_den] or 5-int with duration",
            )
            if len(row) == 5:
                need(row[4] > 0, "vfr_pts duration_den must be positive")
            vfr_val.append(list(row))

    fc = FrameClock(fps=fps, start=f0, end=f1, cuts=validated_cuts, audio=audio_val, vfr_pts=vfr_val)
    dialogue_evidence(fc, root)
    return fc


def camera_at(clock: FrameClock | dict[str, Any], cameras: dict[str, Any] | list[str], frame: int) -> str:
    """Return active camera ID for a frame inside half-open [start, end)."""
    start, end = clock["start"], clock["end"]
    need(type(frame) is int and start <= frame < end, "Frame outside canonical clock")
    name = next(iter(cameras))
    for cut in clock.get("cuts", []):
        if cut["frame"] <= frame:
            name = cut["camera"]
    return name


def encode_movie(
    clock: FrameClock | dict[str, Any],
    frames_dir: Path | str,
    root: Path | str,
    dest: Path | str,
    ffmpeg: str | None = None,
) -> dict[str, Any]:
    """Encode PNG frame sequence on half-open [start, end) clock to H.264 MP4."""
    exe = ffmpeg or shutil.which("ffmpeg")
    need(bool(exe), "FFmpeg unavailable; preserve PNG sequence instead")
    dest_path = Path(dest)
    need(not dest_path.exists(), "Movie already exists")
    frames_path = Path(frames_dir)
    start, end = clock["start"], clock["end"]
    n = end - start
    fps = parse_fps(clock["fps"])
    fps_float = fps.to_float()
    args: list[Any] = [
        exe,
        "-v",
        "error",
        "-n",
        "-framerate",
        fps.as_str(),
        "-start_number",
        str(start),
        "-i",
        str(frames_path / "frame_%06d.png"),
    ]
    audio = clock["audio"] if "audio" in clock else None
    if audio:
        delay = round((audio["start_frame"] - start) * 1000.0 / fps_float)
        args += [
            "-i",
            str(safe_file(root, audio["path"])),
            "-filter_complex",
            f"[1:a]adelay={delay}:all=1,apad[a]",
            "-map",
            "0:v:0",
            "-map",
            "[a]",
            "-c:a",
            "aac",
        ]
    else:
        args += ["-map", "0:v:0"]
    args += [
        "-frames:v",
        str(n),
        "-t",
        f"{n / fps_float:.9f}",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-movflags",
        "+faststart",
        str(dest_path),
    ]
    subprocess.run(args, check=True, timeout=600)
    need(dest_path.is_file() and dest_path.stat().st_size > 0, "Movie encoding produced no output")
    return {
        "frames": n,
        "fps": fps.num if fps.den == 1 else fps.as_str(),
        "duration_seconds": n / fps_float,
        "sha256": sha256_file(dest_path),
        "audio_offset_seconds": (audio["start_frame"] - start) / fps_float if audio else None,
    }


encode = encode_movie


def verify_decoded_pcm(
    media_path: Path | str,
    expected_rate: int = 48000,
    expected_channels: int = 2,
    *,
    expected_samples: int | None = None,
    tolerance_samples: int = 0,
    ffmpeg: str | None = None,
) -> dict[str, Any]:
    """Decode audio stream to raw f32le PCM and verify sample rate, channels, and sample drift."""
    need(tolerance_samples >= 0, "tolerance_samples must be non-negative")
    p = Path(media_path)
    info = ffprobe_json(p)
    astream = audio_stream(info)
    need(astream is not None, f"No audio stream found in {p}")
    actual_rate = int(astream.get("sample_rate") or 0)
    actual_channels = int(astream.get("channels") or 0)
    need(
        actual_rate == expected_rate,
        f"Audio sample rate mismatch: expected {expected_rate}, got {actual_rate}",
    )
    need(
        actual_channels == expected_channels,
        f"Audio channel count mismatch: expected {expected_channels}, got {actual_channels}",
    )

    exe = ffmpeg or shutil.which("ffmpeg")
    need(bool(exe), "FFmpeg unavailable for PCM verification")
    proc = subprocess.run(
        [
            exe,
            "-nostdin",
            "-v",
            "error",
            "-i",
            str(p),
            "-map",
            "0:a:0",
            "-acodec",
            "pcm_f32le",
            "-f",
            "f32le",
            "pipe:1",
        ],
        capture_output=True,
        check=True,
    )
    raw = proc.stdout
    bytes_per_frame = 4 * actual_channels
    need(len(raw) % bytes_per_frame == 0, "Decoded PCM stream truncated mid-sample")
    decoded_samples = len(raw) // bytes_per_frame
    if expected_samples is None:
        nb_ts = astream.get("duration_ts")
        if nb_ts is not None and astream.get("time_base"):
            tb = Fraction(str(astream["time_base"]))
            expected_samples = round(Fraction(int(nb_ts), 1) * tb * expected_rate)
        elif astream.get("duration") is not None:
            expected_samples = round(Decimal(str(astream["duration"])) * expected_rate)
        else:
            expected_samples = decoded_samples
    drift = decoded_samples - expected_samples
    passed = abs(drift) <= tolerance_samples
    return {
        "sample_rate": actual_rate,
        "channels": actual_channels,
        "decoded_samples": decoded_samples,
        "expected_samples": expected_samples,
        "drift_samples": drift,
        "tolerance_samples": tolerance_samples,
        "pcm_sha256": hashlib.sha256(raw).hexdigest(),
        "passed": passed,
    }


def clock_sha256(value: dict[str, Any]) -> str:
    """The identity of an authoritative clock: rate, length and every segment boundary."""
    rate = parse_fps(value["fps"])
    return token({"fps": rate.as_str(), "total_frames": value["total_frames"],
                  "segments": [[s["shot_id"], s["start_frame"], s["end_frame"]] for s in value["segments"]]})


def clock(d: Path | str, mode: str) -> dict[str, Any]:
    """Return authoritative production segment clock (absorbed from coordination_worker.clock)."""
    proj = Path(d)
    if mode == "reference":
        meta = read_json_strict(proj / "reference.json")
        fps_val = parse_fps(meta["fps"] if "fps" in meta else 30)
        segs = [
            {
                "shot_id": s["id"],
                "start_frame": s["start_frame"],
                "end_frame": s["end_frame"],
            }
            for s in meta["shots"]
        ]
        need(
            bool(segs) and segs[-1]["end_frame"] == meta["total_frames"],
            "Reference clock mismatch",
        )
        fps_out: int | str = fps_val.num if fps_val.den == 1 else fps_val.as_str()
    else:
        from . import workflow

        fps_raw, segs = workflow.script_clock(proj)
        fps_val = parse_fps(fps_raw)
        fps_out = fps_val.num if fps_val.den == 1 else fps_val.as_str()

    need(
        segs
        and segs[0]["start_frame"] == 0
        and all(x["end_frame"] > x["start_frame"] for x in segs)
        and all(x["end_frame"] == y["start_frame"] for x, y in zip(segs, segs[1:])),
        "Invalid production clock",
    )
    return {"fps": fps_out, "total_frames": segs[-1]["end_frame"], "segments": segs}


def exact_audio_samples(total_frames: int, fps: Any, sample_rate: int = 48000) -> int:
    """Compute exact integer audio sample count from rational FPS: int(Fraction(total_frames * sample_rate, 1) / fps).

    Rounding contract: floor/truncate towards zero via ``int(Fraction(...))`` matching
    ``int(Fraction(total_frames * 48000, fps))`` for non-integer NTSC rates such as ``24000/1001``.
    """
    need(type(total_frames) is int and total_frames >= 0, f"total_frames must be non-negative int: {total_frames!r}")
    need(type(sample_rate) is int and sample_rate > 0, f"sample_rate must be positive int: {sample_rate!r}")
    fps_frac = parse_fps(fps).as_fraction()
    return int(Fraction(total_frames * sample_rate, 1) / fps_frac)


@dataclasses.dataclass(frozen=True)
class TimebaseContract:
    """Single authoritative rational timebase contract for shots, EDLs, and 48 kHz audio."""

    fps_num: int
    fps_den: int
    total_frames: int
    start_frame: int = 0
    sample_rate: int = 48000

    def __post_init__(self) -> None:
        need(
            type(self.fps_num) is int and self.fps_num > 0 and type(self.fps_den) is int and self.fps_den > 0,
            f"Invalid rational fps {self.fps_num}/{self.fps_den}",
        )
        need(
            type(self.start_frame) is int and 0 <= self.start_frame <= MAX_CLOCK_FRAME,
            f"Invalid start_frame: {self.start_frame!r}",
        )
        need(
            type(self.total_frames) is int and 0 < self.total_frames <= MAX_CLOCK_FRAME,
            f"Invalid total_frames: {self.total_frames!r}",
        )
        need(
            type(self.sample_rate) is int and self.sample_rate > 0,
            f"Invalid sample_rate: {self.sample_rate!r}",
        )
        # Normalize reduced rational representation for canonical equivalence.
        reduced = Fraction(self.fps_num, self.fps_den)
        object.__setattr__(self, "fps_num", reduced.numerator)
        object.__setattr__(self, "fps_den", reduced.denominator)

    def fps_fraction(self) -> Fraction:
        return Fraction(self.fps_num, self.fps_den)

    def rational_fps(self) -> RationalFPS:
        return RationalFPS(self.fps_num, self.fps_den)

    @property
    def end_frame(self) -> int:
        return self.start_frame + self.total_frames

    def audio_sample_count(self, sample_rate: int | None = None) -> int:
        sr = self.sample_rate if sample_rate is None else sample_rate
        return exact_audio_samples(self.total_frames, self.fps_fraction(), sr)

    def frame_to_sample(self, frame: int, sample_rate: int | None = None) -> int:
        need(type(frame) is int and frame >= 0, f"frame must be non-negative int: {frame!r}")
        sr = self.sample_rate if sample_rate is None else sample_rate
        need(type(sr) is int and sr > 0, f"sample_rate must be positive int: {sr!r}")
        return int(Fraction(frame * sr, 1) / self.fps_fraction())

    def p02_inclusive_range(self) -> tuple[int, int]:
        """Map half-open [start_frame, end_frame) to P02 inclusive [start, end - 1]."""
        return (self.start_frame, self.end_frame - 1)

    def blender_1based_range(self) -> tuple[int, int]:
        """Map half-open [start_frame, end_frame) to legacy Blender 1-based inclusive [start + 1, end]."""
        return (self.start_frame + 1, self.end_frame)

    def to_dict(self) -> dict[str, Any]:
        return {
            "fps_num": self.fps_num,
            "fps_den": self.fps_den,
            "total_frames": self.total_frames,
            "start_frame": self.start_frame,
            "sample_rate": self.sample_rate,
        }

    @classmethod
    def from_dict(cls, doc: dict[str, Any]) -> "TimebaseContract":
        need(isinstance(doc, dict), "TimebaseContract must be an object")
        total = doc["total_frames"]
        start = doc.get("start_frame", 0)
        sr = doc.get("sample_rate", 48000)
        if "fps_num" in doc and "fps_den" in doc:
            return cls(
                fps_num=doc["fps_num"],
                fps_den=doc["fps_den"],
                total_frames=total,
                start_frame=start,
                sample_rate=sr,
            )
        fps = parse_fps(doc["fps"])
        return cls(
            fps_num=fps.num,
            fps_den=fps.den,
            total_frames=total,
            start_frame=start,
            sample_rate=sr,
        )

