"""Unified rational-clock editorial, EDL v1 compiler, streaming disk-backed compositor, and continuity audits.

Consolidates:
  - director_engine/creative/sequence.py
  - director_engine/creative/editorial.py
  - director_engine/creative/media.py
  - director_engine/creative/policy.py
  - director_engine/creative/audio_edit.py
  - director_engine/creative/compositing.py
  - director_engine/continuity.py

Lifts legacy 240-shot, 240-frame window, and 1e9-pixel caps via a disk-backed
ring buffer bounded at <= 256 MB RAM, piped to FFmpeg with explicit rational
frame rate and BT.709 color tags.
"""

from __future__ import annotations

from fractions import Fraction
import math
from pathlib import Path
import shutil
import subprocess
import tempfile
from typing import Any, Callable, Sequence
import wave

import cv2
import numpy as np
from scipy.spatial import Delaunay, QhullError

from cinematic_engine import camera as cine_camera
from look_engine import color as look_color
from production_engine.time_contracts import TimebaseContract, exact_audio_samples
from production_engine.verify.audit import video_report
from reference_engine.common import ROOT, digest, probe, read, run, write
from reference_engine.render import audio_hash, audio_stream, stream_start, video_stream
from studio_core.types import array, fields, ident, integer, need, number, parse_fps, text

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

EDL_SCHEMA = "edl/v1"
TRACK_KINDS = ("video", "2d_card", "2d5_plane", "3d_render", "caption", "audio")
CUTS = {"cut", "match_cut", "reaction_cut", "motivated_cut"}
FADES = {"fade_black", "fade_white"}
OVERLAPS = {"dissolve", "wipe_left", "wipe_right", "wipe_up", "wipe_down", "wipe_radial", "morph"}
MAX_SHOTS = 10_000
MAX_RETIMES = 256
MAX_VISUAL_EDITS = 256
MAX_WINDOW_FRAMES = 100_000
RING_BUFFER_MAX_BYTES = 256 * 1024 * 1024  # 256 MiB RAM ceiling for streaming window buffers
SR = 48000

_BT709_FFMPEG_ARGS = (
    "-vf",
    "scale=out_color_matrix=bt709",
    "-colorspace",
    "bt709",
    "-color_primaries",
    "bt709",
    "-color_trc",
    "bt709",
)


# ---------------------------------------------------------------------------
# Disk-Backed Bounded Ring Buffer (<= 256 MB RAM)
# ---------------------------------------------------------------------------


