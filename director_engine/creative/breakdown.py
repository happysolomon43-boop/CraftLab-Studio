"""ProductionIntent, ProductionBreakdown, StyleProfile, and Screen Weight (SW) estimation.

Implements P04.2:
- 4-level StyleProfile deep-merge inheritance (project -> sequence -> shot -> asset)
  with explicit ``{"+append": [...]}`` and ``{"+remove": [...]}`` list operators.
- All 8 supported mediums with required rule defaults and ``exempt_checks`` / ``paper_cut``.
- Maximum visible vertical frame-height fraction Screen Weight (``SW``) estimator
  with separate ``screen_time_s`` and ``sharpness_peak`` tracking.
"""

from __future__ import annotations

import copy
import dataclasses
import math
from typing import Any, Sequence

from production_engine.time_contracts import clock_sha256
from studio_core.io import SchemaError
from studio_core.sealed import digest_of, freeze, is_sha256, thaw
from studio_core.types import finite, need, parse_fps, token

from .narrative import narrative_graph_sha256, validate_narrative_graph

INTENT_SCHEMA = "studio-intent/v1"
BREAKDOWN_SCHEMA = "studio-breakdown/v1"
STYLE_PROFILE_SCHEMA = "studio-style-profile/v1"

INTENT_MODES = frozenset({"script", "reference", "hybrid", "series"})
HERO_TIERS = ("H0", "H1", "H2", "H3")
SW_PRIORS: dict[str, float] = {"H0": 0.04, "H1": 0.12, "H2": 0.28, "H3": 0.50}
SW_SOURCES = frozenset({"prior", "animatic_proxy", "final_pre_render"})

SUPPORTED_MEDIUMS: dict[str, dict[str, Any]] = {
    "realistic_3d": {
        "render_family": "pbr",
        "framerate_cadence": "on-1s",
        "shading_model": "pbr_ggx",
        "linework": {"enabled": False},
        "texture_regime": "pbr_linear",
        "palette_rules": {"colorspace": "ACEScg"},
        "lighting_rules": {"view_transform": "AgX", "physical_falloff": True},
        "camera_rules": {"physical_dof": True},
        "animation_rules": {"exposure_cadence": "on-1s"},
        "post_rules": {"view_transform": "AgX"},
        "exempt_checks": [],
    },
    "stylized_3d": {
        "render_family": "stylized_pbr",
        "framerate_cadence": "on-1s",
        "shading_model": "controlled_roughness_bands",
        "linework": {"enabled": False},
        "texture_regime": "stylized_handpainted",
        "palette_rules": {"silhouette_ratio": "simplified"},
        "lighting_rules": {"pushed_rim_light": True},
        "camera_rules": {"physical_dof": True},
        "animation_rules": {"exposure_cadence": "on-1s"},
        "post_rules": {"view_transform": "AgX"},
        "exempt_checks": [],
    },
    "painterly_npr": {
        "render_family": "npr",
        "framerate_cadence": "on-2s",
        "shading_model": "painterly_brush",
        "linework": {"enabled": False, "edge_pigment_bleed": 0.35},
        "texture_regime": "canvas_grain",
        "palette_rules": {"brush_directionality": "form_following", "canvas_grain_scale": 1.0},
        "lighting_rules": {"soft_terminators": True},
        "camera_rules": {"physical_dof": False},
        "animation_rules": {"exposure_cadence": "on-2s"},
        "post_rules": {"edge_pigment_bleed": 0.35},
        "exempt_checks": ["pbr_roughness_realism"],
    },
    "cel": {
        "render_family": "npr_cel",
        "framerate_cadence": "on-2s",
        "shading_model": "SHADER_TO_RGB",
        "linework": {"enabled": True, "ink_thickness_px": 2.0},
        "texture_regime": "flat_bands",
        "palette_rules": {"terminator_bands": 3, "cycles_fallback": "luminance_ramp"},
        "lighting_rules": {"quantized_terminator": True},
        "camera_rules": {"physical_dof": False},
        "animation_rules": {"exposure_cadence": "on-2s"},
        "post_rules": {"ink_thickness_px": 2.0},
        "exempt_checks": ["pbr_roughness_realism"],
    },
    "voxel": {
        "render_family": "stylized_voxel",
        "framerate_cadence": "on-1s",
        "shading_model": "voxel_pbr",
        "linework": {"enabled": False},
        "texture_regime": "palette_uv_indexed",
        "palette_rules": {"chunk_grid_size": 16, "micro_bevel_width": 0.002},
        "lighting_rules": {"physical_falloff": True},
        "camera_rules": {"physical_dof": True},
        "animation_rules": {"exposure_cadence": "on-1s"},
        "post_rules": {"view_transform": "AgX"},
        "exempt_checks": ["smooth_organic_normals"],
    },
    "brick": {
        "render_family": "stylized_brick",
        "framerate_cadence": "on-2s",
        "shading_model": "abs_plastic_pbr",
        "linework": {"enabled": False},
        "texture_regime": "brick_micro",
        "palette_rules": {
            "pitch_mm": 8.0,
            "plate_h_mm": 3.2,
            "stud_d_mm": 4.8,
            "seam_gap_mm": 0.1,
            "tint_jitter": 0.03,
        },
        "lighting_rules": {"physical_falloff": True},
        "camera_rules": {"physical_dof": True},
        "animation_rules": {"exposure_cadence": "on-2s"},
        "post_rules": {"view_transform": "AgX"},
        "exempt_checks": ["smooth_organic_normals"],
    },
    "stop_motion": {
        "render_family": "tactile_stop_motion",
        "framerate_cadence": "on-2s",
        "shading_model": "clay_pbr",
        "linework": {"enabled": False},
        "texture_regime": "tactile_fingerprint",
        "palette_rules": {"displacement_jitter_m": 0.0005, "thumbprint_relief": 0.25},
        "lighting_rules": {"miniature_practical": True},
        "camera_rules": {"physical_dof": True},
        "animation_rules": {"exposure_cadence": "on-2s", "smear_frames": False},
        "post_rules": {"view_transform": "AgX"},
        "exempt_checks": ["smooth_temporal_interpolation"],
    },
    "hybrid_2d_25d": {
        "render_family": "gpv3_hybrid",
        "framerate_cadence": "on-2s",
        "shading_model": "card_composite",
        "linework": {"enabled": True, "paper_cut": False},
        "texture_regime": "illustrated_cards",
        "palette_rules": {"gpv3_parallax_order": True, "depth_sorted_occlusion": True, "card_aspect_lock": True},
        "lighting_rules": {"layer_tinted": True},
        "camera_rules": {"physical_dof": False},
        "animation_rules": {"exposure_cadence": "on-2s"},
        "post_rules": {"paper_cut": False},
        "exempt_checks": ["manifold_solid_volume"],
    },
}

