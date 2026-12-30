"""Tar-packed, epoch-fenced render chunks, the cross-session seam proof and the OOM ladder.

Layout under one shot::

    chunks/<shot>/<first>-<last>/e<epoch>/{frames.tar, chunk.json, COMPLETE.json}
    chunks/<shot>/void_e<epoch>.json      sessions whose chunks of that epoch were rejected
    chunks/<shot>/ladder.json             settings the shot has degraded to (never mixed mid-shot)

A chunk is *live* when its package verifies, its ``content_fp`` matches the wanted build, shot and
settings, and its ``(epoch, session)`` has not been voided.
"""
from __future__ import annotations

import os
import re
import shutil
import tarfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable

from production_engine.runtime import package_store
from studio_core.io import (GateFailureError, IntegrityError, StudioError, canonical_sha256, read_json_strict,
                            sha256_file, write_json_atomic)

CHUNK_SCHEMA = "studio-chunk/v1"
VOID_SCHEMA = "studio-chunk-void/v1"
LADDER_SCHEMA = "studio-oom-ladder/v1"
TARGET_CHUNK_S = 600.0
MAX_CHUNK_FRAMES = 240
DISK_HEADROOM = 256 * 1024 * 1024
# 8-bit floors for the same frame rendered with the same seed on another host.
SEAM_MEAN_FLOOR = 1.0
SEAM_P999_FLOOR = 12.0
GAP_STEP = 5
_EPOCH_DIR = re.compile(r"^e(\d+)$")
_OOM = re.compile(r"out of (?:gpu |video |device )?memory|CUDA_ERROR_OUT_OF_MEMORY|OPTIX_ERROR_\w*OUT_OF_MEMORY"
                  r"|std::bad_alloc|\bMemoryError\b", re.IGNORECASE)


def frame_name(frame: int) -> str:
    return f"frame_{frame:06d}.png"


