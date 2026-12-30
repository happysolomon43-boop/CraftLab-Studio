"""Master-linked SceneRevision compiler and worker job/receipt validators.

Layer 2-3 module: imports stdlib and studio_core only (zero upward domain imports).
Canonical frame intervals are 0-indexed half-open [start, end).
"""

from __future__ import annotations

import dataclasses
import math
from pathlib import Path
from typing import Any, Sequence

from studio_core.io import (
    PathSafetyError,
    SchemaError,
    canonical_sha256,
    read_json_strict,
    write_json_atomic,
)
from studio_core.types import (
    RationalFPS,
    fields,
    ident,
    need,
    nonempty_text,
    parse_fps,
    resolve_format_profile,
)

from studio_core.shot_style import check_block, color_for, project_style

SCENE_REVISION_SCHEMA = "scene-revision/v1"
SCENE_BUILD_JOB_SCHEMA = "scene-build-job/v1"
SCENE_BUILD_RECEIPT_SCHEMA = "scene-build-receipt/v1"
SCENE_RENDER_JOB_SCHEMA = "scene-render-job/v1"
SCENE_RENDER_RECEIPT_SCHEMA = "scene-render-receipt/v1"

VALID_TIERS = ("proxy", "production_native")
VALID_ENGINES = ("BLENDER_EEVEE_NEXT", "CYCLES")
CAMERA_VECTORS = {"location": 3, "rotation_euler": 3, "quat_wxyz": 4}
VALID_DENOISERS = ("OIDN", "OPTIX", "NONE")
DEFAULT_CHUNK_FRAMES = 120


def _validate_sha256_or_none(value: Any, label: str) -> str | None:
    if value is None:
        return None
    need(
        isinstance(value, str) and len(value) == 64 and all(c in "0123456789abcdef" for c in value),
        f"{label}: expected 64-char lowercase hex sha256 or None",
    )
    return value


def _validate_frame_range(frame_range: Sequence[int], label: str = "frame_range") -> list[int]:
    need(isinstance(frame_range, (list, tuple)) and len(frame_range) == 2, f"{label}: expected [start, end)")
    start, end = frame_range
    need(
        type(start) is int and type(end) is int and 0 <= start < end,
        f"{label}: invalid half-open interval [{start}, {end})",
    )
    return [start, end]


def _static_camera_fields(cam: dict[str, Any], label: str) -> dict[str, Any]:
    """A track-less camera's placement and optics, validated. Dropping one would render the wrong picture."""
    def number(value: Any, name: str) -> float:
        need(isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value),
             f"{label}.{name} must be a finite number")
        return float(value)

    out: dict[str, Any] = {}
    for name, size in CAMERA_VECTORS.items():
        if cam.get(name) is not None:
            need(isinstance(cam[name], (list, tuple)) and len(cam[name]) == size,
                 f"{label}.{name} must have {size} numbers")
            out[name] = [number(v, name) for v in cam[name]]
    if cam.get("lens") is not None:
        out["lens"] = number(cam["lens"], "lens")
        need(out["lens"] > 0, f"{label}.lens must be positive")
    if cam.get("dof") is not None:
        need(isinstance(cam["dof"], dict), f"{label}.dof must be an object")
        out["dof"] = dict(cam["dof"])
    return out


def _normalize_engine(engine: str) -> str:
    norm = str(engine).strip().upper()
    if norm in ("EEVEE", "EEVEE_NEXT", "BLENDER_EEVEE_NEXT"):
        return "BLENDER_EEVEE_NEXT"
    if norm == "CYCLES":
        return "CYCLES"
    raise SchemaError(f"Unsupported render engine: {engine!r}")