_STYLE_FIELDS = (
    "profile_id",
    "medium",
    "render_family",
    "framerate_cadence",
    "shading_model",
    "linework",
    "texture_regime",
    "palette_rules",
    "lighting_rules",
    "camera_rules",
    "animation_rules",
    "post_rules",
    "exempt_checks",
    "overrides",
)


def _clamp(x: float, lo: float, hi: float) -> float:
    return lo if x < lo else (hi if x > hi else x)


def _apply_list_ops(parent: list[Any], child_op: dict[str, Any]) -> list[Any]:
    unknown = [k for k in child_op if k not in ("+append", "+remove")]
    if unknown:
        raise ValueError(f"Unknown StyleProfile list operator(s): {unknown}")
    out = copy.deepcopy(parent)
    if "+remove" in child_op:
        rm = child_op["+remove"]
        if not isinstance(rm, list):
            raise ValueError("+remove operand must be a list")
        out = [item for item in out if item not in rm]
    if "+append" in child_op:
        ap = child_op["+append"]
        if not isinstance(ap, list):
            raise ValueError("+append operand must be a list")
        for item in ap:
            if item not in out:
                out.append(copy.deepcopy(item))
    return out


def _deep_merge_style(parent: Any, child: Any) -> Any:
    if isinstance(child, dict):
        # Detect explicit list operators {"+append": [...]} / {"+remove": [...]}
        if any(isinstance(k, str) and k.startswith("+") for k in child):
            if not isinstance(parent, list):
                unknown = [k for k in child if k not in ("+append", "+remove")]
                if unknown:
                    raise ValueError(f"Unknown StyleProfile operator(s): {unknown}")
                return _apply_list_ops([], child)
            return _apply_list_ops(parent, child)
        if not isinstance(parent, dict):
            return copy.deepcopy(child)
        out = copy.deepcopy(parent)
        for key, val in child.items():
            if val is None and key in out and not isinstance(out[key], (dict, list)):
                # Explicit None unsets optional scalar key
                out[key] = None
            elif val is None:
                out[key] = None
            elif key in out:
                out[key] = _deep_merge_style(out[key], val)
            else:
                if isinstance(val, dict) and any(isinstance(k, str) and k.startswith("+") for k in val):
                    out[key] = _apply_list_ops([], val)
                else:
                    out[key] = copy.deepcopy(val)
        return out
    # Scalars and plain lists replace parent
    return copy.deepcopy(child)


