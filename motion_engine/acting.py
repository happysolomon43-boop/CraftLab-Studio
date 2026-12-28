"""``acting-stack/v1``: eight quaternion layers over one rational shot clock.

Poses are ``{"rotations": {bone: [w,x,y,z]}, "locations": {bone: [x,y,z]}}`` in
Blender pose-basis space (the ``ik_contact`` convention). Layers apply in the
fixed order of :data:`LAYERS`; there is no Euler addition anywhere:

    override   q = slerp(q_below, q_layer, w)
    additive   q = q_below * slerp(identity, q_layer, w)

Every frame time is the exact ``Fraction(frame) / fps``. An actor on twos or
threes holds its pose (and everything it carries) on that same clock, so mixed
cadences never drift against dialogue audio.
"""
from __future__ import annotations

import copy
import math
from fractions import Fraction
from typing import Any, Callable

import numpy as np

from motion_engine.dialogue import schedule
from rigging_engine import anchors, facial, ik_contact as ik, profiles
from studio_core.types import (need, parse_fps, quat_axis_angle, quat_conj, quat_mul, quat_slerp,
                               quaternion, rotation_between)

SCHEMA = "acting-stack/v1"
LAYERS = ("L1_root", "L2_locomotion", "L3_pelvis_spine_balance", "L4_limb_ik_contact",
          "L5_gesture_body_acting", "L6_head_gaze_neck", "L7_face_viseme_blink", "L8_sim_secondary_overlap")
IDENTITY = (1.0, 0.0, 0.0, 0.0)
SUBSTEP = Fraction(1, 240)
MOUTH = frozenset(("AU10", "AU12", "AU14", "AU15", "AU16", "AU17", "AU18", "AU20", "AU22", "AU23",
                   "AU24", "AU25", "AU26", "AU27", "AU28", "tongue_out", "tongue_tip", "lip_bite"))
JAW_DEG = {"AU26": 14.0, "AU27": 24.0}

Source = Callable[[float], dict]


# ---------------------------------------------------------------------------
# Pose algebra
# ---------------------------------------------------------------------------

def blend(below: dict, layer: dict, weight: float = 1.0, mode: str = "override",
          bone_weights: dict[str, float] | None = None) -> dict:
    """One layer over the stack beneath it. Bones the layer does not name are untouched."""
    need(mode in ("override", "additive"), "layer mode is override or additive")
    out = {"rotations": {k: list(v) for k, v in below["rotations"].items()},
           "locations": {k: list(v) for k, v in below["locations"].items()}}
    for name, q in layer.get("rotations", {}).items():
        w = weight * (1.0 if bone_weights is None else bone_weights.get(name, 0.0))
        if w == 0:
            continue
        base = out["rotations"].get(name, IDENTITY)
        out["rotations"][name] = (quat_slerp(base, q, w) if mode == "override"
                                  else quat_mul(base, quat_slerp(IDENTITY, q, w)))
    for name, p in layer.get("locations", {}).items():
        w = weight * (1.0 if bone_weights is None else bone_weights.get(name, 0.0))
        if w == 0:
            continue
        base = out["locations"].get(name, (0.0, 0.0, 0.0))
        out["locations"][name] = [a + (b - a) * w for a, b in zip(base, p)] if mode == "override" \
            else [a + b * w for a, b in zip(base, p)]
    return out


def ease(kind: str, u: float) -> float:
    """``hold``, ``linear``, ``smooth`` or ``settle`` (overshoots about 7% and comes to rest)."""
    u = min(max(u, 0.0), 1.0)
    if kind == "hold":
        return 0.0 if u < 1.0 else 1.0
    if kind == "linear":
        return u
    if kind == "smooth":
        return u * u * (3 - 2 * u)
    need(kind == "settle", "ease is hold, linear, smooth or settle")
    return 1 + 2.4 * (u - 1) ** 3 + 1.4 * (u - 1) ** 2


def keyed(keys: list[dict], *, moving_hold_deg: float = 0.0, hold_period_s: float = 3.1) -> Source:
    """Key and breakdown poses: ``[{"at": seconds, "pose": ..., "ease": ...}]``.

    ``ease`` shapes the travel *into* that key. ``moving_hold_deg`` keeps a held
    pose alive with a slow deterministic drift instead of freezing it.
    """
    need(keys and all(b["at"] > a["at"] for a, b in zip(keys, keys[1:])), "keys must be in increasing time order")

    def sample(t: float) -> dict:
        i = next((n for n, k in enumerate(keys) if k["at"] > t), len(keys))
        if i == 0 or i == len(keys):
            pose = copy.deepcopy(keys[max(i - 1, 0)]["pose"])
        else:
            a, b = keys[i - 1], keys[i]
            u = ease(b.get("ease", "smooth"), (t - a["at"]) / (b["at"] - a["at"]))
            pose = ik.blend_pose({"rotations": {}, "locations": {}, **a["pose"]},
                                 {"rotations": {}, "locations": {}, **b["pose"]}, u)
        pose.setdefault("rotations", {})
        pose.setdefault("locations", {})
        if moving_hold_deg:
            for n, name in enumerate(sorted(pose["rotations"])):
                angle = math.radians(moving_hold_deg) * math.sin(2 * math.pi * t / hold_period_s + 1.7 * n)
                pose["rotations"][name] = quat_mul(pose["rotations"][name], quat_axis_angle((1, 0, 0), angle))
        return {"pose": pose}

    return sample