def partition(start: int, end: int, t_frame_s: float) -> list[tuple[int, int]]:
    """Half-open spans of ``clamp(floor(600 s / t_frame), 1, 240)`` frames. Stable for a given previs."""
    size = max(1, min(MAX_CHUNK_FRAMES, int(TARGET_CHUNK_S // max(float(t_frame_s), 1e-3))))
    return [(a, min(a + size, end)) for a in range(start, end, size)]


def content_fp(build_ref: str, shot_id: str, settings: dict[str, Any]) -> str:
    return canonical_sha256({"build": build_ref, "shot": shot_id, "settings": settings})


def span_dir(shot_root: Path, span: tuple[int, int]) -> Path:
    return Path(shot_root) / f"{span[0]:06d}-{span[1] - 1:06d}"


def check_disk(path: Path | str, frames: int, width: int, height: int, *, bytes_per_channel: int = 1,
               disk_usage: Callable[[str], Any] = shutil.disk_usage) -> None:
    """Worst case: raw frames are held as work files, chunk tars and the staged film at the same time."""
    probe = Path(path)
    while not probe.exists():
        probe = probe.parent
    needed = frames * width * height * 3 * bytes_per_channel * 3 + DISK_HEADROOM
    free = disk_usage(str(probe)).free
    if free < needed:
        raise GateFailureError(f"not enough disk: need about {needed >> 20} MiB, {free >> 20} MiB free at {probe}",
                               code="ERR_DISK_BUDGET", details={"needed_bytes": needed, "free_bytes": free})


# ---- chunks ----------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Chunk:
    path: Path
    span: tuple[int, int]
    epoch: int
    session: str
    meta: dict[str, Any]


def pack_frames(frames_dir: Path, span: tuple[int, int], tar_path: Path) -> dict[str, str]:
    """Deterministic uncompressed tar (PNG is already compressed). Returns ``{name: sha256}``."""
    digests: dict[str, str] = {}
    tar_path.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(tar_path, "w", format=tarfile.USTAR_FORMAT) as tar:
        for frame in range(*span):
            source = Path(frames_dir) / frame_name(frame)
            info = tarfile.TarInfo(source.name)
            info.size, info.mtime, info.mode = source.stat().st_size, 0, 0o644
            with open(source, "rb") as fh:
                tar.addfile(info, fh)
            digests[source.name] = sha256_file(source)
    return digests


def unpack(chunk: Chunk, out_dir: Path) -> None:
    """Extract exactly the listed frames; anything else in the tar is refused."""
    want = dict(chunk.meta["frames"])
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    with tarfile.open(chunk.path / "frames.tar", "r:") as tar:
        members = tar.getmembers()
        if sorted(m.name for m in members) != sorted(want) or not all(m.isfile() for m in members):
            raise IntegrityError(f"chunk tar does not match its listing: {chunk.path}", code="ERR_CHUNK_CONTENT")
        for member in members:
            target = out_dir / member.name                    # names were matched against frame_%06d.png
            partial = target.with_name(target.name + ".part")
            with tar.extractfile(member) as source, open(partial, "wb") as sink:
                shutil.copyfileobj(source, sink)
            os.replace(partial, target)
            if sha256_file(target) != want[member.name]:
                raise IntegrityError(f"chunk frame differs from its listing: {member.name}", code="ERR_CHUNK_CONTENT")


def read_voids(shot_root: Path) -> set[tuple[int, str]]:
    voids: set[tuple[int, str]] = set()
    for path in Path(shot_root).glob("void_e*.json"):
        doc = read_json_strict(path)
        voids.update((int(doc["epoch"]), s) for s in doc["sessions"])
    return voids


def write_void(shot_root: Path, epoch: int, sessions: Iterable[str], reason: str, measured: Any) -> None:
    path = Path(shot_root) / f"void_e{epoch}.json"
    old = read_json_strict(path)["sessions"] if path.is_file() else []
    write_json_atomic(path, {"schema": VOID_SCHEMA, "epoch": epoch, "sessions": sorted({*old, *sessions}),
                             "reason": reason, "measured": measured}, sort_keys=True)


def _read_chunk(folder: Path, span: tuple[int, int], epoch: int) -> Chunk | None:
    """A half-synced, torn or edited chunk is simply not live: the frames get rendered again."""
    try:
        if package_store.open_package(folder) is None:
            return None
        meta = read_json_strict(folder / "chunk.json")
        if meta.get("schema") != CHUNK_SCHEMA or meta.get("span") != list(span) or meta.get("epoch") != epoch:
            return None
        if sorted(meta["frames"]) != [frame_name(f) for f in range(*span)]:
            return None
    except (StudioError, OSError, ValueError, KeyError, TypeError):
        return None
    return Chunk(folder, span, epoch, str(meta["session"]), meta)


def live_chunks(shot_root: Path, spans: list[tuple[int, int]], fingerprint: str) -> dict[tuple[int, int], Chunk]:
    """Newest live chunk per span."""
    voids = read_voids(shot_root) if Path(shot_root).is_dir() else set()
    live: dict[tuple[int, int], Chunk] = {}
    for span in spans:
        base = span_dir(shot_root, span)
        if not base.is_dir():
            continue
        epochs = sorted((int(m[1]) for p in base.iterdir() if (m := _EPOCH_DIR.match(p.name))), reverse=True)
        for epoch in epochs:
            chunk = _read_chunk(base / f"e{epoch}", span, epoch)
            if chunk and chunk.meta["content_fp"] == fingerprint and (epoch, chunk.session) not in voids:
                live[span] = chunk
                break
    return live


def publish_chunk(shot_root: Path, span: tuple[int, int], *, epoch: int, session: str, fingerprint: str,
                  frames_dir: Path, staging: Path, evidence: dict[str, Any]) -> Chunk:
    """Three files per chunk, ``COMPLETE.json`` last. Replaces a stale or voided chunk at the same epoch."""
    dest = span_dir(shot_root, span) / f"e{epoch}"
    shutil.rmtree(staging, ignore_errors=True)
    tar_path = Path(staging) / "frames.tar"
    meta = {"schema": CHUNK_SCHEMA, "span": list(span), "epoch": epoch, "session": session,
            "content_fp": fingerprint, "frames": pack_frames(frames_dir, span, tar_path), **evidence}
    write_json_atomic(Path(staging) / "chunk.json", meta, sort_keys=True)
    if dest.exists():
        shutil.rmtree(dest)
    package_store.publish_package(dest, {"frames.tar": tar_path, "chunk.json": Path(staging) / "chunk.json"})
    shutil.rmtree(staging, ignore_errors=True)
    return Chunk(dest, span, epoch, session, meta)


# ---- seam proof ------------------------------------------------------------------------------------
def seam_delta(first: Path, second: Path) -> dict[str, float]:
    """Mean and 99.9th percentile absolute difference on the 8-bit scale."""
    import numpy as np
    from PIL import Image

    with Image.open(first) as a, Image.open(second) as b:
        left = np.asarray(a.convert("RGB"), np.int16)
        right = np.asarray(b.convert("RGB"), np.int16)
    if left.shape != right.shape:
        return {"mean": 255.0, "p999": 255.0}
    diff = np.abs(left - right)
    return {"mean": round(float(diff.mean()), 4), "p999": round(float(np.percentile(diff, 99.9)), 4)}


def seam_ok(measured: dict[str, float], calibration: dict[str, float] | None) -> bool:
    """Tolerance is three times this scene's repeat-render noise, never below the cross-host floors."""
    cal = calibration or {}
    return (measured["mean"] <= max(SEAM_MEAN_FLOOR, 3.0 * cal.get("mean", 0.0))
            and measured["p999"] <= max(SEAM_P999_FLOOR, 3.0 * cal.get("p999", 0.0)))


# ---- OOM ladder ------------------------------------------------------------------------------------
_ACTIONS = {1: "fresh_process", 2: "tiled_no_persistent", 3: "texture_clamp_owner_review", 4: "cpu_render",
            GAP_STEP: "vram_exceeded"}


class OutOfMemory(GateFailureError):
    """A backend that can tell directly that it ran out of memory raises this."""


def is_oom(exc: BaseException) -> bool:
    if isinstance(exc, (OutOfMemory, MemoryError)):
        return True
    details = getattr(exc, "details", None) or {}
    if details.get("cancelled"):
        return False
    if details.get("returncode") in (-9, 137) or "memory ceiling" in str(exc):
        return True
    text = "\n".join(str(details.get(k) or "") for k in ("log_tail", "stderr"))
    return bool(_OOM.search(text) or _OOM.search(str(exc)))


def next_step(step: int, engine: str, *, allow_texture_clamp: bool) -> int:
    """The next rung that applies to ``engine``; ``GAP_STEP`` when nothing is left."""
    cycles = engine == "CYCLES"
    allowed = {1: True, 2: cycles, 3: cycles and allow_texture_clamp, 4: cycles}
    return next((n for n in range(step + 1, GAP_STEP) if allowed[n]), GAP_STEP)


def step_overrides(step: int) -> dict[str, Any]:
    if step == 2:
        return {"tile_size": 512, "persistent_data": False}
    if step == 3:
        return {"tile_size": 512, "persistent_data": False, "texture_limit": "2048"}
    if step == 4:
        return {"device": "CPU", "persistent_data": False}
    return {}


def degradation(shot_id: str, step: int, detail: str) -> dict[str, Any]:
    return {"shot": shot_id, "step": step, "action": _ACTIONS[step], "detail": detail[:300]}


def load_ladder(shot_root: Path, build_ref: str) -> dict[str, Any] | None:
    path = Path(shot_root) / "ladder.json"
    doc = read_json_strict(path) if path.is_file() else None
    return doc if doc and doc.get("build") == build_ref else None


def save_ladder(shot_root: Path, build_ref: str, step: int, rows: list[dict[str, Any]]) -> None:
    Path(shot_root).mkdir(parents=True, exist_ok=True)
    write_json_atomic(Path(shot_root) / "ladder.json",
                      {"schema": LADDER_SCHEMA, "build": build_ref, "step": step, "degradations": rows},
                      sort_keys=True)
