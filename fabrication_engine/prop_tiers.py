"""Canonical 3-tier prop budgeting and Screen Weight auto-promotion (P06.2 / §3.1).

Framing (vertical frame-height Screen Weight ``SW``) sets the default tier.
Story importance (``H2``/``H3``), actor grip/contact/articulation, and close-read
content carriers always override framing.
"""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Any

from studio_core.sealed import verify_seal

TIER_ORDER: tuple[str, ...] = ("BACKGROUND", "MIDGROUND", "HERO_INTERACTIVE")
_TIER_RANK = {name: idx for idx, name in enumerate(TIER_ORDER)}


@dataclass(frozen=True)
class TierBudget:
    """Budget and required verification checks for a prop tier."""

    name: str
    max_tris: int
    texture_min: int
    texture_max: int
    instancing: str
    required_checks: tuple[str, ...]
    min_wall_m: float = 0.0
    min_bevel_m: float = 0.0
    min_uv_fill: float = 0.0
    allow_udim: bool = False
    allow_booleans: bool = True


TIERS: dict[str, TierBudget] = {
    "HERO_INTERACTIVE": TierBudget(
        name="HERO_INTERACTIVE",
        max_tris=150_000,
        texture_min=2048,
        texture_max=4096,
        instancing="unique_or_variant",
        required_checks=(
            "verify_cuts",
            "check_channels",
            "linkages",
            "z0_rest",
            "grip_sockets",
            "state_variants",
        ),
        min_wall_m=0.002,
        min_bevel_m=0.001,
        min_uv_fill=0.65,
        allow_udim=True,
        allow_booleans=True,
    ),
    "MIDGROUND": TierBudget(
        name="MIDGROUND",
        max_tris=25_000,
        texture_min=1024,
        texture_max=2048,
        instancing="optional_shared",
        required_checks=("check_geometry", "z0_rest", "uv_fill"),
        min_uv_fill=0.65,
        allow_udim=False,
        allow_booleans=True,
    ),
    "BACKGROUND": TierBudget(
        name="BACKGROUND",
        max_tris=3_000,
        texture_min=512,
        texture_max=1024,
        instancing="mandatory_shared",
        required_checks=("bounds", "outward_normals"),
        allow_udim=False,
        allow_booleans=False,
    ),
}

# Framing defaults (§3.1 single canonical source)
SW_MIDGROUND_MIN = 0.08
SW_HERO_MIN = 0.25
DIST_MIDGROUND_MAX_M = 10.0
DIST_HERO_MAX_M = 2.5


@dataclass(frozen=True)
class TierDecision:
    """Auditable tier evaluation result for a single prop asset."""

    asset_id: str
    from_tier: str
    to_tier: str
    trigger_reason: str
    sw_value: float
    min_cam_dist_m: float | None
    override_reason: str | None
    budget: TierBudget

    def to_dict(self) -> dict[str, Any]:
        return {
            "asset_id": self.asset_id,
            "from_tier": self.from_tier,
            "to_tier": self.to_tier,
            "trigger_reason": self.trigger_reason,
            "sw_value": round(float(self.sw_value), 6),
            "min_cam_dist_m": None if self.min_cam_dist_m is None else round(float(self.min_cam_dist_m), 4),
            "override_reason": self.override_reason,
            "max_tris": self.budget.max_tris,
            "instancing": self.budget.instancing,
            "required_checks": list(self.budget.required_checks),
        }


def _extract_mapping(obj: Any, attr: str) -> dict[str, Any]:
    if obj is None:
        return {}
    if isinstance(obj, dict):
        val = obj.get(attr, {})
    else:
        val = getattr(obj, attr, {})
    return val if isinstance(val, dict) else {}


def _asset_id(asset: dict[str, Any] | str) -> str:
    if isinstance(asset, str):
        return asset
    for key in ("asset_id", "id", "name"):
        val = asset.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    raise ValueError("asset must supply 'asset_id', 'id', or 'name'")