class DiskRingBuffer:
    """Disk-backed ``uint8`` BGR frame buffer supporting arbitrary-length windows under a hard RAM cap."""

    def __init__(
        self,
        num_frames: int,
        height: int,
        width: int,
        *,
        channels: int = 3,
        tmp_dir: Path | str | None = None,
        max_ram_bytes: int = RING_BUFFER_MAX_BYTES,
    ) -> None:
        if num_frames <= 0 or height <= 0 or width <= 0 or channels <= 0:
            raise ValueError(f"Invalid ring buffer shape: ({num_frames}, {height}, {width}, {channels})")
        if max_ram_bytes <= 0:
            raise ValueError("max_ram_bytes must be positive")
        self.num_frames = int(num_frames)
        self.height = int(height)
        self.width = int(width)
        self.channels = int(channels)
        self.frame_bytes = self.height * self.width * self.channels
        self.total_bytes = self.num_frames * self.frame_bytes
        self.max_ram_bytes = int(max_ram_bytes)
        self._owns_dir = tmp_dir is None
        self._dir = Path(tempfile.mkdtemp(prefix="edl_ring_")) if self._owns_dir else Path(tmp_dir)
        self.path = self._dir / "window.dat"
        self._mm = np.memmap(
            self.path,
            dtype=np.uint8,
            mode="w+",
            shape=(self.num_frames, self.height, self.width, self.channels),
        )
        # Active page-cache flush budget (flush after writing ~16 MiB so RSS stays well below 256 MiB)
        self._flush_interval = max(1, (16 * 1024 * 1024) // max(1, self.frame_bytes))
        self._written = 0

    def __len__(self) -> int:
        return self.num_frames

    def __setitem__(self, index: int, frame: np.ndarray) -> None:
        self._mm[index] = frame
        self._written += 1
        if self._written % self._flush_interval == 0:
            self._mm.flush()

    def __getitem__(self, index: int | slice) -> np.ndarray:
        return self._mm[index]

    def close(self) -> None:
        if getattr(self, "_mm", None) is not None:
            try:
                self._mm.flush()
            except Exception:
                pass
            self._mm = None
        if self.path.exists():
            self.path.unlink(missing_ok=True)
        if self._owns_dir and self._dir.exists():
            shutil.rmtree(self._dir, ignore_errors=True)

    def __enter__(self) -> "DiskRingBuffer":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()


# ---------------------------------------------------------------------------
# Reference Editorial Policy (folded from policy.py)
# ---------------------------------------------------------------------------


def get_policy(d: Path | str) -> dict[str, Any]:
    d = Path(d)
    p = d / "editorial_policy.json"
    if not p.is_file():
        return {"reference": "faithful"}
    doc = read(p)
    fields(doc, ("reference", "source_sha256", "authorization"), label="editorial policy")
    need(doc["reference"] == "visual_recut", "unknown reference policy")
    text(doc["authorization"], "user authorization")
    meta = read(d / "reference.json")
    need(doc["source_sha256"] == meta["sha256"] == digest(d / meta["reference"]), "editorial policy source changed")
    return doc


def authorize_policy(d: Path | str, reason: str) -> dict[str, Any]:
    from production_engine import workflow

    d = Path(d)
    text(reason, "user authorization")
    with workflow.lock(d):
        need(workflow.mode(d) == "reference", "visual recut policy requires reference mode")
        need(
            not any((d / f).exists() for f in ("creative_direction.json", "preview_manifest.json", "approval.json", "final_manifest.json")),
            "authorize visual recut before creative direction or preview",
        )
        ref = read(d / "reference.json")
        need(digest(d / ref["reference"]) == ref["sha256"], "reference changed")
        doc = {"reference": "visual_recut", "source_sha256": ref["sha256"], "authorization": reason}
        write(d / "editorial_policy.json", doc)
        return doc


# Compatibility aliases
get = get_policy
authorize = authorize_policy


# ---------------------------------------------------------------------------
# Immutable Editorial Media Registry (folded from media.py)
# ---------------------------------------------------------------------------


def media_directory(d: Path | str) -> Path:
    return Path(d) / "editorial_media"


def catalog_media(d: Path | str) -> list[dict[str, Any]]:
    root = media_directory(d)
    out: list[dict[str, Any]] = []
    if not root.is_dir():
        return out
    for p in sorted(root.iterdir()):
        if not p.is_dir() or p.name.startswith("."):
            continue
        need(not p.is_symlink() and ident(p.name) == p.name, "invalid editorial media identity")
        doc = read(p / "media.json")
        need(doc["id"] == p.name and doc["kind"] in ("video", "audio"), "invalid editorial media manifest")
        f = p / ("video.mp4" if doc["kind"] == "video" else "audio.wav")
        need(f.is_file() and not f.is_symlink() and digest(f) == doc["sha256"], "editorial media changed: " + p.name)
        out.append(doc)
    return out


def media_file(d: Path | str, doc: dict[str, Any]) -> Path:
    name = ident(doc["id"])
    p = media_directory(d) / name / ("video.mp4" if doc["kind"] == "video" else "audio.wav")
    need(
        p.is_file()
        and not p.is_symlink()
        and p.resolve().is_relative_to(media_directory(d).resolve())
        and digest(p) == doc["sha256"],
        "editorial media changed: " + name,
    )
    return p


def register_media(
    d: Path | str,
    name: str,
    source: Path | str,
    kind: str,
    authorization: str,
    *,
    fps: Any = None,
) -> dict[str, Any]:
    from production_engine import workflow

    d = Path(d)
    source = Path(source).resolve()
    ident(name)
    text(authorization, "media rights and authorization")
    need(kind in ("video", "audio"), "choose video or audio")
    need(source.is_file() and source.stat().st_size <= 2_000_000_000, "missing or oversized local media")
    with workflow.lock(d):
        need(
            not any(
                (d / f).exists()
                for f in ("creative_direction.json", "preview_manifest.json", "script_preview_manifest.json", "approval.json", "script_approval.json")
            ),
            "register media before compiling creative direction",
        )
        mode = workflow.mode(d)
        need(kind != "audio" or mode != "reference", "reference soundtrack is protected")
        if fps is None:
            if (d / "project_snapshot.json").is_file():
                fps = read(d / "project_snapshot.json").get("active_fps")
            elif mode == "reference" and (d / "reference.json").is_file():
                fps = read(d / "reference.json").get("fps")
            else:
                try:
                    fps = workflow.script_clock(d)[0]
                except Exception:
                    fps = None
        fps_val = parse_fps(fps if fps is not None else 24)
        fps_out: int | str = fps_val.num if fps_val.den == 1 else fps_val.as_str()
        root = media_directory(d)
        root.mkdir(exist_ok=True)
        target = root / name
        need(not target.exists(), "editorial media identity already exists")
        source_hash = digest(source)
        info = probe(source)
        stream = next(
            (x for x in info["streams"] if x["codec_type"] == kind and not x.get("disposition", {}).get("attached_pic")),
            None,
        )
        need(stream is not None, "media stream missing")
        duration = float(stream.get("duration") or info["format"].get("duration") or 0)
        need(0 < duration <= 3600, "media duration must be positive and at most one hour")
        with tempfile.TemporaryDirectory(prefix=".media_", dir=root) as tmp:
            p = Path(tmp)
            doc: dict[str, Any] = {"id": name, "kind": kind, "authorization": authorization, "source_sha256": source_hash}
            if kind == "video":
                w, h = int(stream["width"]), int(stream["height"])
                need(2 <= max(w, h) <= 7680 and 2 <= min(w, h) <= 4320 and w * h <= 7680 * 4320, "unsupported editorial video dimensions")
                dest = p / "video.mp4"
                run(
                    [
                        "ffmpeg", "-v", "error", "-xerror", "-y", "-i", source,
                        "-map", f"0:{stream['index']}", "-an",
                        "-vf", f"fps={fps_val.as_str()},scale=trunc(iw/2)*2:trunc(ih/2)*2:out_color_matrix=bt709,setsar=1",
                        "-c:v", "libx264", "-threads", "2", "-crf", "15", "-pix_fmt", "yuv420p",
                        "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
                        dest,
                    ],
                    capture_output=True,
                )
                r = video_report(dest)
                need(parse_fps(r["fps"]) == fps_val and not r["audio_present"] and r["frames"] > 0, "editorial video normalization failed")
                doc.update(frames=r["frames"], fps=fps_out, size=r["size"])
            else:
                dest = p / "audio.wav"
                run(
                    ["ffmpeg", "-v", "error", "-xerror", "-y", "-i", source, "-map", f"0:{stream['index']}", "-vn", "-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le", dest],
                    capture_output=True,
                )
                with wave.open(str(dest), "rb") as f:
                    need(f.getframerate() == 48000 and f.getnchannels() == 2 and f.getsampwidth() == 2 and f.getnframes() > 0, "audio normalization failed")
                    doc.update(samples=f.getnframes(), rate=48000, channels=2)
            need(digest(source) == source_hash, "source changed during registration")
            doc["sha256"] = digest(dest)
            write(p / "media.json", doc)
            p.rename(target)
        return doc


def range_ref(row: dict[str, Any], n: int, ctx: dict[str, Any]) -> dict[str, Any]:
    fields(row, ("asset", "start_frame"), label="render handle")
    m = next((m for m in ctx.get("editorial_media", []) if m["id"] == row["asset"] and m["kind"] == "video"), None)
    need(m is not None, "unknown registered visual handle")
    need(parse_fps(m["fps"]) == parse_fps(ctx["clock"]["fps"]), "handle frame rate differs from production")
    integer(row["start_frame"], 0, m["frames"] - n, "render handle start")
    return {**row, "sha256": m["sha256"], "kind": "video", "id": m["id"], "size": m["size"], "fps": m["fps"], "frames": m["frames"]}


# Compatibility aliases
directory = media_directory
catalog = catalog_media
file = media_file
register = register_media


# ---------------------------------------------------------------------------
# Audio Bridges (folded from audio_edit.py)
# ---------------------------------------------------------------------------


def audio_bridge_assets() -> dict[str, Path]:
    return {p.stem: p for p in sorted((ROOT / "assets/sfx").glob("*.wav")) if p.is_file()}


def compile_bridges(score: dict[str, Any], ctx: dict[str, Any]) -> list[dict[str, Any]]:
    rows = array(score.get("audio_bridges", []), 512, "audio bridges")
    need(not rows or ctx["mode"] != "reference", "reference soundtrack cannot be redesigned")
    n = exact_audio_samples(ctx["clock"]["total_frames"], ctx["clock"]["fps"], SR)
    out: list[dict[str, Any]] = []
    cat = audio_bridge_assets()
    for t in rows:
        fields(t, ("asset", "start_sample", "source_start_sample", "samples", "gain", "fade_in", "fade_out", "reason"), ("pan",), label="audio bridge")
        text(t["reason"])
        m = next((m for m in ctx.get("editorial_media", []) if m["id"] == t["asset"] and m["kind"] == "audio"), None)
        need(m is not None or t["asset"] in cat, "unknown audio bridge asset")
        a = integer(t["start_sample"], 0, n - 1, "bridge start")
        length = integer(t["samples"], 1, n - a, "bridge length")
        offset = integer(t["source_start_sample"], 0, SR * 36000, "bridge source start")
        number(t["gain"], 0, 1, "bridge gain")
        i = integer(t["fade_in"], 0, length, "fade in samples")
        j = integer(t["fade_out"], 0, length, "fade out samples")
        need(i + j <= length, "audio fades overlap")
        if "pan" in t:
            number(t["pan"], -1, 1, "bridge pan")
        if m:
            count = m["samples"]
            h = m["sha256"]
        else:
            p = cat[t["asset"]]
            with wave.open(str(p), "rb") as w:
                count = (w.getnframes() * SR) // w.getframerate()
            h = digest(p)
        need(offset + length <= count, "bridge exceeds real source samples")
        out.append({**t, "asset_sha256": h, **({"media": m} if m else {})})
    need(sum(x["samples"] for x in out) <= SR * 3600 * 4, "audio edit sample budget exceeded")
    return out


def mix_bridges(
    rows: Sequence[dict[str, Any]],
    n: int,
    load: Callable[[str], np.ndarray] | None,
    project: Path | str | None = None,
) -> np.ndarray:
    out = np.zeros((n, 2), np.float32)
    cat = audio_bridge_assets()
    for t in rows:
        if "media" in t:
            need(project is not None, "registered audio requires a project")
            p = media_file(project, t["media"])
            with wave.open(str(p), "rb") as w:
                need(w.getframerate() == SR and w.getnchannels() == 2 and w.getsampwidth() == 2, "registered audio format changed")
                w.setpos(t["source_start_sample"])
                raw = w.readframes(t["samples"])
            x = np.frombuffer(raw, dtype="<i2").reshape(-1, 2).astype(np.float32) / 32768.0
        else:
            p = cat[t["asset"]]
            need(digest(p) == t["asset_sha256"], "audio bridge asset changed")
            if load is None:
                import soundfile as sf

                arr, sr = sf.read(p, dtype="float32", always_2d=True)
                if sr != SR:
                    from scipy.signal import resample_poly

                    g = math.gcd(SR, sr)
                    arr = resample_poly(arr, SR // g, sr // g, axis=0).astype(np.float32)
                src = arr.mean(axis=1)
            else:
                src = load(str(p))
            s = t["source_start_sample"]
            x = np.repeat(src[s : s + t["samples"], None], 2, axis=1)
        a = t["start_sample"]
        z = a + t["samples"]
        need(0 <= a < z <= n and len(x) == t["samples"], "bridge exceeds source or mix clock")
        x = x.copy() * t["gain"]
        i = t["fade_in"]
        j = t["fade_out"]
        pan = t.get("pan", 0.0)
        # Equal-power pan when pan is non-zero; keep unity center (legacy stereo bridge exactness)
        if abs(pan) > 1e-9:
            angle = (max(-1.0, min(1.0, float(pan))) + 1.0) * math.pi / 4.0
            scale = math.sqrt(2.0)
            x[:, 0] *= min(1.0, math.cos(angle) * scale)
            x[:, 1] *= min(1.0, math.sin(angle) * scale)
        if i:
            x[:i] *= np.linspace(0, 1, i)[:, None] if i > 1 else 0
        if j:
            x[-j:] *= np.linspace(1, 0, j)[:, None] if j > 1 else 0
        out[a:z] += x
    return out


assets = audio_bridge_assets
mix = mix_bridges


# ---------------------------------------------------------------------------
# Frame-Addressed Compositing (folded from compositing.py; caps lifted)
# ---------------------------------------------------------------------------


def mesh(points: Sequence[dict[str, Any]]):
    """Corresponding normalized image points, with fixed boundary corners."""
    array(points, 64, "morph landmarks")
    need(len(points) >= 1, "morph requires reviewed correspondence")
    a = [[0, 0], [1, 0], [1, 1], [0, 1]]
    b = [p[:] for p in a]
    for p in points:
        fields(p, ("from", "to"), label="morph landmark")
        for k, target in [("from", a), ("to", b)]:
            need(isinstance(p[k], list) and len(p[k]) == 2, "morph point must be XY")
            target.append([number(v, 0.001, 0.999, "morph coordinate") for v in p[k]])
    a_arr = np.asarray(a, dtype=float)
    b_arr = np.asarray(b, dtype=float)
    for x in (a_arr, b_arr):
        distances = np.linalg.norm(x[:, None] - x[None, :], axis=2) + np.eye(len(x))
        need(distances.min() > 0.0001, "duplicate morph points")
    try:
        tris = Delaunay((a_arr + b_arr) / 2).simplices
    except QhullError as e:
        raise ValueError("Degenerate morph landmarks") from e

    def det(x):
        return (x[1, 0] - x[0, 0]) * (x[2, 1] - x[0, 1]) - (x[1, 1] - x[0, 1]) * (x[2, 0] - x[0, 0])

    for tri in tris:
        v0, v1, vm = det(a_arr[tri]), det(b_arr[tri]), det((a_arr[tri] + b_arr[tri]) / 2)
        q = 2 * (v0 + v1 - 2 * vm)
        r = v1 - v0 - q
        values = [v0, v1]
        if abs(q) > 1e-12 and 0 < -r / (2 * q) < 1:
            t = -r / (2 * q)
            values.append(q * t * t + r * t + v0)
        need(min(values) > 1e-7 or max(values) < -1e-7, "morph correspondence folds or collapses")
    return a_arr, b_arr, tris


def morph(a: np.ndarray, b: np.ndarray, t: float, geometry) -> np.ndarray:
    if t == 0:
        return a.copy()
    if t == 1:
        return b.copy()
    h, w = a.shape[:2]
    p, q, tris = geometry
    scale = np.array([w - 1, h - 1])
    p = p * scale
    q = q * scale
    m = p * (1 - t) + q * t
    ax = np.zeros((h, w), np.float32)
    ay = ax.copy()
    bx = ax.copy()
    by = ax.copy()
    covered = np.zeros((h, w), bool)
    for tri in tris:
        s = m[tri]
        x0 = max(0, int(np.floor(s[:, 0].min())))
        x1 = min(w, int(np.ceil(s[:, 0].max())) + 1)
        y0 = max(0, int(np.floor(s[:, 1].min())))
        y1 = min(h, int(np.ceil(s[:, 1].max())) + 1)
        yy, xx = np.mgrid[y0:y1, x0:x1]
        uv = np.linalg.solve(
            np.stack((s[1] - s[0], s[2] - s[0]), axis=1),
            np.stack((xx - s[0, 0], yy - s[0, 1])).reshape(2, -1),
        ).reshape(2, *xx.shape)
        u, v = uv
        mask = (u >= -1e-5) & (v >= -1e-5) & (u + v <= 1 + 1e-5)
        for source, mx, my in ((p, ax, ay), (q, bx, by)):
            x = source[tri]
            xy = x[0] + u[..., None] * (x[1] - x[0]) + v[..., None] * (x[2] - x[0])
            mx[y0:y1, x0:x1][mask] = xy[..., 0][mask]
            my[y0:y1, x0:x1][mask] = xy[..., 1][mask]
        covered[y0:y1, x0:x1] |= mask
    need(covered.all(), "morph mesh left an uncovered pixel")
    aa = cv2.remap(a, ax, ay, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    bb = cv2.remap(b, bx, by, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    return cv2.addWeighted(aa, 1 - t, bb, t, 0)


def composite(a: np.ndarray, b: np.ndarray, t: float, kind: str, geometry=None) -> np.ndarray:
    if t <= 0:
        return a.copy()
    if t >= 1:
        return b.copy()
    if kind == "dissolve":
        return cv2.addWeighted(a, 1 - t, b, t, 0)
    if kind == "morph":
        return morph(a, b, t, geometry)
    h, w = a.shape[:2]
    out = a.copy()
    if kind == "wipe_left":
        out[:, : round(w * t)] = b[:, : round(w * t)]
    elif kind == "wipe_right":
        out[:, w - round(w * t) :] = b[:, w - round(w * t) :]
    elif kind == "wipe_up":
        out[: round(h * t)] = b[: round(h * t)]
    elif kind == "wipe_down":
        out[h - round(h * t) :] = b[h - round(h * t) :]
    elif kind == "wipe_radial":
        y, x = np.ogrid[:h, :w]
        mask = ((x - (w - 1) / 2) ** 2 + (y - (h - 1) / 2) ** 2) <= (t * math.hypot(w - 1, h - 1) / 2) ** 2
        out[mask] = b[mask]
    else:
        raise ValueError("Unknown compositor")
    return out


def window(t: dict[str, Any]) -> tuple[int, int]:
    return (
        (t["start_frame"], t["end_frame"])
        if t["kind"] in ("retime", "replace")
        else (t["frame"] - t["out_frames"], t["frame"] + t["in_frames"])
    )


def check_retime(t: dict[str, Any], n: int) -> dict[str, Any]:
    fields(t, ("start_frame", "end_frame", "keys", "reason", "allow_retiming"), label="retime")
    a = integer(t["start_frame"], 0, n - 2, "retime start")
    z = integer(t["end_frame"], a + 2, min(n, a + MAX_WINDOW_FRAMES), "retime end")
    text(t["reason"])
    need(t["allow_retiming"] is True, "retime requires explicit visual timing acknowledgement")
    keys = array(t["keys"], 256, "retime keys")
    need(len(keys) >= 2, "retime requires two keys")
    last = -1
    for k in keys:
        need(isinstance(k, list) and len(k) == 2, "retime key is [output offset, source offset]")
        f = integer(k[0], 0, z - a - 1, "retime output")
        number(k[1], 0, z - a - 1, "retime source")
        need(f > last, "retime key output order")
        last = f
    need(keys[0][0] == 0 and keys[-1][0] == z - a - 1, "retime keys must cover whole interval")
    return {"kind": "retime", **t}


def samples(buf, x: float) -> np.ndarray:
    return np.asarray(buf[min(len(buf) - 1, max(0, int(math.floor(x + 0.5))))])


def render_window(buf, t: dict[str, Any], put_frame: Callable[[np.ndarray], None], handles=None) -> None:
    n = len(buf)
    kind = t["kind"]
    if kind == "replace":
        for f in handles["source"]:
            put_frame(f)
    elif kind == "retime":
        keys = t["keys"]
        src = np.interp(np.arange(n), [k[0] for k in keys], [k[1] for k in keys])
        for x in src:
            put_frame(samples(buf, float(x)))
    elif kind in OVERLAPS:
        a = t["out_frames"]
        b = t["in_frames"]
        geo = mesh(t["landmarks"]) if kind == "morph" else None
        for i in range(n):
            p = i / (n - 1) if n > 1 else 0.0
            x, y = (
                (handles["outgoing"][i], handles["incoming"][i])
                if handles
                else (samples(buf[:a], p * (a - 1)), samples(buf[a:], p * (b - 1)))
            )
            put_frame(composite(x, y, p, kind, geo))
    else:
        a = t["out_frames"]
        col = 0 if kind == "fade_black" else 255
        for i in range(n):
            p = (i / (a - 1) if a > 1 else 1.0) if i < a else (1 - (i - a) / max(1, n - a - 1))
            put_frame(cv2.addWeighted(buf[i], 1 - p, np.full_like(buf[i], col), p, 0))


def encode(
    video: Path | str,
    target: Path | str,
    clock: dict[str, Any],
    edits: Sequence[dict[str, Any]],
    size: Sequence[int],
    quality: str,
    project: Path | str | None = None,
) -> None:
    """Sequential decode with disk-backed ring buffer (<= 256 MB RAM), explicit rational fps & BT.709 tags."""
    w, h = int(size[0]), int(size[1])
    fps_val = parse_fps(clock["fps"])
    n = int(clock["total_frames"])
    ordered = sorted(edits, key=lambda t: window(t)[0])
    cursor = 0
    for t in ordered:
        a, z = window(t)
        need(0 <= cursor <= a < z <= n and (z - a) <= MAX_WINDOW_FRAMES, "invalid or overlapping edit window")
        cursor = z
    cap = cv2.VideoCapture(str(video))
    need(cap.isOpened(), "cannot decode source for editorial composition")
    try:
        with tempfile.TemporaryFile() as log, tempfile.TemporaryDirectory(prefix="windows_", dir=Path(target).parent) as tmp:
            cmd = [
                "ffmpeg", "-nostdin", "-v", "error", "-y",
                "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{w}x{h}", "-r", fps_val.as_str(),
                "-i", "-", "-i", str(video),
                "-map", "0:v:0", "-map", "1:a:0?",
                "-c:a", "copy",
                *_BT709_FFMPEG_ARGS,
                "-r", fps_val.as_str(),
                "-c:v", "libx264", "-threads", "2", "-preset", "fast",
                "-crf", "17" if quality == "preview" else "15",
                "-pix_fmt", "yuv420p", "-movflags", "+faststart",
                str(target),
            ]
            proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=log)

            def read_frame() -> np.ndarray:
                ok, f = cap.read()
                need(ok and f.shape == (h, w, 3), "incomplete or inconsistent decoded frames")
                return f

            def put(f: np.ndarray) -> None:
                proc.stdin.write(np.ascontiguousarray(f).tobytes())

            try:
                pos = 0
                for t in ordered:
                    a, z = window(t)
                    while pos < a:
                        put(read_frame())
                        pos += 1
                    with DiskRingBuffer(z - a, h, w, tmp_dir=tmp) as buf:
                        for i in range(z - a):
                            buf[i] = read_frame()
                        handles: dict[str, Any] = {}
                        paths: list[Path] = []
                        if t["kind"] == "replace" or t.get("resample") == "handles":
                            need(project is not None, "registered handles require a project")
                            for k in (("source",) if t["kind"] == "replace" else ("outgoing", "incoming")):
                                info = t[k]
                                src = media_file(project, info)
                                a0 = info["start_frame"]
                                raw = Path(tmp) / f"{k}.raw"
                                vf = (
                                    f"trim=start_frame={a0}:end_frame={a0 + z - a},"
                                    f"scale={w}:{h}:force_original_aspect_ratio=decrease,"
                                    f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1"
                                )
                                run(
                                    ["ffmpeg", "-v", "error", "-xerror", "-y", "-threads", "1", "-i", src, "-map", "0:v:0", "-vf", vf, "-an", "-c:v", "rawvideo", "-threads", "1", "-pix_fmt", "bgr24", "-f", "rawvideo", raw],
                                    capture_output=True,
                                )
                                need(raw.stat().st_size == (z - a) * w * h * 3, "incomplete registered handle decode")
                                handles[k] = np.memmap(raw, dtype=np.uint8, mode="r", shape=(z - a, h, w, 3))
                                paths.append(raw)
                            render_window(buf, t, put, handles)
                            handles.clear()
                            for raw in paths:
                                raw.unlink(missing_ok=True)
                        else:
                            render_window(buf, t, put)
                    pos = z
                while pos < n:
                    put(read_frame())
                    pos += 1
                need(not cap.read()[0], "source contains more frames than canonical clock")
                proc.stdin.close()
                rc = proc.wait()
                log.seek(0)
                need(rc == 0, "editorial encoder failed: " + log.read().decode(errors="replace")[-2000:])
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()
                if proc.stdin and not proc.stdin.closed:
                    proc.stdin.close()
    finally:
        cap.release()


# ---------------------------------------------------------------------------
# Sequence Compilation & Finishing (folded from sequence.py & editorial.py)
# ---------------------------------------------------------------------------


def recut_allowed(context: dict[str, Any]) -> bool:
    return context.get("editorial_policy", {}).get("reference") == "visual_recut"


def compile_shots(score: dict[str, Any], context: dict[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    clock = context["clock"]
    rows: list[dict[str, Any]] = []
    trans: list[dict[str, Any]] = []
    for i, (b, s) in enumerate(zip(score["beats"], clock["segments"])):
        dur = s["end_frame"] - s["start_frame"]
        previous = -1
        ss = array(b["shots"], 2048, "beat shots")
        need(bool(ss), "every beat requires a camera")
        need(context["mode"] != "reference" or recut_allowed(context) or len(ss) == 1, "reference source cut clock is protected")
        for sh in ss:
            fields(sh, ("frame", "purpose", "observable", "requires", "camera", "transition"), label="shot")
            integer(sh["frame"], 0, dur - 1, "shot frame")
        for j, sh in enumerate(ss):
            f = integer(sh["frame"], 0, dur - 1, "shot frame")
            need((f == 0 if j == 0 else f > previous and f >= 2), "camera cuts must start at zero and increase; first later cut at least two frames in")
            previous = f
            text(sh["purpose"], "shot purpose")
            text(sh["observable"], "observable visual intention")
            end = ss[j + 1]["frame"] if j + 1 < len(ss) else dur
            rows.append(
                {
                    "id": f"b{i:03d}s{j:03d}",
                    "beat": i,
                    "index": j,
                    "start_frame": s["start_frame"] + f,
                    "end_frame": s["start_frame"] + end,
                    "purpose": sh["purpose"],
                    "observable": sh["observable"],
                    "requires": sh["requires"],
                    "transition": sh["transition"],
                }
            )
    need(len(rows) <= MAX_SHOTS, f"too many shots in one creative score (max {MAX_SHOTS})")
    for i, row in enumerate(rows):
        t = fields(row["transition"], ("kind", "reason"), ("out_frames", "in_frames", "resample", "landmarks", "outgoing", "incoming"), label="transition")
        text(t["reason"], "transition reason")
        k = t["kind"]
        need(k in CUTS | FADES | OVERLAPS, "unsupported transition")
        if i == 0:
            need(k == "cut", "first shot starts without incoming transition")
        if k in CUTS:
            need(set(t) == {"kind", "reason"}, "hard cuts cannot have fade handles")
        else:
            need(context["mode"] != "reference" or recut_allowed(context), "reference editorial transitions are protected")
            need(i > 0, "fade requires previous shot")
            if k in OVERLAPS:
                need(t.get("resample") in ("stretch", "handles"), "unsupported transition: overlap needs explicit stretch or registered handles")
            prev = rows[i - 1]
            out = integer(t.get("out_frames"), 2, prev["end_frame"] - prev["start_frame"], "fade out frames")
            inc = integer(t.get("in_frames"), 2, row["end_frame"] - row["start_frame"], "fade in frames")
            edit: dict[str, Any] = {"frame": row["start_frame"], "kind": k, "out_frames": out, "in_frames": inc, "reason": t["reason"]}
            if k in OVERLAPS:
                edit["resample"] = t["resample"]
                if t["resample"] == "handles":
                    edit["outgoing"] = range_ref(t.get("outgoing"), out + inc, context)
                    edit["incoming"] = range_ref(t.get("incoming"), out + inc, context)
                else:
                    need(not set(t) & {"outgoing", "incoming"}, "stretch uses native adjacent shot windows")
                if k == "morph":
                    mesh(t.get("landmarks"))
                    edit["landmarks"] = t["landmarks"]
                else:
                    need("landmarks" not in t, "landmarks belong only to morph")
            else:
                need(not set(t) & {"resample", "landmarks", "outgoing", "incoming"}, "fade has no overlapping source windows")
            trans.append(edit)
    for t in array(score.get("retimes", []), MAX_RETIMES, "visual retimes"):
        need(context["mode"] != "reference" or recut_allowed(context), "reference editorial timing is protected")
        edit = check_retime(t, clock["total_frames"])
        a, z = window(edit)
        need(any(sh["start_frame"] <= a < z <= sh["end_frame"] for sh in rows), "retime must stay within one shot")
        trans.append(edit)
    for t in array(score.get("visual_edits", []), MAX_VISUAL_EDITS, "visual edits"):
        need(context["mode"] != "reference" or recut_allowed(context), "reference editorial timing is protected")
        fields(t, ("start_frame", "end_frame", "source", "reason"), label="visual edit")
        a = integer(t["start_frame"], 0, clock["total_frames"] - 1, "visual edit start")
        z = integer(t["end_frame"], a + 1, min(clock["total_frames"], a + MAX_WINDOW_FRAMES), "visual edit end")
        text(t["reason"])
        need(any(sh["start_frame"] <= a < z <= sh["end_frame"] for sh in rows), "visual replacement must stay within one authored shot")
        trans.append({"kind": "replace", "start_frame": a, "end_frame": z, "source": range_ref(t["source"], z - a, context), "reason": t["reason"]})
    occupied: list[tuple[int, int]] = []
    trans.sort(key=lambda t: window(t)[0])
    for t in trans:
        a, z = window(t)
        need(not any(max(a, c) < min(z, d) for c, d in occupied), "overlapping edit windows")
        occupied.append((a, z))
    return rows, trans


def finish(
    video: Path | str,
    clock: dict[str, Any],
    transitions: Sequence[dict[str, Any]],
    quality: str = "preview",
    project: Path | str | None = None,
) -> dict[str, Any] | None:
    if not transitions:
        return None
    video = Path(video)
    before = video_report(video)
    fps = clock["fps"]
    fps_val = parse_fps(fps)
    fps_f = fps_val.to_float()
    n = int(clock["total_frames"])
    need(before["frames"] == n and parse_fps(before["fps"]) == fps_val, "transition input clock mismatch")
    old = probe(video)
    old_audio = audio_stream(old)
    audio = audio_hash(video) if old_audio else None
    advanced = any(t["kind"] in OVERLAPS or t["kind"] in ("retime", "replace") for t in transitions)
    last = 0
    for t in sorted(transitions, key=lambda t: window(t)[0]):
        if t["kind"] == "replace":
            a, z = window(t)
            integer(a, last, n - 1, "visual edit start")
            integer(z, a + 1, min(n, a + MAX_WINDOW_FRAMES), "visual edit end")
            need(project is not None, "visual replacement requires registered project media")
            last = z
            continue
        if t["kind"] == "retime":
            edit = check_retime({k: v for k, v in t.items() if k != "kind"}, n)
            a, z = window(edit)
            need(a >= last, "overlapping edit windows")
            last = z
            continue
        f = integer(t["frame"], 1, n - 1, "transition frame")
        a = integer(t["out_frames"], 2, f, "fade out")
        b = integer(t["in_frames"], 2, n - f, "fade in")
        need(t["kind"] in {"fade_black", "fade_white"} | OVERLAPS and f - a >= last, "unsupported or overlapping edit")
        last = f + b
        if t["kind"] in OVERLAPS:
            need(t.get("resample") in ("stretch", "handles"), "overlap resampling must be explicit")
            need(t["resample"] != "handles" or project is not None, "registered handles require project media")
            if t["kind"] == "morph":
                mesh(t.get("landmarks"))
    ordered = sorted(transitions, key=lambda t: window(t)[0])
    with tempfile.TemporaryDirectory(prefix=".editorial_", dir=video.parent) as tmp:
        target = Path(tmp) / "edit.mp4"
        if advanced:
            encode(video, target, clock, ordered, before["size"], quality, project)
        else:
            graph: list[str] = []
            parts: list[str] = []
            cursor = 0

            def segment(a: int, z: int, fade: tuple[str, str] | None = None) -> None:
                if a == z:
                    return
                k = len(parts)
                chain = f"[v{k}]trim=start_frame={a}:end_frame={z},setpts=PTS-STARTPTS"
                if fade:
                    direction, colour = fade
                    chain += f",fade=t={direction}:s=0:n={z - a - 1}:color={colour}"
                label = f"p{k}"
                graph.append(chain + f"[{label}]")
                parts.append(f"[{label}]")

            for t in ordered:
                f = t["frame"]
                a = f - t["out_frames"]
                z = f + t["in_frames"]
                colour = "black" if t["kind"] == "fade_black" else "white"
                segment(cursor, a)
                segment(a, f, ("out", colour))
                segment(f, z, ("in", colour))
                cursor = z
            segment(cursor, n)
            count = len(parts)
            graph.insert(0, "[0:v:0]split=" + str(count) + "".join(f"[v{k}]" for k in range(count)))
            graph.append("".join(parts) + f"concat=n={count}:v=1:a=0,scale=out_color_matrix=bt709[outv]")
            run(
                [
                    "ffmpeg", "-v", "error", "-y", "-filter_complex_threads", "1", "-i", video,
                    "-filter_complex", ";".join(graph),
                    "-map", "[outv]", "-map", "0:a:0?", "-c:a", "copy",
                    "-c:v", "libx264", "-threads", "2", "-preset", "fast",
                    "-crf", "17" if quality == "preview" else "15",
                    "-pix_fmt", "yuv420p", "-r", fps_val.as_str(),
                    "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
                    "-movflags", "+faststart", target,
                ],
                capture_output=True,
            )
        after = video_report(target)
        new = probe(target)
        new_audio = audio_stream(new)
        need(all(after[k] == before[k] for k in ("frames", "fps", "size", "audio_present")), "editorial finish changed output contract")
        if old_audio:
            need(new_audio is not None and audio_hash(target) == audio, "editorial finish changed decoded audio")
            need(
                abs((stream_start(old_audio) - stream_start(video_stream(old))) - (stream_start(new_audio) - stream_start(video_stream(new))))
                <= 1 / fps_f + 1e-8,
                "editorial finish changed audio offset",
            )
        need(digest(video) == before["sha256"], "editorial input changed during processing")
        target.replace(video)
    return {
        "input_sha256": before["sha256"],
        "output_sha256": after["sha256"],
        "audio_sha256": audio,
        "frames": n,
        "fps": fps,
        "transitions": ordered,
        "method": "frame-addressed composition and visual remapping; audio stream copy" if advanced else "frame-local fades; audio stream copy",
    }


# ---------------------------------------------------------------------------
# Canonical edl/v1 Schema, Compiler & Caption Exporters
# ---------------------------------------------------------------------------


def validate_edl(
    doc: dict[str, Any],
    *,
    allow_diagnostic_cameras: bool = False,
    policy: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Validate canonical ``edl/v1`` document on the single rational TimebaseContract clock."""
    need(isinstance(doc, dict), "EDL must be an object")
    need(doc.get("schema") == EDL_SCHEMA, f"Unsupported EDL schema: {doc.get('schema')!r}")
    tb = TimebaseContract.from_dict(doc["clock"])
    res = doc.get("resolution")
    need(
        isinstance(res, list) and len(res) == 2 and all(type(v) is int and v >= 2 for v in res),
        f"Invalid EDL resolution: {res!r}",
    )
    tracks = array(doc.get("tracks", []), 128, "EDL tracks")
    seen_tracks: set[str] = set()
    for tr in tracks:
        fields(tr, ("id", "kind", "z"), ("enabled", "source_ref"), label="EDL track")
        need(isinstance(tr["id"], str) and tr["id"] and tr["id"] not in seen_tracks, f"Invalid/duplicate track id: {tr.get('id')!r}")
        seen_tracks.add(tr["id"])
        need(tr["kind"] in TRACK_KINDS, f"Unsupported EDL track kind: {tr['kind']!r}")
        need(type(tr["z"]) in (int, float) and math.isfinite(tr["z"]), "EDL track z must be finite")

    shots = array(doc.get("shots", []), MAX_SHOTS, "EDL shots")
    need(bool(shots), "EDL requires at least one shot")
    cursor = tb.start_frame
    seen_shots: set[str] = set()
    for sh in shots:
        fields(
            sh,
            ("id", "start_frame", "end_frame", "camera_ref"),
            ("color_script_ref", "audio_handles", "holds", "crossing_waiver", "state_delta_ref", "metadata"),
            label="EDL shot",
        )
        sid = sh["id"]
        need(isinstance(sid, str) and sid and sid not in seen_shots, f"Invalid/duplicate shot id: {sid!r}")
        seen_shots.add(sid)
        sf = integer(sh["start_frame"], 0, tb.end_frame - 1, f"{sid}.start_frame")
        ef = integer(sh["end_frame"], sf + 1, tb.end_frame, f"{sid}.end_frame")
        need(sf == cursor, f"EDL shot {sid} gap/overlap: expected start_frame {cursor}, got {sf}")
        cursor = ef
        if not allow_diagnostic_cameras:
            cine_camera.require_production_camera(sh["camera_ref"])
        handles = sh.get("audio_handles")
        if handles is not None:
            fields(handles, ("j_frames", "l_frames"), label=f"{sid}.audio_handles")
            integer(handles["j_frames"], 0, tb.total_frames, f"{sid}.j_frames")
            integer(handles["l_frames"], 0, tb.total_frames, f"{sid}.l_frames")
    need(cursor == tb.end_frame, f"EDL shots end at {cursor}, expected {tb.end_frame}")

    transitions = array(doc.get("transitions", []), MAX_SHOTS, "EDL transitions")
    for tr in transitions:
        fields(
            tr,
            ("kind", "at_frame", "out_frames", "in_frames", "reason"),
            ("resample", "landmarks", "outgoing", "incoming"),
            label="EDL transition",
        )
        need(tr["kind"] in CUTS | FADES | OVERLAPS, f"Unsupported transition kind: {tr['kind']!r}")
        integer(tr["at_frame"], tb.start_frame, tb.end_frame, "transition.at_frame")
        integer(tr["out_frames"], 0, MAX_WINDOW_FRAMES, "transition.out_frames")
        integer(tr["in_frames"], 0, MAX_WINDOW_FRAMES, "transition.in_frames")
        text(tr["reason"], "transition.reason")

    is_faithful_ref = (policy or {}).get("reference") == "faithful"
    retimes = array(doc.get("retimes", []), MAX_RETIMES, "EDL retimes")
    for rt in retimes:
        need(not is_faithful_ref, "Retiming is forbidden under faithful reference policy")
        check_retime(rt, tb.end_frame)

    captions = doc.get("captions")
    if captions is not None:
        fields(captions, ("format", "style_profile_ref", "cues"), label="EDL captions")
        need(captions["format"] in ("srt", "webvtt"), f"Unsupported caption format: {captions['format']!r}")
        text(captions["style_profile_ref"], "captions.style_profile_ref")
        array(captions["cues"], 20_000, "captions.cues")
    return doc


def compile_edl(
    *,
    clock: dict[str, Any] | TimebaseContract,
    resolution: Sequence[int],
    tracks: Sequence[dict[str, Any]],
    shots: Sequence[dict[str, Any]],
    transitions: Sequence[dict[str, Any]] = (),
    retimes: Sequence[dict[str, Any]] = (),
    captions: dict[str, Any] | None = None,
    allow_diagnostic_cameras: bool = False,
    policy: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compile and validate a canonical ``edl/v1`` document sorted by track Z-order."""
    tb = clock if isinstance(clock, TimebaseContract) else TimebaseContract.from_dict(clock)
    ordered_tracks = sorted((dict(t) for t in tracks), key=lambda t: (float(t["z"]), str(t["id"])))
    doc = {
        "schema": EDL_SCHEMA,
        "clock": {"fps_num": tb.fps_num, "fps_den": tb.fps_den, "total_frames": tb.total_frames},
        "resolution": [int(resolution[0]), int(resolution[1])],
        "tracks": ordered_tracks,
        "shots": [dict(s) for s in shots],
        "transitions": [dict(t) for t in transitions],
        "retimes": [dict(r) for r in retimes],
        "captions": dict(captions) if captions is not None else {"format": "srt", "style_profile_ref": "sub_clean_v1", "cues": []},
        "audio_samples": tb.audio_sample_count(SR),
    }
    # Validate structural core without extra summary field
    core = {k: v for k, v in doc.items() if k != "audio_samples"}
    validate_edl(core, allow_diagnostic_cameras=allow_diagnostic_cameras, policy=policy)
    return doc


def _fmt_caption_ts(seconds: float, sep: str) -> str:
    ms_total = max(0, round(float(seconds) * 1000.0))
    hh = ms_total // 3_600_000
    rem = ms_total % 3_600_000
    mm = rem // 60_000
    rem %= 60_000
    ss = rem // 1000
    ms = rem % 1000
    return f"{hh:02d}:{mm:02d}:{ss:02d}{sep}{ms:03d}"


def export_srt(cues: Sequence[dict[str, Any]], *, fps: Any = None) -> str:
    """Render SRT captions from cues with ``start_s`/`end_s`` or ``start_frame`/`end_frame``."""
    lines: list[str] = []
    fps_frac = parse_fps(fps).as_fraction() if fps is not None else None
    for idx, cue in enumerate(cues, 1):
        if "start_s" in cue and "end_s" in cue:
            t0, t1 = float(cue["start_s"]), float(cue["end_s"])
        elif fps_frac is not None:
            t0 = float(Fraction(int(cue["start_frame"]), 1) / fps_frac)
            t1 = float(Fraction(int(cue["end_frame"]), 1) / fps_frac)
        else:
            raise ValueError("Caption cue needs start_s/end_s or fps with start_frame/end_frame")
        body = str(cue["text"]).strip()
        lines.append(f"{idx}\n{_fmt_caption_ts(t0, ',')} --> {_fmt_caption_ts(t1, ',')}\n{body}\n")
    return "\n".join(lines)


def export_webvtt(cues: Sequence[dict[str, Any]], *, fps: Any = None) -> str:
    """Render WebVTT captions from cues with ``start_s`/`end_s`` or ``start_frame`/`end_frame``."""
    lines: list[str] = ["WEBVTT\n"]
    fps_frac = parse_fps(fps).as_fraction() if fps is not None else None
    for cue in cues:
        if "start_s" in cue and "end_s" in cue:
            t0, t1 = float(cue["start_s"]), float(cue["end_s"])
        elif fps_frac is not None:
            t0 = float(Fraction(int(cue["start_frame"]), 1) / fps_frac)
            t1 = float(Fraction(int(cue["end_frame"]), 1) / fps_frac)
        else:
            raise ValueError("Caption cue needs start_s/end_s or fps with start_frame/end_frame")
        body = str(cue["text"]).strip()
        lines.append(f"{_fmt_caption_ts(t0, '.')} --> {_fmt_caption_ts(t1, '.')}\n{body}\n")
    return "\n".join(lines)


def measure_caption_bounds(text_str: str, font_path: Path | str, font_size_px: float = 36.0) -> dict[str, float]:
    """Measure caption glyph advance width and vertical extents using fonttools."""
    from fontTools.ttLib import TTFont

    with TTFont(str(font_path)) as font:
        upem = float(font["head"].unitsPerEm)
        hmtx = font["hmtx"]
        cmap = font.getBestCmap() or {}
        os2 = font["OS/2"] if "OS/2" in font else None
        hhea = font["hhea"]
        scale = float(font_size_px) / upem
        width_units = 0.0
        for ch in text_str:
            gname = cmap.get(ord(ch))
            if gname and gname in hmtx.metrics:
                width_units += float(hmtx.metrics[gname][0])
        ascent = float(os2.sTypoAscender if os2 is not None else hhea.ascent) * scale
        descent = float(os2.sTypoDescender if os2 is not None else hhea.descent) * scale
        return {
            "width_px": round(width_units * scale, 3),
            "ascent_px": round(ascent, 3),
            "descent_px": round(descent, 3),
            "height_px": round(ascent - descent, 3),
        }


# ---------------------------------------------------------------------------
# 2D / 3D Hybrid Depth Compositing + BT.709 Encode
# ---------------------------------------------------------------------------


def composite_2d_over_3d_depth(
    rgb_3d_lin: np.ndarray,
    depth_3d_m: np.ndarray,
    cards_2d: Sequence[dict[str, Any]],
    *,
    cdl_spec: dict[str, Any] | None = None,
    encode_display: bool = True,
) -> np.ndarray:
    """Composite Z-sorted 2D/GPv3 RGBA cards over a 3D linear RGB frame using per-pixel depth testing.

    Each card dict holds ``{"rgba_lin": (H, W, 4) float, "depth_m": float | (H, W) array}``.
    Optional ASC-CDL is applied in linear scene-referred space prior to sRGB display encoding.
    """
    base = np.asarray(rgb_3d_lin, dtype=np.float32).copy()
    zbuf = np.asarray(depth_3d_m, dtype=np.float32).copy()
    if base.ndim != 3 or base.shape[2] != 3:
        raise ValueError(f"rgb_3d_lin must be (H, W, 3), got {base.shape}")
    h, w = base.shape[:2]
    if zbuf.shape != (h, w):
        raise ValueError(f"depth_3d_m shape {zbuf.shape} does not match image {(h, w)}")

    # Painter's order: farthest card composited first so closer cards layer cleanly on top.
    def _sort_key(card: dict[str, Any]) -> float:
        d = card["depth_m"]
        return float(np.mean(d)) if isinstance(d, np.ndarray) else float(d)

    for card in sorted(cards_2d, key=_sort_key, reverse=True):
        rgba = np.asarray(card["rgba_lin"], dtype=np.float32)
        if rgba.shape != (h, w, 4):
            raise ValueError(f"Card rgba_lin shape {rgba.shape} != {(h, w, 4)}")
        cd = card["depth_m"]
        card_z = np.full((h, w), float(cd), dtype=np.float32) if np.ndim(cd) == 0 else np.asarray(cd, dtype=np.float32)
        if card_z.shape != (h, w):
            raise ValueError(f"Card depth_m shape {card_z.shape} != {(h, w)}")
        alpha = np.clip(rgba[..., 3], 0.0, 1.0)
        visible = (card_z <= zbuf) & (alpha > 0.0)
        a_eff = np.where(visible, alpha, 0.0)[..., None]
        base = rgba[..., :3] * a_eff + base * (1.0 - a_eff)
        # Update z-buffer where card is substantially opaque
        zbuf = np.where(visible & (alpha >= 0.5), card_z, zbuf)

    if cdl_spec is not None:
        base = np.asarray(look_color.apply_cdl(base, cdl_spec), dtype=np.float32)
    if encode_display:
        srgb = np.clip(look_color.linear_to_srgb(np.clip(base, 0.0, 1.0)), 0.0, 1.0)
        return (srgb * 255.0 + 0.5).astype(np.uint8)
    return base


def composite_hybrid_edl(
    edl_doc: dict[str, Any],
    frame_sources: Sequence[dict[str, Any]],
    output_mp4: Path | str,
    *,
    color_script: dict[str, Any] | None = None,
    audio_wav: Path | str | None = None,
) -> dict[str, Any]:
    """Stream hybrid 3D (linear RGB + Depth) + 2D/GPv3 RGBA cards into a BT.709 H.264 MP4."""
    validate_edl(edl_doc, allow_diagnostic_cameras=True)
    tb = TimebaseContract.from_dict(edl_doc["clock"])
    w, h = edl_doc["resolution"]
    need(len(frame_sources) == tb.total_frames, f"Expected {tb.total_frames} hybrid frame sources, got {len(frame_sources)}")
    out = Path(output_mp4)
    out.parent.mkdir(parents=True, exist_ok=True)
    fps_str = f"{tb.fps_num}/{tb.fps_den}"
    # Build frame -> shot color_script lookup
    shot_for_frame: dict[int, dict[str, Any]] = {}
    for sh in edl_doc["shots"]:
        for fr in range(sh["start_frame"], sh["end_frame"]):
            shot_for_frame[fr] = sh

    cmd = [
        "ffmpeg", "-nostdin", "-v", "error", "-y",
        "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{w}x{h}", "-r", fps_str,
        "-i", "-",
    ]
    if audio_wav is not None:
        cmd += ["-i", str(audio_wav), "-map", "0:v:0", "-map", "1:a:0", "-c:a", "aac", "-b:a", "192k"]
    else:
        cmd += ["-map", "0:v:0"]
    cmd += [
        *_BT709_FFMPEG_ARGS,
        "-r", fps_str,
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-movflags", "+faststart",
        str(out),
    ]
    with tempfile.TemporaryFile() as log:
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=log)
        try:
            for idx, src in enumerate(frame_sources):
                global_frame = tb.start_frame + idx
                sh = shot_for_frame.get(global_frame)
                cdl_spec = None
                if color_script is not None and sh is not None and sh.get("color_script_ref"):
                    look = look_color.resolve_shot_look(color_script, sh["color_script_ref"])
                    cdl_spec = look.get("cdl")
                rgb_srgb = composite_2d_over_3d_depth(
                    src["rgb_3d_lin"],
                    src["depth_3d_m"],
                    src.get("cards_2d", ()),
                    cdl_spec=cdl_spec,
                    encode_display=True,
                )
                proc.stdin.write(np.ascontiguousarray(rgb_srgb).tobytes())
            proc.stdin.close()
            rc = proc.wait()
            log.seek(0)
            need(rc == 0, "Hybrid EDL FFmpeg encode failed: " + log.read().decode(errors="replace")[-2000:])
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
            if proc.stdin and not proc.stdin.closed:
                proc.stdin.close()

    info = probe(out)
    vstream = video_stream(info)
    return {
        "schema": "hybrid-edl-render/v1",
        "output_mp4": str(out),
        "sha256": digest(out),
        "frames": int(vstream.get("nb_frames") or 0),
        "fps": fps_str,
        "resolution": [w, h],
        "color_space": vstream.get("color_space"),
        "color_primaries": vstream.get("color_primaries"),
        "color_transfer": vstream.get("color_transfer"),
    }


# ---------------------------------------------------------------------------
# Cut-Boundary Continuity Audit & StateDelta Handoff
# ---------------------------------------------------------------------------


def audit_cut_boundaries(
    shots: Sequence[dict[str, Any]],
    *,
    color_script: dict[str, Any] | None = None,
    wardrobe_manifests: dict[str, Any] | None = None,
    max_jump_m: float = 0.5,
    axis_tol_deg: float = 12.0,
) -> dict[str, Any]:
    """Audit all adjacent shot[N].last_frame -> shot[N+1].first_frame cut boundaries across 5 dimensions:
      1. StateDelta parity (transforms, joints/doors, props, lights, residues)
      2. Optional CastWardrobeManifest outfit/hair/damage/prop match
      3. Actor pose/velocity jump delta (max_jump_m)
      4. Eyeline / screen-direction delta (Delta axis deg via 180-deg rule)
      5. Color script delta (Delta EV, Delta CCT_K)
    """
    from world_engine.kits_and_assembly import validate_state_delta

    cuts: list[dict[str, Any]] = []
    all_passed = True
    for a, b in zip(shots, shots[1:]):
        cut_id = f"{a['id']}->{b['id']}"
        issues: list[dict[str, Any]] = []
        delta_ev = 0.0
        delta_cct_k = 0.0
        delta_axis_deg = 0.0
        sd_status = "absent"

        # 1. StateDelta parity
        sd_out = a.get("state_delta_out")
        sd_in = b.get("state_delta_in")
        if sd_out is not None or sd_in is not None:
            if sd_out is not None:
                validate_state_delta(sd_out)
            if sd_in is not None:
                validate_state_delta(sd_in)
            if sd_out is None or sd_in is None:
                sd_status = "mismatch"
                issues.append({"kind": "state_delta_missing_side", "cut_id": cut_id})
            else:
                mismatches = []
                for key in (
                    "transforms",
                    "joints_and_doors",
                    "prop_states",
                    "sim_residues",
                    "decals",
                    "lights",
                    "deformations",
                    "spawned",
                    "removed",
                ):
                    if sd_out.get(key) != sd_in.get(key):
                        mismatches.append(key)
                if mismatches:
                    sd_status = "mismatch"
                    issues.append({"kind": "state_delta_mismatch", "fields": mismatches})
                else:
                    sd_status = "ok"

        # 2. Optional CastWardrobeManifest match
        if wardrobe_manifests is not None:
            w_a = a.get("wardrobe") or {}
            w_b = b.get("wardrobe") or {}
            for actor_id in sorted(set(w_a) & set(w_b)):
                if w_a[actor_id] != w_b[actor_id]:
                    issues.append(
                        {"kind": "wardrobe_mismatch", "actor_id": actor_id, "from": w_a[actor_id], "to": w_b[actor_id]}
                    )
                if actor_id in wardrobe_manifests:
                    man = wardrobe_manifests[actor_id]
                    allowed = getattr(man, "outfit_variants", None) or (man.get("outfit_variants") if isinstance(man, dict) else {})
                    if allowed and isinstance(w_b[actor_id], str) and w_b[actor_id] not in allowed:
                        issues.append({"kind": "wardrobe_undeclared_variant", "actor_id": actor_id, "variant": w_b[actor_id]})

        # 3. Actor pose jump delta (metres)
        poses_a = a.get("end_poses_m") or {}
        poses_b = b.get("start_poses_m") or {}
        for actor_id in sorted(set(poses_a) & set(poses_b)):
            pa, pb = poses_a[actor_id], poses_b[actor_id]
            dist = math.dist(pa[:3], pb[:3])
            if dist > max_jump_m:
                issues.append({"kind": "pose_jump", "actor_id": actor_id, "jump_m": round(dist, 4), "limit_m": max_jump_m})

        # 4. Eyeline / screen-direction axis delta
        axis_pair = a.get("interaction_axis") or b.get("interaction_axis")
        cam_a = a.get("end_camera_pos_m")
        cam_b = b.get("start_camera_pos_m")
        if axis_pair is not None and cam_a is not None and cam_b is not None:
            ax_res = cine_camera.check_axis_of_action(
                axis_pair[0],
                axis_pair[1],
                cam_a,
                cam_b,
                axis_tol_deg=axis_tol_deg,
                crossing_waiver=b.get("crossing_waiver"),
                strict=False,
            )
            delta_axis_deg = ax_res["delta_axis_deg"]
            if not ax_res["passed"]:
                issues.append({"kind": "axis_180_flip", **ax_res})

        # 5. Color script delta
        if color_script is not None and a.get("color_script_ref") and b.get("color_script_ref"):
            la = look_color.resolve_shot_look(color_script, a["color_script_ref"])
            lb = look_color.resolve_shot_look(color_script, b["color_script_ref"])
            delta_ev = round(lb["exposure_ev"] - la["exposure_ev"], 4)
            delta_cct_k = round(lb["white_balance_k"] - la["white_balance_k"], 2)
            cc = look_color.audit_cut_continuity(la, lb)
            if not cc["passed"]:
                issues.append({"kind": "color_script_jump", **cc})

        passed = len(issues) == 0
        if not passed:
            all_passed = False
        cuts.append(
            {
                "cut_id": cut_id,
                "frame_a": int(a["end_frame"]) - 1,
                "frame_b": int(b["start_frame"]),
                "transition": str((b.get("transition") or {}).get("kind", "cut")),
                "delta_ev": delta_ev,
                "delta_cct_k": delta_cct_k,
                "delta_axis_deg": delta_axis_deg,
                "state_delta_status": sd_status,
                "issues": issues,
                "passed": passed,
            }
        )
    return {
        "schema": "cut-boundary-audit/v1",
        "cuts": cuts,
        "passed": all_passed,
    }


def orchestrate_cut_state_handoff(
    prev_scene: Any,
    next_scene: Any,
    *,
    prev_end_frame: int,
    next_start_frame: int,
    fps_rational: str = "24/1",
    prev_assembly: dict[str, Any] | None = None,
    next_assembly: dict[str, Any] | None = None,
    shot_start_frame: int | None = None,
    artifact_root: Path | str | None = None,
) -> dict[str, Any]:
    """Capture shot N end state via ``physics_engine.state_delta`` and apply to shot N+1."""
    from physics_engine.state_delta import apply_incoming_deltas, capture_shot_end_state

    delta = capture_shot_end_state(
        prev_scene,
        prev_assembly,
        prev_end_frame,
        fps_rational,
        shot_start_frame=shot_start_frame,
        artifact_root=artifact_root,
    )
    applied = apply_incoming_deltas(
        next_scene,
        next_assembly,
        delta,
        next_start_frame,
        artifact_root=artifact_root,
    )
    return {"delta": delta, "applied": applied}


# ---------------------------------------------------------------------------
# Staging Continuity Review (folded from director_engine/continuity.py)
# ---------------------------------------------------------------------------


def review_continuity(plan: dict[str, Any], sets: dict[str, Any] | None = None) -> dict[str, Any]:
    flags: list[dict[str, Any]] = []
    last = None

    def flag(i: int, code: str, **data: Any) -> None:
        flags.append({"beat": i, "code": code, **data})

    for i, b in enumerate(plan["beats"]):
        places = b.get("place", {})
        shots = b.get("shots", [])
        roles = set(places)
        end = {r: list(p[:2]) for r, p in places.items()}
        for a in b.get("do", []):
            if a.get("do") in ("walk", "run") and a.get("who") in end and isinstance(a.get("to"), list) and len(a["to"]) == 2:
                end[a["who"]] = a["to"]
        if sets and b.get("set") in sets:
            meta = sets[b["set"]]
            bounds = meta.get("stage") if isinstance(meta, dict) else None
            if isinstance(bounds, (list, tuple)) and len(bounds) == 4:
                for r, p in places.items():
                    if not bounds[0] <= p[0] <= bounds[2] or not bounds[1] <= p[1] <= bounds[3]:
                        flag(i, "outside_stage", actor=r)
        for r, p in places.items():
            for s, q in places.items():
                if r < s and math.dist(p[:2], q[:2]) < 2:
                    flag(i, "actor_overlap_risk", actors=[r, s])
        for shot in shots:
            on = shot.get("on")
            on = [on] if isinstance(on, str) else on
            if isinstance(on, list) and len(on) > 1 and shot.get("size") == "close":
                flag(i, "tight_group_framing", actors=on)
        if last and last[0] == b.get("set"):
            for r in sorted(roles & set(last[1])):
                distance = math.dist(places[r][:2], last[1][r])
                if distance > 1.5:
                    flag(i, "same_set_position_jump", actor=r, distance=distance)
                old = last[2].get(r)
                new = b.get("outfit_assets", {}).get(r, plan["cast"].get(r))
                if old and old != new:
                    flag(i, "same_set_wardrobe_change", actor=r)
        last = (b.get("set"), end, {r: b.get("outfit_assets", {}).get(r, plan["cast"].get(r)) for r in roles})
    return {
        "schema": "director-continuity/v1",
        "flags": flags,
        "requires_review": True,
        "limits": "Staging and continuity heuristics; not semantic or rendered visual acceptance.",
    }


review = review_continuity