@dataclasses.dataclass(frozen=True)
class StyleProfile:
    """Resolved style profile (`studio-style-profile/v1`)."""

    profile_id: str
    medium: str
    render_family: str
    framerate_cadence: str
    shading_model: str
    linework: dict[str, Any]
    texture_regime: str
    palette_rules: dict[str, Any]
    lighting_rules: dict[str, Any]
    camera_rules: dict[str, Any]
    animation_rules: dict[str, Any]
    post_rules: dict[str, Any]
    exempt_checks: tuple[str, ...] = ()
    overrides: dict[str, Any] = dataclasses.field(default_factory=dict)
    schema: str = STYLE_PROFILE_SCHEMA

    def __post_init__(self) -> None:
        need(self.medium in SUPPORTED_MEDIUMS, f"Unsupported StyleProfile medium: {self.medium!r}")
        need(isinstance(self.profile_id, str) and bool(self.profile_id.strip()), "StyleProfile profile_id required")
        cadence = self.animation_rules.get("exposure_cadence", self.framerate_cadence)
        if self.medium == "stop_motion":
            need(cadence in ("on-1s", "on-2s", "on-3s"), f"Invalid stop_motion exposure_cadence: {cadence!r}")

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "profile_id": self.profile_id,
            "medium": self.medium,
            "render_family": self.render_family,
            "framerate_cadence": self.framerate_cadence,
            "shading_model": self.shading_model,
            "linework": copy.deepcopy(self.linework),
            "texture_regime": self.texture_regime,
            "palette_rules": copy.deepcopy(self.palette_rules),
            "lighting_rules": copy.deepcopy(self.lighting_rules),
            "camera_rules": copy.deepcopy(self.camera_rules),
            "animation_rules": copy.deepcopy(self.animation_rules),
            "post_rules": copy.deepcopy(self.post_rules),
            "exempt_checks": list(self.exempt_checks),
            "overrides": copy.deepcopy(self.overrides),
        }

    @classmethod
    def from_dict(cls, doc: dict[str, Any]) -> "StyleProfile":
        if not isinstance(doc, dict):
            raise SchemaError("StyleProfile must be an object")
        medium = doc.get("medium", "realistic_3d")
        if medium not in SUPPORTED_MEDIUMS:
            raise SchemaError(f"Unsupported StyleProfile medium: {medium!r}")
        base = {
            "profile_id": doc.get("profile_id", f"style_{medium}"),
            "medium": medium,
            **copy.deepcopy(SUPPORTED_MEDIUMS[medium]),
            "overrides": {},
        }
        merged = _deep_merge_style(base, {k: v for k, v in doc.items() if k != "schema"})
        exempt = merged.get("exempt_checks", [])
        if not isinstance(exempt, (list, tuple)):
            raise SchemaError("StyleProfile exempt_checks must be a list")
        return cls(
            profile_id=str(merged["profile_id"]),
            medium=str(merged["medium"]),
            render_family=str(merged["render_family"]),
            framerate_cadence=str(merged["framerate_cadence"]),
            shading_model=str(merged["shading_model"]),
            linework=dict(merged.get("linework") or {}),
            texture_regime=str(merged["texture_regime"]),
            palette_rules=dict(merged.get("palette_rules") or {}),
            lighting_rules=dict(merged.get("lighting_rules") or {}),
            camera_rules=dict(merged.get("camera_rules") or {}),
            animation_rules=dict(merged.get("animation_rules") or {}),
            post_rules=dict(merged.get("post_rules") or {}),
            exempt_checks=tuple(str(x) for x in exempt),
            overrides=dict(merged.get("overrides") or {}),
        )


