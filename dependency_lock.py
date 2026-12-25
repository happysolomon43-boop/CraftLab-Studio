#!/usr/bin/env python3
"""Offline SHA-256 hash-locked dependency manager for Roblox Reference Studio.

Subcommands:
    generate --wheelhouse wheelhouse --lock requirements.lock
    verify   --wheelhouse wheelhouse --lock requirements.lock
    install  --wheelhouse wheelhouse --lock requirements.lock

All verification and installation commands run strictly offline using:
    pip install --no-index --find-links <wheelhouse> --require-hashes -r <lock>
"""
from __future__ import annotations

import argparse
from collections import defaultdict
import email.parser
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parent
_NAME_RE = re.compile(r"^[a-z0-9]([a-z0-9-]*[a-z0-9])?$")
_VER_RE = re.compile(r"^[A-Za-z0-9.!+_-]+$")
_HEX_RE = re.compile(r"^[0-9a-f]{64}$")


def _normalize_name(raw: str) -> str:
    return re.sub(r"[-_.]+", "-", raw.strip()).lower()


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(1024 * 1024):
            h.update(chunk)
    return h.hexdigest()


def _archive_identity(path: Path) -> tuple[str, str]:
    name = path.name
    if name.endswith(".whl"):
        with zipfile.ZipFile(path) as zf:
            meta_files = [m for m in zf.namelist() if re.fullmatch(r"[^/]+\.dist-info/METADATA", m)]
            if meta_files:
                raw = zf.read(meta_files[0]).decode("utf-8", errors="replace")
                msg = email.parser.Parser().parsestr(raw, headersonly=True)
                pkg = msg.get("Name")
                ver = msg.get("Version")
                if pkg and ver:
                    return _normalize_name(pkg), ver.strip()
        stem_parts = name[:-4].split("-")
        if len(stem_parts) >= 5:
            return _normalize_name(stem_parts[0]), stem_parts[1]
    elif name.endswith(".tar.gz"):
        base = name[:-7]
        if "-" in base:
            pkg, ver = base.rsplit("-", 1)
            return _normalize_name(pkg), ver
    elif name.endswith(".zip"):
        base = name[:-4]
        if "-" in base:
            pkg, ver = base.rsplit("-", 1)
            return _normalize_name(pkg), ver
    raise ValueError(f"Cannot determine package identity from archive: {path}")


def _write_text_atomic(target: Path, text: str) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=target.parent, prefix=f".{target.name}.", suffix=".tmp")
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, target)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def _scan_wheelhouse(wheelhouse: Path) -> dict[tuple[str, str], list[str]]:
    if not wheelhouse.is_dir():
        raise FileNotFoundError(f"Wheelhouse directory not found: {wheelhouse}")
    entries: dict[tuple[str, str], list[str]] = defaultdict(list)
    archives = sorted(
        p for p in wheelhouse.iterdir()
        if p.is_file() and (p.name.endswith(".whl") or p.name.endswith(".tar.gz") or p.name.endswith(".zip"))
    )
    if not archives:
        raise ValueError(f"No wheel or sdist archives found in {wheelhouse}")
    for archive in archives:
        pkg, ver = _archive_identity(archive)
        if not _NAME_RE.match(pkg) or not _VER_RE.match(ver):
            raise ValueError(f"Invalid package identity {pkg}=={ver} from {archive.name}")
        entries[(pkg, ver)].append(_sha256_file(archive))
    return {key: sorted(set(hashes)) for key, hashes in sorted(entries.items())}


