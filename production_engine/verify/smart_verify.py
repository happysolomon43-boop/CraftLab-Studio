"""Smart Stage×Tier verification, Dual-Channel Reference Guidance, unbiased Critique Packets & review gates (Layer 2)."""

from __future__ import annotations

import json
import os
import re
import shutil
from pathlib import Path
from typing import Any, Sequence

from studio_core.io import (
    GateFailureError,
    PathSafetyError,
    SchemaError,
    read_json_strict,
    sha256_file,
    studio_root,
    write_json_atomic,
)
from studio_core.types import need

REFERENCE_GUIDANCE_SCHEMA = "reference-guidance/v1"
ANCHOR_PACK_SCHEMA = "studio-anchor-pack/v1"
CRITIQUE_PACKET_SCHEMA = "critique-packet/v1"
REVIEW_RECORD_SCHEMA = "studio-review-record/v1"

CRAFT_DEPARTMENTS = (
    "world_staging",
    "vfx_atmosphere",
    "acting_motion",
    "camera_edit",
    "audio_cadence",
    "look_mood",
)
SUPPORTED_MODALITIES = frozenset(
    {
        "live_action",
        "animation_2d",
        "animation_3d",
        "game_machinima",
        "motion_graphics",
        "stop_motion_miniature",
        "documentary_collage",
        "creature_object_abstract",
        "mixed",
    }
)
FORBIDDEN_TRANSFERS = (
    "face_likeness",
    "voice_timbre_cloning",
    "dialogue_wording",
    "exact_set_copy",
    "brand_marks",
)
ALLOWED_PACKET_DIRS = (
    "renders",
    "crops",
    "clay_shaded_pairs",
    "cut_boundary_sheets",
    "audio_clips",
    "reference_anchors",
)
ALLOWED_PACKET_ROOT_FILES = frozenset({"objective_spec.json", "critique_packet.json"})
DENYLIST_JSON_KEYS = frozenset(
    {
        "builder_notes",
        "rationale",
        "self_score",
        "attempt_history",
        "prompt_draft",
        "confidence",
        "reasoning",
    }
)
DENYLIST_TEXT_RE = re.compile(r"(?i)(?:\bI tried\b|\blooks great\b|\bfixed by\b|\bscore:\s*\d)")
_TEXT_SCAN_SUFFIXES = frozenset({".json", ".txt", ".md", ".yaml", ".yml", ".csv", ".log"})
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
ALL_Q_AXES = tuple(f"Q{i}" for i in range(1, 13))

STAGE_TIER_MATRIX: dict[str, dict[str, tuple[str, ...]]] = {
    "draft": {
        "stage_1": ("schema", "bounds", "proxy_stills"),
        "stage_2": ("weight_sum_1e-3", "clay_turnaround"),
        "stage_3": ("cache_sha256", "audio_clip_probe"),
        "stage_4": ("proxy_timeline", "frame_count"),
    },
    "standard": {
        "stage_1": ("schema", "bounds", "proxy_stills", "silhouette_iou_dice", "boundary_f_score"),
        "stage_2": ("weight_sum_1e-3", "clay_turnaround", "blink_yaw_occlusion", "uv_seam"),
        "stage_3": ("cache_sha256", "audio_clip_probe", "exr_aovs_finite", "domain_box_wall", "ebur128", "sfx_restraint_sync"),
        "stage_4": ("proxy_timeline", "frame_count", "cut_boundary_sheet", "critique_packet"),
    },
    "hero": {
        "stage_1": (
            "schema",
            "bounds",
            "proxy_stills",
            "silhouette_iou_dice",
            "boundary_f_score",
            "chamfer_hausdorff_10k",
            "umeyama_similarity",
        ),
        "stage_2": (
            "weight_sum_1e-3",
            "clay_turnaround",
            "blink_yaw_occlusion",
            "uv_seam",
            "clay_shaded_pairs",
        ),
        "stage_3": (
            "cache_sha256",
            "audio_clip_probe",
            "exr_aovs_finite",
            "domain_box_wall",
            "ebur128",
            "sfx_restraint_sync",
            "weight_sum_1e-5",
            "light_shadow",
            "contrast_mode_vocal_register",
        ),
        "stage_4": (
            "proxy_timeline",
            "frame_count",
            "cut_boundary_sheet",
            "critique_packet",
            "review_record_continuous",
        ),
    },
}

_STAGE_DEFAULT_DEPTS: dict[str, tuple[str, ...]] = {
    "stage_1": ("world_staging", "look_mood"),
    "stage_2": ("acting_motion", "look_mood"),
    "stage_3": ("vfx_atmosphere", "world_staging", "audio_cadence"),
    "stage_4": ("camera_edit", "audio_cadence", "look_mood"),
    "understand": ("world_staging", "camera_edit", "audio_cadence", "look_mood"),
    "previsualize": ("world_staging", "camera_edit", "acting_motion"),
    "engineer": ("world_staging", "vfx_atmosphere"),
    "manufacture": ("world_staging", "look_mood", "vfx_atmosphere"),
    "integrate": ("acting_motion", "camera_edit", "audio_cadence", "vfx_atmosphere"),
    "realize": ("look_mood", "vfx_atmosphere", "camera_edit"),
    "elevate": CRAFT_DEPARTMENTS,
    "accept": CRAFT_DEPARTMENTS,
}