def _validate_master(entry: dict[str, Any], idx: int) -> dict[str, Any]:
    need(isinstance(entry, dict), f"masters[{idx}] must be an object")
    sid = ident(entry.get("subject_id"), label=f"masters[{idx}].subject_id")
    expected_coll = f"MASTER_{sid}"
    coll = str(entry.get("collection") or expected_coll)
    need(coll == expected_coll, f"masters[{idx}].collection must equal {expected_coll!r}, got {coll!r}")
    blend_path = nonempty_text(entry.get("blend_path"), f"masters[{idx}].blend_path", limit=1024)
    need("\x00" not in blend_path, f"masters[{idx}].blend_path contains NUL")
    sha = _validate_sha256_or_none(entry.get("sha256"), f"masters[{idx}].sha256")
    out: dict[str, Any] = {
        "subject_id": sid,
        "collection": coll,
        "blend_path": blend_path,
        "sha256": sha,
    }
    if "tier_map" in entry and entry["tier_map"] is not None:
        need(isinstance(entry["tier_map"], dict), f"masters[{idx}].tier_map must be an object")
        out["tier_map"] = dict(entry["tier_map"])
    if "tier_paths" in entry and entry["tier_paths"] is not None:
        need(isinstance(entry["tier_paths"], dict), f"masters[{idx}].tier_paths must be an object")
        out["tier_paths"] = dict(entry["tier_paths"])
    if "override_deltas" in entry and entry["override_deltas"] is not None:
        need(isinstance(entry["override_deltas"], dict), f"masters[{idx}].override_deltas must be an object")
        out["override_deltas"] = dict(entry["override_deltas"])
    return out


def _validate_world(world: dict[str, Any] | None) -> dict[str, Any] | None:
    if world is None:
        return None
    need(isinstance(world, dict), "world must be an object or None")
    need("asset_id" not in world or "selections" in world,
         "A published world must be expanded with world_engine.shot_world.expand() first")
    coll = nonempty_text(world.get("collection", "WORLD_main"), "world.collection", limit=128)
    blend_path = nonempty_text(world.get("blend_path"), "world.blend_path", limit=1024)
    need("\x00" not in blend_path, "world.blend_path contains NUL")
    out: dict[str, Any] = {
        "collection": coll,
        "blend_path": blend_path,
    }
    if "sha256" in world:
        out["sha256"] = _validate_sha256_or_none(world.get("sha256"), "world.sha256")
    if "tier_map" in world and world["tier_map"] is not None:
        need(isinstance(world["tier_map"], dict), "world.tier_map must be an object")
        out["tier_map"] = dict(world["tier_map"])
    if "tier_paths" in world and world["tier_paths"] is not None:
        need(isinstance(world["tier_paths"], dict), "world.tier_paths must be an object")
        out["tier_paths"] = dict(world["tier_paths"])
    if "selections" in world:                      # a published world: what each tier links
        out.update(_validate_published_world(world, out.get("sha256")))
    return out


def _validate_published_world(world: dict[str, Any], master_sha: str | None) -> dict[str, Any]:
    """The extra, hash-pinned fields ``world_engine.shot_world.expand`` adds to a shot's world."""
    revision = _validate_sha256_or_none(world.get("revision"), "world.revision")
    need(revision is not None and master_sha is not None, "A published world is pinned by hash")
    need(isinstance(world.get("residency"), dict), "world.residency must be an object")
    view = world.get("view")
    need(view is None or (isinstance(view, dict) and {"position_m", "target_m", "fov_h_deg", "fov_v_deg"} <= set(view)),
         "world.view must be a camera with position_m, target_m, fov_h_deg and fov_v_deg")
    selections = world.get("selections")
    need(isinstance(selections, dict) and set(selections) == set(VALID_TIERS),
         f"world.selections needs exactly {VALID_TIERS}")
    for tier, selection in selections.items():
        need(isinstance(selection, dict) and isinstance(selection.get("link"), list)
             and isinstance(selection.get("indirect_only"), list)
             and isinstance(selection.get("clay_override"), bool),
             f"world.selections.{tier} is not a shot selection")
    return {
        "asset_id": ident(world.get("asset_id"), label="world.asset_id"),
        "revision": revision,
        "residency": dict(world["residency"]),
        "view": None if view is None else dict(view),
        "selections": {tier: dict(selections[tier]) for tier in VALID_TIERS},
    }


