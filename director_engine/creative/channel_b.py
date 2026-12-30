"""Channel B: owner-pinned direction operators, applied only where the bundle is silent.

An anchor pack contributes *timing and manner*, never content. It cannot add a
cut, a sound or a camera move, its preview video is never opened, and it cannot
move roots, planted feet or a hand that holds a prop: the only bones it can ever
drive are the eyes, head, neck and chest.
"""
from __future__ import annotations

import math
from typing import Any

from studio_core import wire
from studio_core.io import GateFailureError, SchemaError
from studio_core.types import quat_axis_angle, quat_mul

OPERATORS = ("moving_hold", "reaction_own_beat", "gaze_lead", "anticipate", "settle", "listener_micro")
MAX_SLOTS = 5
MAX_DEG = 8.0
BONES = ("head", "neck", "chest")
FORBIDDEN_EVENT_WORDS = ("cut", "shot", "transition", "camera", "sound", "sfx", "music", "audio", "voice")
DYNAMICS_LIMITS = {"gaze_lead_ms": (0, 400), "reaction_delay_ms": (0, 2000),
                   "settle_damping": (0.05, 2.0), "anticipation_frac": (0.0, 0.5)}


def _reject(message: str) -> None:
    raise GateFailureError(message, code="ERR_CHANNEL_B")


def load_pack(doc: Any) -> dict[str, Any]:
    """Validate a ``studio-anchor-pack/v2`` and return it, failing closed on anything unknown."""
    wire.validate(wire.ANCHOR_PACK_SCHEMA, doc)
    anchors = doc["anchors"]
    if len(anchors) > MAX_SLOTS:
        _reject(f"an anchor pack has at most {MAX_SLOTS} slots")
    if len({a["id"] for a in anchors}) != len(anchors):
        _reject("duplicate anchor id")
    for anchor in anchors:
        unknown = sorted(set(anchor["directives"]) - set(OPERATORS))
        if unknown:
            _reject(f"anchor {anchor['id']}: unknown directives {unknown}")
        for event in anchor["events"]:
            words = event["class"].lower().replace("-", "_").split("_")
            if any(w in FORBIDDEN_EVENT_WORDS for w in words):
                _reject(f"anchor {anchor['id']}: may not inject a {event['class']!r} event")
        for key, (low, high) in DYNAMICS_LIMITS.items():
            if not low <= anchor["dynamics"][key] <= high:
                _reject(f"anchor {anchor['id']}: dynamics.{key} is outside [{low}, {high}]")
    return doc


def plan(doc: Any, beats: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Match anchors to beats.

    A beat is ``{"id", "function", "actor", "start_s", "end_s", "authored"}``.
    ``authored`` lists what the bundle already directs for that actor there; a
    beat that authors an operator (or ``"*"``) keeps the bundle's direction.
    """
    pack = load_pack(doc)
    rows = []
    for beat in beats:
        if beat["end_s"] <= beat["start_s"]:
            raise SchemaError(f"beat {beat['id']} is empty")
        authored = set(beat.get("authored", ()))
        if "*" in authored:
            continue
        for anchor in pack["anchors"]:
            if anchor["origin"] == "absent" or anchor["function"] != beat["function"]:
                continue
            if anchor["applies_to"] and beat["actor"] not in anchor["applies_to"]:
                continue
            for operator in anchor["directives"]:
                if operator in anchor["never"] or operator in authored \
                        or any(r["beat"] == beat["id"] and r["operator"] == operator for r in rows):
                    continue
                rows.append({"beat": beat["id"], "actor": beat["actor"], "operator": operator,
                             "anchor": anchor["id"], "start_s": float(beat["start_s"]),
                             "end_s": float(beat["end_s"]), "dynamics": dict(anchor["dynamics"])})
    return rows


def _ease(u: float) -> float:
    u = min(max(u, 0.0), 1.0)
    return u * u * (3 - 2 * u)


def _operator(row: dict[str, Any], t: float) -> dict[str, tuple[float, float]]:
    """``{part: (pitch_deg, yaw_deg)}``; every operator starts and ends at rest."""
    d, span = row["dynamics"], row["end_s"] - row["start_s"]
    local = t - row["start_s"]
    window = _ease(local / 0.25) * _ease((span - local) / 0.25)
    name = row["operator"]
    if name == "moving_hold":
        return {"head": (0.8 * window * math.sin(2 * math.pi * local / 3.1),
                         1.2 * window * math.sin(2 * math.pi * local / 4.3))}
    if name == "reaction_own_beat":
        u = local - d["reaction_delay_ms"] / 1000.0
        return {"head": (-3.0 * window * _ease(u / 0.3), 0.0), "chest": (-1.2 * window * _ease((u - 0.08) / 0.4), 0.0)}
    if name == "gaze_lead":
        lead = d["gaze_lead_ms"] / 1000.0
        eyes = 6.0 * window * _ease(local / 0.06)
        head = 4.0 * window * _ease((local - lead) / 0.35)
        return {"eyes": (0.0, eyes - head), "head": (0.0, head)}
    if name == "anticipate":
        length = max(d["anticipation_frac"] * span, 1e-6)
        return {"chest": (-2.5 * math.sin(math.pi * local / length) if local < length else 0.0, 0.0)}
    if name == "settle":
        damping = d["settle_damping"]
        swing = math.exp(-damping * 6.0 * local) * math.sin(2 * math.pi * 1.6 * local)
        return {"head": (2.5 * window * swing, 0.0), "neck": (1.0 * window * swing, 0.0)}
    nod = max(0.0, math.sin(2 * math.pi * (local - d["reaction_delay_ms"] / 1000.0) / 2.4))
    return {"head": (5.0 * window * nod ** 3, 0.0)}


def evaluate(rows: list[dict[str, Any]], actor: str, t: float) -> dict[str, tuple[float, float]]:
    """Summed ``(pitch, yaw)`` degrees per part at ``t``, each clamped to ``±8``."""
    total: dict[str, list[float]] = {}
    for row in rows:
        if row["actor"] != actor or not row["start_s"] <= t <= row["end_s"]:
            continue
        for part, (pitch, yaw) in _operator(row, t).items():
            acc = total.setdefault(part, [0.0, 0.0])
            acc[0] += pitch
            acc[1] += yaw
    clamp = lambda v: min(max(v, -MAX_DEG), MAX_DEG)
    return {part: (clamp(v[0]), clamp(v[1])) for part, v in sorted(total.items())}


def pose_source(rows: list[dict[str, Any]], actor: str):
    """An additive ``L6_head_gaze_neck`` source for ``motion_engine.acting``.

    Offsets are about the bone's own axes (flexion X, turn Y), like every
    additive layer there. Eyes are reported separately for the face bake.
    """
    def sample(t: float) -> dict[str, Any]:
        angles = evaluate(rows, actor, t)
        rotations = {part: quat_mul(quat_axis_angle((0, 1, 0), math.radians(angles[part][1])),
                                    quat_axis_angle((1, 0, 0), math.radians(angles[part][0])))
                     for part in BONES if part in angles}
        return {"pose": {"rotations": rotations, "locations": {}}, "eyes_deg": angles.get("eyes", (0.0, 0.0))}

    return sample
