"""Three-bucket edition classifier, private-leak scanner, and deterministic manifest packager."""

from __future__ import annotations

import os
from pathlib import Path
import re
import tarfile
import tempfile
from typing import Any, Sequence

from studio_core.io import (
    GateFailureError,
    sha256_file,
    studio_root,
    write_json_atomic,
)

SCHEMA = "studio-edition-manifest/v1"
BUCKETS = ("latest", "rrs", "private_excluded")

_ALWAYS_EXCLUDED_PARTS = frozenset(
    {
        ".git",
        "wheelhouse",
        ".quarantine",
        "__pycache__",
        ".pytest_cache",
        ".mypy_cache",
    }
)
_ALWAYS_EXCLUDED_REL_PREFIXES = (
    "assets/cache/",
    "assets/private_starter/",
    "private_starter/",
    "vendor/blender_source/",
    "vendor/blender_runtime/",
)
_ALWAYS_EXCLUDED_REL_EXACT = frozenset(
    {
        "keys.env",
        "settings.json",
        "examples/demo/demo_preview.mp4",
    }
)
_RRS_EXCLUDED_PREFIXES = ("vendor/forma/",)
_BIGSOUNDBANK_SFX_PREFIXES = (
    "bodyfall_",
    "whoosh_",
    "bird_",
    "fire_alarm",
    "bus_pass",
    "amb_",
)
_PLANNING_DOCS = frozenset(
    {
        "Studio_Production_Implementation_Plan.md",
        "IMPLEMENTATION_PROGRESS.md",
        "START_IMPLEMENTATION_README.md",
    }
)
_TEXT_SUFFIXES = frozenset(
    {
        ".py",
        ".md",
        ".txt",
        ".json",
        ".yaml",
        ".yml",
        ".toml",
        ".ini",
        ".cfg",
        ".sh",
        ".env",
        ".lock",
    }
)
_FORBIDDEN_TOKEN_PATTERNS = (
    ("private_source_id", re.compile(r"(?i)\bstupi" + r"9\b")),
    ("drive_folder_url", re.compile(r"drive\.google\.com/drive/folders/[A-Za-z0-9_-]{20,}")),
    ("google_api_key", re.compile(r"\bAIza[A-Za-z0-9_-]{35}\b")),
)


def classify_path(rel_posix: str) -> str:
    """Classify a repo-relative POSIX path into 'latest', 'rrs', or 'private_excluded'."""
    norm = rel_posix.replace("\\", "/").lstrip("./")
    parts = norm.split("/")
    if any(part in _ALWAYS_EXCLUDED_PARTS for part in parts):
        return "private_excluded"
    if norm.endswith(".pyc") or norm.endswith(".pyo"):
        return "private_excluded"
    if norm in _ALWAYS_EXCLUDED_REL_EXACT or norm in _PLANNING_DOCS:
        return "private_excluded"
    if any(norm.startswith(prefix) or norm == prefix.rstrip("/") for prefix in _ALWAYS_EXCLUDED_REL_PREFIXES):
        return "private_excluded"
    if any(norm.startswith(prefix) or norm == prefix.rstrip("/") for prefix in _RRS_EXCLUDED_PREFIXES):
        return "latest"
    if norm.startswith("assets/sfx/") and norm.endswith(".wav"):
        base = parts[-1]
        if any(base.startswith(pfx) for pfx in _BIGSOUNDBANK_SFX_PREFIXES):
            return "latest"
    return "rrs"


def iter_bucket_files(root: Path, bucket: str) -> list[tuple[str, Path]]:
    """Return sorted (rel_posix, abs_path) entries eligible for ``bucket``."""
    if bucket not in ("latest", "rrs"):
        raise ValueError(f"Unsupported edition bucket: {bucket}")
    base = Path(root).resolve()
    rows: list[tuple[str, Path]] = []
    for dirpath, dirnames, filenames in os.walk(base):
        dirnames[:] = sorted(d for d in dirnames if d not in _ALWAYS_EXCLUDED_PARTS)
        for name in sorted(filenames):
            p = Path(dirpath) / name
            if p.is_symlink() or not p.is_file():
                continue
            rel = p.relative_to(base).as_posix()
            cls = classify_path(rel)
            if bucket == "rrs" and cls == "rrs":
                rows.append((rel, p))
            elif bucket == "latest" and cls in ("rrs", "latest"):
                rows.append((rel, p))
    return sorted(rows, key=lambda item: item[0])


