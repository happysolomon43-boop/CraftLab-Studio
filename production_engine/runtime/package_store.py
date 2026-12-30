"""Idempotent content-addressed package publisher & consumer (``COMPLETE.json`` written last).

A *package* is a directory of immutable files plus a ``COMPLETE.json`` marker
(``package-complete/v1``) listing every file's relative path, SHA-256, MD5 (the checksum Drive's API
reports), and byte size. Consumers treat a directory without ``COMPLETE.json`` as *not yet published*
(``open_package`` returns ``None``); any listed-file mutation, missing file, symlink, or unlisted extra
file fails closed.

Two stores share identical semantics:

* ``local`` — any local directory root.
* ``drive`` — a mounted/synced Drive folder root (``STUDIO_DRIVE_ROOT``); files are copied first and
  ``COMPLETE.json`` last so remote watchers never observe a partially-published package.
"""

from __future__ import annotations

import hashlib
import os
import shutil
from pathlib import Path
from typing import Any, Iterable, Mapping

from studio_core.io import (
    IntegrityError,
    PathSafetyError,
    SchemaError,
    canonical_sha256,
    read_json_strict,
    safe_file,
    write_json_atomic,
)
from studio_core.types import need
from studio_core.wire import PACKAGE_COMPLETE_SCHEMA, validate

COMPLETE_NAME = "COMPLETE.json"
STORE_KINDS = ("local", "drive")


def _digests(path: Path, chunk: int = 1024 * 1024) -> tuple[str, str, int]:
    sha = hashlib.sha256()
    md5 = hashlib.md5(usedforsecurity=False)
    size = 0
    with open(path, "rb") as fh:
        while True:
            block = fh.read(chunk)
            if not block:
                break
            sha.update(block)
            md5.update(block)
            size += len(block)
    return sha.hexdigest(), md5.hexdigest(), size


def _norm_rel(rel: str) -> str:
    rel = str(rel).replace("\\", "/")
    parts = rel.split("/")
    need(bool(rel) and not rel.startswith("/"), f"Package path must be relative: {rel!r}", exc=PathSafetyError)
    need(all(p not in ("", ".", "..") for p in parts), f"Unsafe package path: {rel!r}", exc=PathSafetyError)
    need(rel != COMPLETE_NAME, f"{COMPLETE_NAME} is reserved", exc=PathSafetyError)
    return rel


def _walk_files(root: Path) -> list[str]:
    out: list[str] = []
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        base = Path(dirpath)
        for d in list(dirnames):
            if (base / d).is_symlink():
                raise PathSafetyError(f"Symlinked directory inside package: {(base / d).relative_to(root)}")
        for name in filenames:
            p = base / name
            rel = p.relative_to(root).as_posix()
            if rel == COMPLETE_NAME:
                continue
            if p.is_symlink():
                raise PathSafetyError(f"Symlinked file inside package: {rel}")
            out.append(rel)
    return sorted(out)


def package_sha256(entries: Iterable[Mapping[str, Any]]) -> str:
    """Canonical digest of the sorted ``(path, sha256, bytes)`` listing (MD5 excluded)."""
    listing = sorted(({"path": e["path"], "sha256": e["sha256"], "bytes": int(e["bytes"])} for e in entries), key=lambda e: e["path"])
    return canonical_sha256(listing)


def store_root(kind: str = "local", root: Path | str | None = None) -> Path:
    need(kind in STORE_KINDS, f"Unknown package store {kind!r}", exc=SchemaError)
    if root is not None:
        return Path(root)
    if kind == "drive":
        env = os.environ.get("STUDIO_DRIVE_ROOT", "").strip()
        need(bool(env), "Drive store requires STUDIO_DRIVE_ROOT (mounted/synced Drive folder)", exc=SchemaError)
        return Path(env)
    raise SchemaError("Local store requires an explicit root directory")


