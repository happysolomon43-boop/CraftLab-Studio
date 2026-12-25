"""Atomic ProjectSnapshot state, portable resume, and non-mutating RC2 project migrator."""

from __future__ import annotations

import dataclasses
import os
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from studio_core.io import (
    IntegrityError,
    PathSafetyError,
    SchemaError,
    read_json_strict,
    safe_file,
    sha256_file,
    write_json_atomic,
)
from studio_core.types import EpistemicTag, fields, ident, migrate_epistemic_tag, need, parse_fps

SNAPSHOT_SCHEMA = "project-snapshot/v1"
SNAPSHOT_FILE = "project_snapshot.json"


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def _rewrite_epistemic_tags(obj: Any) -> tuple[Any, int]:
    """Recursively migrate legacy 'estimated' epistemic/basis values to 'inferred'."""
    count = 0
    if isinstance(obj, dict):
        out: dict[str, Any] = {}
        for k, v in obj.items():
            if k in ("epistemic", "epistemic_tag", "basis") and v == "estimated":
                out[k] = migrate_epistemic_tag("estimated").value
                count += 1
            else:
                nv, c = _rewrite_epistemic_tags(v)
                out[k] = nv
                count += c
        return out, count
    if isinstance(obj, list):
        out_list = []
        for item in obj:
            nv, c = _rewrite_epistemic_tags(item)
            out_list.append(nv)
            count += c
        return out_list, count
    return obj, count


@dataclasses.dataclass
class ProjectSnapshot:
    """Portable project resume state (project-snapshot/v1)."""

    project_id: str
    active_fps: str = "24/1"
    format_profile: dict[str, Any] = dataclasses.field(
        default_factory=lambda: {"width": 1920, "height": 1080, "aspect": "16:9"}
    )
    masters: dict[str, Any] = dataclasses.field(default_factory=dict)
    shots: dict[str, Any] = dataclasses.field(default_factory=dict)
    open_defects: list[dict[str, Any]] = dataclasses.field(default_factory=list)
    failed_attempts: list[dict[str, Any]] = dataclasses.field(default_factory=list)
    pending_remote_jobs: list[dict[str, Any]] = dataclasses.field(default_factory=list)
    provenance: dict[str, Any] = dataclasses.field(default_factory=dict)
    updated_utc: str = dataclasses.field(default_factory=_utc_now)
    schema: str = SNAPSHOT_SCHEMA

    def to_dict(self) -> dict[str, Any]:
        fps = parse_fps(self.active_fps).as_str()
        return {
            "schema": self.schema,
            "project_id": self.project_id,
            "updated_utc": self.updated_utc,
            "active_fps": fps,
            "format_profile": dict(self.format_profile),
            "masters": dict(self.masters),
            "shots": dict(self.shots),
            "open_defects": list(self.open_defects),
            "failed_attempts": list(self.failed_attempts),
            "pending_remote_jobs": list(self.pending_remote_jobs),
            "provenance": dict(self.provenance),
        }

    @classmethod
    def from_dict(cls, doc: dict[str, Any]) -> "ProjectSnapshot":
        fields(
            doc,
            (
                "schema",
                "project_id",
                "updated_utc",
                "active_fps",
                "format_profile",
                "masters",
                "shots",
                "open_defects",
                "failed_attempts",
                "pending_remote_jobs",
            ),
            ("provenance",),
            label="ProjectSnapshot",
        )
        need(doc["schema"] == SNAPSHOT_SCHEMA, f"Unsupported snapshot schema: {doc['schema']!r}")
        ident(doc["project_id"], label="project_id")
        fps_str = parse_fps(doc["active_fps"]).as_str()
        return cls(
            schema=doc["schema"],
            project_id=doc["project_id"],
            updated_utc=str(doc["updated_utc"]),
            active_fps=fps_str,
            format_profile=dict(doc["format_profile"]),
            masters=dict(doc["masters"]),
            shots=dict(doc["shots"]),
            open_defects=list(doc["open_defects"]),
            failed_attempts=list(doc["failed_attempts"]),
            pending_remote_jobs=list(doc["pending_remote_jobs"]),
            provenance=dict(doc.get("provenance") or {}),
        )


def load_snapshot(project_dir: Path | str) -> ProjectSnapshot:
    proj = Path(project_dir)
    path = proj / SNAPSHOT_FILE
    need(path.is_file(), f"Missing {SNAPSHOT_FILE} in {proj}", exc=PathSafetyError)
    return ProjectSnapshot.from_dict(read_json_strict(path))