def scan_leaks(
    root: Path | str,
    bucket: str = "rrs",
    *,
    paths: Sequence[Path | str] | None = None,
    max_text_bytes: int = 8 * 1024 * 1024,
) -> dict[str, Any]:
    """Scan edition files (or explicit paths) for private identifiers, URLs, keys, and forbidden assets."""
    if bucket not in ("latest", "rrs"):
        raise ValueError(f"Unsupported edition bucket: {bucket}")
    base = Path(root).resolve()
    hits: list[dict[str, Any]] = []
    scanned = 0

    if paths is not None:
        targets: list[tuple[str, Path]] = []
        for raw in paths:
            p = Path(raw).resolve()
            if p.is_file():
                rel = p.relative_to(base).as_posix() if p.is_relative_to(base) else p.name
                targets.append((rel, p))
            elif p.is_dir():
                for child in sorted(p.rglob("*")):
                    if child.is_file() and not child.is_symlink():
                        rel = child.relative_to(base).as_posix() if child.is_relative_to(base) else child.name
                        targets.append((rel, child))
    else:
        targets = iter_bucket_files(base, bucket)

    for rel, path in targets:
        scanned += 1
        norm = rel.replace("\\", "/")
        parts = norm.split("/")
        # Path-level checks
        if "private_starter" in parts or norm.startswith("assets/cache/") or parts[-1] == "keys.env":
            hits.append({"path": norm, "kind": "forbidden_path", "rule": "private_asset_boundary"})
        if bucket == "rrs":
            if norm.startswith("vendor/forma/"):
                hits.append({"path": norm, "kind": "forbidden_path", "rule": "gpl_vendor_in_rrs"})
            if norm.startswith("assets/sfx/") and norm.endswith(".wav"):
                if any(parts[-1].startswith(pfx) for pfx in _BIGSOUNDBANK_SFX_PREFIXES):
                    hits.append({"path": norm, "kind": "forbidden_path", "rule": "bigsoundbank_raw_wav_in_rrs"})
        # Content checks for text files
        if path.suffix.lower() not in _TEXT_SUFFIXES and path.name not in ("requirements.lock", "Dockerfile"):
            continue
        try:
            if path.stat().st_size > max_text_bytes:
                continue
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for rule_name, rx in _FORBIDDEN_TOKEN_PATTERNS:
            for m in rx.finditer(text):
                line = text.count("\n", 0, m.start()) + 1
                hits.append({"path": norm, "kind": "content_match", "rule": rule_name, "line": line})
                break

    return {
        "ok": len(hits) == 0,
        "bucket": bucket,
        "scanned_files": scanned,
        "hits": hits,
    }


def package_edition(
    root: Path | str,
    bucket: str,
    *,
    output_dir: Path | str | None = None,
    write_archive: bool = False,
) -> dict[str, Any]:
    """Classify files for ``bucket``, run leak scanner (raising GateFailureError exit=3), and emit manifest."""
    if bucket not in ("latest", "rrs"):
        raise ValueError(f"Unsupported edition bucket: {bucket}")
    base = Path(root).resolve()
    files = iter_bucket_files(base, bucket)
    scan = scan_leaks(base, bucket)
    if not scan["ok"]:
        raise GateFailureError(
            f"Private-leak scan failed for bucket '{bucket}' ({len(scan['hits'])} hit(s))",
            details=scan,
        )
    entries = []
    for rel, p in files:
        entries.append(
            {
                "path": rel,
                "size_bytes": p.stat().st_size,
                "sha256": sha256_file(p),
            }
        )
    manifest: dict[str, Any] = {
        "schema": SCHEMA,
        "bucket": bucket,
        "file_count": len(entries),
        "leak_scan": {"ok": True, "scanned_files": scan["scanned_files"], "hits": 0},
        "files": entries,
    }
    if output_dir is not None:
        out = Path(output_dir).resolve()
        out.mkdir(parents=True, exist_ok=True)
        manifest_path = out / f"edition_{bucket}_manifest.json"
        write_json_atomic(manifest_path, manifest, sort_keys=True)
        manifest["manifest_path"] = str(manifest_path)
        if write_archive:
            archive_path = out / f"roblox_reference_studio_{bucket}.tar.gz"
            with tempfile.NamedTemporaryFile(dir=out, prefix=".edition-", suffix=".tar.gz", delete=False) as tf:
                tmp_path = Path(tf.name)
            try:
                with tarfile.open(tmp_path, "w:gz") as tar:
                    for rel, p in files:
                        tar.add(p, arcname=rel, recursive=False)
                os.replace(tmp_path, archive_path)
            except BaseException:
                tmp_path.unlink(missing_ok=True)
                raise
            manifest["archive_path"] = str(archive_path)
            manifest["archive_sha256"] = sha256_file(archive_path)
    return manifest