def planted_stop(clip: dict, wanted_s: float) -> float:
    """The time nearest ``wanted_s`` at which every foot is on the ground.

    A walk held at an arbitrary time freezes with a foot in the air. Gaits with a
    flight phase and no all-planted frame keep the requested time.
    """
    count, cycle = len(clip["frames"]), clip["cycle_s"]
    planted = [i for i in range(count)
               if all(any(a <= i < b for a, b in rows) for rows in clip["stance_windows"].values())]
    if not planted:
        return wanted_s
    base = math.floor(wanted_s / cycle)
    times = [(base + k + i / count) * cycle for k in (-1, 0, 1) for i in planted]
    return min((t for t in times if t >= 0), key=lambda t: abs(t - wanted_s))


def locomotion(clip: dict, *, start_s: float = 0.0, origin=(0.0, 0.0, 0.0), yaw: float = 0.0,
               duration_s: float | None = None) -> Source:
    """Loop a ``gait-clip/v1`` while travelling from ``origin`` along ``yaw``.

    After ``duration_s`` the actor keeps its last pose and position.
    """
    frames, fps = clip["frames"], clip["fps"]
    windows, phases = clip["stance_windows"], clip["stance_phases"]
    heading = ik.yaw_matrix(yaw)
    stop_s = None if duration_s is None else planted_stop(clip, duration_s)

    def sample(t: float) -> dict:
        local = max(t - start_s, 0.0)
        if stop_s is not None:
            local = min(local, stop_s)
        cycle = local / clip["cycle_s"]
        pose = ik.sample_clip(clip, cycle % 1.0)
        index = int(math.floor((cycle % 1.0) * len(frames) + 1e-7)) % len(frames)
        stance = {}
        for chain, rows in windows.items():
            stance[chain] = None
            for (a, b), (u0, u1) in zip(rows, phases[chain]):
                if a <= index < b:
                    stance[chain] = u0 + (u1 - u0) * (index - a) / max(b - a - 1, 1)
        root = np.asarray(origin, float) + heading @ np.array((0.0, -clip["speed_mps"] * local, 0.0))
        return {"pose": pose, "root": root.tolist(), "yaw": yaw, "stance": stance,
                "stride_m": clip["stride_m"], "fps": fps}

    return sample


# ---------------------------------------------------------------------------
# Perf capture intake
# ---------------------------------------------------------------------------

def perf_layer(profile: dict, capture: dict, mapping: dict[str, tuple[str, str]], *,
               min_confidence: float = 0.3) -> Source:
    """Aim bones along captured keypoint pairs (validated ``perf-capture/v1``).

    Image x maps to the character's left (+X), image y down to world -Z; a
    missing depth keeps the rest depth of the bone. The result is always tagged
    ``inferred`` with per-bone confidence, never ``observed`` or ``authored``.
    """
    need(capture.get("schema") == "perf-capture/v1" and capture.get("frames"), "a perf-capture/v1 take is required")
    skeleton = ik.Skeleton(profile)
    need(all(b in skeleton.bones for b in mapping), "perf mapping names unknown bones")
    order = [n for n in skeleton.order if n in mapping]
    times, poses, weights = [], [], []
    origin_t = capture["frames"][0]["pts_num"] / capture["frames"][0]["pts_den"]
    for frame in capture["frames"]:
        pose, confidence = ik.empty_pose(), {}
        matrices = skeleton.fk(pose)
        for name in order:
            a, b = (frame["keypoints"].get(k) for k in mapping[name])
            if a is None or b is None or min(a[3], b[3]) < min_confidence:
                continue
            rest = skeleton.rest[name][:3, 1]
            depth = (b[2] - a[2]) if a[2] is not None and b[2] is not None else None
            seen = np.array((b[0] - a[0], 0.0, -(b[1] - a[1])), float)
            if np.linalg.norm(seen) < 1e-9:
                continue
            if depth is None:
                seen = seen / np.linalg.norm(seen) * math.hypot(rest[0], rest[2])
                seen[1] = rest[1]
            else:
                seen[1] = depth
            matrices = skeleton.fk(pose)
            current = matrices[name][:3, 1]
            turned = np.array(rotation_between(current, seen / np.linalg.norm(seen))) @ matrices[name][:3, :3]
            local = quaternion(skeleton.frame(name, matrices)[:3, :3].T @ turned)
            pose["rotations"][name] = ik.clamp_rotation(skeleton, name, local)
            confidence[name] = float(min(a[3], b[3]))
        times.append(frame["pts_num"] / frame["pts_den"] - origin_t)
        poses.append(pose)
        weights.append(confidence)

    def sample(t: float) -> dict:
        i = int(np.clip(np.searchsorted(times, t, side="right") - 1, 0, len(times) - 1))
        j = min(i + 1, len(times) - 1)
        u = 0.0 if i == j else min(max((t - times[i]) / (times[j] - times[i]), 0.0), 1.0)
        pose, conf = ik.empty_pose(), {}
        for name in set(poses[i]["rotations"]) | set(poses[j]["rotations"]):
            a = poses[i]["rotations"].get(name, poses[j]["rotations"].get(name))
            b = poses[j]["rotations"].get(name, a)
            pose["rotations"][name] = quat_slerp(a, b, u)
            # A keypoint lost on one side fades out instead of popping.
            conf[name] = weights[i].get(name, 0.0) * (1 - u) + weights[j].get(name, 0.0) * u
        return {"pose": pose, "bone_weights": conf, "provenance": "inferred"}

    return sample