_FILENAME_RE = re.compile(r"^([^_]+)__([^_]+)__([^_]+)__([^_.]+)\.[A-Za-z0-9]+$")


def plan_stage_checks(stage: str | int, tier: str) -> tuple[str, ...]:
    """Return the checks scheduled for ``(stage, tier)``."""
    need(tier in STAGE_TIER_MATRIX, f"Unsupported verification tier: {tier!r}", exc=SchemaError)
    key = f"stage_{stage}" if isinstance(stage, int) else str(stage).lower()
    if key not in STAGE_TIER_MATRIX[tier]:
        raise SchemaError(f"Unsupported verification stage: {stage!r}")
    return STAGE_TIER_MATRIX[tier][key]


def _normalize_departments(stage: str, departments: Sequence[str] | None) -> tuple[str, ...]:
    if departments is None:
        return _STAGE_DEFAULT_DEPTS.get(stage.lower(), CRAFT_DEPARTMENTS)
    out = tuple(str(d) for d in departments)
    for d in out:
        need(d in CRAFT_DEPARTMENTS, f"Unsupported craft department: {d!r}", exc=SchemaError)
    return out


def _scan_channel_a(
    anim_ref_dir: Path | str | None,
    medium: str,
    departments: tuple[str, ...],
    beat_function: str | None,
    default_root: Path | None,
) -> tuple[str, list[dict[str, Any]]]:
    candidate: Path | None
    if anim_ref_dir is None and os.environ.get("STUDIO_BUNDLE_MODE") == "1":
        return "absent", []            # a sealed bundle run never discovers the shared reference library
    if anim_ref_dir is not None:
        candidate = Path(anim_ref_dir).expanduser().resolve()
    elif default_root is not None:
        candidate = Path(default_root).expanduser().resolve()
    else:
        candidate = (studio_root() / "assets" / "cache" / "ref_library").resolve()

    if not candidate.is_dir():
        return "absent", []

    entries: list[dict[str, Any]] = []
    idx_path = candidate / "index.json"
    if idx_path.is_file():
        doc = read_json_strict(idx_path)
        items = doc.get("clips") if isinstance(doc, dict) else None
        need(isinstance(items, list), "Channel A index.json must contain a 'clips' list", exc=SchemaError)
        for row in items:
            if not isinstance(row, dict) or not row.get("path"):
                continue
            entries.append(dict(row))
    else:
        for p in sorted(candidate.rglob("*")):
            if not p.is_file() or p.is_symlink() or p.suffix.lower() not in (".mp4", ".mov", ".mkv", ".png", ".jpg"):
                continue
            m = _FILENAME_RE.match(p.name)
            if m:
                category, action, clip_medium, cadence = m.groups()
                entries.append(
                    {
                        "ref_id": p.stem,
                        "path": str(p),
                        "category": category,
                        "action": action,
                        "medium": clip_medium,
                        "cadence": cadence,
                        "department": category if category in CRAFT_DEPARTMENTS else "look_mood",
                    }
                )
            else:
                entries.append(
                    {
                        "ref_id": p.stem,
                        "path": str(p),
                        "category": "general",
                        "medium": "",
                        "department": "look_mood",
                    }
                )

    if not entries:
        return "absent", []

    selected: list[dict[str, Any]] = []
    used_ids: set[str] = set()
    med_low = str(medium).lower()
    beat_low = str(beat_function or "").lower()

    for dept in departments:
        scored: list[tuple[int, str, dict[str, Any]]] = []
        for row in entries:
            rid = str(row.get("ref_id") or Path(str(row["path"])).stem)
            score = 0
            row_dept = str(row.get("department") or "").lower()
            if row_dept == dept:
                score += 4
            row_med = str(row.get("medium") or "").lower()
            if row_med and row_med == med_low:
                score += 3
            if beat_low and beat_low in str(row.get("action", "")).lower():
                score += 2
            scored.append((score, rid, row))
        scored.sort(key=lambda t: (-t[0], t[1]))
        picked = 0
        for score, rid, row in scored:
            if rid in used_ids:
                continue
            if picked >= 1 and score <= 0:
                break
            raw_path = Path(str(row["path"]))
            full_path = raw_path if raw_path.is_absolute() else (candidate / raw_path)
            selected.append(
                {
                    "channel": "A",
                    "ref_id": rid,
                    "department": dept,
                    "media_or_proxy_path": str(full_path),
                    "extract_targets": list(row.get("extract_targets") or ["medium_finish", "cadence", "line_or_shading"]),
                    "upgrade_directives": list(
                        row.get("upgrade_directives")
                        or [f"Match {medium} target finish and temporal stability for {dept}."]
                    ),
                }
            )
            used_ids.add(rid)
            picked += 1
            if picked >= 3:
                break
    return "active", selected