def resolve_style(
    project_style: StyleProfile | dict[str, Any] | str,
    sequence_style: dict[str, Any] | None = None,
    shot_style: dict[str, Any] | None = None,
    asset_style: dict[str, Any] | None = None,
) -> StyleProfile:
    """4-level StyleProfile deep-merge inheritance: project -> sequence -> shot -> asset."""
    if isinstance(project_style, StyleProfile):
        cur = project_style.to_dict()
        cur.pop("schema", None)
    elif isinstance(project_style, str):
        need(project_style in SUPPORTED_MEDIUMS, f"Unsupported StyleProfile medium: {project_style!r}")
        cur = {
            "profile_id": f"style_{project_style}",
            "medium": project_style,
            **copy.deepcopy(SUPPORTED_MEDIUMS[project_style]),
            "overrides": {},
        }
    elif isinstance(project_style, dict):
        medium = project_style.get("medium", "realistic_3d")
        need(medium in SUPPORTED_MEDIUMS, f"Unsupported StyleProfile medium: {medium!r}")
        base = {
            "profile_id": project_style.get("profile_id", f"style_{medium}"),
            "medium": medium,
            **copy.deepcopy(SUPPORTED_MEDIUMS[medium]),
            "overrides": {},
        }
        cur = _deep_merge_style(base, {k: v for k, v in project_style.items() if k != "schema"})
    else:
        raise SchemaError(f"Unsupported project_style type: {type(project_style).__name__}")

    for level in (sequence_style, shot_style, asset_style):
        if level is None:
            continue
        if not isinstance(level, dict):
            raise SchemaError("StyleProfile override level must be a dict")
        # Reject unknown top-level + ops explicitly
        for k in level:
            if isinstance(k, str) and k.startswith("+"):
                raise ValueError(f"Unknown StyleProfile operator: {k}")
        if "medium" in level and level["medium"] is not None:
            new_medium = level["medium"]
            need(new_medium in SUPPORTED_MEDIUMS, f"Unsupported StyleProfile medium: {new_medium!r}")
            if new_medium != cur["medium"]:
                old_medium = cur["medium"]
                old_pid = cur.get("profile_id")
                old_overrides = dict(cur.get("overrides") or {})
                cur = {
                    "profile_id": (
                        f"style_{new_medium}"
                        if not old_pid or old_pid == f"style_{old_medium}"
                        else old_pid
                    ),
                    "medium": new_medium,
                    **copy.deepcopy(SUPPORTED_MEDIUMS[new_medium]),
                    "overrides": old_overrides,
                }
        cur = _deep_merge_style(cur, {k: v for k, v in level.items() if k != "schema"})

    # Validate unknown keys inside overrides aren't hiding invalid ops
    exempt = cur.get("exempt_checks", [])
    if not isinstance(exempt, (list, tuple)):
        raise ValueError("StyleProfile exempt_checks must resolve to a list")
    return StyleProfile(
        profile_id=str(cur.get("profile_id") or f"style_{cur['medium']}"),
        medium=str(cur["medium"]),
        render_family=str(cur["render_family"]),
        framerate_cadence=str(cur["framerate_cadence"]),
        shading_model=str(cur["shading_model"]),
        linework=dict(cur.get("linework") or {}),
        texture_regime=str(cur["texture_regime"]),
        palette_rules=dict(cur.get("palette_rules") or {}),
        lighting_rules=dict(cur.get("lighting_rules") or {}),
        camera_rules=dict(cur.get("camera_rules") or {}),
        animation_rules=dict(cur.get("animation_rules") or {}),
        post_rules=dict(cur.get("post_rules") or {}),
        exempt_checks=tuple(str(x) for x in exempt),
        overrides=dict(cur.get("overrides") or {}),
    )