@dataclasses.dataclass
class SceneRevision:
    """Canonical Master-linked shot assembly contract (scene-revision/v1)."""

    project_id: str
    shot_id: str
    tier: str
    fps: str
    frame_range: list[int]
    format: dict[str, Any]
    color: dict[str, Any] = dataclasses.field(
        default_factory=lambda: {
            "view_transform": "AgX",
            "look": "None",
            "exposure": 0.0,
            "ocio_config": None,
        }
    )
    masters: list[dict[str, Any]] = dataclasses.field(default_factory=list)
    world: dict[str, Any] | None = None
    cameras: list[dict[str, Any]] = dataclasses.field(default_factory=list)
    audio: dict[str, Any] | None = None
    tracks_ref: str | None = None
    overrides: dict[str, Any] = dataclasses.field(default_factory=lambda: {"actions": [], "state_deltas": []})
    render_settings: dict[str, Any] = dataclasses.field(
        default_factory=lambda: {
            "engine": "BLENDER_EEVEE_NEXT",
            "samples": 16,
            "denoiser": "NONE",
            "chunk_frames": DEFAULT_CHUNK_FRAMES,
            "allow_cpu_fallback": False,
        }
    )
    style: dict[str, Any] | None = None
    schema: str = SCENE_REVISION_SCHEMA
    revision_sha256: str = ""

    def __post_init__(self) -> None:
        self.fps = parse_fps(self.fps).as_str()
        self.frame_range = _validate_frame_range(self.frame_range)
        self.format = resolve_format_profile(self.format, quality=self.tier)
        self.validate()
        if not self.revision_sha256:
            self.revision_sha256 = self.compute_sha256()

    def payload_without_sha(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "project_id": self.project_id,
            "shot_id": self.shot_id,
            "tier": self.tier,
            "fps": self.fps,
            "frame_range": list(self.frame_range),
            "format": dict(self.format),
            "color": dict(self.color),
            "masters": [dict(m) for m in self.masters],
            "world": dict(self.world) if self.world is not None else None,
            "cameras": [dict(c) for c in self.cameras],
            "audio": dict(self.audio) if self.audio is not None else None,
            "tracks_ref": self.tracks_ref,
            "overrides": {
                "actions": list(self.overrides.get("actions", [])),
                "state_deltas": list(self.overrides.get("state_deltas", [])),
            },
            "render_settings": dict(self.render_settings),
            **({} if self.style is None else {"style": dict(self.style)}),
        }

    def compute_sha256(self) -> str:
        return canonical_sha256(self.payload_without_sha())

    def validate(self) -> None:
        need(self.schema == SCENE_REVISION_SCHEMA, f"Unsupported scene revision schema: {self.schema!r}")
        ident(self.project_id, label="project_id")
        ident(self.shot_id, label="shot_id")
        need(self.tier in VALID_TIERS, f"Invalid tier {self.tier!r}; expected {VALID_TIERS}")
        parse_fps(self.fps)
        _validate_frame_range(self.frame_range)
        need(isinstance(self.color, dict), "color must be an object")
        self.color = {
            "view_transform": str(self.color.get("view_transform") or "AgX"),
            "look": str(self.color.get("look") or "None"),
            "exposure": float(self.color.get("exposure", 0.0)),
            "ocio_config": self.color.get("ocio_config"),
        }
        seen_subjects: set[str] = set()
        norm_masters: list[dict[str, Any]] = []
        for idx, entry in enumerate(self.masters):
            norm = _validate_master(entry, idx)
            need(norm["subject_id"] not in seen_subjects, f"Duplicate master subject_id: {norm['subject_id']}")
            seen_subjects.add(norm["subject_id"])
            norm_masters.append(norm)
        self.masters = norm_masters
        self.world = _validate_world(self.world)
        if self.style is not None:
            check_block(self.style)
        need(isinstance(self.cameras, list), "cameras must be a list")
        norm_cams: list[dict[str, Any]] = []
        for idx, cam in enumerate(self.cameras):
            need(isinstance(cam, dict), f"cameras[{idx}] must be an object")
            cid = nonempty_text(cam.get("id"), f"cameras[{idx}].id", limit=128)
            row = {
                "id": cid,
                "kind": str(cam.get("kind") or "production"),
                "track_ref": cam.get("track_ref"),
                "active": bool(cam.get("active", idx == 0)),
            }
            row.update(_static_camera_fields(cam, f"cameras[{idx}]"))     # only when given: digests stay stable
            norm_cams.append(row)
        self.cameras = norm_cams
        if self.audio is not None:
            need(isinstance(self.audio, dict), "audio must be an object or None")
        need(isinstance(self.overrides, dict), "overrides must be an object")
        self.overrides = {
            "actions": list(self.overrides.get("actions", [])),
            "state_deltas": list(self.overrides.get("state_deltas", [])),
        }
        rs = dict(self.render_settings or {})
        eng = _normalize_engine(rs.get("engine", "BLENDER_EEVEE_NEXT"))
        samples = int(rs.get("samples", 16))
        need(1 <= samples <= 4096, f"render_settings.samples out of range: {samples}")
        denoiser = str(rs.get("denoiser", "NONE")).upper()
        need(denoiser in VALID_DENOISERS, f"Invalid denoiser {denoiser!r}; expected {VALID_DENOISERS}")
        chunk_frames = int(rs.get("chunk_frames", DEFAULT_CHUNK_FRAMES))
        need(1 <= chunk_frames <= 108000, f"Invalid chunk_frames: {chunk_frames}")
        self.render_settings = {
            "engine": eng,
            "samples": samples,
            "denoiser": denoiser,
            "chunk_frames": chunk_frames,
            "allow_cpu_fallback": bool(rs.get("allow_cpu_fallback", False)),
        }

    @property
    def frame_count(self) -> int:
        return self.frame_range[1] - self.frame_range[0]

    @property
    def fps_obj(self) -> RationalFPS:
        return parse_fps(self.fps)

    def chunk_ranges(self, chunk_frames: int | None = None) -> list[tuple[int, int]]:
        """Partition half-open [start, end) into bounded render chunks."""
        step = chunk_frames if chunk_frames is not None else int(self.render_settings["chunk_frames"])
        need(type(step) is int and step >= 1, f"chunk_frames must be positive int, got {step!r}")
        start, end = self.frame_range
        return [(f, min(end, f + step)) for f in range(start, end, step)]

    def resolve_tier_revision(
        self,
        target_tier: str,
        *,
        tier_assets: dict[str, dict[str, str]] | None = None,
    ) -> "SceneRevision":
        """Return a new SceneRevision re-targeted to ``target_tier`` preserving clock, cameras, and overrides."""
        need(target_tier in VALID_TIERS, f"Invalid target tier: {target_tier!r}")
        tier_assets = tier_assets or {}
        new_masters: list[dict[str, Any]] = []
        for m in self.masters:
            updated = dict(m)
            sid = m["subject_id"]
            old_path = m["blend_path"]
            if sid in tier_assets and target_tier in tier_assets[sid]:
                updated["blend_path"] = tier_assets[sid][target_tier]
            elif isinstance(m.get("tier_paths"), dict) and target_tier in m["tier_paths"]:
                updated["blend_path"] = m["tier_paths"][target_tier]
            if updated["blend_path"] != old_path:
                updated["sha256"] = (m.get("tier_sha256s") or {}).get(target_tier)
            new_masters.append(updated)
        new_world = dict(self.world) if self.world is not None else None
        if new_world is not None:
            old_wpath = new_world["blend_path"]
            if "__world__" in tier_assets and target_tier in tier_assets["__world__"]:
                new_world["blend_path"] = tier_assets["__world__"][target_tier]
            elif isinstance(new_world.get("tier_paths"), dict) and target_tier in new_world["tier_paths"]:
                new_world["blend_path"] = new_world["tier_paths"][target_tier]
            if new_world["blend_path"] != old_wpath:
                new_world["sha256"] = (new_world.get("tier_sha256s") or {}).get(target_tier)
        return SceneRevision(
            project_id=self.project_id,
            shot_id=self.shot_id,
            tier=target_tier,
            fps=self.fps,
            frame_range=list(self.frame_range),
            format=dict(self.format),
            color=dict(self.color),
            masters=new_masters,
            world=new_world,
            cameras=[dict(c) for c in self.cameras],
            audio=dict(self.audio) if self.audio is not None else None,
            tracks_ref=self.tracks_ref,
            overrides=dict(self.overrides),
            render_settings=dict(self.render_settings),
            style=self.style,
        )

    def to_dict(self) -> dict[str, Any]:
        payload = self.payload_without_sha()
        payload["revision_sha256"] = self.revision_sha256 or self.compute_sha256()
        return payload

    @classmethod
    def from_dict(cls, doc: dict[str, Any]) -> "SceneRevision":
        fields(
            doc,
            ("schema", "project_id", "shot_id", "tier", "fps", "frame_range", "format", "color", "masters", "cameras", "render_settings"),
            ("revision_sha256", "world", "audio", "tracks_ref", "overrides", "style"),
            label="SceneRevision",
        )
        rev = cls(
            schema=doc["schema"],
            project_id=doc["project_id"],
            shot_id=doc["shot_id"],
            tier=doc["tier"],
            fps=doc["fps"],
            frame_range=list(doc["frame_range"]),
            format=dict(doc["format"]),
            color=dict(doc["color"]),
            masters=[dict(m) for m in doc["masters"]],
            world=dict(doc["world"]) if doc.get("world") is not None else None,
            cameras=[dict(c) for c in doc["cameras"]],
            audio=dict(doc["audio"]) if doc.get("audio") is not None else None,
            tracks_ref=doc.get("tracks_ref"),
            overrides=dict(doc["overrides"]) if doc.get("overrides") is not None else {"actions": [], "state_deltas": []},
            render_settings=dict(doc["render_settings"]),
            style=doc.get("style"),
            revision_sha256=str(doc.get("revision_sha256") or ""),
        )
        expected = doc.get("revision_sha256")
        if expected:
            need(rev.compute_sha256() == expected, "SceneRevision revision_sha256 mismatch")
        return rev

    def write_atomic(self, path: Path | str) -> str:
        return write_json_atomic(path, self.to_dict(), sort_keys=True)