def _validate_and_route_channel_b(
    perf_anchor_pack: dict[str, Any] | Path | str | None,
    medium: str,
    departments: tuple[str, ...],
    beat_function: str | None,
) -> tuple[str, list[dict[str, Any]]]:
    if perf_anchor_pack is None:
        return "absent", []
    if isinstance(perf_anchor_pack, (str, Path)):
        p = Path(perf_anchor_pack).expanduser().resolve()
        if not p.is_file():
            return "absent", []
        pack = read_json_strict(p)
    elif isinstance(perf_anchor_pack, dict):
        pack = perf_anchor_pack
    else:
        raise SchemaError("perf_anchor_pack must be a dict, path, or None")

    need(pack.get("schema") == ANCHOR_PACK_SCHEMA,
         f"Expected Channel B schema {ANCHOR_PACK_SCHEMA!r}, got {pack.get('schema')!r}",
         exc=SchemaError)

    # Hard identity/voice & cross-channel contamination firewall.
    if pack.get("allow_face_likeness_from_parent") is True:
        raise GateFailureError(
            "Channel B firewall violation: allow_face_likeness_from_parent must be False",
            code="ERR_FORBIDDEN_TRANSFER",
        )
    if pack.get("allow_voice_conditioning_on_parent") is True:
        raise GateFailureError(
            "Channel B firewall violation: allow_voice_conditioning_on_parent must be False",
            code="ERR_FORBIDDEN_TRANSFER",
        )
    if pack.get("downgrade_to_source_look") is True or pack.get("override_channel_a_medium") is True:
        raise GateFailureError(
            "Cross-channel contamination blocked: Channel B cannot downgrade or override Channel A medium polish",
            code="ERR_MEDIUM_CONTAMINATION",
        )

    modality = pack.get("source_modality") or pack.get("modality") or "mixed"
    need(modality in SUPPORTED_MODALITIES, f"Unsupported Channel B modality: {modality!r}", exc=SchemaError)

    slots = pack.get("slots") or pack.get("anchors") or []
    need(isinstance(slots, list), "Channel B pack slots must be a list", exc=SchemaError)
    if not slots:
        return "absent", []

    selected: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    beat_low = str(beat_function or "").lower()

    valid_slots: list[dict[str, Any]] = []
    for idx, slot in enumerate(slots):
        need(isinstance(slot, dict), f"Channel B slot[{idx}] must be an object", exc=SchemaError)
        if slot.get("allow_face_likeness_from_parent") is True or slot.get("allow_voice_conditioning_on_parent") is True:
            raise GateFailureError(
                f"Channel B slot[{idx}] violates identity/voice-cloning firewall",
                code="ERR_FORBIDDEN_TRANSFER",
            )
        if slot.get("downgrade_to_source_look") is True or slot.get("override_channel_a_medium") is True:
            raise GateFailureError(
                f"Channel B slot[{idx}] attempts cross-channel medium downgrade",
                code="ERR_MEDIUM_CONTAMINATION",
            )
        ref_id = str(slot.get("ref_id") or slot.get("slot_id") or f"ANCHOR_{idx + 1:02d}")
        dept = str(slot.get("department") or "")
        need(dept in CRAFT_DEPARTMENTS, f"Channel B slot {ref_id!r} has invalid department: {dept!r}", exc=SchemaError)
        path_val = str(slot.get("media_or_proxy_path") or slot.get("path") or "")
        need(bool(path_val), f"Channel B slot {ref_id!r} requires media_or_proxy_path or path", exc=SchemaError)
        directives = slot.get("upgrade_directives")
        if not directives and slot.get("upgrade_directive"):
            directives = [slot["upgrade_directive"]]
        need(isinstance(directives, list) and len(directives) >= 1 and all(isinstance(d, str) and d.strip() for d in directives),
             f"Channel B slot {ref_id!r} must include non-empty upgrade_directives[]",
             exc=SchemaError)
        valid_slots.append(
            {
                "ref_id": ref_id,
                "department": dept,
                "media_or_proxy_path": path_val,
                "subject_kind": str(slot.get("subject_kind") or "general"),
                "extract_targets": list(slot.get("extract_targets") or ["craft_execution", "timing", "staging"]),
                "upgrade_directives": [str(d) for d in directives],
                "tags": " ".join(str(x) for x in (slot.get("tags") or ())),
            }
        )

    for dept in departments:
        matches = [s for s in valid_slots if s["department"] == dept and s["ref_id"] not in seen_ids]
        matches.sort(
            key=lambda s: (
                0 if (beat_low and beat_low in s["tags"].lower()) else 1,
                s["ref_id"],
            )
        )
        for s in matches[:3]:
            selected.append(
                {
                    "channel": "B",
                    "ref_id": s["ref_id"],
                    "department": dept,
                    "source_modality": modality,
                    "subject_kind": s["subject_kind"],
                    "media_or_proxy_path": s["media_or_proxy_path"],
                    "extract_targets": s["extract_targets"],
                    "upgrade_directives": s["upgrade_directives"],
                }
            )
            seen_ids.add(s["ref_id"])
    return "active", selected