def save_snapshot(project_dir: Path | str, snap: ProjectSnapshot) -> str:
    proj = Path(project_dir)
    proj.mkdir(parents=True, exist_ok=True)
    snap.updated_utc = _utc_now()
    return write_json_atomic(proj / SNAPSHOT_FILE, snap.to_dict(), sort_keys=True)


def _clear_stale_lock(lock_dir: Path) -> bool:
    if not lock_dir.is_dir():
        return False
    owner_file = lock_dir / "owner.json"
    if not owner_file.is_file():
        return False
    try:
        owner = read_json_strict(owner_file)
        pid = int(owner.get("pid", 0))
    except (ValueError, TypeError, SchemaError):
        return False
    if pid > 0 and not _pid_alive(pid):
        shutil.rmtree(lock_dir)
        return True
    return False


def resume_project(project_dir: Path | str) -> dict[str, Any]:
    """Validate snapshot digests, clear stale dead-PID locks, and surface defects/jobs."""
    proj = Path(project_dir).resolve()
    snap = load_snapshot(proj)
    cleared_locks: list[str] = []
    for lock_name in (".production_lock", ".workspace.lock"):
        candidate = proj / lock_name
        if candidate.is_dir() and _clear_stale_lock(candidate):
            cleared_locks.append(lock_name)

    digest_errors: list[dict[str, str]] = []
    for mid, meta in snap.masters.items():
        rel_path = meta.get("path")
        expected = meta.get("revision_sha256")
        if rel_path and expected:
            try:
                p = safe_file(proj, rel_path)
                actual = sha256_file(p)
                if actual != expected:
                    digest_errors.append({"scope": f"master:{mid}", "path": rel_path, "reason": "sha256_mismatch"})
            except PathSafetyError as exc:
                digest_errors.append({"scope": f"master:{mid}", "path": str(rel_path), "reason": str(exc)})

    for sid, meta in snap.shots.items():
        rel_path = meta.get("latest_render_path")
        expected = meta.get("latest_render_sha256")
        if rel_path and expected:
            try:
                p = safe_file(proj, rel_path)
                actual = sha256_file(p)
                if actual != expected:
                    digest_errors.append({"scope": f"shot:{sid}", "path": rel_path, "reason": "sha256_mismatch"})
            except PathSafetyError as exc:
                digest_errors.append({"scope": f"shot:{sid}", "path": str(rel_path), "reason": str(exc)})

    return {
        "schema": SNAPSHOT_SCHEMA,
        "project_id": snap.project_id,
        "project_dir": str(proj),
        "active_fps": snap.active_fps,
        "resumable": len(digest_errors) == 0,
        "cleared_stale_locks": cleared_locks,
        "digest_errors": digest_errors,
        "open_defects": snap.open_defects,
        "failed_attempts": snap.failed_attempts,
        "pending_remote_jobs": snap.pending_remote_jobs,
    }


def _tree_digests(root: Path) -> dict[str, str]:
    result: dict[str, str] = {}
    for p in sorted(root.rglob("*")):
        if p.is_symlink():
            raise PathSafetyError(f"Symlink refused during migration: {p}")
        if p.is_file():
            result[p.relative_to(root).as_posix()] = sha256_file(p)
    return result


