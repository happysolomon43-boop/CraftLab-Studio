"""Broker-managed host orchestration for Blender scene compilation, tier swaps, and chunked rendering.

All Blender invocations pass exclusively through blender_runtime.run_managed().
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Sequence

import blender_runtime
from studio_core.io import read_json_strict, sha256_file, studio_root, write_json_atomic
from studio_core.types import need

from .scene_compiler import (
    SCENE_RENDER_RECEIPT_SCHEMA,
    SceneRevision,
    build_render_job,
    build_scene_job,
    validate_build_receipt,
    validate_render_receipt,
)

ROOT = studio_root()
_CODE_ROOT = Path(__file__).resolve().parents[2]
SCENE_WORKER = _CODE_ROOT / "blender" / "studio_scene_worker.py"
RENDER_WORKER = _CODE_ROOT / "blender" / "studio_scene_render_worker.py"


def build_scene(
    project_dir: Path | str,
    revision: SceneRevision,
    *,
    out_blend: Path | str | None = None,
    executable: Path | str | None = None,
    timeout_s: float = 1800.0,
    cache_dir: Path | str | None = None,
) -> dict[str, Any]:
    """Compile a SceneRevision into a Master-linked .blend via run_managed(studio_scene_worker.py)."""
    proj = Path(project_dir).resolve()
    shot_dir = proj / "shots" / revision.shot_id
    shot_dir.mkdir(parents=True, exist_ok=True)
    rev_path = shot_dir / f"scene_revision_{revision.tier}.json"
    revision.write_atomic(rev_path)
    blend_path = Path(out_blend).resolve() if out_blend is not None else (shot_dir / f"{revision.shot_id}_{revision.tier}.blend")
    job_path = shot_dir / f"build_job_{revision.tier}.json"
    receipt_path = shot_dir / f"build_receipt_{revision.tier}.json"

    job = build_scene_job(
        revision,
        revision_path=rev_path,
        out_blend_path=blend_path,
        rel_base_dir=blend_path.parent,
        mode="build",
        target_tier=revision.tier,
    )
    write_json_atomic(job_path, job, sort_keys=True)
    blender_runtime.run_managed(
        SCENE_WORKER,
        [str(job_path), str(receipt_path)],
        project_dir=proj,
        job_id=f"scene_build_{revision.shot_id}_{revision.tier}",
        executable=executable,
        timeout_s=timeout_s,
        log_path=shot_dir / f"build_{revision.tier}.log",
        cache_dir=cache_dir,
    )
    receipt = validate_build_receipt(
        read_json_strict(receipt_path),
        expected_masters=[m["subject_id"] for m in revision.masters],
        world=revision.world,
    )
    return {
        "blend_path": str(blend_path),
        "revision_path": str(rev_path),
        "receipt_path": str(receipt_path),
        "receipt": receipt,
    }


def swap_scene_tier(
    project_dir: Path | str,
    current_revision: SceneRevision,
    current_blend: Path | str,
    target_tier: str,
    *,
    tier_assets: dict[str, dict[str, str]] | None = None,
    executable: Path | str | None = None,
    timeout_s: float = 1800.0,
    cache_dir: Path | str | None = None,
) -> dict[str, Any]:
    """Relink a built shot .blend to target_tier preserving camera, clock, and NLA endpoints."""
    proj = Path(project_dir).resolve()
    blend_path = Path(current_blend).resolve(strict=True)
    new_rev = current_revision.resolve_tier_revision(target_tier, tier_assets=tier_assets)
    shot_dir = proj / "shots" / new_rev.shot_id
    shot_dir.mkdir(parents=True, exist_ok=True)
    rev_path = shot_dir / f"scene_revision_{target_tier}.json"
    new_rev.write_atomic(rev_path)
    job_path = shot_dir / f"swap_job_{target_tier}.json"
    receipt_path = shot_dir / f"swap_receipt_{target_tier}.json"

    job = build_scene_job(
        new_rev,
        revision_path=rev_path,
        out_blend_path=blend_path,
        rel_base_dir=blend_path.parent,
        mode="swap_tier",
        target_tier=target_tier,
    )
    write_json_atomic(job_path, job, sort_keys=True)
    blender_runtime.run_managed(
        SCENE_WORKER,
        [str(job_path), str(receipt_path)],
        project_dir=proj,
        job_id=f"scene_swap_{new_rev.shot_id}_{target_tier}",
        executable=executable,
        timeout_s=timeout_s,
        log_path=shot_dir / f"swap_{target_tier}.log",
        cache_dir=cache_dir,
    )
    receipt = validate_build_receipt(
        read_json_strict(receipt_path),
        expected_masters=[m["subject_id"] for m in new_rev.masters],
        world=new_rev.world,
    )
    return {
        "blend_path": str(blend_path),
        "revision": new_rev,
        "revision_path": str(rev_path),
        "receipt_path": str(receipt_path),
        "receipt": receipt,
    }


def render_scene(
    project_dir: Path | str,
    revision: SceneRevision,
    blend_path: Path | str,
    *,
    out_dir: Path | str | None = None,
    camera_id: str | None = None,
    frame_range: Sequence[int] | None = None,
    device_preference: Sequence[str] | None = None,
    allow_cpu_fallback: bool | None = None,
    executable: Path | str | None = None,
    host_profile: dict[str, Any] | None = None,
    timeout_s: float = 1800.0,
    cache_dir: Path | str | None = None,
) -> dict[str, Any]:
    """Negotiate render backend, partition into bounded chunks, and invoke studio_scene_render_worker.py."""
    proj = Path(project_dir).resolve()
    bpath = Path(blend_path).resolve(strict=True)
    bsha = sha256_file(bpath)
    frames_dir = Path(out_dir).resolve() if out_dir is not None else (proj / "shots" / revision.shot_id / f"frames_{revision.tier}")
    frames_dir.mkdir(parents=True, exist_ok=True)
    job_dir = frames_dir.parent / f"render_jobs_{revision.tier}"
    job_dir.mkdir(parents=True, exist_ok=True)

    allow_cpu = revision.render_settings["allow_cpu_fallback"] if allow_cpu_fallback is None else bool(allow_cpu_fallback)
    backend = blender_runtime.negotiate_render_backend(
        revision.render_settings["engine"],
        host_profile=host_profile,
        executable=executable,
        cache_dir=cache_dir,
        device_preference=device_preference,
        allow_cpu_fallback=allow_cpu,
    )

    if frame_range is not None:
        start, end = int(frame_range[0]), int(frame_range[1])
        need(revision.frame_range[0] <= start < end <= revision.frame_range[1], "Requested frame_range outside SceneRevision")
        step = int(revision.render_settings["chunk_frames"])
        chunks = [(f, min(end, f + step)) for f in range(start, end, step)]
    else:
        start, end = revision.frame_range
        chunks = revision.chunk_ranges()

    all_written: list[str] = []
    manifest: dict[str, str] = {}
    peak_rss = 0
    total_elapsed = 0.0
    actual_engine = backend["actual_engine"]
    actual_device = backend["actual_device"]

    for idx, (c0, c1) in enumerate(chunks):
        job_path = job_dir / f"chunk_{idx:04d}_job.json"
        receipt_path = job_dir / f"chunk_{idx:04d}_receipt.json"
        job = build_render_job(
            revision,
            blend_path=bpath,
            blend_sha256=bsha,
            out_dir=frames_dir,
            frame_range=(c0, c1),
            camera_id=camera_id,
            device_preference=[actual_device] if actual_device != "GPU_EGL" else device_preference,
            allow_cpu_fallback=allow_cpu,
        )
        write_json_atomic(job_path, job, sort_keys=True)
        blender_runtime.run_managed(
            RENDER_WORKER,
            [str(job_path), str(receipt_path)],
            project_dir=proj,
            job_id=f"scene_render_{revision.shot_id}_{revision.tier}_{idx:04d}",
            executable=executable,
            timeout_s=timeout_s,
            log_path=job_dir / f"chunk_{idx:04d}.log",
            cache_dir=cache_dir,
        )
        rec = validate_render_receipt(read_json_strict(receipt_path), expected_frames=(c0, c1))
        actual_engine = rec["actual_engine"]
        actual_device = rec["actual_device"]
        all_written.extend(rec["frames_written"])
        manifest.update(rec["sha256_manifest"])
        peak_rss = max(peak_rss, int(rec.get("peak_rss_bytes", 0)))
        total_elapsed += float(rec.get("elapsed_s", 0.0))

    merged = validate_render_receipt(
        {
            "schema": SCENE_RENDER_RECEIPT_SCHEMA,
            "actual_engine": actual_engine,
            "actual_device": actual_device,
            "frames_written": all_written,
            "sha256_manifest": manifest,
            "peak_rss_bytes": peak_rss,
            "elapsed_s": round(total_elapsed, 4),
            "chunks": len(chunks),
            "warnings": list(backend["warnings"]),
        },
        expected_frames=(start, end),
    )
    merged_path = job_dir / "render_receipt.json"
    write_json_atomic(merged_path, merged, sort_keys=True)
    return {
        "frames_dir": str(frames_dir),
        "receipt_path": str(merged_path),
        "receipt": merged,
    }


__all__ = [
    "RENDER_WORKER",
    "SCENE_WORKER",
    "build_scene",
    "render_scene",
    "swap_scene_tier",
]
