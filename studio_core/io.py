"""Crash-safe, canonical, symlink-safe filesystem, JSON, hashing, media probes, and error primitives.

Layer-0 module: standard library only. Zero domain imports.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import tempfile
from pathlib import Path
from typing import Any


class StudioError(Exception):
    """Base error carrying structured code, CLI exit code, and optional details."""

    default_code = "STUDIO_ERROR"
    default_exit_code = 1

    def __init__(
        self,
        message: str,
        *,
        code: str | None = None,
        exit_code: int | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code if code is not None else self.default_code
        self.exit_code = exit_code if exit_code is not None else self.default_exit_code
        self.details = dict(details) if details is not None else {}


class SchemaError(StudioError, ValueError):
    """Validation, JSON syntax, duplicate key, nonfinite number, or schema mismatch."""

    default_code = "SCHEMA_ERROR"
    default_exit_code = 2


class PathSafetyError(StudioError, ValueError):
    """Absolute path, traversal, NUL byte, symlink escape, or missing file violation."""

    default_code = "PATH_SAFETY_ERROR"
    default_exit_code = 2


class ResourceLimitError(StudioError, RuntimeError):
    """Memory, disk, byte cap, timeout, or broker ceiling violation."""

    default_code = "RESOURCE_LIMIT_ERROR"
    default_exit_code = 4


class IntegrityError(StudioError, ValueError):
    """Digest mismatch, tampered input, or corrupt snapshot/CAS blob."""

    default_code = "INTEGRITY_ERROR"
    default_exit_code = 1


class GateFailureError(StudioError, ValueError):
    """Readiness gate, leak scan, or contract verification failure."""

    default_code = "GATE_FAILURE_ERROR"
    default_exit_code = 3


class ExternalAccessError(StudioError, ValueError):
    """Blocked network egress, invalid scheme, redirect, or missing API key."""

    default_code = "EXTERNAL_ACCESS_ERROR"
    default_exit_code = 2


class SubprocessFailureError(StudioError, RuntimeError):
    """Managed subprocess exited with non-zero return code."""

    default_code = "SUBPROCESS_FAILURE_ERROR"
    default_exit_code = 1


class EGLUnavailableError(StudioError, RuntimeError):
    """Headless EGL context unavailable for EEVEE Next rendering."""

    default_code = "EGL_UNAVAILABLE"
    default_exit_code = 1


def studio_root() -> Path:
    """Return studio repository root, honoring STUDIO_ROOT override when set."""
    override = os.environ.get("STUDIO_ROOT")
    if override:
        return Path(override).expanduser().resolve()
    return Path(__file__).resolve().parents[1]


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in pairs:
        if k in out:
            raise SchemaError(f"Duplicate JSON key: {k!r}", details={"key": k})
        out[k] = v
    return out


def _reject_constant(value: str) -> Any:
    raise SchemaError(f"Nonfinite JSON constant rejected: {value!r}", details={"constant": value})


def parse_json_strict(raw: str | bytes, *, label: str = "JSON") -> Any:
    """Parse JSON rejecting duplicate object keys and NaN/Infinity constants."""
    if isinstance(raw, (bytes, bytearray)):
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise SchemaError(f"{label}: invalid UTF-8: {exc}") from exc
    else:
        text = raw
    try:
        return json.loads(
            text,
            object_pairs_hook=_reject_duplicate_keys,
            parse_constant=_reject_constant,
        )
    except json.JSONDecodeError as exc:
        raise SchemaError(f"{label}: invalid JSON: {exc}") from exc


def read_json_strict(path: Path | str, *, max_bytes: int = 64 * 1024 * 1024) -> Any:
    """Read UTF-8 JSON file with size cap, duplicate-key rejection, and nonfinite rejection."""
    p = Path(path)
    try:
        size = p.stat().st_size
    except OSError as exc:
        raise PathSafetyError(f"Cannot stat JSON file {p}: {exc}") from exc
    if size > max_bytes:
        raise SchemaError(
            f"JSON file exceeds max_bytes ({size} > {max_bytes}): {p}",
            details={"size_bytes": size, "max_bytes": max_bytes},
        )
    raw = p.read_bytes()
    return parse_json_strict(raw, label=str(p))


def canonical_json_bytes(value: Any) -> bytes:
    """Serialize value as canonical UTF-8 JSON bytes (sorted keys, compact, no NaN)."""
    try:
        return json.dumps(
            value,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise SchemaError(f"Cannot serialize canonical JSON: {exc}") from exc


def canonical_sha256(value: Any) -> str:
    """Return lowercase 64-hex SHA-256 digest of canonical JSON representation."""
    return hashlib.sha256(canonical_json_bytes(value)).hexdigest()


def _fsync_dir(directory: Path) -> None:
    if os.name != "posix":
        return
    flags = getattr(os, "O_RDONLY", 0) | getattr(os, "O_DIRECTORY", 0)
    try:
        fd = os.open(directory, flags)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def write_json_atomic(
    path: Path | str,
    value: Any,
    *,
    sort_keys: bool = False,
    indent: int = 2,
) -> str:
    """Atomically write strict JSON (allow_nan=False) via temp file + fsync + os.replace.

    Returns the canonical SHA-256 digest of ``value``.
    """
    target = Path(path)
    try:
        payload = json.dumps(
            value,
            sort_keys=sort_keys,
            indent=indent,
            ensure_ascii=False,
            allow_nan=False,
        ) + "\n"
    except (TypeError, ValueError) as exc:
        raise SchemaError(f"Cannot serialize JSON for {target}: {exc}") from exc
    digest = canonical_sha256(value)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=target.parent,
            prefix=f".{target.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            tmp_path = Path(handle.name)
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, target)
        tmp_path = None
        _fsync_dir(target.parent)
    finally:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)
    return digest


def safe_file(
    root: Path | str,
    rel: str | Path,
    *,
    must_exist: bool = True,
    allow_symlinks: bool = False,
) -> Path:
    """Resolve relative path strictly inside ``root``, rejecting traversal and symlinks."""
    rel_str = str(rel)
    if not rel_str or "\x00" in rel_str:
        raise PathSafetyError(f"Empty or NUL-containing path rejected: {rel_str!r}")
    if "\\" in rel_str or ":" in rel_str:
        raise PathSafetyError(f"Unsafe path separator or drive rejected: {rel_str!r}")
    if rel_str.startswith("/"):
        raise PathSafetyError(f"Absolute path rejected: {rel_str!r}")
    parts = rel_str.split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise PathSafetyError(f"Path traversal or empty segment rejected: {rel_str!r}")

    root_path = Path(root)
    if not allow_symlinks and root_path.is_symlink():
        raise PathSafetyError(f"Symlink root refused: {root_path}")
    cur = root_path
    for part in parts:
        cur = cur / part
        if not allow_symlinks and cur.is_symlink():
            raise PathSafetyError(f"Symlink component refused: {rel_str!r}")

    resolved_root = root_path.resolve()
    resolved = cur.resolve()
    if not resolved.is_relative_to(resolved_root):
        raise PathSafetyError(f"Path escapes root {resolved_root}: {rel_str!r}")
    if must_exist and not cur.is_file():
        raise PathSafetyError(f"Missing or non-regular file: {rel_str!r}")
    return cur


def sha256_file(path: Path | str, *, chunk_bytes: int = 1024 * 1024) -> str:
    """Compute SHA-256 hex digest of a file using bounded streaming chunks."""
    if chunk_bytes <= 0:
        raise SchemaError("chunk_bytes must be positive")
    h = hashlib.sha256()
    with Path(path).open("rb") as handle:
        while True:
            chunk = handle.read(chunk_bytes)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def copy_chunked(
    src: Path | str,
    dst: Path | str,
    *,
    chunk_bytes: int = 1024 * 1024,
    max_bytes: int | None = None,
) -> tuple[str, int]:
    """Stream-copy ``src`` to ``dst`` atomically, returning ``(sha256_hex, size_bytes)``."""
    if chunk_bytes <= 0:
        raise SchemaError("chunk_bytes must be positive")
    src_path = Path(src)
    dst_path = Path(dst)
    dst_path.parent.mkdir(parents=True, exist_ok=True)
    h = hashlib.sha256()
    total = 0
    tmp_path: Path | None = None
    try:
        with src_path.open("rb") as reader, tempfile.NamedTemporaryFile(
            mode="wb",
            dir=dst_path.parent,
            prefix=f".{dst_path.name}.",
            suffix=".tmp",
            delete=False,
        ) as writer:
            tmp_path = Path(writer.name)
            while True:
                chunk = reader.read(chunk_bytes)
                if not chunk:
                    break
                total += len(chunk)
                if max_bytes is not None and total > max_bytes:
                    raise ResourceLimitError(
                        f"Copy exceeded max_bytes ({total} > {max_bytes}): {src_path}",
                        details={"size_bytes": total, "max_bytes": max_bytes},
                    )
                h.update(chunk)
                writer.write(chunk)
            writer.flush()
            os.fsync(writer.fileno())
        os.replace(tmp_path, dst_path)
        tmp_path = None
        _fsync_dir(dst_path.parent)
    finally:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)
    return h.hexdigest(), total


def run_checked(cmd: list[Any] | tuple[Any, ...], **kw: Any) -> subprocess.CompletedProcess[Any]:
    """Run a non-Blender command with check=True, coercing arguments to strings."""
    return subprocess.run([str(x) for x in cmd], check=True, **kw)


def ffprobe_json(path: Path | str) -> dict[str, Any]:
    """Probe media container streams and format metadata using ffprobe."""
    proc = run_checked(
        ["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", path],
        capture_output=True,
        text=True,
    )
    data = parse_json_strict(proc.stdout, label=f"ffprobe({path})")
    if not isinstance(data, dict):
        raise SchemaError(f"ffprobe did not return an object for {path}")
    return data


def video_stream(info: dict[str, Any]) -> dict[str, Any]:
    """Return primary non-attached-pic video stream from ffprobe JSON."""
    for stream in info.get("streams", ()):
        if stream.get("codec_type") == "video" and not stream.get("disposition", {}).get("attached_pic"):
            return stream
    raise SchemaError("Media contains no primary video stream")


def audio_stream(info: dict[str, Any]) -> dict[str, Any] | None:
    """Return first audio stream from ffprobe JSON, or None if absent."""
    return next((s for s in info.get("streams", ()) if s.get("codec_type") == "audio"), None)


def stream_start(stream: dict[str, Any]) -> float:
    """Return stream start_time in seconds (default 0.0)."""
    return float(stream.get("start_time") or 0.0)


def audio_hash(path: Path | str) -> str:
    """Return deterministic FFmpeg SHA-256 hash of decoded pcm_s32le audio stream."""
    proc = run_checked(
        ["ffmpeg", "-v", "error", "-i", path, "-map", "0:a:0", "-c:a", "pcm_s32le", "-f", "hash", "-hash", "sha256", "-"],
        capture_output=True,
        text=True,
    )
    return proc.stdout.strip()