@dataclasses.dataclass(frozen=True)
class ProductionIntent:
    """Authoritative production commission intent."""

    intent_id: str
    mode: str
    premise: str
    target_runtime_s: float
    timebase: dict[str, Any]
    project_style: dict[str, Any]
    constraints: dict[str, Any] = dataclasses.field(default_factory=dict)
    protected_beats: tuple[str, ...] = ()
    optional_script_ref: str | None = None
    schema: str = INTENT_SCHEMA

    def __post_init__(self) -> None:
        need(isinstance(self.intent_id, str) and bool(self.intent_id.strip()), "intent_id required")
        need(self.mode in INTENT_MODES, f"Invalid ProductionIntent mode: {self.mode!r}")
        need(isinstance(self.premise, str) and bool(self.premise.strip()), "premise required")
        need(finite(self.target_runtime_s) and self.target_runtime_s > 0, "target_runtime_s must be > 0")
        need(isinstance(self.timebase, dict), "timebase must be a dict")
        fps_str = self.timebase.get("fps")
        if fps_str is not None:
            parse_fps(fps_str)
        elif "fps_num" in self.timebase and "fps_den" in self.timebase:
            parse_fps(f"{self.timebase['fps_num']}/{self.timebase['fps_den']}")

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "intent_id": self.intent_id,
            "mode": self.mode,
            "premise": self.premise,
            "target_runtime_s": float(self.target_runtime_s),
            "timebase": copy.deepcopy(self.timebase),
            "project_style": copy.deepcopy(self.project_style),
            "constraints": copy.deepcopy(self.constraints),
            "protected_beats": list(self.protected_beats),
            "optional_script_ref": self.optional_script_ref,
        }

    def sha256(self) -> str:
        return token(self.to_dict())

    @classmethod
    def from_dict(cls, doc: dict[str, Any]) -> "ProductionIntent":
        if not isinstance(doc, dict):
            raise SchemaError("ProductionIntent must be an object")
        return cls(
            intent_id=str(doc["intent_id"]),
            mode=str(doc["mode"]),
            premise=str(doc["premise"]),
            target_runtime_s=float(doc["target_runtime_s"]),
            timebase=dict(doc["timebase"]),
            project_style=dict(doc.get("project_style") or {"medium": "realistic_3d"}),
            constraints=dict(doc.get("constraints") or {}),
            protected_beats=tuple(str(b) for b in doc.get("protected_beats") or ()),
            optional_script_ref=doc.get("optional_script_ref"),
        )


def _overlap_frames(entry: dict[str, Any], shot: dict[str, Any]) -> int:
    s_lo = int(shot.get("start_frame", 0))
    s_hi = int(shot.get("end_frame", s_lo))
    if s_hi <= s_lo:
        return 0
    if "start_frame" in entry and "end_frame" in entry:
        lo = max(s_lo, int(entry["start_frame"]))
        hi = min(s_hi, int(entry["end_frame"]))
        return max(0, hi - lo)
    shot_ids = entry.get("shot_ids")
    if shot_ids is not None:
        sid = shot.get("shot_id", shot.get("id"))
        return (s_hi - s_lo) if sid in shot_ids else 0
    return s_hi - s_lo


def screen_weight_stats(
    entry: dict[str, Any],
    shots: Sequence[dict[str, Any]],
    proxy_bboxes: dict[str, dict[str, Any]] | None = None,
    *,
    fps_num: int = 24,
    fps_den: int = 1,
) -> dict[str, Any]:
    """Compute max vertical frame-height fraction ``SW``, ``screen_time_s``, and ``sharpness_peak``."""
    asset_id = str(entry.get("asset_id") or entry.get("id") or "")
    tier = str(entry.get("tier") or entry.get("hero_tier") or "H1")
    prior = SW_PRIORS.get(tier, SW_PRIORS["H1"])

    if not proxy_bboxes or asset_id not in proxy_bboxes:
        # Prior fallback with separate screen_time_s and sharpness_peak
        total_s = 0.0
        for sh in shots:
            ov = _overlap_frames(entry, sh)
            if ov > 0:
                total_s += (ov * fps_den) / fps_num
        return {
            "sw": round(prior, 6),
            "screen_time_s": round(total_s, 6),
            "sharpness_peak": 1.0,
            "sw_source": "prior",
        }

    per_shot = proxy_bboxes[asset_id]
    sw = 0.0
    screen_time_s = 0.0
    sharpness_peak = 0.0
    for sh in shots:
        sid = str(sh.get("shot_id", sh.get("id", "")))
        ov = _overlap_frames(entry, sh)
        if ov <= 0 or sid not in per_shot:
            continue
        info = per_shot[sid]
        frame_h = float(info.get("frame_h", 1.0))
        if frame_h <= 0:
            continue
        if "height_frac" in info:
            h_frac = _clamp(float(info["height_frac"]), 0.0, 1.0)
        elif "ndc_bbox" in info:
            # ndc_bbox = [x0, y0, x1, y1] clipped to NDC [-1, 1]^2
            _, y0, _, y1 = info["ndc_bbox"]
            cy0, cy1 = _clamp(float(y0), -1.0, 1.0), _clamp(float(y1), -1.0, 1.0)
            h_frac = _clamp((cy1 - cy0) * 0.5, 0.0, 1.0)
        else:
            bbox_h_px = float(info.get("projected_bbox_height_px", 0.0))
            h_frac = _clamp(bbox_h_px / frame_h, 0.0, 1.0)

        coc_norm = _clamp(float(info.get("coc_norm", 0.0)), 0.0, 1.0)
        blur_norm = _clamp(float(info.get("blur_norm", 0.0)), 0.0, 1.0)
        sharp_s = _clamp(1.0 - 0.75 * max(coc_norm, blur_norm), 0.25, 1.0)
        seconds_s = (ov * fps_den) / fps_num
        screen_time_s += seconds_s
        if h_frac > sw:
            sw = h_frac
        if sharp_s > sharpness_peak:
            sharpness_peak = sharp_s

    if sharpness_peak == 0.0:
        sharpness_peak = 1.0
    return {
        "sw": round(sw, 6),
        "screen_time_s": round(screen_time_s, 6),
        "sharpness_peak": round(sharpness_peak, 6),
        "sw_source": "animatic_proxy",
    }