def _normalize_tier(name: str | None) -> str:
    if not name:
        return "BACKGROUND"
    upper = str(name).strip().upper()
    aliases = {
        "AMBIENT": "BACKGROUND",
        "SUPPORTING": "MIDGROUND",
        "HERO": "HERO_INTERACTIVE",
    }
    upper = aliases.get(upper, upper)
    if upper not in TIERS:
        raise ValueError(f"Unknown prop tier: {name!r} (expected one of {TIER_ORDER})")
    return upper


def _max_tier(a: str, b: str) -> str:
    return a if _TIER_RANK[a] >= _TIER_RANK[b] else b


def evaluate_tier(
    asset: dict[str, Any] | str,
    breakdown: Any = None,
    animatic_stats: dict[str, Any] | None = None,
) -> TierDecision:
    """Evaluate final prop tier from framing SW, camera distance, story flags, and overrides.

    Parameters
    ----------
    asset:
        Asset identifier string or dict with optional keys: ``tier`` / ``base_tier``,
        ``read_required``, ``interactive``, ``has_grip``, ``has_contact``,
        ``articulated``, ``tier_override``, ``override_reason``, ``locked``.
    breakdown:
        ``ProductionBreakdown`` instance or dict carrying ``hero_tiers``,
        ``screen_weights``, and optional ``tier_overrides``.
    animatic_stats:
        Optional dict keyed by asset_id (or global dict with ``assets``/``stats``)
        containing ``sw`` / ``screen_weight`` and ``min_cam_dist_m``.
    """
    aid = _asset_id(asset)
    meta = asset if isinstance(asset, dict) else {}
    if isinstance(breakdown, dict) and breakdown.get("schema") == "studio-breakdown/v1":
        verify_seal(breakdown, "ProductionBreakdown")          # never tier from an edited breakdown
    from_tier = _normalize_tier(meta.get("tier") or meta.get("base_tier") or "BACKGROUND")

    # Gather animatic stats for this asset if supplied.
    stats_row: dict[str, Any] = {}
    if isinstance(animatic_stats, dict):
        if aid in animatic_stats and isinstance(animatic_stats[aid], dict):
            stats_row = animatic_stats[aid]
        elif isinstance(animatic_stats.get("assets"), dict) and isinstance(animatic_stats["assets"].get(aid), dict):
            stats_row = animatic_stats["assets"][aid]
        elif isinstance(animatic_stats.get("stats"), dict) and isinstance(animatic_stats["stats"].get(aid), dict):
            stats_row = animatic_stats["stats"][aid]

    sw_map = _extract_mapping(breakdown, "screen_weights")
    raw_sw = stats_row.get("sw", stats_row.get("screen_weight", sw_map.get(aid, meta.get("sw", 0.0))))
    sw_value = max(0.0, min(1.0, float(raw_sw)))

    raw_dist = stats_row.get("min_cam_dist_m", meta.get("min_cam_dist_m"))
    min_cam_dist_m = None if raw_dist is None else float(raw_dist)
    if min_cam_dist_m is not None and min_cam_dist_m < 0.0:
        raise ValueError("min_cam_dist_m must be non-negative")

    # Start with base tier and apply framing defaults.
    current = from_tier
    reasons: list[str] = []

    if sw_value >= SW_HERO_MIN:
        current = _max_tier(current, "HERO_INTERACTIVE")
        reasons.append(f"sw={sw_value:.3f}>={SW_HERO_MIN}")
    elif sw_value >= SW_MIDGROUND_MIN:
        current = _max_tier(current, "MIDGROUND")
        reasons.append(f"sw={sw_value:.3f}>={SW_MIDGROUND_MIN}")

    if min_cam_dist_m is not None:
        if min_cam_dist_m <= DIST_HERO_MAX_M:
            current = _max_tier(current, "HERO_INTERACTIVE")
            reasons.append(f"min_cam_dist_m={min_cam_dist_m:.2f}<={DIST_HERO_MAX_M}")
        elif min_cam_dist_m <= DIST_MIDGROUND_MAX_M:
            current = _max_tier(current, "MIDGROUND")
            reasons.append(f"min_cam_dist_m={min_cam_dist_m:.2f}<={DIST_MIDGROUND_MAX_M}")

    # Story / interaction / readability triggers (always override framing).
    hero_tiers = _extract_mapping(breakdown, "hero_tiers")
    story_hero = str(hero_tiers.get(aid, "")).upper()
    has_grip_or_contact = bool(
        meta.get("has_grip")
        or meta.get("has_contact")
        or meta.get("interactive")
        or meta.get("articulated")
        or meta.get("grip_event")
        or meta.get("contact_event")
        or stats_row.get("has_grip")
        or stats_row.get("has_contact")
    )
    read_required = bool(meta.get("read_required") or stats_row.get("read_required"))

    if story_hero in ("H2", "H3"):
        current = "HERO_INTERACTIVE"
        reasons.append(f"breakdown.hero_tiers[{aid}]={story_hero}")
    if read_required:
        current = "HERO_INTERACTIVE"
        reasons.append("read_required=true")
    if has_grip_or_contact:
        current = "HERO_INTERACTIVE"
        reasons.append("actor_grip_or_articulation")

    # Explicit tier_override from breakdown or asset metadata.
    overrides_map = _extract_mapping(breakdown, "tier_overrides")
    bd_override = overrides_map.get(aid)
    override_tier_raw = None
    override_reason = None
    if isinstance(bd_override, dict):
        override_tier_raw = bd_override.get("tier") or bd_override.get("tier_override")
        override_reason = bd_override.get("reason") or bd_override.get("override_reason")
    elif isinstance(bd_override, str):
        override_tier_raw = bd_override
        override_reason = meta.get("override_reason")
    elif meta.get("tier_override"):
        override_tier_raw = meta.get("tier_override")
        override_reason = meta.get("override_reason")

    if override_tier_raw is not None:
        target_override = _normalize_tier(override_tier_raw)
        if not (isinstance(override_reason, str) and override_reason.strip()):
            raise ValueError(f"tier_override for {aid!r} requires a non-empty override_reason")
        override_reason = override_reason.strip()
        if _TIER_RANK[target_override] < _TIER_RANK[current]:
            # Never override contact/grip/articulation or read_required hero rules.
            if has_grip_or_contact:
                reasons.append("override_blocked_by_contact_or_grip")
            elif read_required and target_override != "HERO_INTERACTIVE":
                reasons.append("override_blocked_by_read_required")
            else:
                current = target_override
                reasons.append(f"tier_override={target_override}")
        elif _TIER_RANK[target_override] > _TIER_RANK[current]:
            current = target_override
            reasons.append(f"tier_override={target_override}")

    trigger = "; ".join(reasons) if reasons else "base_tier_retained"
    return TierDecision(
        asset_id=aid,
        from_tier=from_tier,
        to_tier=current,
        trigger_reason=trigger,
        sw_value=sw_value,
        min_cam_dist_m=min_cam_dist_m,
        override_reason=override_reason,
        budget=TIERS[current],
    )