def read_revision(path: Path | str) -> SceneRevision:
    return SceneRevision.from_dict(read_json_strict(path))


def _safe_project_id(raw: str) -> str:
    cleaned = "".join(c if c.isalnum() or c == "_" else "_" for c in raw.lower().replace("-", "_").replace(" ", "_"))
    if not cleaned or not cleaned[0].isalpha():
        cleaned = "proj_" + cleaned
    return cleaned[:64]


def compile_scene_revision(
    project_dir: Path | str,
    shot_id: str,
    *,
    tier: str = "proxy",
    fps: Any = None,
    format_spec: str | dict[str, Any] | None = None,
    frame_range: Sequence[int] | None = None,
    masters: Sequence[dict[str, Any]] | None = None,
    world: dict[str, Any] | None = None,
    cameras: Sequence[dict[str, Any]] | None = None,
    audio: dict[str, Any] | None = None,
    tracks_ref: str | None = None,
    overrides: dict[str, Any] | None = None,
    render_settings: dict[str, Any] | None = None,
    out_path: Path | str | None = None,
) -> SceneRevision:
    """Compile a validated SceneRevision from explicit parameters and project snapshot defaults."""
    proj = Path(project_dir).resolve()
    snap = read_json_strict(proj / "project_snapshot.json") if (proj / "project_snapshot.json").is_file() else {}
    project_id = _safe_project_id(str(snap.get("project_id") or proj.name))
    shot_key = _safe_project_id(shot_id) if not shot_id or not shot_id[0].islower() else shot_id
    ident(shot_key, label="shot_id")

    fps_raw = fps if fps is not None else snap.get("active_fps") or "24/1"
    fps_str = parse_fps(fps_raw).as_str()

    fmt_input = format_spec if format_spec is not None else snap.get("format_profile")
    fmt = resolve_format_profile(fmt_input, quality=tier)

    shot_meta = (snap.get("shots") or {}).get(shot_id) or (snap.get("shots") or {}).get(shot_key) or {}
    if frame_range is None:
        if "frame_range" in shot_meta:
            frame_range = shot_meta["frame_range"]
        else:
            frame_range = [0, 24]
    fr = _validate_frame_range(frame_range)

    if masters is None:
        masters = shot_meta.get("masters") or []
    if world is None:
        world = shot_meta.get("world")
    cams = (
        list(cameras)
        if cameras is not None
        else list(shot_meta.get("cameras") or [{"id": f"CAM_PROD_{shot_key}", "kind": "production", "track_ref": None, "active": True}])
    )
    rs = {
        "engine": "BLENDER_EEVEE_NEXT",
        "samples": 8 if tier == "proxy" else 32,
        "denoiser": "NONE",
        "chunk_frames": DEFAULT_CHUNK_FRAMES,
        "allow_cpu_fallback": False,
    }
    if render_settings:
        rs.update(render_settings)

    # The sealed breakdown, when the project has one, decides how this shot looks.
    style = project_style(proj, shot_key)
    styled: dict[str, Any] = {}
    if style is not None:
        styled = {"style": style, "color": color_for(style["profile"], {
            "view_transform": "AgX", "look": "None", "exposure": 0.0, "ocio_config": None})}

    rev = SceneRevision(
        **styled,
        project_id=project_id,
        shot_id=shot_key,
        tier=tier,
        fps=fps_str,
        frame_range=fr,
        format=fmt,
        masters=list(masters or []),
        world=world,
        cameras=cams,
        audio=audio,
        tracks_ref=tracks_ref,
        overrides=dict(overrides or {"actions": [], "state_deltas": []}),
        render_settings=rs,
    )
    if out_path is not None:
        rev.write_atomic(out_path)
    return rev