def estimate_screen_weight(
    entry: dict[str, Any],
    shots: Sequence[dict[str, Any]],
    proxy_bboxes: dict[str, dict[str, Any]] | None = None,
) -> float:
    """Return max visible vertical frame-height fraction ``SW`` in ``[0.0, 1.0]``."""
    return float(screen_weight_stats(entry, shots, proxy_bboxes)["sw"])


def default_tier_for_sw(
    sw: float,
    *,
    min_cam_dist_m: float | None = None,
    story_override: str | None = None,
    heat: str | None = None,
) -> str:
    """Canonical §3.1 prop-tier rule driven by vertical frame-height SW with story overrides."""
    if story_override in ("HERO_INTERACTIVE", "SUPPORTING", "AMBIENT"):
        return story_override
    if heat in ("H2", "H3") or (min_cam_dist_m is not None and min_cam_dist_m <= 2.5) or sw >= 0.25:
        return "HERO_INTERACTIVE"
    if (min_cam_dist_m is not None and min_cam_dist_m <= 10.0) or sw >= 0.08:
        return "SUPPORTING"
    return "AMBIENT"


def _hero_tier_from_sw(sw: float, explicit: str | None = None) -> str:
    if explicit in HERO_TIERS:
        return explicit
    if sw >= 0.40:
        return "H3"
    if sw >= 0.25:
        return "H2"
    if sw >= 0.08:
        return "H1"
    return "H0"


@dataclasses.dataclass(frozen=True)
class ProductionBreakdown:
    """Canonical style- and rig-agnostic ``studio-breakdown/v1`` artifact."""

    intent_sha256: str
    style_profile_id: str
    timebase_ref: dict[str, Any]
    sequences: tuple[dict[str, Any], ...]
    shots: tuple[dict[str, Any], ...]
    assets: tuple[dict[str, Any], ...]
    environments: tuple[dict[str, Any], ...]
    vfx_briefs: tuple[dict[str, Any], ...]
    hero_tiers: dict[str, str]
    screen_weights: dict[str, float]
    sw_source: str = "prior"
    screen_time_s: dict[str, float] = dataclasses.field(default_factory=dict)
    sharpness_peaks: dict[str, float] = dataclasses.field(default_factory=dict)
    style_profile: dict[str, Any] = dataclasses.field(default_factory=dict)
    shot_styles: dict[str, Any] = dataclasses.field(default_factory=dict)
    asset_styles: dict[str, Any] = dataclasses.field(default_factory=dict)
    sw_sources: dict[str, str] = dataclasses.field(default_factory=dict)
    narrative_graph_sha256: str | None = None
    schema: str = BREAKDOWN_SCHEMA
    sha256: str = ""

    _NESTED = ("timebase_ref", "sequences", "shots", "assets", "environments", "vfx_briefs", "hero_tiers",
               "screen_weights", "screen_time_s", "sharpness_peaks", "style_profile", "shot_styles",
               "asset_styles", "sw_sources")

    def __post_init__(self) -> None:
        need(self.sw_source in SW_SOURCES, f"Invalid sw_source: {self.sw_source!r}")
        need(set(self.sw_sources.values()) <= SW_SOURCES, "Invalid per-asset sw_source")
        for name in self._NESTED:                    # sealed: nothing may drift after the digest is taken
            object.__setattr__(self, name, freeze(getattr(self, name)))
        actual = digest_of(self._body_dict())
        need(not self.sha256 or self.sha256 == actual,
             "ProductionBreakdown digest does not match its content; it was edited or forged")
        object.__setattr__(self, "sha256", actual)

    def _body_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "intent_sha256": self.intent_sha256,
            "style_profile_id": self.style_profile_id,
            "sw_source": self.sw_source,
            "narrative_graph_sha256": self.narrative_graph_sha256,
            **{name: thaw(getattr(self, name)) for name in self._NESTED},
        }

    def to_dict(self) -> dict[str, Any]:
        doc = self._body_dict()
        doc["sha256"] = self.sha256
        return doc

    @classmethod
    def from_dict(cls, doc: dict[str, Any]) -> "ProductionBreakdown":
        if not isinstance(doc, dict):
            raise SchemaError("ProductionBreakdown must be an object")
        return cls(
            intent_sha256=str(doc["intent_sha256"]),
            style_profile_id=str(doc["style_profile_id"]),
            timebase_ref=dict(doc["timebase_ref"]),
            sequences=tuple(doc.get("sequences") or ()),
            shots=tuple(doc.get("shots") or ()),
            assets=tuple(doc.get("assets") or ()),
            environments=tuple(doc.get("environments") or ()),
            vfx_briefs=tuple(doc.get("vfx_briefs") or ()),
            hero_tiers=dict(doc.get("hero_tiers") or {}),
            screen_weights={k: float(v) for k, v in (doc.get("screen_weights") or {}).items()},
            sw_source=str(doc.get("sw_source", "prior")),
            screen_time_s={k: float(v) for k, v in (doc.get("screen_time_s") or {}).items()},
            sharpness_peaks={k: float(v) for k, v in (doc.get("sharpness_peaks") or {}).items()},
            style_profile=dict(doc.get("style_profile") or {}),
            shot_styles=dict(doc.get("shot_styles") or {}),
            asset_styles=dict(doc.get("asset_styles") or {}),
            sw_sources=dict(doc.get("sw_sources") or {}),
            narrative_graph_sha256=doc.get("narrative_graph_sha256"),
            schema=str(doc.get("schema", BREAKDOWN_SCHEMA)),
            sha256=str(doc.get("sha256", "")),
        )