def guide_reference_usage(
    stage: str,
    medium: str,
    *,
    anim_ref_dir: Path | str | None = None,
    perf_anchor_pack: dict[str, Any] | Path | str | None = None,
    handoff_manifest: dict[str, Any] | Path | str | None = None,
    beat_function: str | None = None,
    departments: Sequence[str] | None = None,
    default_anim_ref_root: Path | None = None,
) -> dict[str, Any]:
    """Build a ``reference-guidance/v1`` routing packet across Channel A & Channel B.

    Absent/empty channels emit ``"absent"`` without failing. Active channels
    become mandatory to consult and cite in ``review_record.json`` and must
    elevate (never downgrade) target medium polish.
    """
    depts = _normalize_departments(stage, departments)
    ch_a_status, ch_a_refs = _scan_channel_a(anim_ref_dir, medium, depts, beat_function, default_anim_ref_root)
    ch_b_status, ch_b_refs = _validate_and_route_channel_b(perf_anchor_pack, medium, depts, beat_function)
    handoff_bindings: dict[str, Any] | None = None
    if handoff_manifest is not None:
        hm = read_json_strict(handoff_manifest) if isinstance(handoff_manifest, (str, Path)) else dict(handoff_manifest)
        need(isinstance(hm, dict), "handoff_manifest must be a dict or JSON path", exc=SchemaError)
        h_schema = hm.get("schema")
        need(h_schema == "studio-handoff/v1", f"Unsupported handoff_manifest schema: {h_schema!r}", exc=SchemaError)
        files_map = hm.get("files") if isinstance(hm.get("files"), dict) else {}
        ms_ref = hm.get("master_script_ref")
        if ms_ref is None and isinstance(files_map.get("master_script"), dict):
            ms_ref = files_map["master_script"].get("path")
        sb_sha = hm.get("series_bible_sha256")
        if sb_sha is None and isinstance(files_map.get("series_bible"), dict):
            sb_sha = files_map["series_bible"].get("sha256")
        handoff_bindings = {
            "master_script_ref": ms_ref,
            "series_bible_sha256": sb_sha,
            "staging_planes_active": list(hm.get("staging_planes_active") or ()),
        }
    selected = ch_a_refs + ch_b_refs
    mandatory = [c for c, st in (("A", ch_a_status), ("B", ch_b_status)) if st == "active"]
    verify_against = sorted({f"{r['channel']}:{r['ref_id']} ({r['department']})" for r in selected})
    if mandatory:
        instruction = (
            f"Consult and cite active reference channel(s) {mandatory}. "
            "Elevate parent craft per upgrade_directives[]; never downgrade target medium or transfer likeness/voice."
        )
    else:
        instruction = "Both reference channels absent; proceed cleanly using StyleProfile and craft manuals."
    out: dict[str, Any] = {
        "schema": REFERENCE_GUIDANCE_SCHEMA,
        "stage": str(stage),
        "medium": str(medium),
        "beat_function": beat_function,
        "departments": list(depts),
        "channel_a_status": ch_a_status,
        "channel_b_status": ch_b_status,
        "selected_refs": selected,
        "forbidden_transfers": list(FORBIDDEN_TRANSFERS),
        "verify_against": verify_against,
        "mandatory_citation_channels": mandatory,
        "instruction": instruction,
    }
    if handoff_bindings is not None:
        out["handoff_bindings"] = handoff_bindings
    return out


def _find_denied_json_keys(obj: Any, prefix: str = "") -> list[str]:
    hits: list[str] = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            path = f"{prefix}.{k}" if prefix else str(k)
            if str(k) in DENYLIST_JSON_KEYS:
                hits.append(path)
            hits.extend(_find_denied_json_keys(v, path))
    elif isinstance(obj, list):
        for idx, item in enumerate(obj):
            hits.extend(_find_denied_json_keys(item, f"{prefix}[{idx}]"))
    return hits


def scan_critique_packet_denylist(packet_dir: Path | str) -> dict[str, Any]:
    """Scan a critique packet directory for disallowed paths, JSON keys, or self-grading phrases."""
    root = Path(packet_dir).resolve()
    need(root.is_dir(), f"Critique packet directory missing: {root}", exc=PathSafetyError)
    violations: list[dict[str, str]] = []
    for p in sorted(root.rglob("*")):
        if p.is_symlink():
            violations.append({"path": str(p.relative_to(root)), "rule": "symlink_forbidden", "detail": "Symlink inside packet"})
            continue
        if not p.is_file():
            continue
        rel = p.relative_to(root)
        parts = rel.parts
        if len(parts) == 1:
            if parts[0] not in ALLOWED_PACKET_ROOT_FILES:
                violations.append({"path": rel.as_posix(), "rule": "disallowed_root_file", "detail": parts[0]})
        else:
            if parts[0] not in ALLOWED_PACKET_DIRS:
                violations.append({"path": rel.as_posix(), "rule": "disallowed_directory", "detail": parts[0]})
        if p.suffix.lower() in _TEXT_SCAN_SUFFIXES:
            text = p.read_text(encoding="utf-8", errors="replace")
            if p.suffix.lower() == ".json":
                try:
                    parsed = json.loads(text)
                    for key_path in _find_denied_json_keys(parsed):
                        violations.append({"path": rel.as_posix(), "rule": "denylist_json_key", "detail": key_path})
                except json.JSONDecodeError:
                    pass
            m = DENYLIST_TEXT_RE.search(text)
            if m:
                violations.append({"path": rel.as_posix(), "rule": "denylist_text_regex", "detail": m.group(0)})
    if violations:
        raise GateFailureError(
            f"Critique packet denylist failed with {len(violations)} violation(s)",
            code="ERR_CRITIQUE_LEAK",
            details={"violations": violations},
        )
    return {"ok": True, "violations": []}