# ---------------------------------------------------------------------------
# Face arbitration
# ---------------------------------------------------------------------------

def arbitrate_mouth(expression: dict, vocal: dict, phoneme: dict, *, speaking: float,
                    bilabial: float) -> dict[str, float]:
    """``bilabial > active phoneme > vocal channel > idle expression``.

    Each tier suppresses the mouth controls of every tier below it by its own
    presence; brows, lids and cheeks outside the mouth simply combine.
    """
    voiced = max(vocal.values(), default=0.0)
    out: dict[str, float] = {}
    for controls, keep in ((expression, (1 - min(voiced, 1.0)) * (1 - speaking)),
                           (vocal, 1 - speaking), (phoneme, 1.0)):
        for name, value in controls.items():
            share = keep if name.split("_L")[0].split("_R")[0] in MOUTH else 1.0
            out[name] = min(1.0, out.get(name, 0.0) + value * share)
    for name in list(out):
        base = name.split("_L")[0].split("_R")[0]
        if base in ("AU25", "AU26", "AU27", "tongue_out"):
            out[name] *= 1 - bilabial
    if bilabial:
        out["AU24"] = max(out.get("AU24", 0.0), facial.VISEMES["m"]["AU24"] * bilabial)
    return {k: round(v, 6) for k, v in sorted(out.items()) if v > 1e-4}


def _sample_curves(record: dict | None, t: float) -> dict[str, float]:
    if not record:
        return {}
    return {name: float(np.interp(t, *np.asarray(keys, float).T)) for name, keys in record["controls"].items()}


def face_source(spec: dict) -> Callable[[float], dict]:
    """A ``face-performance/v1`` direction, arbitrated by mouth priority."""
    duration = spec["duration"]
    base = {"schema": facial.PERFORMANCE_SCHEMA, "duration": duration, "seed": spec.get("seed", 0)}
    quiet = {"blinks": {"mode": "none"}, "saccades": False}
    idle = facial.perform({**base, "expressions": spec.get("expressions", []), "blinks": spec.get("blinks", {})})
    vocal = facial.perform({**base, "vocal": spec.get("vocal", []), **quiet}) if spec.get("vocal") else None
    spans, speech = [], None
    if spec.get("phonemes"):
        events = schedule(spec["phonemes"], duration)
        spans = [(row["at"], events[i + 1]["at"], row["viseme"])
                 for i, row in enumerate(events[:-1]) if row["viseme"] != "rest"]
        speech = facial.perform({**base, "phonemes": spec["phonemes"], **quiet,
                                 "anticipation": spec.get("anticipation", 0.045)})
    lead = spec.get("anticipation", 0.045)

    def presence(t: float, only: str | None = None) -> float:
        best = 0.0
        for start, end, viseme in spans:
            if only is None or viseme == only:
                best = max(best, min(1.0, max(0.0, min((t - start + lead) / lead, (end + lead - t) / lead))))
        return best

    def sample(t: float) -> dict:
        return arbitrate_mouth(_sample_curves(idle, t), _sample_curves(vocal, t), _sample_curves(speech, t),
                               speaking=presence(t), bilabial=presence(t, "m"))

    return sample


# ---------------------------------------------------------------------------
# Actors, props, stack
# ---------------------------------------------------------------------------

class Actor:
    """One performer: a rig profile, a cadence and its layers."""

    def __init__(self, actor_id: str, profile: dict, *, cadence: int = 1, origin=(0.0, 0.0, 0.0),
                 yaw: float = 0.0, hero: bool = False):
        need(type(cadence) is int and cadence in (1, 2, 3), "cadence is 1, 2 or 3 (on ones, twos, threes)")
        self.id, self.cadence, self.hero = actor_id, cadence, hero
        self.skeleton = ik.Skeleton(profile)
        self.profile = profile
        self.origin, self.yaw = list(origin), float(yaw)
        self.layers: dict[str, list] = {name: [] for name in LAYERS}
        self.contact = False
        self.face = None
        self.gaze_rows: list = []
        self.secondary: list = []

    def add(self, layer: str, source: Source, *, mode: str = "override", weight=1.0, bones=None) -> "Actor":
        """``weight`` is a number or ``[[seconds, weight], ...]``; ``bones`` limits the layer."""
        need(layer in LAYERS and layer not in ("L7_face_viseme_blink", "L8_sim_secondary_overlap"),
             "use speak()/overlap() for face and secondary layers")
        need(mode in ("override", "additive"), "layer mode is override or additive")
        need(bones is None or all(b in self.skeleton.bones for b in bones), "layer mask names unknown bones")
        self.layers[layer].append((source, mode, weight, None if bones is None else set(bones)))
        return self

    def lock_feet(self) -> "Actor":
        self.contact = True
        return self

    def speak(self, performance: dict) -> "Actor":
        self.face = face_source(performance)
        return self

    def look(self, rows: list) -> "Actor":
        """Gaze keys ``{"at", "yaw_deg", "pitch_deg"}``: eyes lead, then head, then chest."""
        self.gaze_rows = list(rows)
        return self

    def overlap(self, chain: list[str], *, frequency_hz: float = 3.0, damping: float = 0.45) -> "Actor":
        need(chain and all(b in self.skeleton.bones for b in chain), "overlap chain names unknown bones")
        for a, b in zip(chain, chain[1:]):
            need(self.skeleton.bones[b]["parent"] == a, f"overlap chain: {b} is not a child of {a}")
        need(0.2 <= frequency_hz <= 12 and 0.05 <= damping <= 2.0, "overlap frequency or damping out of range")
        self.secondary.append((list(chain), float(frequency_hz), float(damping)))
        return self

    def protected(self) -> set[str]:
        """Bones owned by the contact solve: locked legs and every bone that carries them."""
        out: set[str] = set()
        for chain in ik.leg_chains(self.profile):
            leg = ik.Leg(self.skeleton, chain)
            out.update(self.skeleton.descendants(leg.solved[0]))
            name = leg.solved[0]
            while name is not None:
                out.add(name)
                name = self.skeleton.bones[name]["parent"]
        return out