def enforce_tier_budget(
    tier: str,
    tri_count: int,
    *,
    texture_size: int | None = None,
    uv_fill: float | None = None,
    is_instanced: bool | None = None,
    has_booleans: bool = False,
) -> dict[str, Any]:
    """Validate geometry/texture/instancing metrics against the canonical tier budget."""
    norm = _normalize_tier(tier)
    budget = TIERS[norm]
    violations: list[str] = []

    if type(tri_count) is not int or tri_count < 0:
        raise ValueError("tri_count must be a non-negative integer")
    if texture_size is not None and (type(texture_size) is not int or texture_size <= 0):
        raise ValueError("texture_size must be a positive integer")
    if uv_fill is not None and (
        isinstance(uv_fill, bool) or not isinstance(uv_fill, (int, float))
        or not math.isfinite(uv_fill) or not 0 <= uv_fill <= 1
    ):
        raise ValueError("uv_fill must be a finite number from 0 to 1")
    if tri_count > budget.max_tris:
        violations.append(f"tri_count {tri_count} exceeds {norm} max {budget.max_tris}")
    if texture_size is not None and texture_size < budget.texture_min:
        violations.append(f"texture_size {texture_size} below {norm} min {budget.texture_min}")
    if texture_size is not None and texture_size > budget.texture_max:
        violations.append(f"texture_size {texture_size} exceeds {norm} max {budget.texture_max}")
    if uv_fill is not None and budget.min_uv_fill > 0 and uv_fill < budget.min_uv_fill:
        violations.append(f"uv_fill {uv_fill:.3f} below {norm} min {budget.min_uv_fill:.2f}")
    if budget.instancing == "mandatory_shared" and is_instanced is False:
        violations.append("BACKGROUND tier requires mandatory shared obj.data instancing")
    if has_booleans and not budget.allow_booleans:
        violations.append("BACKGROUND tier forbids internal booleans")

    return {
        "tier": norm,
        "max_tris": budget.max_tris,
        "tri_count": tri_count,
        "passed": not violations,
        "violations": violations,
    }


