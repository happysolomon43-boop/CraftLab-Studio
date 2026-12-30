"""Diagnose-first root-cause classification, 2-strike escalation, TRF solver & Two-Speed Reinforcement Loop (Layer 2)."""

from __future__ import annotations

import json
import os
import resource
import shutil
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Sequence

import numpy as np
from scipy.optimize import least_squares

from production_engine.project_state import ProjectSnapshot, load_snapshot, save_snapshot
from studio_core.io import (
    GateFailureError,
    SchemaError,
    studio_root,
    write_json_atomic,
)
from studio_core.types import need

from .smart_verify import REFERENCE_GUIDANCE_SCHEMA

ESCALATION_LADDER = (
    "Local Tweak",
    "Region Rework",
    "Foundation Rebuild",
    "Method Switch",
)

ROOT_CAUSE_DOMAINS: tuple[dict[str, Any], ...] = (
    {
        "domain_id": 1,
        "name": "Camera / FOV",
        "owner_module": "cinematic_engine/camera.py",
        "primary_action": "Constrained TRF focal/pose fit or waiver",
        "keywords": ("camera", "fov", "clipping", "aspect", "180", "axis_flip", "framing"),
        "metrics": ("fov_mismatch", "axis_flip", "camera_clipping"),
    },
    {
        "domain_id": 2,
        "name": "Pose / Blocking",
        "owner_module": "motion_engine/ / production_engine/runtime/scene_compiler.py",
        "primary_action": "Retarget/IK clamp or path/plane re-solve",
        "keywords": ("pose", "blocking", "foot_slide", "hover", "teleport", "keep_out", "clearance", "obscured_bg_gag_plane", "gag_plane"),
        "metrics": ("foot_drift_m", "hover_m", "penetration_m", "keep_out_hit", "obscured_bg_gag_plane"),
    },
    {
        "domain_id": 3,
        "name": "Silhouette",
        "owner_module": "visual_asset_engine/",
        "primary_action": "Proportions rebuild (NOT shader patch)",
        "keywords": ("silhouette", "chamfer", "iou", "massing", "proportion", "primitive"),
        "metrics": ("chamfer_m", "silhouette_iou", "boundary_f1"),
    },
    {
        "domain_id": 4,
        "name": "Topology / Rig",
        "owner_module": "rigging_engine/",
        "primary_action": "Weight/socket/corrective rebuild",
        "keywords": ("topology", "rig", "weight", "bend_ratio", "eye_occlusion", "eyeball", "skinning"),
        "metrics": ("weight_sum_err", "min_bend_ratio", "eye_occluded"),
    },
    {
        "domain_id": 5,
        "name": "UV / Drawing / Deform",
        "owner_module": "visual_asset_engine/uv_bake.py / look_engine/",
        "primary_action": "Re-unwrap & rebake under target UV",
        "keywords": ("uv", "seam", "atlas", "texel", "drawing", "deform", "stretch"),
        "metrics": ("uv_overlap", "uv_oob", "seam_tear"),
    },
    {
        "domain_id": 6,
        "name": "OCIO / Material / Light",
        "owner_module": "look_engine/materials.py",
        "primary_action": "Delit/linearize shader, rebalance rig",
        "keywords": ("ocio", "agx", "material", "light", "albedo", "baked_light", "ev", "exposure", "look"),
        "metrics": ("baked_lighting_detected", "delta_ev", "luma_clip_pct"),
    },
    {
        "domain_id": 7,
        "name": "VFX Timing / Cache / Comp",
        "owner_module": "vfx_engine/",
        "primary_action": "Falloff margin, re-bake, bypass check",
        "keywords": ("vfx", "cache", "domain_wall", "box_wall", "exr", "nan", "aov", "comp"),
        "metrics": ("domain_box_wall", "cache_sha_mismatch", "nan_exr"),
    },
    {
        "domain_id": 8,
        "name": "Audio Mix / Expressive Sound",
        "owner_module": "audio_tools/{cues,master,expression,make_voice}.py",
        "primary_action": "Re-run two-pass loudnorm, fix cue frame-lock, prune unmotivated SFX, or adjust vocal register DSP",
        "keywords": ("audio", "lufs", "dbtp", "drift", "pcm", "pump", "consent", "voice", "cadence", "dropout", "sting", "sfx_restraint", "shout_clip", "vocal_register"),
        "metrics": ("lufs_err", "dbtp_over", "pcm_drift_samples", "sfx_restraint_breach", "shout_clip", "dropout_lock_err"),
    },
)

