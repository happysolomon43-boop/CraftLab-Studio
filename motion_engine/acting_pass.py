"""What the build keys onto a character: living holds plus Channel B direction, frame by frame.

Pure functions over sampled poses; ``blender/studio_acting_worker.py`` only reads and writes bones.
Everything is a function of ``(actor seed, episode time)``, so a reverse angle or a rebuild gets the
same breath. Offsets are *additive* on the authored pose and never touch roots, feet or hands.
"""
from __future__ import annotations

import hashlib
import math
from typing import Any, Mapping

from director_engine.creative import channel_b
from motion_engine import living_hold
from studio_core.types import quat_axis_angle, quat_mul

EDGE_S = 0.25                    # ambient life fades in and out of a hold that starts or ends mid-shot
DIRECTED = ("head", "neck", "chest")


def actor_seed(bundle_ref: str, subject: str) -> int:
    """Per episode and actor, not per shot: breathing carries across cuts."""
    digest = hashlib.sha256(f"{bundle_ref}|{subject}".encode("utf-8")).digest()
    return int.from_bytes(digest[:4], "big") & 0x7FFFFFFF


def subjects(spec: Mapping[str, Any]) -> list[str]:
    return sorted({h["subject_id"] for h in spec["holds"]} | {r["actor"] for r in spec["direction"]})


def _hold_at(spec: Mapping[str, Any], subject: str, frame: int) -> Mapping[str, Any] | None:
    return next((h for h in spec["holds"]
                 if h["subject_id"] == subject and h["start_frame"] <= frame < h["end_frame"]), None)


def _envelope(spec: Mapping[str, Any], hold: Mapping[str, Any], frame: int) -> float:
    """0..1. No ramp on a side that coincides with the shot boundary: a cut must not reset the breath."""
    num, den = spec["fps"]
    edges = []
    if hold["start_frame"] > spec["start_frame"]:
        edges.append((frame - hold["start_frame"]) * den / num / EDGE_S)
    if hold["end_frame"] < spec["end_frame"]:
        edges.append((hold["end_frame"] - 1 - frame) * den / num / EDGE_S)
    u = min([1.0, *edges])
    return u * u * (3 - 2 * u)


def offsets(spec: Mapping[str, Any], subject: str, frame: int) -> dict[str, Any]:
    """``{"rotations": {bone: quat}, "chest_scale", "blink", "hip_shift_m", "hip_bob_m"}`` for one frame."""
    num, den = spec["fps"]
    fps, step = (num, den), spec.get("step", 1)
    t = frame * den / num
    hold = _hold_at(spec, subject, frame)
    life = {"chest_scale": 0.0, "blink": 0.0, "hip_shift_m": 0.0, "hip_bob_m": 0.0}
    if hold is not None:
        t = living_hold.pose_time(t, hold["start_frame"] * den / num, true_freeze=hold["true_freeze"])
        weight = _envelope(spec, hold, frame)
        sample = living_hold.ambient(hold["seed"], t, fps=fps, step=step)
        life = {"chest_scale": sample["chest_scale"] * weight,
                "blink": sample["blink"] * (1.0 if hold["true_freeze"] else weight),
                "hip_shift_m": sample["hip_shift_m"] * weight, "hip_bob_m": sample["hip_bob_m"] * weight}
    exposed = living_hold.exposure_time(t, fps, step)
    angles = channel_b.evaluate(spec["direction"], subject, exposed)
    overshoot = float(spec.get("motion_overshoot", 1.0))
    damping = float(spec.get("settle_damping_mult", 1.0))
    # Higher damping tightens oscillation; higher overshoot amplifies directed follow-through.
    motion_gain = overshoot / max(damping, 0.25) if (overshoot != 1.0 or damping != 1.0) else 1.0
    rotations = {}
    for part in (*DIRECTED, "eyes"):
        if part in angles:
            pitch, yaw = angles[part]
            pitch, yaw = pitch * motion_gain, yaw * motion_gain
            rotations[part] = quat_mul(quat_axis_angle((0, 1, 0), math.radians(yaw)),
                                       quat_axis_angle((1, 0, 0), math.radians(pitch)))
    return {"rotations": rotations, **life}


def compose(spec: Mapping[str, Any], subject: str, base: Mapping[int, Mapping[str, Any]]) -> dict[str, Any]:
    """Keys for every sampled frame of each bone this actor's acting touches.

    ``base[frame]`` is ``{"rotations": {bone: quat}, "scales": {bone: [x,y,z]}}`` of the authored pose.
    A touched bone is keyed on *every* frame, so no interpolation can leak between keys. Parts the rig
    lacks are listed in ``missing`` instead of silently vanishing.
    """
    per_frame = {f: offsets(spec, subject, f) for f in sorted(base)}
    bones = set()
    for row in base.values():
        bones |= set(row["rotations"])
    eyes = sorted(b for b in bones if b.lower() in ("eye.l", "eye.r", "eye_l", "eye_r"))
    wanted = sorted({p for o in per_frame.values() for p in o["rotations"]})
    missing = [p for p in wanted if (p == "eyes" and not eyes) or (p != "eyes" and p not in bones)]
    rotations: dict[str, dict[int, list[float]]] = {}
    for part in wanted:
        if part in missing:
            continue
        for bone in (eyes if part == "eyes" else [part]):
            rotations[bone] = {f: quat_mul(base[f]["rotations"][bone],
                                           per_frame[f]["rotations"].get(part, (1.0, 0.0, 0.0, 0.0)))
                               for f in base}
    scales: dict[str, dict[int, list[float]]] = {}
    if any(o["chest_scale"] for o in per_frame.values()):
        if "chest" in bones:
            # Only the chest is keyed. The worker stops its children inheriting scale, so the ribcage
            # swells while the head stays put and a hand holding something does not drift with the breath.
            amp = float(spec.get("breath_amp", 1.0))             # a studio release scales the breath, not the pose
            grow = {f: 1.0 + amp * per_frame[f]["chest_scale"] for f in base}
            scales["chest"] = {f: [base[f]["scales"]["chest"][0] * grow[f], base[f]["scales"]["chest"][1],
                                   base[f]["scales"]["chest"][2] * grow[f]] for f in base}
        else:
            missing.append("chest")
    return {"rotations": rotations, "scales": scales,
            "blink": {f: o["blink"] for f, o in per_frame.items()},
            "hip_shift_m": {f: o["hip_shift_m"] for f, o in per_frame.items()},
            "hip_bob_m": {f: o["hip_bob_m"] for f, o in per_frame.items()},
            "missing": sorted(set(missing))}
