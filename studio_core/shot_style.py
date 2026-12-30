"""How a sealed breakdown's StyleProfile reaches a render. Stdlib only.

The profile travels verbatim inside the SceneRevision and the render job. Values
this module cannot honour are errors, never silently replaced.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from .io import read_json_strict
from .sealed import thaw, verify_seal
from .types import need, token

BREAKDOWN_NAME = "production_breakdown.json"
CADENCE_STEP = {"on-1s": 1, "on-2s": 2, "on-3s": 3}
# The profile fields that change what the render worker builds.
_RENDERED = ("render_family", "framerate_cadence", "shading_model", "linework", "camera_rules", "animation_rules")


def style_block(profile: dict[str, Any]) -> dict[str, Any]:
    need(isinstance(profile, dict) and bool(profile.get("profile_id")) and bool(profile.get("medium")),
         "A style block needs a resolved StyleProfile with profile_id and medium")
    exposure_step(profile)
    plain = thaw(profile)
    return {"profile": plain, "sha256": token(plain)}


def check_block(block: dict[str, Any]) -> dict[str, Any]:
    """The profile of a style block, after proving it was not edited in transit."""
    need(isinstance(block, dict) and isinstance(block.get("profile"), dict), "Invalid style block")
    need(block.get("sha256") == token(block["profile"]), "Style profile was changed after it was resolved")
    return block["profile"]


def project_style(project_dir: Path | str, shot_id: str) -> dict[str, Any] | None:
    """The style block for one shot of a project, or ``None`` when it has no styled breakdown."""
    path = Path(project_dir) / BREAKDOWN_NAME
    if not path.is_file():
        return None
    record = verify_seal(read_json_strict(path), "ProductionBreakdown")
    shot_styles = record.get("shot_styles") or {}
    known = {str(s.get("shot_id", s.get("id"))) for s in record.get("shots") or ()}
    need(not shot_styles or str(shot_id) in known,
         f"Shot {shot_id!r} is not in the breakdown, so its style cannot be chosen; use the breakdown's shot ids")
    profile = shot_styles.get(str(shot_id)) or record.get("style_profile")
    # One look is applied to the whole shot. An asset override that would render differently is not dropped quietly.
    unrendered = sorted(aid for aid, own in (record.get("asset_styles") or {}).items()
                        if any(own.get(k) != (record.get("style_profile") or {}).get(k) for k in _RENDERED))
    need(not unrendered, f"Per-asset render styles are not supported by the shot renderer yet: {unrendered}")
    return style_block(profile) if profile else None


def color_for(profile: dict[str, Any], color: dict[str, Any]) -> dict[str, Any]:
    """``color`` with the view transform the profile declares, if it declares one."""
    declared = {(profile.get(key) or {}).get("view_transform") for key in ("post_rules", "lighting_rules")} - {None}
    need(len(declared) <= 1, f"StyleProfile declares conflicting view transforms: {sorted(map(str, declared))}")
    return {**color, **({"view_transform": declared.pop()} if declared else {})}


def exposure_step(profile: dict[str, Any]) -> int:
    cadence = (profile.get("animation_rules") or {}).get("exposure_cadence") or profile.get("framerate_cadence")
    need(cadence in CADENCE_STEP or cadence is None, f"Unsupported exposure cadence: {cadence!r}")
    return CADENCE_STEP.get(cadence, 1)


def held_frame(frame: int, anchor: int, step: int) -> int:
    """The scene frame to show at ``frame`` when each drawing is held ``step`` frames from ``anchor``."""
    return anchor + ((frame - anchor) // step) * step


def held_frame_anchored(frame: int, anchors: "list[int] | tuple[int, ...]", step: int) -> int:
    """Contact-preserving stepped cadence: ``a + ((f - a) // step) * step`` with ``a`` the latest anchor ``<= f``.

    Anchors are shot starts, contact frames, and sound-cue frames; the hold grid resets at each so a hand
    contact lands on its exact foley frame even on ``on-2s`` / ``on-3s``. With no anchor ``<= frame`` the
    frame is shown as-is.
    """
    if step < 1:
        raise ValueError("step must be >= 1")
    prior = [a for a in anchors if a <= frame]
    if not prior:
        return frame
    a = max(prior)
    return a + ((frame - a) // step) * step
