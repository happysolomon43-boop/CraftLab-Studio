"""Blender EEVEE Next proxy animatic renderer via SceneCompiler (replaces PIL wireframe painter).

All rendering executes through native_scene_blender -> blender_runtime.run_managed()
with zero PIL wireframe synthesis or hardcoded 9:16 portrait dimensions.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Sequence

from studio_core.io import (
    read_json_strict,
    sha256_file,
    write_json_atomic,
)
from studio_core.types import need, parse_fps, resolve_format_profile

from .. import time_contracts
from ..verify.audit import video_report
from . import native_scene_blender
from .scene_compiler import compile_scene_revision

PREVIS_SCHEMA = "studio-progressive-previs/v2"


def _draft_format(format_spec: str | dict[str, Any] | None) -> dict[str, Any]:
    """Preserve target aspect ratio at even draft proxy dimensions."""
    resolved = resolve_format_profile(format_spec, quality="preview")
    return resolved


def _resolve_frame_range(proj: Path, frame_range: Sequence[int] | None, fps_str: str) -> list[int]:
    if frame_range is not None:
        a, z = int(frame_range[0]), int(frame_range[1])
        need(0 <= a < z, f"Invalid frame_range [{a}, {z})")
        return [a, z]
    snap_path = proj / "project_snapshot.json"
    if snap_path.is_file():
        snap = read_json_strict(snap_path)
        shots = snap.get("shots") or {}
        if shots:
            lo = min(int(s["frame_range"][0]) for s in shots.values() if "frame_range" in s)
            hi = max(int(s["frame_range"][1]) for s in shots.values() if "frame_range" in s)
            if hi > lo:
                return [lo, hi]
    plan_path = proj / ("reference_plan.json" if (proj / "reference_plan.json").is_file() else "plan.json")
    if plan_path.is_file():
        plan = read_json_strict(plan_path)
        if type(plan.get("total_frames")) is int and plan["total_frames"] > 0:
            return [0, plan["total_frames"]]
        if type(plan.get("duration_frames")) is int and plan["duration_frames"] > 0:
            return [0, plan["duration_frames"]]
        beats = plan.get("beats") or []
        if beats and all(type(b.get("start_frame")) is int and type(b.get("end_frame")) is int for b in beats):
            return [beats[0]["start_frame"], beats[-1]["end_frame"]]
    fps_val = parse_fps(fps_str)
    return [0, max(1, round(fps_val.to_float()))]


def _resolve_audio(proj: Path, audio: dict[str, Any] | None, silent: bool, start_frame: int) -> dict[str, Any] | None:
    if silent:
        return None
    if audio is not None:
        return dict(audio)
    for rel in ("audio/vo.wav", "audio/mix.wav"):
        if (proj / rel).is_file():
            return {"path": rel, "start_frame": start_frame}
    return None


def compute_animatic_stats(
    breakdown: Any,
    subject_graphs: Sequence[Any] | None = None,
    *,
    cameras: Sequence[dict[str, Any]] | None = None,
    frame_size: tuple[int, int] = (1280, 720),
    proxy_bboxes: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Compute animatic proxy bbox screen-weight stats for ``compile_breakdown(..., animatic_stats=...)``."""
    bd_dict = breakdown.to_dict() if hasattr(breakdown, "to_dict") else (dict(breakdown) if isinstance(breakdown, dict) else {})
    shots = list(bd_dict.get("shots") or [])
    w, h = int(frame_size[0]), int(frame_size[1])
    nodes_summary: dict[str, list[dict[str, Any]]] = {}
    for sg in subject_graphs or ():
        sg_dict = sg.to_dict() if hasattr(sg, "to_dict") else dict(sg)
        sid = str(sg_dict.get("subject_id", "subject"))
        nodes_summary[sid] = [
            {
                "part_id": n["part_id"],
                "geometry_role": n["geometry_role"],
                "socket_names": sorted((n.get("sockets") or {}).keys()),
            }
            for n in sg_dict.get("nodes", [])
        ]

    resolved_bboxes: dict[str, dict[str, Any]] = {}
    if isinstance(proxy_bboxes, dict):
        for aid, per_shot in proxy_bboxes.items():
            resolved_bboxes[str(aid)] = {str(k): dict(v) for k, v in per_shot.items()}
    else:
        for asset in bd_dict.get("assets") or []:
            aid = str(asset.get("asset_id") or asset.get("id") or "")
            if not aid:
                continue
            per_shot = {}
            for sh in shots:
                sh_id = str(sh.get("shot_id", sh.get("id", "")))
                # Use declared proxy bbox height if attached, else conservative proxy fraction
                est_h = float(asset.get("proxy_height_px", h * float(asset.get("proxy_height_frac", 0.2))))
                per_shot[sh_id] = {
                    "frame_w": w,
                    "frame_h": h,
                    "projected_bbox_height_px": max(0.0, min(float(h), est_h)),
                    "coc_norm": float(asset.get("coc_norm", 0.0)),
                    "blur_norm": float(asset.get("blur_norm", 0.0)),
                }
            resolved_bboxes[aid] = per_shot

    return {
        "schema": "studio-animatic-stats/v1",
        "sw_source": "animatic_proxy",
        "frame_size": [w, h],
        "camera_count": len(cameras) if cameras else 0,
        "subject_proxies": nodes_summary,
        "proxy_bboxes": resolved_bboxes,
    }


