"""Living holds: ambient life and held poses that keep breathing across cuts.

Every ambient signal is a pure function of ``(actor_seed, episode_time_s)``, so
a reverse angle or a resumed render sees the same breath, blink and weight shift.
Nothing here is state to carry: it is left out of ``state-delta/v1`` and simply
recomputed from the episode clock.
"""
from __future__ import annotations

import hashlib
import math
from typing import Any

from studio_core.io import GateFailureError, SchemaError

BREATH_PERIOD_S = (3.6, 4.8)
CHEST_SCALE_MAX = 0.015
BLINK_GAP_S = (2.2, 5.5)
BLINK_CLOSE_S, BLINK_HOLD_S, BLINK_OPEN_S = 0.055, 0.025, 0.130
SHIFT_PERIOD_S = (4.0, 7.0)
SHIFT_MAX_M = 0.02
SHIFT_MOVE_S = 1.4
SWAY_M, BOB_M = 0.004, 0.002                  # continuous postural sway: a hold never goes dead between shifts
SWAY_PERIOD_S, BOB_PERIOD_S = (3.0, 4.2), (1.9, 2.6)
HERO_FRAME_HEIGHT = 0.25                      # the studio's Hero tier: below this a breath is sub-pixel
MIN_GATED_HOLD_S = 0.5
EYE_LEAD_S = (0.080, 0.160)
HOLD_MOTION_PX_AT_1080 = (0.05, 1.5)
MAX_EPISODE_S = 3600.0


def _unit(*key: Any) -> float:
    """A stable number in [0, 1) for ``key``; identical on every machine and Python."""
    raw = hashlib.sha256("|".join(str(k) for k in key).encode("utf-8")).digest()
    return int.from_bytes(raw[:7], "big") / float(1 << 56)


def _between(bounds: tuple[float, float], *key: Any) -> float:
    return bounds[0] + (bounds[1] - bounds[0]) * _unit(*key)


def _smooth(u: float) -> float:
    u = min(max(u, 0.0), 1.0)
    return u * u * u * (u * (u * 6 - 15) + 10)


def _clock(t: float) -> float:
    if not math.isfinite(t) or not 0.0 <= t <= MAX_EPISODE_S:
        raise SchemaError(f"episode time must be 0..{MAX_EPISODE_S} s, got {t!r}")
    return float(t)


def exposure_time(episode_time_s: float, fps: tuple[int, int], step: int = 1) -> float:
    """The episode time actually exposed by a character animated on ``step``s."""
    if step not in (1, 2, 3):
        raise SchemaError("exposure step is 1, 2 or 3")
    num, den = fps
    frame = math.floor(_clock(episode_time_s) * num / den + 1e-7)
    return (frame - frame % step) * den / num


def breath(seed: int, t: float) -> float:
    """Chest scale increase, ``0..CHEST_SCALE_MAX``."""
    period = _between(BREATH_PERIOD_S, seed, "breath-period")
    phase = 2 * math.pi * _unit(seed, "breath-phase")
    return CHEST_SCALE_MAX * 0.5 * (1 - math.cos(2 * math.pi * _clock(t) / period + phase))


def _timeline(seed: int, tag: str, gap: tuple[float, float], until: float):
    at, index = _between((0.3, gap[0]), seed, tag, "first"), 0
    while at <= until:
        yield index, at
        index += 1
        at += _between(gap, seed, tag, index)


def blink(seed: int, t: float) -> float:
    """Lid closure ``0..1``: 55 ms shut, 25 ms held, 130 ms open."""
    t = _clock(t)
    closure = 0.0
    for _, onset in _timeline(seed, "blink", BLINK_GAP_S, t):
        dt = t - onset
        if dt <= BLINK_CLOSE_S:
            closure = _smooth(dt / BLINK_CLOSE_S)
        elif dt <= BLINK_CLOSE_S + BLINK_HOLD_S:
            closure = 1.0
        else:
            closure = 1.0 - _smooth((dt - BLINK_CLOSE_S - BLINK_HOLD_S) / BLINK_OPEN_S)
    return closure