def _timebase_ref(intent: "ProductionIntent", shots: list, clock: dict[str, Any] | None) -> dict[str, Any]:
    """The clock a breakdown is bound to. With an authoritative ``clock``, the intent may only agree with it."""
    tb = intent.timebase
    declared = None
    if "fps_num" in tb and "fps_den" in tb:
        declared = parse_fps(f"{tb['fps_num']}/{tb['fps_den']}")
    elif tb.get("fps") is not None:
        declared = parse_fps(tb["fps"])
    supplied = tb.get("time_contract_sha256")
    need(supplied is None or is_sha256(supplied), "timebase.time_contract_sha256 must be a SHA-256")
    if clock is not None:
        rate = parse_fps(clock["fps"])
        need(declared is None or declared == rate, "Intent frame rate disagrees with the production clock")
        need(not tb.get("total_frames") or int(tb["total_frames"]) == clock["total_frames"],
             "Intent length disagrees with the production clock")
        digest = clock_sha256(clock)
        need(supplied is None or supplied == digest, "Intent time contract is not the production clock")
        total = clock["total_frames"]
    else:
        rate = declared or parse_fps("24/1")
        total = int(tb.get("total_frames") or max((int(s.get("end_frame", 0)) for s in shots), default=0)
                    or max(1, round(intent.target_runtime_s * rate.to_float())))
        digest = supplied or token({"fps_num": rate.num, "fps_den": rate.den, "total_frames": total})
    return {"fps_num": rate.num, "fps_den": rate.den, "total_frames": total, "time_contract_sha256": digest}