def build_scene_job(
    revision: SceneRevision,
    *,
    revision_path: Path | str,
    out_blend_path: Path | str,
    rel_base_dir: Path | str,
    mode: str = "build",
    target_tier: str | None = None,
) -> dict[str, Any]:
    """Emit canonical scene-build-job/v1 IPC payload for blender/studio_scene_worker.py."""
    need(mode in ("build", "swap_tier"), f"Invalid scene build job mode: {mode!r}")
    tier = target_tier or revision.tier
    need(tier in VALID_TIERS, f"Invalid target_tier: {tier!r}")
    out_blend = Path(out_blend_path)
    need(not str(out_blend).startswith("\x00"), "Invalid out_blend_path")
    return {
        "schema": SCENE_BUILD_JOB_SCHEMA,
        "scene_revision_id": f"rev_{revision.revision_sha256[:12]}",
        "scene_revision_path": str(Path(revision_path).resolve()),
        "shot_id": revision.shot_id,
        "tier": revision.tier,
        "target_tier": tier,
        "mode": mode,
        "fps_rational": revision.fps,
        "frame_range": list(revision.frame_range),
        "out_blend_path": str(out_blend.resolve()),
        "out_blend": str(out_blend),
        "rel_base_dir": str(Path(rel_base_dir).resolve()),
        "masters": [
            {
                "subject_id": m["subject_id"],
                "blend": m["blend_path"],
                "blend_path": m["blend_path"],
                "collection": m["collection"],
                "sha256": m.get("sha256"),
            }
            for m in revision.masters
        ],
        "world": dict(revision.world) if revision.world is not None else None,
        "overrides": dict(revision.overrides),
        "cameras": [dict(c) for c in revision.cameras],
        "relative_paths": True,
    }