def weight_shift(seed: int, t: float) -> float:
    """Sideways hip offset in metres, alternating sides; leaves room for :func:`sway` under the cap."""
    t = _clock(t)
    previous = current = 0.0
    changed = 0.0
    for index, at in _timeline(seed, "shift", SHIFT_PERIOD_S, t):
        side = 1.0 if (index + int(_unit(seed, "side") * 2)) % 2 else -1.0
        previous, current, changed = current, side * _between((0.4, 1.0), seed, "amp", index) * (SHIFT_MAX_M - SWAY_M), at
    return previous + (current - previous) * _smooth((t - changed) / SHIFT_MOVE_S)


def sway(seed: int, t: float) -> tuple[float, float]:
    """``(lateral, vertical)`` hip metres. Two unrelated periods, so the pair rarely stops together."""
    t = _clock(t)
    side = math.sin(2 * math.pi * (t / _between(SWAY_PERIOD_S, seed, "sway-period") + _unit(seed, "sway-phase")))
    lift = math.sin(2 * math.pi * (t / _between(BOB_PERIOD_S, seed, "bob-period") + _unit(seed, "bob-phase")))
    return SWAY_M * side, -BOB_M * 0.5 * (1 + lift)


def ambient(seed: int, episode_time_s: float, *, fps: tuple[int, int], step: int = 1) -> dict[str, float]:
    t = exposure_time(episode_time_s, fps, step)
    lateral, lift = sway(seed, t)
    return {"chest_scale": breath(seed, t), "blink": blink(seed, t),
            "hip_shift_m": weight_shift(seed, t) + lateral, "hip_bob_m": lift}


def pose_time(t: float, hold_onset_s: float, *, true_freeze: bool) -> float:
    """``true_freeze`` locks poses, simulation and noise at the onset of the hold."""
    return min(t, hold_onset_s) if true_freeze else t


def render_plan(start_frame: int, end_frame: int, *, true_freeze: bool, static_camera: bool) -> dict[int, int]:
    """``{frame: frame to copy from}``. A fully static frozen hold renders once."""
    if end_frame <= start_frame:
        raise SchemaError("a hold needs at least one frame")
    once = true_freeze and static_camera
    return {f: start_frame if once else f for f in range(start_frame, end_frame)}


def eye_head_shift(t: float, start_s: float, yaw_deg: float, *, lead_s: float = 0.12,
                   head_share: float = 0.6, move_s: float = 0.35) -> tuple[float, float]:
    """``(eye_yaw, head_yaw)`` for a gaze change: the eyes arrive first, then recentre."""
    lead_s = min(max(lead_s, EYE_LEAD_S[0]), EYE_LEAD_S[1])
    gaze = yaw_deg * _smooth((t - start_s) / 0.05)
    head = head_share * yaw_deg * _smooth((t - start_s - lead_s) / move_s)
    return gaze - head, head