class Prop:
    """A held object handed along an ordered socket chain and finally released.

    Events: ``{"frame", "actor", "socket", "offset"?, "blend_frames"?}`` or, last,
    ``{"frame", "release": True}``.
    """

    def __init__(self, prop_id: str, events: list[dict], *, keys: list[dict] | None = None):
        need(events and "release" not in events[0] and events[0]["frame"] == 0, "a prop starts carried at frame 0")
        need(all(type(e["frame"]) is int for e in events)
             and all(b["frame"] > a["frame"] for a, b in zip(events, events[1:])), "prop events must be ordered")
        need(all(not e.get("release") for e in events[:-1]), "release is the final event: physics owns it after")
        if events[-1].get("release"):
            after = [k for k in keys or () if k["frame"] >= events[-1]["frame"]]
            need(not after, f"prop {prop_id}: authored keys after release would fight the simulation")
        self.id, self.events = prop_id, events


class ActingStack:
    def __init__(self, fps, frames: int):
        rate = parse_fps(fps)
        self.fps = rate.as_fraction()
        need(type(frames) is int and 1 <= frames <= 108000, "frames must be 1..108000")
        self.frames = frames
        self.actors: list[Actor] = []
        self.props: list[Prop] = []

    def add_actor(self, actor: Actor) -> Actor:
        need(all(a.id != actor.id for a in self.actors), "duplicate actor " + actor.id)
        self.actors.append(actor)
        return actor

    def add_prop(self, prop: Prop) -> Prop:
        self.props.append(prop)
        return prop

    def time_of(self, frame: int) -> Fraction:
        return Fraction(frame) / self.fps

    def held_frame(self, frame: int, cadence: int) -> int:
        return frame - frame % cadence

    # -- composition -------------------------------------------------------
    def _compose(self, actor: Actor, samples: list, names: tuple, keep_out: set) -> None:
        for s in samples:
            t = s["seconds"]
            for layer in names:
                for source, mode, weight, mask in actor.layers[layer]:
                    got = source(t)
                    w = weight if isinstance(weight, (int, float)) else float(np.interp(t, *np.array(weight, float).T))
                    pose = got.get("pose", {})
                    if keep_out or mask is not None:
                        usable = lambda n: n not in keep_out and (mask is None or n in mask)
                        pose = {k: {n: v for n, v in pose.get(k, {}).items() if usable(n)}
                                for k in ("rotations", "locations")}
                    s["pose"] = blend(s["pose"], pose, w, mode, got.get("bone_weights"))
                    if "root" in got and not keep_out:
                        s["root"], s["yaw"] = list(got["root"]), float(got.get("yaw", s["yaw"]))
                    if "stance" in got:
                        s["stance"], s["stride_m"] = got["stance"], got["stride_m"]
                    if "provenance" in got:
                        s.setdefault("provenance", {})[layer] = got["provenance"]
                s["layers"][layer] = copy.deepcopy(s["pose"])

    def _contact(self, actor: Actor, samples: list, nav_bvh) -> dict | None:
        legs = ik.leg_chains(actor.profile)
        stanced = [s for s in samples if "stance" in s]
        need(stanced and legs, f"{actor.id}: foot locking needs legs and a locomotion layer")
        windows, phases = {}, {}
        for chain in legs:
            rows, spans, start = [], [], None
            for i, s in enumerate(samples + [{}]):
                u = s.get("stance", {}).get(chain)
                previous = samples[i - 1].get("stance", {}).get(chain) if start is not None else None
                if start is not None and (u is None or u < previous - 0.5):
                    rows.append([start, i])
                    spans.append([samples[start]["stance"][chain], previous])
                    start = None
                if start is None and u is not None:
                    start = i
            windows[chain], phases[chain] = rows, spans
        reach = float(np.mean([ik.Leg(actor.skeleton, c).full_length for c in legs]))
        solved = ik.solve_foot_contact_terrain(
            {"profile": actor.profile, "frames": [{"pose": s["pose"], "root": s["root"], "yaw": s["yaw"]}
                                                  for s in samples]},
            legs, nav_bvh, windows, stride_m=stanced[0]["stride_m"], limb_length_m=reach,
            hero=actor.hero, stance_phases=phases)
        for s, f in zip(samples, solved["frames"]):
            s["pose"] = f["pose"]
            s["layers"]["L4_limb_ik_contact"] = copy.deepcopy(f["pose"])
        return {k: solved[k] for k in ("ok", "failures", "metrics", "limits", "footsteps")}

    def _gaze(self, actor: Actor, samples: list, keep_out: set) -> None:
        duration = float(self.time_of(self.frames))
        times = np.linspace(0.0, duration, int(math.ceil(duration * facial.RATE_HZ)) + 1)
        eye, head = facial.gaze_tracks(actor.gaze_rows, times, duration)
        total = eye + head
        # The chest follows last and takes over a little of the head's turn.
        chest = 0.2 * np.array([np.interp(times - 0.16, times, row, left=0.0) for row in head])
        shares = [(n, s, src) for n, s, src in (("chest", 1.0, chest), ("neck", 0.35, head - chest),
                                                ("head", 0.65, head - chest))
                  if n in actor.skeleton.bones and n not in keep_out]
        for s in samples:
            layer = ik.empty_pose()
            for name, share, source in shares:
                yaw, pitch = (math.radians(share * float(np.interp(s["seconds"], times, source[i]))) for i in (0, 1))
                world = np.array(ik.quat_matrix(quat_mul(quat_axis_angle((0, 0, 1), yaw),
                                                         quat_axis_angle((1, 0, 0), -pitch))))
                rest = actor.skeleton.rest[name][:3, :3]
                layer["rotations"][name] = quaternion(rest.T @ world @ rest)
            s["pose"] = blend(s["pose"], layer, 1.0, "additive")
            for name in layer["rotations"]:
                s["pose"]["rotations"][name] = ik.clamp_rotation(actor.skeleton, name, s["pose"]["rotations"][name])
            looking = [float(np.interp(s["seconds"], times, total[i] - head[i])) for i in (0, 1)]
            yaw, pitch = facial.clamp_gaze(*looking)
            s["face"]["gaze"] = {"yaw": round(float(yaw), 4), "pitch": round(float(pitch), 4)}
            s["layers"]["L6_head_gaze_neck"] = copy.deepcopy(s["pose"])

    def _face(self, actor: Actor, samples: list) -> None:
        for s in samples:
            if actor.face:
                controls = actor.face(s["seconds"])
                s["face"]["controls"] = controls
                if "jaw" in actor.skeleton.bones:
                    degrees = min(30.0, sum(controls.get(k, 0.0) * v for k, v in JAW_DEG.items()))
                    s["pose"] = blend(s["pose"], {"rotations": {"jaw": quat_axis_angle((1, 0, 0),
                                                  math.radians(degrees))}}, 1.0, "additive")
            s["layers"]["L7_face_viseme_blink"] = copy.deepcopy(s["pose"])

    def _secondary(self, actor: Actor, samples: list) -> None:
        """Damped springs on chain tips, stepped at a fixed 1/240 s in world space."""
        skeleton = actor.skeleton

        def world(s, p):
            return ik.yaw_matrix(s["yaw"]) @ p + np.asarray(s["root"], float)

        for chain, frequency, damping in actor.secondary:
            stiffness, drag = (2 * math.pi * frequency) ** 2, 4 * math.pi * frequency * damping
            targets = []
            for s in samples:
                m = skeleton.fk(s["pose"])
                targets.append([world(s, skeleton.tail(m, n)) for n in chain])
            position = [p.copy() for p in targets[0]]
            velocity = [np.zeros(3) for _ in chain]
            clock = Fraction(samples[0]["frame"]) / self.fps
            for k in range(1, len(samples)):
                t0, t1 = Fraction(samples[k - 1]["frame"]) / self.fps, Fraction(samples[k]["frame"]) / self.fps
                while clock + SUBSTEP <= t1:
                    clock += SUBSTEP
                    u = float((clock - t0) / (t1 - t0))
                    for j in range(len(chain)):
                        goal = targets[k - 1][j] * (1 - u) + targets[k][j] * u
                        travel = (targets[k][j] - targets[k - 1][j]) / float(t1 - t0)
                        velocity[j] += (stiffness * (goal - position[j]) - drag * (velocity[j] - travel)) * float(SUBSTEP)
                        position[j] += velocity[j] * float(SUBSTEP)
                s = samples[k]
                back = ik.yaw_matrix(s["yaw"]).T
                matrices = skeleton.fk(s["pose"])
                for j, name in enumerate(chain):
                    origin = skeleton.head(matrices, name)
                    want = back @ (position[j] - np.asarray(s["root"], float)) - origin
                    if np.linalg.norm(want) < 1e-9:
                        continue
                    turned = np.array(rotation_between(matrices[name][:3, 1], want)) @ matrices[name][:3, :3]
                    local = quaternion(skeleton.frame(name, matrices)[:3, :3].T @ turned)
                    s["pose"]["rotations"][name] = ik.clamp_rotation(skeleton, name, local)
                    matrices = skeleton.fk(s["pose"])
                    # The particle stays one bone length from its joint.
                    position[j] = world(s, skeleton.tail(matrices, name))
        for s in samples:
            s["layers"]["L8_sim_secondary_overlap"] = copy.deepcopy(s["pose"])

    def evaluate(self, nav_bvh=None) -> dict[str, Any]:
        """Compose every actor and prop. Deterministic: same stack, same numbers."""
        result = {"schema": SCHEMA, "fps": f"{self.fps.numerator}/{self.fps.denominator}", "frames": self.frames,
                  "actors": {}, "props": {}, "releases": []}
        for actor in self.actors:
            samples = [{"frame": f, "seconds": float(self.time_of(f)), "pose": ik.empty_pose(),
                        "root": list(actor.origin), "yaw": actor.yaw, "face": {}, "layers": {}}
                       for f in range(0, self.frames, actor.cadence)]
            self._compose(actor, samples, LAYERS[:3], set())
            contact = None
            if actor.contact:
                contact = self._contact(actor, samples, nav_bvh)
            else:
                self._compose(actor, samples, LAYERS[3:4], set())
            keep_out = actor.protected() if actor.contact else set()
            self._compose(actor, samples, LAYERS[4:5], keep_out)
            self._compose(actor, samples, LAYERS[5:6], keep_out)
            if actor.gaze_rows:
                self._gaze(actor, samples, keep_out)
            self._face(actor, samples)
            self._secondary(actor, samples)
            result["actors"][actor.id] = {"cadence": actor.cadence, "rig_id": actor.profile["rig_id"],
                                          "samples": samples, "contact": contact}
        for prop in self.props:
            self._prop(prop, result)
        return result

    # -- props -------------------------------------------------------------
    def _socket(self, result: dict, actor_id: str, socket: str, frame: int) -> np.ndarray:
        actor = next((a for a in self.actors if a.id == actor_id), None)
        need(actor is not None, "prop names unknown actor " + actor_id)
        s = result["actors"][actor_id]["samples"][frame // actor.cadence]
        place = np.eye(4)
        place[:3, :3] = ik.yaw_matrix(s["yaw"])
        place[:3, 3] = s["root"]
        mount = actor.profile.get("sockets", {}).get(socket)
        need(mount is not None, f"{actor_id} has no socket {socket!r}")
        return (place @ actor.skeleton.fk(s["pose"])[mount["bone"]]
                @ np.array(mount["matrix_4x4"], float).reshape(4, 4))

    def _prop(self, prop: Prop, result: dict) -> None:
        cadence = {a.id: a.cadence for a in self.actors}
        track: list = [None] * self.frames
        holds = [e for e in prop.events if not e.get("release")]
        release = prop.events[-1] if prop.events[-1].get("release") else None
        need(all(e["frame"] < self.frames for e in prop.events), "prop event beyond the shot")
        offsets, previous = [], None
        for n, event in enumerate(holds):
            end = prop.events[n + 1]["frame"] if n + 1 < len(prop.events) else self.frames
            step = cadence[event["actor"]]
            authored = None if "offset" not in event else np.array(event["offset"], float).reshape(4, 4)
            offset = np.eye(4) if authored is None else authored
            start_offset = offset
            if previous is not None:  # keep the object exactly where it is at the moment of the exchange
                socket = self._socket(result, event["actor"], event["socket"], event["frame"])
                start_offset = np.linalg.inv(socket) @ previous["world"]
                offset = start_offset if authored is None else authored
                previous["record"]["gap_m"] = float(np.linalg.norm(socket[:3, 3] - previous["socket"][:3, 3]))
            blend_frames = event.get("blend_frames", 0)
            for f in range(event["frame"], end):
                held = self.held_frame(f, step)
                socket = self._socket(result, event["actor"], event["socket"], held)
                local = offset
                if previous is not None and authored is not None and blend_frames:
                    w = ease("smooth", (held - event["frame"]) / blend_frames)
                    local = _mix(start_offset, offset, w)
                track[f] = {"world": socket @ local, "holder": event["actor"], "socket": event["socket"],
                            "local": local}
            offsets.append(local)
            if n + 1 < len(holds):
                at = holds[n + 1]["frame"]
                held = self.held_frame(at, step)
                giver = self._socket(result, event["actor"], event["socket"], held)
                record = {"prop": prop.id, "frame": at, "from": event["actor"], "to": holds[n + 1]["actor"]}
                result.setdefault("handoffs", []).append(record)
                previous = {"world": giver @ local, "socket": giver, "record": record}
        if release:
            at = release["frame"]
            last = holds[-1]
            step = cadence[last["actor"]]
            held = self.held_frame(at, step)
            count = len(range(0, self.frames, step)) * step
            before, after = max(held - step, 0), min(held + step, count - step)
            need(after > before, "a release needs at least two frames of carried motion")
            a, b = (self._socket(result, last["actor"], last["socket"], f) @ offsets[-1] for f in (before, after))
            now = self._socket(result, last["actor"], last["socket"], held) @ offsets[-1]
            seconds = float(Fraction(after - before) / self.fps)
            turn = quat_mul(quaternion(b[:3, :3]), quat_conj(quaternion(a[:3, :3])))
            if turn[0] < 0:
                turn = [-v for v in turn]
            sine = math.sqrt(sum(v * v for v in turn[1:]))
            omega = [0.0, 0.0, 0.0] if sine < 1e-12 else \
                [v / sine * 2 * math.atan2(sine, turn[0]) / seconds for v in turn[1:]]
            rotation, location = anchors.split(now.reshape(-1).tolist())
            result["releases"].append({"prop": prop.id, "frame": at, "from": last["actor"], "pos_m": location,
                                       "quat_wxyz": rotation,
                                       "v_release_mps": [float(v) for v in (b[:3, 3] - a[:3, 3]) / seconds],
                                       "omega_release_rps": omega})
        rows = []
        for f, row in enumerate(track):
            if row is None:
                continue
            rotation, location = anchors.split(row["world"].reshape(-1).tolist())
            rows.append({"frame": f, "pos_m": location, "quat_wxyz": rotation, "holder": row["holder"],
                         "socket": row["socket"]})
        result["props"][prop.id] = rows


def _mix(a: np.ndarray, b: np.ndarray, w: float) -> np.ndarray:
    out = np.eye(4)
    out[:3, :3] = ik.quat_matrix(quat_slerp(quaternion(a[:3, :3]), quaternion(b[:3, :3]), w))
    out[:3, 3] = a[:3, 3] * (1 - w) + b[:3, 3] * w
    return out


# ---------------------------------------------------------------------------
# Blender bake
# ---------------------------------------------------------------------------

def layer_deltas(samples: list) -> dict[str, list]:
    """Per layer, the pose delta it added, such that stacking them rebuilds the result."""
    out = {}
    below = [ik.empty_pose() for _ in samples]
    for layer in LAYERS:
        rows = []
        for i, s in enumerate(samples):
            above = s["layers"].get(layer, below[i])
            delta = ik.empty_pose()
            for name, q in above["rotations"].items():
                d = quat_mul(quat_conj(below[i]["rotations"].get(name, IDENTITY)), q)
                delta["rotations"][name] = d if d[0] >= 0 else [-v for v in d]
            for name, p in above["locations"].items():
                delta["locations"][name] = [a - b for a, b in zip(p, below[i]["locations"].get(name, (0, 0, 0)))]
            rows.append(delta)
            below[i] = above
        changed = any(abs(abs(q[0]) - 1) > 1e-12 for r in rows for q in r["rotations"].values()) \
            or any(abs(v) > 1e-9 for r in rows for p in r["locations"].values() for v in p)
        if changed:
            out[layer] = rows
    return out


def _bake_body(armature, profile: dict, actor_result: dict, fps, *, mode: str = "fcurves",
               start_frame: int = 0) -> dict[str, Any]:
    """Write one actor's performance onto a ``build_armature(..., controls=False)`` rig.

    ``fcurves`` locks a single flattened action (production). ``nla`` writes one
    COMBINE strip per contributing layer so each stays editable.
    """
    import bpy

    need(mode in ("fcurves", "nla"), "bake mode is fcurves or nla")
    samples, names = actor_result["samples"], profiles.blender_names(profile)
    rate = parse_fps(fps).as_fraction()
    scene = bpy.context.scene
    scene.render.fps = math.ceil(rate)
    scene.render.fps_base = float(math.ceil(rate) / rate)
    frames = [start_frame + s["frame"] for s in samples]

    def write(action_name: str, poses: list, with_root: bool):
        action = bpy.data.actions.new(action_name)
        slot = action.slots.new(id_type="OBJECT", name=armature.name)
        bag = action.layers.new("Layer").strips.new(type="KEYFRAME").channelbag(slot, ensure=True)

        def curve(path, index, values):
            fc = bag.fcurves.new(path, index=index)
            fc.keyframe_points.add(len(values))
            fc.keyframe_points.foreach_set("co", [c for pair in zip(frames, values) for c in pair])
            for point in fc.keyframe_points:
                point.interpolation = "CONSTANT"  # held frames stay held between samples
            fc.update()

        for bone in sorted({n for p in poses for n in p["rotations"]}):
            path = f'pose.bones["{names[bone]}"].rotation_quaternion'
            values, last = [], IDENTITY
            for p in poses:
                q = list(p["rotations"].get(bone, IDENTITY))
                if sum(a * b for a, b in zip(q, last)) < 0:
                    q = [-v for v in q]
                values.append(q)
                last = q
            for i in range(4):
                curve(path, i, [v[i] for v in values])
        for bone in sorted({n for p in poses for n in p["locations"]}):
            path = f'pose.bones["{names[bone]}"].location'
            for i in range(3):
                curve(path, i, [p["locations"].get(bone, (0, 0, 0))[i] for p in poses])
        if with_root:
            for i in range(3):
                curve("location", i, [s["root"][i] for s in samples])
            curve("rotation_euler", 2, [s["yaw"] for s in samples])
        return action, slot

    armature.rotation_mode = "XYZ"
    data = armature.animation_data or armature.animation_data_create()
    for track in list(data.nla_tracks):
        data.nla_tracks.remove(track)
    data.action = None
    for pose_bone in armature.pose.bones:
        pose_bone.rotation_mode = "QUATERNION"
        pose_bone.matrix_basis.identity()
    if mode == "fcurves":
        action, slot = write(armature.name + "_performance", [s["pose"] for s in samples], True)
        data.action = action
        data.action_slot = slot
        return {"mode": mode, "action": action.name, "keys": len(samples)}
    deltas = layer_deltas(samples)
    if "L1_root" not in deltas:  # the root track rides on the bottom strip
        deltas = {"L1_root": [ik.empty_pose() for _ in samples], **deltas}
    made = []
    for n, (layer, poses) in enumerate(deltas.items()):
        action, slot = write(f"{armature.name}_{layer}", poses, n == 0)
        track = data.nla_tracks.new()
        track.name = layer
        strip = track.strips.new(layer, int(frames[0]), action)
        strip.action_slot = slot
        strip.blend_type = "REPLACE" if n == 0 else "COMBINE"
        strip.extrapolation = "HOLD"
        strip.frame_end = max(strip.frame_end, frames[-1] + 1)
        made.append(layer)
    return {"mode": mode, "tracks": made, "keys": len(samples)}


# ---------------------------------------------------------------------------
# Face and gaze
# ---------------------------------------------------------------------------

def face_tracks(actor_result: dict, available_shapes, *, jaw_bone: bool = False,
                eye_bones: bool = False) -> dict[str, Any]:
    """Shape weights and eye angles per sample, on the actor's own held frames.

    A rig with a jaw bone already opens it in layer L7, so ``jawOpen`` is then
    left alone. Eyes turn by bone where the rig has eye bones, otherwise through
    the ARKit ``eyeLook*`` shapes. ``skipped`` lists controls this mesh lacks.
    """
    samples = actor_result["samples"]
    seconds = [s["seconds"] for s in samples]
    names = sorted({n for s in samples for n in s["face"].get("controls", {})})
    shapes: dict[str, list] = {}
    skipped: list[str] = []
    if names:
        curves = {n: [[t, s["face"].get("controls", {}).get(n, 0.0)] for t, s in zip(seconds, samples)]
                  for n in names}
        routed = facial.route(curves, available_shapes, ("jaw",) if jaw_bone else (), strict=False)
        skipped = routed["skipped"]
        shapes = {name: [float(v) for v in np.interp(seconds, routed["times"], values)]
                  for name, values in routed["shapes"].items()}
    gaze = [s["face"].get("gaze") for s in samples]
    eyes = None
    if any(gaze):
        yaw = [g["yaw"] if g else 0.0 for g in gaze]
        pitch = [g["pitch"] if g else 0.0 for g in gaze]
        if eye_bones:
            eyes = list(zip(yaw, pitch))
        else:
            for name, values in facial.gaze_shape_curves(yaw, pitch).items():
                if name in available_shapes and float(np.max(values)) > 1e-4:
                    shapes[name] = [float(v) for v in values]
    return {"frames": [s["frame"] for s in samples], "shapes": shapes, "eyes": eyes, "skipped": skipped}


def _hold_keys(owner) -> None:
    data = owner.animation_data
    if data and data.action:
        for layer in data.action.layers:
            for strip in layer.strips:
                for bag in strip.channelbags:
                    for curve in bag.fcurves:
                        for point in curve.keyframe_points:
                            point.interpolation = "CONSTANT"


def bake_face(mesh_obj, actor_result: dict, *, armature=None, jaw_bone: bool = False,
              start_frame: int = 0) -> dict[str, Any]:
    """Key the face onto ``mesh_obj`` (and eye bones). Run after :func:`bake`."""
    keys = mesh_obj.data.shape_keys
    need(keys is not None, f"{mesh_obj.name}: a face bake needs shape keys")
    bones = {} if armature is None else armature.pose.bones
    eye_names = [n for n in ("DEF_eye.L", "DEF_eye.R") if n in bones]
    available = {k.name for k in keys.key_blocks if k != keys.reference_key}
    tracks = face_tracks(actor_result, available, jaw_bone=jaw_bone, eye_bones=bool(eye_names))
    spoke = any(s["face"].get("controls") or s["face"].get("gaze") for s in actor_result["samples"])
    need(not spoke or tracks["shapes"] or tracks["eyes"],
         f"{mesh_obj.name}: none of this performance's face controls exist on the mesh")
    frames = [start_frame + f for f in tracks["frames"]]
    for name, values in tracks["shapes"].items():
        block = keys.key_blocks[name]
        for frame, value in zip(frames, values):
            block.value = value
            block.keyframe_insert("value", frame=frame)
    if tracks["shapes"]:
        _hold_keys(keys)
    if tracks["eyes"]:
        for name in eye_names:
            bone = armature.pose.bones[name]
            bone.rotation_mode = "QUATERNION"
            for frame, (yaw, pitch) in zip(frames, tracks["eyes"]):
                # Eye bones face forward with local X to the character's left.
                bone.rotation_quaternion = quat_mul(quat_axis_angle((0, 0, 1), math.radians(-yaw)),
                                                    quat_axis_angle((1, 0, 0), math.radians(-pitch)))
                bone.keyframe_insert("rotation_quaternion", frame=frame)
        _hold_keys(armature)
    return {"mesh": mesh_obj.name, "shapes": sorted(tracks["shapes"]), "eye_bones": eye_names if tracks["eyes"] else [],
            "skipped": tracks["skipped"]}


def bake(armature, profile: dict, actor_result: dict, fps, *, mode: str = "fcurves",
         start_frame: int = 0, face_meshes=()) -> dict[str, Any]:
    """Bake the body onto ``armature`` and the face onto ``face_meshes``.

    ``face_unbaked`` is true in the report when the performance has face or gaze
    data but no mesh was given to receive it.
    """
    report = _bake_body(armature, profile, actor_result, fps, mode=mode, start_frame=start_frame)
    jaw = any(b["name"] == "jaw" for b in profile["bones"])
    report["face"] = [bake_face(m, actor_result, armature=armature, jaw_bone=jaw, start_frame=start_frame)
                      for m in face_meshes]
    report["face_unbaked"] = not face_meshes and any(
        s["face"].get("controls") or s["face"].get("gaze") for s in actor_result["samples"])
    return report