def build_render_job(
    revision: SceneRevision,
    *,
    blend_path: Path | str,
    blend_sha256: str,
    out_dir: Path | str,
    frame_range: Sequence[int] | None = None,
    camera_id: str | None = None,
    file_pattern: str = "frame_%06d.png",
    device_preference: Sequence[str] | None = None,
    allow_cpu_fallback: bool | None = None,
) -> dict[str, Any]:
    """Emit canonical scene-render-job/v1 IPC payload for blender/studio_scene_render_worker.py."""
    fr = _validate_frame_range(frame_range if frame_range is not None else revision.frame_range, label="frames")
    need(fr[0] >= revision.frame_range[0] and fr[1] <= revision.frame_range[1], "Render frame range outside SceneRevision")
    cam = camera_id or next((c["id"] for c in revision.cameras if c.get("active")), None) or (
        revision.cameras[0]["id"] if revision.cameras else f"CAM_PROD_{revision.shot_id}"
    )
    _validate_sha256_or_none(blend_sha256, "blend_sha256")
    need(blend_sha256 is not None, "blend_sha256 is required")
    return {
        "schema": SCENE_RENDER_JOB_SCHEMA,
        "blend_path": str(Path(blend_path).resolve()),
        "blend_sha256": blend_sha256,
        "frames": fr,
        "fps_rational": revision.fps,
        "format": dict(revision.format),
        "camera_id": cam,
        "out_dir": str(Path(out_dir).resolve()),
        "file_pattern": file_pattern,
        "engine": revision.render_settings["engine"],
        "device_preference": list(device_preference) if device_preference else ["OPTIX", "CUDA", "HIP", "METAL", "ONEAPI", "CPU"],
        "allow_cpu_fallback": revision.render_settings["allow_cpu_fallback"] if allow_cpu_fallback is None else bool(allow_cpu_fallback),
        "samples": revision.render_settings["samples"],
        "denoiser": revision.render_settings["denoiser"],
        "color": dict(revision.color),
        **({} if revision.style is None else {"style": {**revision.style, "hold_anchor": revision.frame_range[0]}}),
    }