def compile_breakdown(
    intent: ProductionIntent | dict[str, Any],
    narrative_graph: dict[str, Any] | None = None,
    observations: dict[str, Any] | None = None,
    animatic_stats: dict[str, Any] | None = None,
    *,
    clock: dict[str, Any] | None = None,
    outline: dict[str, Any] | None = None,
) -> ProductionBreakdown:
    """Compile a sealed, deterministic ``ProductionBreakdown``.

    ``narrative_graph`` is a ``studio-narrative-graph/v1`` causal graph and is
    validated before anything is read from it. Productions without one pass the
    plain ``outline`` (``shots``, ``assets``, ``environments``, ``sequences``,
    ``vfx_briefs``). ``clock`` is the authoritative production clock.
    """
    if isinstance(intent, dict):
        intent = ProductionIntent.from_dict(intent)
    graph = None if narrative_graph is None else validate_narrative_graph(narrative_graph)
    source = {**(outline or {}), **(graph or {})}

    beats = list(source.get("beats") or [])
    shots = list(source.get("shots") or [])
    if not shots:
        shots = [{"shot_id": b.get("beat_id", f"sh{i:03d}"), "start_frame": int(b.get("start_frame", 0)),
                  "end_frame": int(b.get("end_frame", 1))} for i, b in enumerate(beats)]
    timebase_ref = _timebase_ref(intent, shots, clock)
    if clock is not None and graph is not None and graph.get("shots"):
        clock_segs = [
            (str(s["shot_id"]), int(s["start_frame"]), int(s["end_frame"]))
            for s in clock["segments"]
        ]
        graph_shots = [
            (str(s.get("shot_id", s.get("id"))), int(s.get("start_frame", -1)), int(s.get("end_frame", -1)))
            for s in graph["shots"]
        ]
        need(
            len(graph_shots) == len(clock_segs) and set(graph_shots) == set(clock_segs),
            "Narrative graph shots do not match production clock segments (shot_id, start_frame, end_frame)",
        )
    need(all(int(x.get("end_frame", 0)) <= timebase_ref["total_frames"] for x in [*beats, *shots]),
         "A beat or shot runs past the end of the production clock")

    assets = list(source.get("assets") or [])
    if not assets and isinstance(observations, dict):
        assets = list(observations.get("assets") or [])
    environments = list(source.get("environments") or [])
    sequences = list(source.get("sequences")
                     or [{"sequence_id": "seq_001", "shots": [s.get("shot_id", s.get("id")) for s in shots]}])
    vfx_briefs = list(source.get("vfx_briefs") or [])

    # Style inherits project -> sequence -> shot, and project -> asset.
    style = resolve_style(intent.project_style)
    sequence_style = {shot_id: row.get("style") for row in sequences if row.get("style")
                      for shot_id in row.get("shots", [])}
    shot_styles = {}
    for shot in shots:
        shot_id = shot.get("shot_id", shot.get("id"))
        above, own = sequence_style.get(shot_id), shot.get("style")
        if above or own:
            shot_styles[str(shot_id)] = resolve_style(intent.project_style, above, own).to_dict()

    measured_ids = set((animatic_stats or {}).get("shot_ids") or ())
    need(not shots or measured_ids <= {str(s.get("shot_id", s.get("id"))) for s in shots},
         "Screen views name shots the production does not have")
    proxy_bboxes = (animatic_stats or {}).get("proxy_bboxes") if isinstance(animatic_stats, dict) else None
    measured_source = "animatic_proxy"
    if proxy_bboxes and (animatic_stats or {}).get("sw_source") in SW_SOURCES - {"prior"}:
        measured_source = str(animatic_stats["sw_source"])

    fps = parse_fps(f"{timebase_ref['fps_num']}/{timebase_ref['fps_den']}")
    hero_tiers, screen_weights, screen_time_s, sharpness_peaks, sw_sources, asset_styles = {}, {}, {}, {}, {}, {}
    for entry in assets:
        aid = str(entry.get("asset_id") or entry.get("id") or "")
        if not aid:
            continue
        stats = screen_weight_stats(entry, shots, proxy_bboxes, fps_num=fps.num, fps_den=fps.den)
        screen_weights[aid] = stats["sw"]
        screen_time_s[aid] = stats["screen_time_s"]
        sharpness_peaks[aid] = stats["sharpness_peak"]
        sw_sources[aid] = measured_source if stats["sw_source"] != "prior" else "prior"
        hero_tiers[aid] = _hero_tier_from_sw(stats["sw"], entry.get("hero_tier"))
        if entry.get("style"):
            asset_styles[aid] = resolve_style(intent.project_style, asset_style=entry["style"]).to_dict()

    return ProductionBreakdown(
        intent_sha256=intent.sha256(),
        style_profile_id=style.profile_id,
        style_profile=style.to_dict(),
        shot_styles=shot_styles,
        asset_styles=asset_styles,
        timebase_ref=timebase_ref,
        sequences=tuple(sequences),
        shots=tuple(shots),
        assets=tuple(assets),
        environments=tuple(environments),
        vfx_briefs=tuple(vfx_briefs),
        hero_tiers=hero_tiers,
        screen_weights=screen_weights,
        sw_source=measured_source if any(v != "prior" for v in sw_sources.values()) else "prior",
        screen_time_s=screen_time_s,
        sharpness_peaks=sharpness_peaks,
        sw_sources=sw_sources,
        narrative_graph_sha256=None if graph is None else narrative_graph_sha256(graph),
    )