def render(
    project_dir: Path | str,
    output_dir: Path | str | None = None,
    *,
    fps: Any = None,
    format_spec: str | dict[str, Any] | None = None,
    silent: bool = False,
    shot_id: str = "sh010",
    frame_range: Sequence[int] | None = None,
    masters: Sequence[dict[str, Any]] | None = None,
    world: dict[str, Any] | None = None,
    cameras: Sequence[dict[str, Any]] | None = None,
    audio: dict[str, Any] | None = None,
    samples: int = 8,
    engine: str = "BLENDER_EEVEE_NEXT",
    allow_cpu_fallback: bool = False,
    executable: Path | str | None = None,
    host_profile: dict[str, Any] | None = None,
    cache_dir: Path | str | None = None,
    breakdown: Any = None,
    subject_graphs: Sequence[Any] | None = None,
) -> dict[str, Any]:
    """Compile proxy SceneRevision, render via Blender workers, encode animatic.mp4, and audit."""
    proj = Path(project_dir).resolve()
    out = Path(output_dir).resolve() if output_dir is not None else (proj / "previs")
    out.mkdir(parents=True, exist_ok=True)

    snap = read_json_strict(proj / "project_snapshot.json") if (proj / "project_snapshot.json").is_file() else {}
    fps_val = parse_fps(fps if fps is not None else snap.get("active_fps") or "24/1")
    fr = _resolve_frame_range(proj, frame_range, fps_val.as_str())
    fmt = _draft_format(format_spec if format_spec is not None else snap.get("format_profile"))
    audio_cfg = _resolve_audio(proj, audio, silent, fr[0])

    animatic_stats_path: str | None = None
    if breakdown is not None or subject_graphs:
        stats = compute_animatic_stats(
            breakdown,
            subject_graphs,
            cameras=cameras,
            frame_size=(fmt["width"], fmt["height"]),
        )
        stats_file = out / "animatic_stats.json"
        write_json_atomic(stats_file, stats, sort_keys=True)
        animatic_stats_path = str(stats_file)

    revision = compile_scene_revision(
        proj,
        shot_id,
        tier="proxy",
        fps=fps_val.as_str(),
        format_spec=fmt,
        frame_range=fr,
        masters=masters,
        world=world,
        cameras=cameras,
        audio=audio_cfg,
        render_settings={
            "engine": engine,
            "samples": samples,
            "denoiser": "NONE",
            "chunk_frames": 120,
            "allow_cpu_fallback": allow_cpu_fallback,
        },
        out_path=out / "scene_revision_proxy.json",
    )

    build_res = native_scene_blender.build_scene(
        proj,
        revision,
        out_blend=out / f"{revision.shot_id}_proxy.blend",
        executable=executable,
        cache_dir=cache_dir,
    )
    frames_dir = out / "frames"
    render_res = native_scene_blender.render_scene(
        proj,
        revision,
        build_res["blend_path"],
        out_dir=frames_dir,
        allow_cpu_fallback=allow_cpu_fallback,
        executable=executable,
        host_profile=host_profile,
        cache_dir=cache_dir,
    )

    clock = time_contracts.FrameClock(
        fps=fps_val,
        start=fr[0],
        end=fr[1],
        audio=audio_cfg,
    )
    target = out / "animatic.mp4"
    if target.exists():
        target.unlink()
    enc = time_contracts.encode_movie(clock, frames_dir, proj, target)
    audit_rep = video_report(target)

    need(
        audit_rep["frames"] == clock.frame_count
        and parse_fps(audit_rep["fps"]) == fps_val
        and audit_rep["size"] == [fmt["width"], fmt["height"]]
        and bool(audit_rep["audio_present"]) == clock.has_audio,
        "Encoded proxy animatic differs from SceneRevision clock, format, or audio presence",
    )

    result = {
        "schema": PREVIS_SCHEMA,
        "shot_id": revision.shot_id,
        "revision_sha256": revision.revision_sha256,
        "fps": fps_val.as_str(),
        "frame_range": list(fr),
        "format": dict(fmt),
        "audio_present": bool(audit_rep["audio_present"]),
        "actual_engine": render_res["receipt"]["actual_engine"],
        "actual_device": render_res["receipt"]["actual_device"],
        "blend_path": build_res["blend_path"],
        "animatic_path": str(target),
        "encode": enc,
        "video": audit_rep,
        "build_receipt_path": build_res["receipt_path"],
        "render_receipt_path": render_res["receipt_path"],
        "animatic_stats_path": animatic_stats_path,
    }
    write_json_atomic(out / "report.json", result, sort_keys=True)
    return result


def verify(project_dir: Path | str, output_dir: Path | str, *, decode: bool = False) -> dict[str, Any]:
    """Verify a studio-progressive-previs/v2 report and animatic artifact digest."""
    out = Path(output_dir).resolve()
    rep = read_json_strict(out / "report.json")
    need(rep.get("schema") == PREVIS_SCHEMA, f"Unsupported previs report schema: {rep.get('schema')!r}")
    animatic = out / "animatic.mp4"
    need(animatic.is_file() and sha256_file(animatic) == rep["video"]["sha256"], "Animatic missing or modified")
    need(
        rep["video"]["frames"] == rep["frame_range"][1] - rep["frame_range"][0]
        and parse_fps(rep["video"]["fps"]) == parse_fps(rep["fps"])
        and rep["video"]["size"] == [rep["format"]["width"], rep["format"]["height"]]
        and bool(rep["video"]["audio_present"]) == bool(rep["audio_present"]),
        "Previs report clock/format/audio mismatch",
    )
    if decode:
        need(video_report(animatic) == rep["video"], "Animatic decode audit changed")
    return rep


__all__ = ["PREVIS_SCHEMA", "compute_animatic_stats", "render", "verify"]