def build_critique_packet(
    project_dir: Path | str,
    packet_id: str,
    *,
    stage: str,
    tier: str,
    objective_spec: dict[str, Any],
    media_files: dict[str, Path | str] | None = None,
    reference_guidance: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Assemble an unbiased ``critique-packet/v1`` directory and enforce the denylist scanner.

    ``media_files`` maps packet-relative paths (e.g. ``'renders/SH003_key.png'``)
    to source files to copy in. Any denylist match deletes the tainted folder
    and raises ``GateFailureError`` (exit 3).
    """
    need(tier in STAGE_TIER_MATRIX, f"Unsupported verification tier: {tier!r}", exc=SchemaError)
    need(isinstance(packet_id, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,64}", packet_id),
         f"Invalid packet_id: {packet_id!r}", exc=SchemaError)
    need(isinstance(objective_spec, dict), "objective_spec must be a dict", exc=SchemaError)

    pkt_dir = Path(project_dir).resolve() / "verify" / f"packet_{packet_id}"
    need(not pkt_dir.exists(), f"Critique packet directory already exists: {pkt_dir}", exc=PathSafetyError)
    for sub in ALLOWED_PACKET_DIRS:
        (pkt_dir / sub).mkdir(parents=True, exist_ok=True)

    try:
        write_json_atomic(pkt_dir / "objective_spec.json", objective_spec, sort_keys=True)
        guidance_ref = None
        if reference_guidance is not None:
            need(reference_guidance.get("schema") == REFERENCE_GUIDANCE_SCHEMA,
                 f"Expected {REFERENCE_GUIDANCE_SCHEMA!r}", exc=SchemaError)
            g_path = pkt_dir / "reference_anchors" / "guidance.json"
            write_json_atomic(g_path, reference_guidance, sort_keys=True)
            guidance_ref = "reference_anchors/guidance.json"

        media_sha256: dict[str, str] = {}
        for rel_str, src in sorted((media_files or {}).items()):
            rel_norm = str(rel_str).replace("\\", "/").lstrip("./")
            rel_path = Path(rel_norm)
            need(not rel_path.is_absolute() and ".." not in rel_path.parts and len(rel_path.parts) >= 2,
                 f"Invalid packet media path: {rel_str!r}", exc=PathSafetyError)
            need(rel_path.parts[0] in ALLOWED_PACKET_DIRS,
                 f"Packet media directory not in allowlist: {rel_path.parts[0]!r}", exc=GateFailureError)
            src_path = Path(src).resolve(strict=True)
            dst_path = (pkt_dir / rel_path).resolve()
            need(dst_path.is_relative_to(pkt_dir.resolve()), f"Packet path escape: {rel_str!r}", exc=PathSafetyError)
            dst_path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src_path, dst_path)
            media_sha256[rel_norm] = sha256_file(dst_path)

        manifest = {
            "schema": CRITIQUE_PACKET_SCHEMA,
            "packet_id": packet_id,
            "stage": str(stage),
            "tier": tier,
            "allowed_dirs": [f"{d}/" for d in ALLOWED_PACKET_DIRS],
            "objective_spec": objective_spec,
            "reference_guidance_ref": guidance_ref,
            "denylist_verified": True,
            "media_sha256": media_sha256,
        }
        write_json_atomic(pkt_dir / "critique_packet.json", manifest, sort_keys=True)
        scan_critique_packet_denylist(pkt_dir)
    except BaseException:
        shutil.rmtree(pkt_dir, ignore_errors=True)
        raise
    return {"packet_dir": str(pkt_dir), "manifest": manifest}


def validate_review_record(
    record: dict[str, Any],
    *,
    tier: str = "hero",
    is_release: bool = False,
    reference_guidance: dict[str, Any] | None = None,
    h3_beats: bool = False,
    applicable_axes: Sequence[str] | None = None,
    h3_peak_axes: Sequence[str] = ("Q2", "Q3", "Q7", "Q8"),
    silent_production: bool = False,
) -> dict[str, Any]:
    """Fail-closed validation of ``review_record.json`` including independence and ref citations."""
    need(isinstance(record, dict), "review_record must be a dict", exc=SchemaError)
    required_keys = (
        "playable_sha256",
        "builder_id",
        "reviewer_id",
        "timestamp_iso",
        "audio_listened",
        "video_watched_continuous",
        "axis_scores",
        "reference_citations",
        "defects",
        "verdict",
    )
    missing = [k for k in required_keys if k not in record]
    need(not missing, f"review_record missing fields: {missing}", exc=SchemaError)
    need(isinstance(record["playable_sha256"], str) and _SHA256_RE.fullmatch(record["playable_sha256"]),
         "playable_sha256 must be 64 lowercase hex characters", exc=SchemaError)
    builder_id = str(record["builder_id"]).strip()
    reviewer_id = str(record["reviewer_id"]).strip()
    need(bool(builder_id) and bool(reviewer_id), "builder_id and reviewer_id must be non-empty", exc=SchemaError)
    need(record["verdict"] in ("pass", "revise"), f"Invalid verdict: {record['verdict']!r}", exc=SchemaError)
    need(isinstance(record["audio_listened"], bool) and isinstance(record["video_watched_continuous"], bool),
         "audio_listened and video_watched_continuous must be booleans", exc=SchemaError)
    need(isinstance(record["axis_scores"], dict), "axis_scores must be a dict", exc=SchemaError)
    need(isinstance(record["reference_citations"], list), "reference_citations must be a list", exc=SchemaError)
    need(isinstance(record["defects"], list), "defects must be a list", exc=SchemaError)

    strict_gate = tier == "hero" or is_release
    if strict_gate and reviewer_id == builder_id:
        raise GateFailureError(
            f"Self-approval forbidden on hero/release review (reviewer_id == builder_id == {builder_id!r})",
            code="ERR_SELF_APPROVAL",
        )
    if strict_gate and record["verdict"] == "pass":
        if not record["video_watched_continuous"]:
            raise GateFailureError("Hero/release pass requires video_watched_continuous=True", code="ERR_UNWATCHED_REVIEW")
        if not silent_production and not record["audio_listened"]:
            raise GateFailureError("Hero/release pass requires audio_listened=True", code="ERR_UNLISTENED_REVIEW")

    axes = tuple(applicable_axes) if applicable_axes is not None else ALL_Q_AXES
    for ax in axes:
        if strict_gate and ax not in record["axis_scores"]:
            raise GateFailureError(f"Missing required review axis score: {ax}", code="ERR_MISSING_AXIS")
        if ax not in record["axis_scores"]:
            continue
        entry = record["axis_scores"][ax]
        need(isinstance(entry, dict) and type(entry.get("score")) is int and 0 <= entry["score"] <= 4,
             f"Axis {ax} requires integer score 0..4", exc=SchemaError)
        cites = entry.get("citations")
        if strict_gate and (not isinstance(cites, list) or not cites or not all(isinstance(c, str) and c.strip() for c in cites)):
            raise GateFailureError(f"Axis {ax} requires non-empty frame/timecode citations", code="ERR_UNCITED_AXIS")
        if strict_gate and record["verdict"] == "pass":
            floor = 4 if (h3_beats and ax in h3_peak_axes) else 3
            if entry["score"] < floor:
                raise GateFailureError(
                    f"Axis {ax} scored {entry['score']} < required floor {floor}",
                    code="ERR_AXIS_BELOW_FLOOR",
                )

    citations = record["reference_citations"]
    cited_by_channel: dict[str, set[str]] = {"A": set(), "B": set()}
    for idx, row in enumerate(citations):
        need(isinstance(row, dict), f"reference_citations[{idx}] must be an object", exc=SchemaError)
        ch = row.get("channel")
        rid = str(row.get("ref_id") or "").strip()
        note = str(row.get("craft_delta_note") or "").strip()
        need(ch in ("A", "B") and bool(rid) and bool(note),
             f"reference_citations[{idx}] requires channel ('A'|'B'), ref_id, and craft_delta_note",
             exc=SchemaError)
        cited_by_channel[ch].add(rid)

    if reference_guidance is not None:
        selected_by_ch: dict[str, set[str]] = {"A": set(), "B": set()}
        for ref in reference_guidance.get("selected_refs") or ():
            if ref.get("channel") in ("A", "B"):
                selected_by_ch[ref["channel"]].add(str(ref["ref_id"]))
        for ch, key in (("A", "channel_a_status"), ("B", "channel_b_status")):
            if reference_guidance.get(key) == "active":
                matched = cited_by_channel[ch] & selected_by_ch[ch] if selected_by_ch[ch] else cited_by_channel[ch]
                if not matched:
                    raise GateFailureError(
                        f"Active Channel {ch} reference(s) were ignored in review_record.json",
                        code="ERR_AVAILABLE_REF_IGNORED",
                        details={"channel": ch, "expected_refs": sorted(selected_by_ch[ch])},
                    )

    return {"ok": True, "verdict": record["verdict"], "strict_gate": strict_gate, "axes_checked": list(axes)}


def verify(doc: Any, frames: Any, context: dict[str, Any] | None = None) -> dict[str, Any]:
    """Handoff entrypoint called by ``director_engine.creative.review.submit_for_verification``."""
    ctx = dict(context or {})
    tier = str(ctx.get("tier", "standard"))
    if tier not in STAGE_TIER_MATRIX:
        tier = "standard"
    stage = str(ctx.get("stage", "stage_4"))
    if stage not in STAGE_TIER_MATRIX[tier]:
        stage = "stage_4"
    stage_plan = plan_stage_checks(stage, tier)
    review_record = ctx.get("review_record")
    if review_record is not None:
        exp_sha = ctx.get("expected_playable_sha256")
        if exp_sha is not None and review_record.get("playable_sha256") != exp_sha:
            raise GateFailureError(
                "review_record playable_sha256 mismatch",
                code="ERR_HASH_MISMATCH",
                details={"expected": exp_sha, "actual": review_record.get("playable_sha256")},
            )
        validated = validate_review_record(
            review_record,
            tier=tier,
            is_release=bool(ctx.get("is_release", False)),
            reference_guidance=ctx.get("reference_guidance"),
            h3_beats=bool(ctx.get("h3_beats", False)),
        )
        verdict = validated["verdict"]
        status = "passed" if verdict == "pass" else "failed"
    else:
        verdict = None
        status = "pending_smart_verify"
    return {
        "schema": "studio-verify-handoff/v1",
        "status": status,
        "direction_schema": doc.get("schema") if isinstance(doc, dict) else None,
        "frame_count": len(frames) if frames is not None else 0,
        "context_keys": sorted(ctx.keys()),
        "stage_plan": stage_plan,
        "verdict": verdict,
    }


_CONTRAST_MODES = ("congruent", "ironic_counterpoint", "subversive_calm")
_NON_DIEGETIC_SFX_CATEGORIES = frozenset({"transition_punctuation", "comic_sting", "censor_bleep"})


def verify_expressive_audio(
    cues: dict[str, Any],
    *,
    master_report: dict[str, Any] | None = None,
    cut_frames: Sequence[int] = (),
    sfx_restraint_budget: dict[str, Any] | None = None,
    tolerance_frames: int = 1,
    peak_dbfs_limit: float = -0.1,
) -> dict[str, Any]:
    """Domain 8 expressive audio craft verifier (non-breaking additive check).

    Checks:
      (a) SFX / sting frame-lock against supplied ``cut_frames`` or explicit ``target_frame`` (±tolerance_frames)
      (b) offscreen cues carry valid ``occlusion_lpf_hz``
      (c) hard music ``dropout_events[]`` satisfy ``cut_ms ∈ [0, 15]``
      (d) intentional ``contrast_mode`` (``ironic_counterpoint`` / ``subversive_calm``) is preserved — never flagged as tone mismatch
      (e) zero clipped shout peaks when ``master_report`` supplies ``peak_dbfs`` or ``true_peak_dbfs``
      (f) ``sfx_restraint_budget`` respected without upward imports into Layer 3 ``audio_tools``
    """
    need(isinstance(cues, dict), "cues must be a dict", exc=SchemaError)
    violations: list[dict[str, Any]] = []
    warnings_out: list[str] = []

    fps_raw = cues.get("fps") or 24
    if isinstance(fps_raw, str) and "/" in fps_raw:
        num, den = fps_raw.split("/", 1)
        fps_val = float(num) / max(1.0, float(den))
    else:
        fps_val = float(fps_raw)
    sr = int(cues.get("sample_rate") or 48000)

    # (a) SFX / sting frame-lock
    sfx_cues = list(cues.get("sfx_cues") or ())
    cut_set = [int(f) for f in cut_frames]
    for idx, sc in enumerate(sfx_cues):
        start_s = sc.get("start_sample")
        frame_pos = None
        if start_s is not None and sr > 0:
            frame_pos = (float(start_s) / float(sr)) * fps_val
        elif sc.get("frame") is not None:
            frame_pos = float(sc["frame"])
        target_f = sc.get("target_frame")
        if target_f is not None and frame_pos is not None:
            if abs(frame_pos - float(target_f)) > float(tolerance_frames):
                violations.append(
                    {
                        "check": "frame_lock",
                        "index": idx,
                        "cue_id": sc.get("cue_id"),
                        "delta_frames": round(frame_pos - float(target_f), 3),
                        "limit_frames": tolerance_frames,
                    }
                )
        elif cut_set and sc.get("category") in ("transition_punctuation", "comic_sting") and frame_pos is not None:
            nearest = min(cut_set, key=lambda c: abs(frame_pos - c))
            if abs(frame_pos - nearest) > float(tolerance_frames):
                warnings_out.append(
                    f"sfx_cues[{idx}] ({sc.get('cue_id', 'unnamed')}) is {frame_pos - nearest:+.2f}f from nearest cut {nearest}"
                )

    # (b) Off-screen occlusion LPF validation
    for group_name in ("foley", "sfx_cues"):
        for idx, item in enumerate(cues.get(group_name) or ()):
            if item.get("offscreen") is True:
                lpf = item.get("occlusion_lpf_hz")
                if not isinstance(lpf, (int, float)) or isinstance(lpf, bool) or not (100.0 <= float(lpf) <= 8000.0):
                    violations.append(
                        {
                            "check": "offscreen_occlusion_lpf",
                            "group": group_name,
                            "index": idx,
                            "occlusion_lpf_hz": lpf,
                        }
                    )

    # (c) Hard music dropout_events[] (0-15 ms cut)
    for idx, ev in enumerate(cues.get("dropout_events") or ()):
        cut_ms = ev.get("cut_ms")
        if not isinstance(cut_ms, (int, float)) or isinstance(cut_ms, bool) or not (0.0 <= float(cut_ms) <= 15.0):
            violations.append({"check": "dropout_cut_ms", "index": idx, "cut_ms": cut_ms, "limit": [0.0, 15.0]})

    # (d) Intentional contrast_mode preservation (never flag ironic_counterpoint/subversive_calm as tone mismatch)
    honored_contrast_modes: list[str] = []
    music_legacy = cues.get("music")
    if isinstance(music_legacy, dict) and music_legacy.get("contrast_mode"):
        cm = str(music_legacy["contrast_mode"])
        if cm not in _CONTRAST_MODES:
            violations.append({"check": "contrast_mode_invalid", "value": cm, "allowed": list(_CONTRAST_MODES)})
        else:
            honored_contrast_modes.append(cm)
    for idx, mc in enumerate(cues.get("music_cues") or ()):
        cm = str(mc.get("contrast_mode") or "congruent")
        if cm not in _CONTRAST_MODES:
            violations.append({"check": "contrast_mode_invalid", "index": idx, "value": cm, "allowed": list(_CONTRAST_MODES)})
        else:
            honored_contrast_modes.append(cm)

    # (e) Zero clipped shout peaks
    if isinstance(master_report, dict):
        peak_val = master_report.get("true_peak_dbfs")
        if peak_val is None:
            peak_val = master_report.get("peak_dbfs")
        if isinstance(peak_val, (int, float)) and not isinstance(peak_val, bool):
            if float(peak_val) > float(peak_dbfs_limit):
                violations.append(
                    {"check": "shout_peak_clip", "peak_dbfs": float(peak_val), "limit_dbfs": float(peak_dbfs_limit)}
                )

    # (f) sfx_restraint_budget (Layer-2 pure check mirroring audio_tools.cues.audit_sfx_restraint_budget)
    dur_s = float(cues.get("duration_s") or 0.0)
    if dur_s <= 0.0:
        n_samp = cues.get("duration_samples") or cues.get("exact_samples")
        if isinstance(n_samp, (int, float)) and n_samp > 0 and sr > 0:
            dur_s = float(n_samp) / float(sr)
        elif isinstance(cues.get("duration_frames"), (int, float)) and fps_val > 0:
            dur_s = float(cues["duration_frames"]) / fps_val
        else:
            dur_s = 60.0
    eff_budget = sfx_restraint_budget if sfx_restraint_budget is not None else cues.get("sfx_restraint_budget")
    total_sfx = len(sfx_cues)
    non_diegetic = sum(1 for row in sfx_cues if row.get("category") in _NON_DIEGETIC_SFX_CATEGORIES)
    per_min = total_sfx / max(1e-6, dur_s / 60.0)
    ratio = (non_diegetic / float(total_sfx)) if total_sfx else 0.0
    restraint_violations: list[str] = []
    if isinstance(eff_budget, dict):
        if eff_budget.get("max_per_min") is not None and per_min > float(eff_budget["max_per_min"]) + 1e-6:
            restraint_violations.append(f"sfx_per_min {per_min:.2f} exceeds budget {float(eff_budget['max_per_min']):.2f}")
        if eff_budget.get("max_non_diegetic_ratio") is not None and ratio > float(eff_budget["max_non_diegetic_ratio"]) + 1e-6:
            restraint_violations.append(
                f"non_diegetic_ratio {ratio:.3f} exceeds budget {float(eff_budget['max_non_diegetic_ratio']):.3f}"
            )
    restraint = {
        "passed": len(restraint_violations) == 0,
        "total_cues": total_sfx,
        "non_diegetic_cues": non_diegetic,
        "sfx_per_min": round(per_min, 3),
        "non_diegetic_ratio": round(ratio, 4),
        "budget": dict(eff_budget) if isinstance(eff_budget, dict) else None,
        "violations": restraint_violations,
    }
    for msg in restraint_violations:
        violations.append({"check": "sfx_restraint_budget", "detail": msg})

    return {
        "schema": "studio-expressive-audio-audit/v1",
        "ok": len(violations) == 0,
        "honored_contrast_modes": sorted(set(honored_contrast_modes)),
        "tone_mismatch_flagged": False,
        "sfx_restraint": restraint,
        "violations": violations,
        "warnings": warnings_out,
    }