def _parse_lock(lock_path: Path) -> dict[tuple[str, str], list[str]]:
    if not lock_path.is_file():
        raise FileNotFoundError(f"Lock file not found: {lock_path}")
    text = lock_path.read_text(encoding="utf-8")
    logical_lines: list[str] = []
    buf = ""
    for raw in text.splitlines():
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.endswith("\\"):
            buf += stripped[:-1] + " "
        else:
            buf += stripped
            logical_lines.append(buf.strip())
            buf = ""
    if buf.strip():
        raise ValueError("Lock file ends with dangling line continuation")

    parsed: dict[tuple[str, str], list[str]] = {}
    for line in logical_lines:
        parts = line.split()
        spec = parts[0]
        if "==" not in spec:
            raise ValueError(f"Lock entry must pin exact version with '==': {spec}")
        pkg_raw, ver = spec.split("==", 1)
        pkg = _normalize_name(pkg_raw)
        if not _NAME_RE.match(pkg) or not _VER_RE.match(ver):
            raise ValueError(f"Invalid locked package specifier: {spec}")
        hashes: list[str] = []
        for token in parts[1:]:
            if not token.startswith("--hash=sha256:"):
                raise ValueError(f"Unexpected lock option in {spec}: {token}")
            digest = token.split("sha256:", 1)[1].lower()
            if not _HEX_RE.match(digest):
                raise ValueError(f"Invalid SHA-256 hash in {spec}: {digest}")
            hashes.append(digest)
        if not hashes:
            raise ValueError(f"Missing --hash=sha256:... for {spec}")
        key = (pkg, ver)
        if key in parsed:
            raise ValueError(f"Duplicate lock entry: {pkg}=={ver}")
        parsed[key] = sorted(set(hashes))
    if not parsed:
        raise ValueError(f"Lock file contains no packages: {lock_path}")
    return parsed


def generate_lock(wheelhouse: Path, lock_path: Path) -> dict[str, object]:
    entries = _scan_wheelhouse(wheelhouse)
    lines = [
        "# Offline SHA-256 hash-locked core dependencies (generated by dependency_lock.py).",
        "# Install strictly offline with:",
        "#   python3 dependency_lock.py install --wheelhouse wheelhouse --lock requirements.lock",
        "",
    ]
    for (pkg, ver), hashes in entries.items():
        lines.append(f"{pkg}=={ver} \\")
        for idx, digest in enumerate(hashes):
            suffix = " \\" if idx < len(hashes) - 1 else ""
            lines.append(f"    --hash=sha256:{digest}{suffix}")
    lines.append("")
    _write_text_atomic(lock_path, "\n".join(lines))
    return {"lock": str(lock_path), "wheelhouse": str(wheelhouse), "packages": len(entries)}


def verify_lock(wheelhouse: Path, lock_path: Path, *, dry_run: bool = True) -> dict[str, object]:
    locked = _parse_lock(lock_path)
    available = _scan_wheelhouse(wheelhouse)
    missing: list[str] = []
    for key, hashes in locked.items():
        avail_hashes = set(available.get(key, ()))
        for h in hashes:
            if h not in avail_hashes:
                missing.append(f"{key[0]}=={key[1]}:{h}")
    if missing:
        raise ValueError(f"Wheelhouse missing locked archive hashes: {', '.join(missing)}")
    if dry_run:
        cmd = [
            sys.executable,
            "-m",
            "pip",
            "install",
            "--no-index",
            "--find-links",
            str(wheelhouse),
            "--require-hashes",
            "-r",
            str(lock_path),
            "--dry-run",
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True)
        if proc.returncode != 0:
            raise RuntimeError(
                f"Offline pip hash verification failed (exit {proc.returncode}): {proc.stderr or proc.stdout}"
            )
    return {
        "ok": True,
        "lock": str(lock_path),
        "wheelhouse": str(wheelhouse),
        "packages": len(locked),
        "hashes": sum(len(v) for v in locked.values()),
    }


def install_lock(wheelhouse: Path, lock_path: Path) -> dict[str, object]:
    verify_lock(wheelhouse, lock_path, dry_run=False)
    cmd = [
        sys.executable,
        "-m",
        "pip",
        "install",
        "--no-index",
        "--find-links",
        str(wheelhouse),
        "--require-hashes",
        "-r",
        str(lock_path),
    ]
    subprocess.run(cmd, check=True)
    return {"ok": True, "lock": str(lock_path), "wheelhouse": str(wheelhouse), "installed": True}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="action", required=True)
    for act in ("generate", "verify", "install"):
        sp = sub.add_parser(act)
        sp.add_argument("--wheelhouse", type=Path, default=ROOT / "wheelhouse")
        sp.add_argument("--lock", type=Path, default=ROOT / "requirements.lock")
    args = ap.parse_args(argv)
    wheelhouse = args.wheelhouse.resolve()
    lock_path = args.lock.resolve()
    if args.action == "generate":
        result = generate_lock(wheelhouse, lock_path)
    elif args.action == "verify":
        result = verify_lock(wheelhouse, lock_path, dry_run=True)
    else:
        result = install_lock(wheelhouse, lock_path)
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