def promotion_audit_log(
    assets: list[dict[str, Any] | str],
    breakdown: Any = None,
    animatic_stats: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Evaluate a batch of assets and return an auditable promotion log."""
    return [evaluate_tier(a, breakdown, animatic_stats).to_dict() for a in assets]


TIER_FIELDS = ("tier", "screen_weight", "min_cam_dist_m", "read_required")
_CONTACT_KEYS = ("attachment", "interaction", "mechanisms", "mechanism_system")


def gate_recipe(recipe: dict[str, Any], tri_count: int, atlas_size: Any, tiles: dict[str, Any]) -> dict[str, Any]:
    """Promote a recipe's declared ``prop_tier`` from its content, then enforce that tier's budget.

    A prop that can be held, touched or operated is promoted to hero, as is one that
    must be read, so a low declared tier cannot dodge the hero budget. Raises
    ``ValueError`` listing every violation; returns the record to store as evidence.
    """
    declared = recipe.get("prop_tier")
    if not isinstance(declared, dict) or "tier" not in declared or set(declared) - set(TIER_FIELDS):
        raise ValueError(f"prop_tier needs 'tier' and allows only {', '.join(TIER_FIELDS)}")
    for key, low, high in (("screen_weight", 0.0, 1.0), ("min_cam_dist_m", 0.0, 1e6)):
        value = declared.get(key, low)
        if type(value) not in (int, float) or not low <= value <= high:
            raise ValueError(f"prop_tier.{key} must be a number from {low:g} to {high:g}")
    if type(declared.get("read_required", False)) is not bool:
        raise ValueError("prop_tier.read_required must be true or false")
    if not isinstance(declared["tier"], str) or not declared["tier"].strip():
        raise ValueError("prop_tier.tier must name a tier")

    asset = {
        "asset_id": recipe["asset"],
        "tier": declared["tier"],
        "sw": declared.get("screen_weight", 0.0),
        "read_required": declared.get("read_required", False),
        "interactive": any(recipe.get(key) for key in _CONTACT_KEYS),
    }
    if "min_cam_dist_m" in declared:
        asset["min_cam_dist_m"] = declared["min_cam_dist_m"]
    decision = evaluate_tier(asset)

    width, height = atlas_size
    # Share of the atlas that authored surfaces occupy; tiles never overlap.
    fill = min(1.0, sum(w * h for _, _, w, h in tiles.values()) / (width * height))
    budget = enforce_tier_budget(decision.to_tier, tri_count, texture_size=max(width, height), uv_fill=fill)
    if not budget["passed"]:
        raise ValueError(
            f"Prop tier budget failed ({decision.to_tier}, {decision.trigger_reason}): "
            + "; ".join(budget["violations"])
        )
    return {
        "declared": decision.from_tier,
        "tier": decision.to_tier,
        "reason": decision.trigger_reason,
        "tri_count": tri_count,
        "texture_size": max(width, height),
        "atlas_fill": round(fill, 6),
    }