def migrate_rc2_project(src_dir: Path | str, dst_dir: Path | str) -> dict[str, Any]:
    """Non-mutating migration of an RC2 project directory into ProjectSnapshot v1."""
    src = Path(src_dir).expanduser().resolve(strict=True)
    dst = Path(dst_dir).expanduser().resolve()
    need(src.is_dir(), f"Source project directory not found: {src}", exc=PathSafetyError)
    need(not dst.exists(), f"Migration destination already exists: {dst}", exc=PathSafetyError)
    need(
        dst != src and not dst.is_relative_to(src) and not src.is_relative_to(dst),
        "Migration destination must be separate from source directory",
        exc=PathSafetyError,
    )

    before_hashes = _tree_digests(src)
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(src, dst, symlinks=False)

    migrated_files: dict[str, str] = {}
    def _load_opt(rel_name: str) -> dict[str, Any] | None:
        p = dst / rel_name
        if not p.is_file():
            return None
        migrated_files[rel_name] = sha256_file(p)
        return read_json_strict(p)

    prod = _load_opt("production.json")
    kernel_state = _load_opt("unified_kernel/state.json")
    ref_meta = _load_opt("reference.json")
    plan = _load_opt("reference_plan.json") or _load_opt("plan.json")
    cine = _load_opt("cinematic.json")
    timings = _load_opt("timings.json")

    fps_raw: Any = 30
    if kernel_state and isinstance(kernel_state.get("contract", {}).get("authority", {}).get("clock"), dict):
        clk = kernel_state["contract"]["authority"]["clock"]
        fps_raw = f"{clk['fps_num']}/{clk['fps_den']}"
    elif ref_meta and "fps" in ref_meta:
        fps_raw = ref_meta["fps"]
    elif plan and "fps" in plan:
        fps_raw = plan["fps"]
    active_fps = parse_fps(fps_raw).as_str()

    # Resolution profile
    res_str = "1080x1920"
    if cine and isinstance(cine.get("defaults"), dict):
        res_str = str(cine["defaults"].get("final_resolution") or cine["defaults"].get("preview_resolution") or res_str)
    try:
        rw, rh = (int(x) for x in res_str.split("x", 1))
    except ValueError:
        rw, rh = 1920, 1080
    aspect = "16:9" if rw * 9 == rh * 16 else ("9:16" if rw * 16 == rh * 9 else f"{rw}:{rh}")

    # Convert shots & clocks to 0-based half-open [start, end)
    shots: dict[str, Any] = {}
    if ref_meta and isinstance(ref_meta.get("shots"), list):
        for s in ref_meta["shots"]:
            sid = str(s.get("id", f"shot_{len(shots):03d}"))
            sf = int(s.get("start_frame", 0))
            ef = int(s.get("end_frame", sf + 1))
            if ef <= sf:
                ef = sf + 1
            shots[sid] = {
                "frame_range": [sf, ef],
                "scene_rev": None,
                "tier": "proxy",
                "status": "migrated",
                "latest_render_sha256": None,
                "gates": {},
            }
    elif plan and isinstance(plan.get("beats"), list):
        cursor = 0
        for idx, b in enumerate(plan["beats"]):
            sid = str(b.get("shot_id") or f"shot_{idx:03d}")
            if "start_frame" in b and "end_frame" in b:
                sf, ef = int(b["start_frame"]), int(b["end_frame"])
            else:
                dur_frames = max(1, round(float(b.get("duration", 1.0)) * parse_fps(active_fps).to_float()))
                sf, ef = cursor, cursor + dur_frames
            cursor = max(cursor, ef)
            shots[sid] = {
                "frame_range": [sf, ef],
                "scene_rev": None,
                "tier": "proxy",
                "status": "migrated",
                "latest_render_sha256": None,
                "gates": {},
            }

    # Rewrite legacy 'estimated' tags inside copied JSON files
    rewritten_tags = 0
    for rel_name in ("unified_kernel/state.json", "plan.json", "reference_plan.json", "production.json"):
        p = dst / rel_name
        if p.is_file():
            data = read_json_strict(p)
            updated, count = _rewrite_epistemic_tags(data)
            if count:
                write_json_atomic(p, updated)
                rewritten_tags += count

    # Ensure safe lowercase project_id
    raw_id = src.name.lower().replace("-", "_").replace(" ", "_")
    if not raw_id or not raw_id[0].isalpha():
        raw_id = "proj_" + "".join(c if c.isalnum() or c == "_" else "_" for c in raw_id)
    project_id = "".join(c for c in raw_id if c.isalnum() or c == "_")[:64]

    snap = ProjectSnapshot(
        project_id=project_id,
        active_fps=active_fps,
        format_profile={"width": rw, "height": rh, "aspect": aspect},
        masters={},
        shots=shots,
        open_defects=[],
        failed_attempts=[],
        pending_remote_jobs=[],
        provenance={
            "migrated_from": migrated_files,
            "source_dir_name": src.name,
            "mode": prod.get("mode") if prod else ("reference" if ref_meta else "script"),
            "has_timings": timings is not None,
            "epistemic_tags_migrated": rewritten_tags,
            "epistemic_tag": EpistemicTag.OBSERVED.value,
        },
    )
    snap_sha = save_snapshot(dst, snap)

    after_hashes = _tree_digests(src)
    need(before_hashes == after_hashes, "Source RC2 project mutated during migration!", exc=IntegrityError)

    return {
        "schema": SNAPSHOT_SCHEMA,
        "project_id": project_id,
        "source_dir": str(src),
        "destination_dir": str(dst),
        "snapshot_path": str(dst / SNAPSHOT_FILE),
        "snapshot_sha256": snap_sha,
        "active_fps": active_fps,
        "shots_migrated": len(shots),
        "epistemic_tags_migrated": rewritten_tags,
        "source_unmodified": True,
    }