def published_world_receipt(world: dict[str, Any] | None) -> list[dict[str, str]]:
    """What a build or swap receipt must report under ``worlds_loaded`` for this world block."""
    if not world or "selections" not in world:
        return []
    return [{"asset_id": world["asset_id"], "revision": world["revision"], "blend_sha256": world["sha256"]}]


def validate_build_receipt(
    receipt: dict[str, Any],
    *,
    expected_masters: Sequence[str] = (),
    world: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Validate scene-build-receipt/v1 ensuring zero unresolved datapaths and relative // links."""
    need(isinstance(receipt, dict) and receipt.get("schema") == SCENE_BUILD_RECEIPT_SCHEMA, "Invalid scene-build-receipt schema")
    _validate_sha256_or_none(receipt.get("out_blend_sha256"), "out_blend_sha256")
    need(bool(receipt.get("out_blend_sha256")), "Missing out_blend_sha256")
    unresolved = list(receipt.get("unresolved_datapaths") or [])
    rebind_errors = list(receipt.get("override_rebind_errors") or [])
    need(not unresolved, f"Unresolved datapaths after scene build/swap: {unresolved}")
    need(not rebind_errors, f"Override rebind errors after scene build/swap: {rebind_errors}")
    linked = list(receipt.get("linked_masters") or [])
    for path_str in linked:
        need(
            isinstance(path_str, str) and path_str.startswith("//"),
            f"Linked master must use Blender relative // path, got {path_str!r}",
            exc=PathSafetyError,
        )
    expected_worlds = published_world_receipt(world)
    if expected_worlds:
        need(
            receipt.get("worlds_loaded") == expected_worlds,
            f"Receipt does not show the pinned published world: expected {expected_worlds}, "
            f"got {receipt.get('worlds_loaded')!r}",
        )
    if expected_masters:
        need(
            len(linked) >= len(expected_masters),
            f"Expected at least {len(expected_masters)} linked masters, receipt reported {len(linked)}",
        )
    return receipt


def validate_render_receipt(receipt: dict[str, Any], *, expected_frames: tuple[int, int]) -> dict[str, Any]:
    """Validate scene-render-receipt/v1 verifying exact half-open frame coverage and manifest."""
    need(isinstance(receipt, dict) and receipt.get("schema") == SCENE_RENDER_RECEIPT_SCHEMA, "Invalid scene-render-receipt schema")
    start, end = expected_frames
    expected_count = end - start
    written = list(receipt.get("frames_written") or [])
    manifest = receipt.get("sha256_manifest") or {}
    need(len(written) == expected_count, f"Expected {expected_count} rendered frames, got {len(written)}")
    need(isinstance(manifest, dict) and len(manifest) == expected_count, "Incomplete sha256_manifest in render receipt")
    need(bool(receipt.get("actual_engine")), "Missing actual_engine in render receipt")
    need(bool(receipt.get("actual_device")), "Missing actual_device in render receipt")
    return receipt


__all__ = [
    "DEFAULT_CHUNK_FRAMES",
    "SCENE_BUILD_JOB_SCHEMA",
    "SCENE_BUILD_RECEIPT_SCHEMA",
    "SCENE_RENDER_JOB_SCHEMA",
    "SCENE_RENDER_RECEIPT_SCHEMA",
    "SCENE_REVISION_SCHEMA",
    "SceneRevision",
    "VALID_DENOISERS",
    "VALID_ENGINES",
    "VALID_TIERS",
    "build_render_job",
    "build_scene_job",
    "compile_scene_revision",
    "read_revision",
    "validate_build_receipt",
    "validate_render_receipt",
]
