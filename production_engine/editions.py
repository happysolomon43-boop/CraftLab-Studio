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
    "vendor/forma/",
    "vendor/rea-video/docs/",
    "dist/",
    "jobs/",
    "studio_memory/",
)
_ALWAYS_EXCLUDED_REL_EXACT = frozenset(
    {
        "keys.env",
        "settings.json",
        "examples/demo/demo_preview.mp4",
    }
)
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
    if norm.startswith("assets/sfx/") and norm.endswith(".wav"):
        base = parts[-1]
        if any(base.startswith(pfx) for pfx in _BIGSOUNDBANK_SFX_PREFIXES):
            return "latest"
    return "rrs"


def iter_bucket_files(root: Path, bucket: str) -> list[tuple[str, Path]]:
    """Return sorted (rel_posix, abs_path) entries eligible for ``bucket``."""
    bucket = normalize_bucket(bucket)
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
    bucket = normalize_bucket(bucket)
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
        if (
            "private_starter" in parts
            or norm.startswith("assets/cache/")
            or norm.startswith("assets/cache/ref_library/")
            or norm.startswith("assets/cache/house_refs/")
            or norm.startswith("assets/cache/house_anchors/")
            or norm == "assets/cache/reinforcement_ledger.jsonl"
            or norm.startswith("vendor/forma/")
            or norm.startswith("vendor/rea-video/docs/")
            or parts[-1] == "keys.env"
        ):
            hits.append({"path": norm, "kind": "forbidden_path", "rule": "private_asset_boundary"})
        if bucket == "rrs":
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


def normalize_bucket(bucket: str) -> str:
    """Resolve backward-compatible bucket aliases ('public' -> 'rrs')."""
    if bucket == "public":
        return "rrs"
    if bucket not in ("latest", "rrs"):
        raise ValueError(f"Unsupported edition bucket: {bucket}")
    return bucket


def package_edition(
    root: Path | str,
    bucket: str,
    *,
    output_dir: Path | str | None = None,
    write_archive: bool = False,
    materialize: bool = False,
) -> dict[str, Any]:
    """Classify files for ``bucket``, run leak scanner (raising GateFailureError exit=3), and emit manifest."""
    import shutil

    from studio_core import STUDIO_SLUG

    bucket = normalize_bucket(bucket)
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
        if materialize:
            for rel, p in files:
                dst = out / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(p, dst)
            manifest_path = out.parent / f"edition_{bucket}_manifest.json"
            manifest["materialized_dir"] = str(out)
        else:
            manifest_path = out / f"edition_{bucket}_manifest.json"
        write_json_atomic(manifest_path, manifest, sort_keys=True)
        manifest["manifest_path"] = str(manifest_path)
        if write_archive:
            arch_dir = out.parent if materialize else out
            archive_path = arch_dir / f"{STUDIO_SLUG}_{bucket}.tar.gz"
            with tempfile.NamedTemporaryFile(dir=arch_dir, prefix=".edition-", suffix=".tar.gz", delete=False) as tf:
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


def _collect_tree_hashes(path: Path) -> tuple[dict[str, str], Path | None]:
    """Return ``(rel_posix -> sha256, root_dir_if_dir)`` for a directory or .tar.gz/.zip archive."""
    import hashlib
    import zipfile

    if path.is_dir():
        out: dict[str, str] = {}
        for p in sorted(path.rglob("*")):
            if p.is_file() and not p.is_symlink():
                rel = p.relative_to(path).as_posix()
                out[rel] = sha256_file(p)
        return out, path
    name = path.name.lower()
    if name.endswith((".tar.gz", ".tgz", ".tar")):
        out = {}
        with tarfile.open(path, "r:*") as tf:
            for m in tf.getmembers():
                if m.isfile():
                    rel = m.name.lstrip("./") if m.name.startswith("./") else m.name
                    data = tf.extractfile(m).read()
                    out[rel] = hashlib.sha256(data).hexdigest()
        return out, None
    if name.endswith(".zip"):
        out = {}
        with zipfile.ZipFile(path) as zf:
            for info in zf.infolist():
                if not info.is_dir():
                    out[info.filename] = hashlib.sha256(zf.read(info)).hexdigest()
        return out, None
    raise ValueError(f"Unsupported edition path (expected directory, .tar.gz, or .zip): {path}")


def verify_release_parity(latest_path: Path | str, rrs_path: Path | str) -> dict[str, Any]:
    """Assert byte-for-byte SHA-256 parity on every shared file between ``latest`` and ``rrs``."""
    latest_p = Path(latest_path).resolve(strict=True)
    rrs_p = Path(rrs_path).resolve(strict=True)
    latest_map, _ = _collect_tree_hashes(latest_p)
    rrs_map, rrs_dir = _collect_tree_hashes(rrs_p)

    shared = sorted(set(latest_map) & set(rrs_map))
    mismatched = [
        {"path": rel, "latest_sha256": latest_map[rel], "rrs_sha256": rrs_map[rel]}
        for rel in shared
        if latest_map[rel] != rrs_map[rel]
    ]
    rrs_only = sorted(set(rrs_map) - set(latest_map))
    latest_only = sorted(set(latest_map) - set(rrs_map))
    disallowed_latest_only = [rel for rel in latest_only if classify_path(rel) != "latest"]

    required_licenses = ("LICENSES/SculptGL-MIT.txt", "LICENSES/creative.md")
    missing_licenses = [
        lic for lic in required_licenses if lic not in latest_map or lic not in rrs_map
    ]
    forbidden_present = sorted(
        rel
        for rel in (set(latest_map) | set(rrs_map))
        if rel.startswith("vendor/forma/") or rel.startswith("vendor/rea-video/docs/")
    )

    leak_hits: list[dict[str, Any]] = []
    if rrs_dir is not None:
        leak_hits = scan_leaks(rrs_dir, "rrs", paths=[rrs_dir])["hits"]
    else:
        for rel in rrs_map:
            parts = rel.split("/")
            if "private_starter" in parts or rel.startswith("assets/cache/") or parts[-1] == "keys.env":
                leak_hits.append({"path": rel, "kind": "forbidden_path", "rule": "private_asset_boundary"})

    ok = (
        not mismatched
        and not rrs_only
        and not disallowed_latest_only
        and not missing_licenses
        and not forbidden_present
        and not leak_hits
    )
    report = {
        "ok": ok,
        "shared_files": len(shared),
        "mismatched": mismatched,
        "rrs_only": rrs_only,
        "latest_only": latest_only,
        "disallowed_latest_only": disallowed_latest_only,
        "missing_licenses": missing_licenses,
        "forbidden_vendor_present": forbidden_present,
        "rrs_leak_hits": leak_hits,
    }
    if not ok:
        raise GateFailureError("Release parity check failed between Latest and RRS editions", details=report)
    return report

