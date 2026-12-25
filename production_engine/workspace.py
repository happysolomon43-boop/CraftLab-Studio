"""Independent studio workspaces with kernel-released flock locks and configurable projects root."""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import shutil
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from studio_core.io import read_json_strict, sha256_file, studio_root, write_json_atomic
from studio_core.types import ident

ROOT = studio_root()


def projects_root(root: Path | str | None = None) -> Path:
    """Return configured projects directory (STUDIO_PROJECTS_ROOT or <ROOT>/projects)."""
    override = os.environ.get("STUDIO_PROJECTS_ROOT")
    if override and root is None:
        return Path(override).expanduser().resolve()
    base = Path(root).resolve() if root is not None else studio_root()
    return base / "projects"


def project_dir(name: str, root: Path | str | None = None) -> Path:
    """Resolve project directory under projects/, falling back read-only to legacy bounce/clips/."""
    safe_name = ident(name)
    primary = projects_root(root) / safe_name
    if primary.exists():
        return primary
    base = Path(root).resolve() if root is not None else studio_root()
    legacy = base / "bounce" / "clips" / safe_name
    if legacy.exists():
        return legacy
    return primary


def _lock_file_for(path: Path) -> Path:
    lock_dir = Path(tempfile.gettempdir()) / f"rrs_workspace_locks_{os.getuid()}"
    lock_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    digest = hashlib.sha256(str(path.resolve()).encode("utf-8")).hexdigest()
    return lock_dir / f"{digest}.lock"


@contextmanager
def reservation(path: Path | str) -> Iterator[Path]:
    """Acquire an exclusive non-blocking flock automatically released by kernel on SIGKILL."""
    target = Path(path)
    lock_file = _lock_file_for(target)
    lock_file.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(lock_file, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ValueError(
                f"Resource reserved: {target}; inspect active owner before retrying"
            ) from exc
        os.ftruncate(fd, 0)
        os.write(fd, (json.dumps({"pid": os.getpid()}) + "\n").encode("utf-8"))
        yield lock_file
    finally:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


def _locate_project(root: Path, name: str) -> Path:
    p_new = root / "projects" / name
    if p_new.is_dir():
        return p_new
    p_old = root / "bounce" / "clips" / name
    if p_old.is_dir():
        return p_old
    return p_new


def create(destination: Path | str, projects: tuple[str, ...] = (), root: Path | str = ROOT) -> dict:
    """Copy a complete runtime plus selected projects without sharing inode data or secrets."""
    root_path = Path(root).resolve()
    dest = Path(destination).expanduser().resolve()
    if dest == root_path or dest.is_relative_to(root_path) or root_path.is_relative_to(dest):
        raise ValueError("Workspace must be outside the source studio tree")
    names = [ident(n) for n in projects]
    if len(set(names)) != len(names):
        raise ValueError("Duplicate project")
    if not (root_path / "production_studio.py").is_file():
        raise ValueError("Missing studio runtime")

    located: dict[str, Path] = {}
    for n in names:
        p = _locate_project(root_path, n)
        if not p.is_dir() or (p / ".production_lock" / "owner.json").exists():
            raise ValueError(f"Project missing or active: {n}")
        located[n] = p
    for n in names:
        meta = located[n] / "production.json"
        if meta.is_file():
            doc = read_json_strict(meta)
            if doc.get("mode") == "hybrid" and doc.get("visual_project") not in names:
                raise ValueError("Include hybrid visual project explicitly: " + str(doc.get("visual_project")))

    dest.parent.mkdir(parents=True, exist_ok=True)
    skip_names = {"__pycache__", ".git", ".pytest_cache", "keys.env", ".production_lock", ".quarantine", "wheelhouse"}

    def ignore(folder: str, entries: list[str]) -> set[str]:
        rel = Path(folder).relative_to(root_path)
        omit = {
            n
            for n in entries
            if n in skip_names
            or n.endswith((".pyc", ".tmp", ".flock", ".workspace.lock"))
            or n == ".env"
            or (n.startswith(".env.") and not n.endswith(".example"))
            or n.startswith(".initialize_")
        }
        if rel in (Path("bounce/clips"), Path("projects")):
            omit.update(n for n in entries if n not in names and n != ".keep")
        if rel == Path("bounce"):
            omit.add("out")
        if rel == Path("assets"):
            omit.update(("cache", "private_starter"))
        if rel == Path("vendor"):
            omit.add("blender_source")
        if rel == Path("."):
            omit.update(("visual_work", "workspace.json", "coordination_artifacts"))
        return omit

    with reservation(dest.parent / f".{dest.name}.workspace_lock"):
        if dest.exists():
            raise ValueError("Destination exists")
        with tempfile.TemporaryDirectory(prefix=".studio_", dir=dest.parent) as temp:
            stage = Path(temp) / "runtime"

            def scan() -> dict[str, str]:
                result: dict[str, str] = {}
                for folder, dirs, files in os.walk(root_path):
                    omitted = ignore(folder, dirs + files)
                    dirs[:] = [n for n in dirs if n not in omitted]
                    for n in dirs + [n for n in files if n not in omitted]:
                        p = Path(folder) / n
                        if p.is_symlink():
                            raise ValueError("Symlink in workspace input: " + str(p))
                        if p.is_file():
                            result[str(p.relative_to(root_path))] = sha256_file(p)
                return result

            before = scan()
            shutil.copytree(root_path, stage, ignore=ignore, symlinks=False)
            copied: dict[str, str] = {}
            for p in stage.rglob("*"):
                if p.is_file():
                    source = root_path / p.relative_to(stage)
                    if source.is_symlink() or sha256_file(p) != sha256_file(source):
                        raise ValueError(f"Source changed during workspace creation: {source}")
                    copied[str(p.relative_to(stage))] = sha256_file(p)
            if before != copied or before != scan():
                raise ValueError("Source tree changed during workspace creation")
            count = len(copied)
            for n in names:
                if (located[n] / ".production_lock").exists():
                    raise ValueError("Project became active during snapshot")
            write_json_atomic(
                stage / "workspace.json",
                {"schema": 1, "copied_files": count, "projects": names, "secrets_copied": False},
            )
            stage.rename(dest)
    return {
        "directory": str(dest),
        "files": count,
        "projects": names,
        "command": str(dest / "production_studio.py"),
    }