def open_package(pkg_dir: Path | str, *, verify: bool = True) -> dict[str, Any] | None:
    """Return the verified ``COMPLETE.json`` document, or ``None`` if the package is not yet published.

    Fails closed (``IntegrityError``) on any byte mutation, missing file, or unlisted extra file.
    """
    root = Path(pkg_dir)
    if root.is_symlink():
        raise PathSafetyError(f"Symlinked package root refused: {root}")
    marker = root / COMPLETE_NAME
    if not root.is_dir() or not marker.is_file():
        return None
    doc = validate(PACKAGE_COMPLETE_SCHEMA, read_json_strict(marker))
    listed = {}
    for entry in doc["files"]:
        rel = _norm_rel(entry["path"])
        need(rel not in listed, f"Duplicate package entry {rel!r}", exc=IntegrityError)
        listed[rel] = entry
    if package_sha256(doc["files"]) != doc["package_sha256"]:
        raise IntegrityError("COMPLETE.json package_sha256 does not match its listing", code="ERR_PACKAGE_INTEGRITY")
    if not verify:
        return doc
    present = _walk_files(root)
    extra = sorted(set(present) - set(listed))
    if extra:
        raise IntegrityError(f"Unlisted extra files in package: {extra}", code="ERR_PACKAGE_EXTRA", details={"extra": extra})
    missing = sorted(set(listed) - set(present))
    if missing:
        raise IntegrityError(f"Package files missing: {missing}", code="ERR_PACKAGE_MISSING", details={"missing": missing})
    for rel, entry in listed.items():
        fp = safe_file(root, rel)
        sha, md5, size = _digests(fp)
        if (sha, md5, size) != (entry["sha256"], entry["md5"], entry["bytes"]):
            raise IntegrityError(
                f"Package file mutated: {rel}",
                code="ERR_PACKAGE_INTEGRITY",
                details={"path": rel, "expected": entry["sha256"], "actual": sha},
            )
    return doc


def _fsync_file(path: Path) -> None:
    with open(path, "rb") as fh:
        os.fsync(fh.fileno())


def publish_package(
    dest_dir: Path | str,
    files: Mapping[str, Path | str | bytes],
) -> dict[str, Any]:
    """Publish ``files`` (``rel_path -> source path | bytes``) into ``dest_dir`` with ``COMPLETE.json`` last.

    Idempotent: re-publishing identical content returns the existing marker; publishing different
    content over a completed package raises ``ERR_PACKAGE_CONFLICT`` (packages are immutable). A
    partially-written directory without ``COMPLETE.json`` is treated as garbage and replaced.
    """
    need(bool(files), "Cannot publish an empty package", exc=SchemaError)
    dest = Path(dest_dir)
    staged: dict[str, tuple[str, str, int, Path | bytes]] = {}
    for rel_raw, src in files.items():
        rel = _norm_rel(rel_raw)
        if isinstance(src, (bytes, bytearray)):
            data = bytes(src)
            staged[rel] = (hashlib.sha256(data).hexdigest(), hashlib.md5(data, usedforsecurity=False).hexdigest(), len(data), data)
        else:
            sp = Path(src)
            need(sp.is_file() and not sp.is_symlink(), f"Package source missing or symlink: {sp}", exc=PathSafetyError)
            sha, md5, size = _digests(sp)
            staged[rel] = (sha, md5, size, sp)
    entries = [{"path": rel, "sha256": v[0], "md5": v[1], "bytes": v[2]} for rel, v in sorted(staged.items())]
    pkg_sha = package_sha256(entries)

    existing = open_package(dest, verify=False) if dest.exists() else None
    if existing is not None:
        if existing["package_sha256"] != pkg_sha:
            raise IntegrityError(
                f"Package already published with different content: {dest}",
                code="ERR_PACKAGE_CONFLICT",
                details={"existing": existing["package_sha256"], "new": pkg_sha},
            )
        return {**open_package(dest), "idempotent": True}  # type: ignore[dict-item]
    if dest.exists():
        shutil.rmtree(dest)  # partial (never completed) publish: discard
    dest.mkdir(parents=True, exist_ok=True)
    for rel, (sha, _md5, _size, src) in sorted(staged.items()):
        target = dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(target.name + ".part")
        if isinstance(src, bytes):
            tmp.write_bytes(src)
        else:
            shutil.copyfile(src, tmp)
        _fsync_file(tmp)
        os.replace(tmp, target)
        need(_digests(target)[0] == sha, f"Copy verification failed for {rel}", exc=IntegrityError)
    doc = {"schema": PACKAGE_COMPLETE_SCHEMA, "package_sha256": pkg_sha, "files": entries}
    validate(PACKAGE_COMPLETE_SCHEMA, doc)
    write_json_atomic(dest / COMPLETE_NAME, doc, sort_keys=True)  # written LAST
    return {**doc, "idempotent": False}


def publish_directory(src_dir: Path | str, dest_dir: Path | str) -> dict[str, Any]:
    """Publish every regular file under ``src_dir`` (excluding any stale ``COMPLETE.json``)."""
    src = Path(src_dir)
    need(src.is_dir(), f"Source directory not found: {src}", exc=PathSafetyError)
    return publish_package(dest_dir, {rel: src / rel for rel in _walk_files(src)})


def package_ref(doc: Mapping[str, Any]) -> str:
    """``sha256:<package_sha256>`` reference for chaining digests (bundle -> build -> previs -> final)."""
    return f"sha256:{doc['package_sha256']}"