def apply_weight_shift(skeleton, pose: dict[str, Any], shift_m: float, bob_m: float = 0.0) -> dict[str, Any]:
    """Move the hips sideways and re-solve the legs so the feet stay where they were.

    Standing legs are nearly straight, where the IK eases off and a foot would
    creep. The hips therefore settle by one constant amount, sized for the
    largest shift, so the knees have slack and nothing pops as the weight moves.
    Pass ``shift_m=0.0`` rather than skipping the call while a hold is alive.
    """
    from rigging_engine import ik_contact as ik

    chains = ik.leg_chains(skeleton.profile)
    out = {"rotations": {k: list(v) for k, v in pose["rotations"].items()},
           "locations": {k: list(v) for k, v in pose["locations"].items()}}
    if not chains:
        return out
    if abs(shift_m) > SHIFT_MAX_M + 1e-9:
        raise SchemaError(f"weight shift is at most {SHIFT_MAX_M} m")
    if not -BOB_M - 1e-9 <= bob_m <= 0.0:       # only downwards: a standing leg has no length to give upwards
        raise SchemaError(f"hip bob is between -{BOB_M} and 0 m")
    legs = [ik.Leg(skeleton, c) for c in chains]
    before = skeleton.fk(out)
    planted = [(leg, skeleton.point(before, leg.foot, leg.where),
                before[leg.foot][:3, :3] @ skeleton.rest[leg.foot][:3, :3].T) for leg in legs]
    hips = ik.body_bone(skeleton, legs)
    drop = 0.0
    for leg, ankle, _ in planted:
        hip = skeleton.head(before, leg.pair[0])
        target = ankle - leg.hock_offset
        reach = leg.length * (ik.SOFT_REACH - 0.001)
        for side in (-SHIFT_MAX_M, SHIFT_MAX_M):
            flat = (hip[0] + side - target[0]) ** 2 + (hip[1] - target[1]) ** 2
            if flat < reach ** 2:
                drop = min(drop, float(target[2] + math.sqrt(reach ** 2 - flat) - hip[2]))
    frame = skeleton.frame(hips, before)[:3, :3]
    local = frame.T @ (shift_m, 0.0, drop + bob_m)
    out["locations"][hips] = [a + float(b) for a, b in zip(out["locations"].get(hips, (0.0, 0.0, 0.0)), local)]
    matrices = skeleton.fk(out)
    for leg, ankle, rotation in planted:
        ik.solve_leg(skeleton, out, matrices, leg, ankle, rotation if leg.rolls else None)
    return out


def check_hold_motion(projected: list[list[tuple[float, float]]], *, height_px: int,
                      true_freeze: bool = False, floor: bool = True) -> dict[str, Any]:
    """Measure hero vertex motion per frame (scaled to 1080p) and fail closed outside the band.

    A living hold must visibly move without drifting; a ``true_freeze`` must not move at all.
    ``floor=False`` drops the lower bound for subjects too small or holds too short to show motion.
    """
    if len(projected) < 2 or len({len(f) for f in projected}) != 1 or not projected[0]:
        raise SchemaError("hold motion needs two or more frames of the same hero vertices")
    scale = 1080.0 / height_px
    steps = [sum(math.dist(a, b) for a, b in zip(p, q)) / len(p) * scale for p, q in zip(projected, projected[1:])]
    mean = sum(steps) / len(steps)
    low, high = (0.0, 0.0) if true_freeze else HOLD_MOTION_PX_AT_1080
    low = low if floor else 0.0
    measured = {"mean_px_per_frame_1080": mean, "max_px_per_frame_1080": max(steps), "true_freeze": true_freeze,
                "floor_gated": bool(floor and not true_freeze)}
    if not low - 1e-9 <= mean <= high + 1e-9 or (true_freeze and max(steps) > 1e-9):
        raise GateFailureError(f"hold motion {mean:.3f} px/frame is outside [{low}, {high}]",
                               code="ERR_HOLD_MOTION", details=measured)
    return measured


def hold_region(shot: str, subject: str, projected: list[list[tuple[float, float]]], *,
                start_frame: int, size: tuple[int, int]) -> dict[str, Any]:
    """One ``hold_regions.json`` row: the hero's screen box over the hold, normalised."""
    xs = [x for frame in projected for x, _ in frame]
    ys = [y for frame in projected for _, y in frame]
    width, height = size
    clamp = lambda v: min(max(v, 0.0), 1.0)
    return {"shot": shot, "subject": subject, "start_frame": start_frame, "end_frame": start_frame + len(projected),
            "bbox": [clamp(min(xs) / width), clamp(min(ys) / height), clamp(max(xs) / width), clamp(max(ys) / height)]}