_SOLVER_FORBIDDEN_DOMAINS = frozenset({"Topology / Rig", "Silhouette"})


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _peak_resources(start_monotonic: float, target_dir: Path | None = None) -> dict[str, Any]:
    rss_kb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    disk_mb = 0.0
    if target_dir is not None and target_dir.is_dir():
        total_b = sum(p.stat().st_size for p in target_dir.rglob("*") if p.is_file() and not p.is_symlink())
        disk_mb = round(total_b / (1024 * 1024), 3)
    return {
        "rss_mb": round(rss_kb / 1024.0, 2),
        "vram_mb": 0,
        "wall_sec": round(max(0.0, time.monotonic() - start_monotonic), 4),
        "disk_mb": disk_mb,
    }


def _append_jsonl(path: Path, row: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(row, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False) + "\n"
    with path.open("a", encoding="utf-8") as fh:
        fh.write(line)
        fh.flush()
        os.fsync(fh.fileno())


def classify_root_cause(symptoms: dict[str, Any] | Sequence[str] | str) -> dict[str, Any]:
    """Map metric triggers or symptom tags to the earliest responsible P12.2 root-cause domain."""
    tokens: list[str] = []
    metric_keys: set[str] = set()
    if isinstance(symptoms, str):
        tokens.append(symptoms.lower())
    elif isinstance(symptoms, dict):
        for k, v in symptoms.items():
            kl = str(k).lower()
            if isinstance(v, bool):
                if v:
                    metric_keys.add(kl)
                    tokens.append(kl)
            elif isinstance(v, (int, float)):
                # Include explicit non-zero/breached numeric signals.
                if kl == "foot_drift_m" and v >= 0.005:
                    metric_keys.add(kl)
                elif kl == "min_bend_ratio" and v < 0.72:
                    metric_keys.add(kl)
                elif kl == "silhouette_iou" and v < 0.75:
                    metric_keys.add(kl)
                elif kl == "boundary_f1" and v < 0.75:
                    metric_keys.add(kl)
                elif kl in ("chamfer_m", "hover_m", "penetration_m", "weight_sum_err", "uv_overlap", "uv_oob",
                            "lufs_err", "dbtp_over", "pcm_drift_samples", "delta_ev", "luma_clip_pct") and abs(v) > 0:
                    metric_keys.add(kl)
                else:
                    tokens.append(kl)
            elif isinstance(v, str):
                tokens.append(kl)
                tokens.append(v.lower())
            elif isinstance(v, (list, tuple)):
                tokens.extend(str(x).lower() for x in v)
    else:
        tokens.extend(str(x).lower() for x in symptoms)

    haystack = " ".join(tokens)
    best: tuple[int, int, dict[str, Any], list[str]] | None = None
    for domain in ROOT_CAUSE_DOMAINS:
        matched: list[str] = []
        score = 0
        for mk in domain["metrics"]:
            if mk in metric_keys:
                score += 5
                matched.append(f"metric:{mk}")
        for kw in domain["keywords"]:
            if kw in haystack:
                score += 2
                matched.append(f"keyword:{kw}")
        if score > 0:
            cand = (score, -domain["domain_id"], domain, matched)
            if best is None or cand[:2] > best[:2]:
                best = cand

    if best is None:
        return {
            "domain_id": 0,
            "root_cause": "Unclassified",
            "owner_module": "production_engine/verify/smart_verify.py",
            "primary_action": "Inspect critique packet manually and classify earliest upstream pass",
            "matched_signals": [],
        }
    _, _, dom, matched = best
    return {
        "domain_id": dom["domain_id"],
        "root_cause": dom["name"],
        "owner_module": dom["owner_module"],
        "primary_action": dom["primary_action"],
        "matched_signals": matched,
    }


def solve_constrained_fit(
    residual_fn: Callable[[np.ndarray], np.ndarray],
    x0: Sequence[float] | np.ndarray,
    bounds: tuple[Sequence[float], Sequence[float]],
    *,
    xtol: float = 1e-8,
    ftol: float = 1e-8,
    max_nfev: int = 200,
    domain: str = "Camera / FOV",
) -> dict[str, Any]:
    """Bounded TRF least-squares solver for camera focal/pose/scale/landmark fits.

    Refuses to substitute numerical fitting for rig/topology or silhouette defects.
    """
    need(
        domain not in _SOLVER_FORBIDDEN_DOMAINS,
        f"Constrained fit forbidden for {domain!r}; rebuild geometry/rig instead of fitting",
        exc=SchemaError,
    )
    x_init = np.asarray(x0, dtype=np.float64)
    lo = np.asarray(bounds[0], dtype=np.float64)
    hi = np.asarray(bounds[1], dtype=np.float64)
    need(x_init.ndim == 1 and lo.shape == x_init.shape and hi.shape == x_init.shape,
         "x0 and bounds must have matching 1D shapes", exc=SchemaError)
    need(np.all(np.isfinite(x_init)) and np.all(np.isfinite(lo)) and np.all(np.isfinite(hi)) and np.all(lo < hi),
         "Bounds must be finite with lo < hi", exc=SchemaError)
    need(np.all(x_init >= lo) and np.all(x_init <= hi), "x0 must lie inside bounds", exc=SchemaError)

    res = least_squares(
        residual_fn,
        x_init,
        method="trf",
        bounds=(lo, hi),
        xtol=float(xtol),
        ftol=float(ftol),
        max_nfev=int(max_nfev),
    )
    tol_hit = 1e-7
    active_bounds: list[dict[str, Any]] = []
    for idx, (val, lo_v, hi_v) in enumerate(zip(res.x, lo, hi)):
        if abs(val - lo_v) <= tol_hit * max(1.0, abs(lo_v)):
            active_bounds.append({"param_index": idx, "side": "lower", "value": float(val)})
        elif abs(val - hi_v) <= tol_hit * max(1.0, abs(hi_v)):
            active_bounds.append({"param_index": idx, "side": "upper", "value": float(val)})

    return {
        "ok": bool(res.success),
        "domain": domain,
        "x": res.x.tolist(),
        "residual_norm": float(np.linalg.norm(res.fun)),
        "cost": float(res.cost),
        "nfev": int(res.nfev),
        "status": int(res.status),
        "message": str(res.message),
        "active_bounds": active_bounds,
    }


class RefinementController:
    """Tracks 2-strike escalation per ``(asset_or_shot_id, scope_key)``, rollbacks & JSONL telemetry."""

    def __init__(self, project_dir: Path | str) -> None:
        self.project_dir = Path(project_dir).resolve()
        self.log_path = self.project_dir / "verify" / "refinement_log.jsonl"
        self._strikes: dict[tuple[str, str], int] = {}
        self._levels: dict[tuple[str, str], int] = {}

    def current_level(self, asset_or_shot_id: str, scope_key: str) -> str:
        idx = self._levels.get((asset_or_shot_id, scope_key), 0)
        return ESCALATION_LADDER[idx]

    def record_attempt(
        self,
        *,
        asset_or_shot_id: str,
        scope_key: str,
        method_id: str,
        root_cause: str,
        metric_delta: dict[str, float],
        improved: bool,
        reason: str,
        regressed: bool = False,
        predecessor_snapshot: ProjectSnapshot | None = None,
        snapshot_restored_id: str | None = None,
        op_id: str | None = None,
    ) -> dict[str, Any]:
        t0 = time.monotonic()
        key = (str(asset_or_shot_id), str(scope_key))
        op = op_id or f"ref_{uuid.uuid4().hex[:8]}"
        level_idx = self._levels.get(key, 0)
        strike_count = self._strikes.get(key, 0)
        failed_attempt: dict[str, Any] | None = None
        restored: str | None = None
        status = "ok"

        is_regression = bool(regressed) or any(float(v) < 0.0 for v in metric_delta.values() if isinstance(v, (int, float)))
        if is_regression:
            status = "reverted"
            if predecessor_snapshot is not None:
                save_snapshot(self.project_dir, predecessor_snapshot)
                restored = snapshot_restored_id or predecessor_snapshot.updated_utc
        elif not improved:
            status = "failed"

        if improved and not is_regression:
            self._strikes[key] = 0
        else:
            strike_count += 1
            if strike_count >= 2:
                level_idx = min(len(ESCALATION_LADDER) - 1, level_idx + 1)
                self._levels[key] = level_idx
                self._strikes[key] = 0
            else:
                self._strikes[key] = strike_count
            escalation_level = ESCALATION_LADDER[level_idx]
            failed_attempt = {
                "asset_or_shot_id": key[0],
                "scope_key": key[1],
                "strike_count": strike_count,
                "escalation_level": escalation_level,
                "method_id": str(method_id),
                "root_cause": str(root_cause),
                "metric_delta": {str(k): float(v) for k, v in metric_delta.items()},
                "reason": str(reason),
                "timestamp_iso": _utc_now(),
            }
            snap_file = self.project_dir / "project_snapshot.json"
            if snap_file.is_file() and not (is_regression and predecessor_snapshot is not None):
                snap = load_snapshot(self.project_dir)
                snap.failed_attempts.append(failed_attempt)
                save_snapshot(self.project_dir, snap)

        row: dict[str, Any] = {
            "op_id": op,
            "asset_or_shot_id": key[0],
            "scope_key": key[1],
            "status": status,
            "escalation_level": ESCALATION_LADDER[level_idx],
            "strike_count": strike_count,
            "metric_delta": {str(k): float(v) for k, v in metric_delta.items()},
            "peak_resources": _peak_resources(t0, self.project_dir),
            "timestamp_iso": _utc_now(),
        }
        if restored is not None:
            row["snapshot_restored"] = restored
        _append_jsonl(self.log_path, row)
        return {
            "op_id": op,
            "status": status,
            "escalation_level": ESCALATION_LADDER[level_idx],
            "strike_count": strike_count,
            "snapshot_restored": restored,
            "failed_attempt": failed_attempt,
            "log_row": row,
        }


def reinforce_from_anchors(
    project_dir: Path | str,
    shot_id: str,
    *,
    guidance: dict[str, Any],
    comparisons: Sequence[dict[str, Any]],
    predecessor_snapshot: ProjectSnapshot | None = None,
) -> dict[str, Any]:
    """Fast Loop: route blind side-by-side reference/anchor gaps through Domains 1–8 and 2-strike loop."""
    need(isinstance(guidance, dict) and guidance.get("schema") == REFERENCE_GUIDANCE_SCHEMA,
         f"Expected {REFERENCE_GUIDANCE_SCHEMA!r}", exc=SchemaError)
    controller = RefinementController(project_dir)
    selected_map = {
        (str(r["channel"]), str(r["ref_id"])): r for r in (guidance.get("selected_refs") or ())
    }
    routed: list[dict[str, Any]] = []
    for idx, comp in enumerate(comparisons):
        need(isinstance(comp, dict), f"comparisons[{idx}] must be a dict", exc=SchemaError)
        if comp.get("downgrade_to_source_look") is True or comp.get("copy_identity_or_voice") is True:
            raise GateFailureError(
                f"Reinforcement comparison[{idx}] violates elevate-not-downgrade / zero-identity-transfer rule",
                code="ERR_MEDIUM_CONTAMINATION",
            )
        ch = str(comp.get("channel") or "")
        rid = str(comp.get("ref_id") or "")
        need((ch, rid) in selected_map, f"Comparison cites unselected reference ({ch}, {rid!r})", exc=SchemaError)
        ref = selected_map[(ch, rid)]
        verdict = str(comp.get("blind_verdict") or "tie")
        need(verdict in ("win", "tie", "loss"), f"Invalid blind_verdict: {verdict!r}", exc=SchemaError)
        gap_signals = comp.get("symptoms") or comp.get("gap") or ref.get("department", "look_mood")
        diag = classify_root_cause(gap_signals)
        delta = dict(comp.get("metric_delta") or {})
        improved = verdict == "win" and not bool(comp.get("regressed", False))
        outcome = controller.record_attempt(
            asset_or_shot_id=shot_id,
            scope_key=f"{ch}:{rid}:{diag['root_cause']}",
            method_id=f"reinforce_{ref['department']}",
            root_cause=diag["root_cause"],
            metric_delta=delta,
            improved=improved,
            reason=str(comp.get("note") or f"Blind {verdict} vs {ch}:{rid}"),
            regressed=bool(comp.get("regressed", False)),
            predecessor_snapshot=predecessor_snapshot,
        )
        routed.append(
            {
                "channel": ch,
                "ref_id": rid,
                "department": ref["department"],
                "blind_verdict": verdict,
                "upgrade_directives": list(ref.get("upgrade_directives") or ()),
                "diagnosis": diag,
                "outcome": outcome,
            }
        )
    return {"shot_id": shot_id, "routed_count": len(routed), "routed": routed}


def graduate_house_anchor(
    comparison_record: dict[str, Any],
    *,
    cache_root: Path | str | None = None,
    ledger_path: Path | str | None = None,
    media_path: Path | str | None = None,
) -> dict[str, Any]:
    """Slow Loop: append blind comparison to ledger & graduate qualifying slots (>=2 wins, Q>=3, H3==4, clean)."""
    required = ("shot_sha256", "channel", "replaced_slot", "blind_verdict", "q_min", "h3_score", "identity_clean")
    missing = [k for k in required if k not in comparison_record]
    need(not missing, f"comparison_record missing keys: {missing}", exc=SchemaError)
    ch = comparison_record["channel"]
    need(ch in ("A", "B"), f"Invalid channel: {ch!r}", exc=SchemaError)
    need(comparison_record["blind_verdict"] in ("win", "tie", "loss"), "Invalid blind_verdict", exc=SchemaError)
    need(isinstance(comparison_record["identity_clean"], bool), "identity_clean must be bool", exc=SchemaError)
    need(type(comparison_record["q_min"]) is int and 0 <= comparison_record["q_min"] <= 4, "q_min must be int 0..4", exc=SchemaError)
    need(type(comparison_record["h3_score"]) is int and 0 <= comparison_record["h3_score"] <= 4, "h3_score must be int 0..4", exc=SchemaError)

    c_root = Path(cache_root).resolve() if cache_root is not None else (studio_root() / "assets" / "cache").resolve()
    l_path = Path(ledger_path).resolve() if ledger_path is not None else (c_root / "reinforcement_ledger.jsonl")

    row = {
        "shot_sha256": str(comparison_record["shot_sha256"]),
        "channel": ch,
        "department": str(comparison_record.get("department") or "general"),
        "replaced_slot": str(comparison_record["replaced_slot"]),
        "blind_verdict": comparison_record["blind_verdict"],
        "q_min": comparison_record["q_min"],
        "h3_score": comparison_record["h3_score"],
        "identity_clean": comparison_record["identity_clean"],
        "timestamp_iso": comparison_record.get("timestamp_iso") or _utc_now(),
    }
    in_bundle = os.environ.get("STUDIO_BUNDLE_MODE") == "1"      # evidence is kept; nothing graduates
    if in_bundle:
        row["bundle_mode"] = True
    _append_jsonl(l_path, row)

    qualifying_wins = 0
    for line in l_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        item = json.loads(line)
        if (
            item.get("channel") == ch
            and item.get("replaced_slot") == row["replaced_slot"]
            and item.get("blind_verdict") == "win"
            and int(item.get("q_min", 0)) >= 3
            and int(item.get("h3_score", 0)) == 4
            and item.get("identity_clean") is True
            and not item.get("bundle_mode")
        ):
            qualifying_wins += 1

    graduated = not in_bundle and qualifying_wins >= 2 and row["identity_clean"] is True
    promoted_path: str | None = None
    if graduated:
        dest_dir = c_root / ("house_refs" if ch == "A" else "house_anchors")
        dest_dir.mkdir(parents=True, exist_ok=True)
        meta_file = dest_dir / f"{row['replaced_slot']}.json"
        payload: dict[str, Any] = {
            "schema": "studio-house-anchor/v1",
            "channel": ch,
            "department": row["department"],
            "replaced_slot": row["replaced_slot"],
            "shot_sha256": row["shot_sha256"],
            "qualifying_wins": qualifying_wins,
            "q_min": row["q_min"],
            "h3_score": row["h3_score"],
            "identity_clean": True,
            "promoted_utc": _utc_now(),
        }
        if media_path is not None:
            src_m = Path(media_path).resolve(strict=True)
            dst_m = dest_dir / f"{row['replaced_slot']}{src_m.suffix}"
            shutil.copy2(src_m, dst_m)
            payload["media_file"] = dst_m.name
        write_json_atomic(meta_file, payload, sort_keys=True)
        promoted_path = str(meta_file)

    return {
        "ok": True,
        "ledger_path": str(l_path),
        "qualifying_wins": qualifying_wins,
        "graduated": graduated,
        "promoted_path": promoted_path,
    }


BEAT_TIMING_REPORT_SCHEMA = "studio-beat-timing-report/v1"
STUDIO_POSTMORTEM_SCHEMA = "studio-postmortem/v1"


def export_beat_timing_report(
    project_dir: Path | str,
    *,
    shots: Sequence[dict[str, Any]],
    fps_rational: str,
    cut_offsets_frames: Sequence[int] = (),
    visual_refresh_median_s: float | None = None,
    lufs: float | None = None,
    sfx_per_min: float | None = None,
    output_path: Path | str | None = None,
) -> Path:
    """Emit ``<project>/verify/beat_timing_report.json`` for companion telemetry sync."""
    proj = Path(project_dir).resolve()
    out = Path(output_path).resolve() if output_path is not None else (proj / "verify" / "beat_timing_report.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    normalized_shots: list[dict[str, Any]] = []
    total_frames = 0
    for idx, sh in enumerate(shots):
        sf = int(sh.get("start_frame", 0))
        ef = int(sh.get("end_frame", sf))
        dur = max(0, ef - sf)
        total_frames += dur
        row: dict[str, Any] = {
            "shot_id": str(sh.get("shot_id") or f"sh{idx + 1:03d}"),
            "start_frame": sf,
            "end_frame": ef,
            "duration_frames": dur,
        }
        if "beat_function" in sh and sh["beat_function"] is not None:
            row["beat_function"] = str(sh["beat_function"])
        if "duration_s" in sh and sh["duration_s"] is not None:
            row["duration_s"] = round(float(sh["duration_s"]), 4)
        normalized_shots.append(row)
    payload: dict[str, Any] = {
        "schema": BEAT_TIMING_REPORT_SCHEMA,
        "project": proj.name,
        "fps_rational": str(fps_rational),
        "total_frames": total_frames,
        "shot_count": len(normalized_shots),
        "shots": normalized_shots,
        "cut_offsets_frames": [int(x) for x in cut_offsets_frames],
        "visual_refresh_median_s": round(float(visual_refresh_median_s), 4) if visual_refresh_median_s is not None else None,
        "lufs": round(float(lufs), 3) if lufs is not None else None,
        "sfx_per_min": round(float(sfx_per_min), 3) if sfx_per_min is not None else None,
        "generated_utc": _utc_now(),
    }
    write_json_atomic(out, payload, sort_keys=True)
    return out


def export_studio_postmortem(
    project_dir: Path | str,
    *,
    review_record: dict[str, Any],
    failed_attempts: Sequence[dict[str, Any]] = (),
    capability_gaps_hit: Sequence[str] = (),
    peak_resources: dict[str, Any] | None = None,
    output_path: Path | str | None = None,
) -> Path:
    """Emit redacted ``<project>/verify/studio_postmortem.json`` companion summary."""
    proj = Path(project_dir).resolve()
    out = Path(output_path).resolve() if output_path is not None else (proj / "verify" / "studio_postmortem.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    raw_scores = review_record.get("axis_scores") or {}
    q_summary = {
        str(k): int(v["score"]) if isinstance(v, dict) and "score" in v else v
        for k, v in sorted(raw_scores.items())
    }
    redacted_attempts = [
        {
            "asset_or_shot_id": str(a.get("asset_or_shot_id", "")),
            "scope_key": str(a.get("scope_key", "")),
            "escalation_level": str(a.get("escalation_level", "")),
            "root_cause": str(a.get("root_cause", "")),
            "reason": str(a.get("reason", ""))[:240],
        }
        for a in failed_attempts
    ]
    payload: dict[str, Any] = {
        "schema": STUDIO_POSTMORTEM_SCHEMA,
        "project": proj.name,
        "playable_sha256": str(review_record.get("playable_sha256") or ""),
        "verdict": str(review_record.get("verdict") or "revise"),
        "q_scores": q_summary,
        "defect_count": len(review_record.get("defects") or ()),
        "reference_citations": list(review_record.get("reference_citations") or ()),
        "failed_attempts": redacted_attempts,
        "capability_gaps_hit": [str(g) for g in capability_gaps_hit],
        "peak_resources": dict(peak_resources or {"rss_mb": 0, "vram_mb": 0, "wall_sec": 0.0, "disk_mb": 0.0}),
        "generated_utc": _utc_now(),
    }
    write_json_atomic(out, payload, sort_keys=True)
    return out

