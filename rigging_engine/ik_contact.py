"""IK solvers, terrain foot contact, gaits and retargeting over ``rig-profile/v1``.

Pure NumPy. A *pose* is ``{"rotations": {bone: [w,x,y,z]}, "locations": {bone:
[x,y,z]}}`` in exactly Blender's ``pose_bone.rotation_quaternion`` /
``location`` sense, so solved poses bake without conversion. Targets are in
armature space unless a function says world. Characters face ``-Y``.
"""
from __future__ import annotations

import copy
import math
from typing import Any

import numpy as np

from rigging_engine import profiles
from rigging_engine.solve import two_bone_ik
from studio_core.types import need, quat_axis_angle, quat_matrix, quat_slerp, quaternion, rotation_between

SOFT_REACH = 0.985
FLAT_SUPPORT_M = 0.006
MAX_HEEL_LIFT_DEG = 50.0
MAX_BODY_PITCH_DEG = 35.0
JOINT_LIMIT_TOLERANCE_DEG = 5.0
UP = np.array((0.0, 0.0, 1.0))


def _unit(v, fallback=None):
    v = np.asarray(v, float)
    n = np.linalg.norm(v)
    if n < 1e-9:
        need(fallback is not None, "degenerate direction")
        return _unit(fallback)
    return v / n


def yaw_matrix(yaw: float) -> np.ndarray:
    c, s = math.cos(yaw), math.sin(yaw)
    return np.array(((c, -s, 0), (s, c, 0), (0, 0, 1.0)))


def _turn(axis, angle) -> np.ndarray:
    return np.array(quat_matrix(quat_axis_angle(axis, angle)))


def empty_pose() -> dict[str, Any]:
    return {"rotations": {}, "locations": {}}


# ---------------------------------------------------------------------------
# Forward kinematics
# ---------------------------------------------------------------------------

class Skeleton:
    """Cached rest data for one validated profile."""

    def __init__(self, profile: dict[str, Any]):
        profiles.validate_profile(profile)
        self.profile = profile
        self.bones = profiles.bone_map(profile)
        self.order = [b["name"] for b in profiles.parent_first(profile)]
        self.rest = profiles.rest_matrices(profile)
        self.length = {n: profiles.bone_length(b) for n, b in self.bones.items()}
        self.relative = {}
        for n, b in self.bones.items():
            parent = b["parent"]
            self.relative[n] = self.rest[n] if parent is None else np.linalg.inv(self.rest[parent]) @ self.rest[n]

    def frame(self, name: str, matrices: dict[str, np.ndarray]) -> np.ndarray:
        """4x4 of ``name`` before its own pose basis."""
        parent = self.bones[name]["parent"]
        return self.relative[name] if parent is None else matrices[parent] @ self.relative[name]

    def fk(self, pose: dict[str, Any], only: list[str] | None = None,
           base: dict[str, np.ndarray] | None = None) -> dict[str, np.ndarray]:
        """Posed armature-space matrix per bone (``pose_bone.matrix``)."""
        out = dict(base or {})
        for name in only or self.order:
            basis = np.eye(4)
            q = pose["rotations"].get(name)
            if q is not None:
                basis[:3, :3] = quat_matrix(q)
            basis[:3, 3] = pose["locations"].get(name, (0, 0, 0))
            out[name] = self.frame(name, out) @ basis
        return out

    def head(self, matrices, name) -> np.ndarray:
        return matrices[name][:3, 3].copy()

    def tail(self, matrices, name) -> np.ndarray:
        return matrices[name][:3, 3] + matrices[name][:3, 1] * self.length[name]

    def point(self, matrices, bone, where) -> np.ndarray:
        return self.head(matrices, bone) if where == "head_m" else self.tail(matrices, bone)

    def orient(self, pose, matrices, name, rotation) -> None:
        """Set ``name``'s local rotation so its armature orientation is ``rotation``; refresh it."""
        F = self.frame(name, matrices)[:3, :3]
        pose["rotations"][name] = quaternion(F.T @ rotation)
        matrices[name] = self.fk(pose, [name], matrices)[name]

    def descendants(self, name: str) -> list[str]:
        found = {name}
        out = []
        for n in self.order:
            if n == name or self.bones[n]["parent"] in found:
                found.add(n)
                out.append(n)
        return out


# ---------------------------------------------------------------------------
# Joint limits (Blender XYZ euler: R = Rz Ry Rx)
# ---------------------------------------------------------------------------

def euler_xyz(R: np.ndarray) -> list[tuple[float, float, float]]:
    """Both XYZ euler branches of a rotation matrix (radians)."""
    sy = max(-1.0, min(1.0, -float(R[2, 0])))
    y = math.asin(sy)
    if abs(math.cos(y)) < 1e-6:
        return [(math.atan2(-R[1, 2], R[1, 1]), y, 0.0)]
    x, z = math.atan2(R[2, 1], R[2, 2]), math.atan2(R[1, 0], R[0, 0])
    wrap = lambda a: (a + math.pi) % (2 * math.pi) - math.pi
    return [(x, y, z), (wrap(x + math.pi), wrap(math.pi - y), wrap(z + math.pi))]


def from_euler_xyz(angles) -> np.ndarray:
    x, y, z = angles
    return _turn((0, 0, 1), z) @ _turn((0, 1, 0), y) @ _turn((1, 0, 0), x)


def _bounds(skeleton: Skeleton, name: str) -> tuple[np.ndarray, np.ndarray]:
    limits = skeleton.bones[name]["dof_limits_deg"]
    return (np.radians([limits[a][0] for a in "xyz"]), np.radians([limits[a][1] for a in "xyz"]))


def limit_violation_deg(skeleton: Skeleton, pose, name: str) -> float:
    q = pose["rotations"].get(name)
    if q is None:
        return 0.0
    lo, hi = _bounds(skeleton, name)
    worst = [float(np.max(np.maximum(lo - e, 0) + np.maximum(e - hi, 0))) for e in
             (np.array(b) for b in euler_xyz(np.array(quat_matrix(q))))]
    return math.degrees(min(worst))


def clamp_rotation(skeleton: Skeleton, name: str, q) -> list[float]:
    """Nearest-branch clamp of a local rotation into the bone's DOF limits."""
    lo, hi = _bounds(skeleton, name)
    best = min((np.array(b) for b in euler_xyz(np.array(quat_matrix(q)))),
               key=lambda e: float(np.sum((np.clip(e, lo, hi) - e) ** 2)))
    return quaternion(from_euler_xyz(np.clip(best, lo, hi)))


# ---------------------------------------------------------------------------
# Solvers
# ---------------------------------------------------------------------------

def soft_two_bone(root, target, pole, l1: float, l2: float, soft: float = SOFT_REACH) -> dict[str, Any]:
    """Analytic two-bone IK that eases into full extension instead of snapping straight."""
    root, target, pole = (np.asarray(v, float) for v in (root, target, pole))
    need(l1 > 0 and l2 > 0 and 0.5 <= soft <= 1.0, "two-bone lengths must be positive and soft in [0.5, 1]")
    offset = target - root
    distance = float(np.linalg.norm(offset))
    axis = _unit(offset, (0, 0, -1))
    full, start = l1 + l2, (l1 + l2) * soft
    reach = distance
    if distance > start and full > start:
        reach = start + (full - start) * (1 - math.exp(-(distance - start) / (full - start)))
    reach = min(max(reach, abs(l1 - l2) + 1e-7), full - 1e-9)
    bend = pole - root - axis * float((pole - root) @ axis)
    if np.linalg.norm(bend) < 1e-7:  # pole on the reach line: any stable perpendicular
        bend = np.cross(axis, (1.0, 0, 0) if abs(axis[0]) < 0.9 else (0, 1.0, 0))
    solved = two_bone_ik(root, root + axis * reach, root + _unit(bend) * full, (l1, l2))
    return {"joint": np.array(solved["joint"]), "end": np.array(solved["end"]),
            "reachable": abs(distance - reach) < 1e-6, "residual_m": abs(distance - reach)}


def aim_two_bone(skeleton: Skeleton, pose, matrices, upper: str, lower: str, joint, end) -> None:
    """Rotate ``upper``/``lower`` onto the solved points with each local X on the bend plane normal.

    Each bone keeps the sign of its own rest hinge: a hip and a knee flex in
    opposite senses, so sharing one signed axis would twist one of them by half a turn.
    """
    root = skeleton.head(matrices, upper)
    d1, d2 = _unit(joint - root), _unit(end - joint)
    normal = np.cross(d1, d2)
    for name, d in ((upper, d1), (lower, d2)):
        rest = skeleton.frame(name, matrices)[:3, :3]  # where this bone sits with no pose of its own
        rest_x = rest[:, 0]
        axis = normal if np.linalg.norm(normal) > 1e-6 else rest_x - d * float(rest_x @ d)
        if float(axis @ rest_x) < 0:
            axis = -axis
        x = _unit(axis - d * float(axis @ d), rest_x)
        skeleton.orient(pose, matrices, name, np.column_stack((x, d, np.cross(x, d))))


def _residual(skeleton, pose, base, bones, end, where, target):
    matrices = skeleton.fk(pose, bones + ([end] if end not in bones else []), base)
    return target - skeleton.point(matrices, end, where), matrices


def solve_chain(skeleton: Skeleton, pose: dict[str, Any], bones: list[str], target, *,
                effector: tuple[str, str] | None = None, method: str = "dls", iterations: int = 60,
                tolerance: float = 1e-4) -> dict[str, Any]:
    """N-bone IK honoring every bone's ``dof_limits_deg``.

    ``method``: ``dls`` (bounded damped least squares on the joint angles),
    ``ccd`` (cyclic coordinate descent) or ``fabrik`` (reaching passes, then
    projection onto the limits). ``effector`` is ``(bone, "head_m"|"tail_m")``
    and defaults to the last bone's tip.
    """
    need(method in ("dls", "ccd", "fabrik"), "method must be dls, ccd or fabrik")
    need(1 <= len(bones) <= 64 and all(n in skeleton.bones for n in bones), "unknown IK chain bones")
    for a, b in zip(bones, bones[1:]):
        need(skeleton.bones[b]["parent"] == a, f"IK chain: {b} is not a child of {a}")
    end, where = effector or (bones[-1], "tail_m")
    target = np.asarray(target, float)
    pose = {"rotations": {k: list(v) for k, v in pose["rotations"].items()},
            "locations": dict(pose["locations"])}
    for n in bones:
        pose["rotations"][n] = clamp_rotation(skeleton, n, pose["rotations"].get(n, (1, 0, 0, 0)))
    base = skeleton.fk(pose)
    error, matrices = _residual(skeleton, pose, base, bones, end, where, target)
    best = (float(np.linalg.norm(error)), copy.deepcopy(pose["rotations"]))
    used = 0
    damping = 0.05
    for used in range(1, iterations + 1):
        if best[0] <= tolerance:
            break
        if method == "dls":
            angles, lows, highs = [], [], []
            for n in bones:
                lo, hi = _bounds(skeleton, n)
                e = min((np.array(b) for b in euler_xyz(np.array(quat_matrix(pose["rotations"][n])))),
                        key=lambda v: float(np.sum((np.clip(v, lo, hi) - v) ** 2)))
                angles.extend(np.clip(e, lo, hi))
                lows.extend(lo)
                highs.extend(hi)
            angles, lows, highs = np.array(angles), np.array(lows), np.array(highs)

            def apply(values):
                for i, n in enumerate(bones):
                    pose["rotations"][n] = quaternion(from_euler_xyz(values[3 * i:3 * i + 3]))
                return _residual(skeleton, pose, base, bones, end, where, target)

            J = np.empty((3, len(angles)))
            for k in range(len(angles)):
                probe = angles.copy()
                step = 1e-5 if probe[k] + 1e-5 <= highs[k] else -1e-5
                probe[k] += step
                J[:, k] = (error - apply(probe)[0]) / step
            previous = float(np.linalg.norm(error))
            # Joints pinned on a limit and pushing outward leave the active set.
            push = J.T @ error
            free = ~(((angles <= lows + 1e-9) & (push < 0)) | ((angles >= highs - 1e-9) & (push > 0)))
            Jf = J[:, free]
            delta = np.zeros_like(angles)
            delta[free] = Jf.T @ np.linalg.solve(Jf @ Jf.T + np.eye(3) * damping ** 2, error)
            limit = np.linalg.norm(delta)
            if limit > 0.4:
                delta *= 0.4 / limit
            trial = np.clip(angles + delta, lows, highs)
            trial_error = apply(trial)[0]
            if np.linalg.norm(trial_error) < previous - 1e-10:
                error, damping = trial_error, max(1e-4, damping * 0.5)
            else:
                error, _ = apply(angles)
                damping *= 4
                if damping > 10:  # stuck (often a perfectly straight chain): nudge off the singularity
                    nudged = np.clip(angles + 0.15 * np.where(np.arange(len(angles)) % 3 == 0, 1, 0), lows, highs)
                    error, _ = apply(nudged)
                    damping = 0.05
        elif method == "ccd":
            for name in reversed(bones):
                matrices = skeleton.fk(pose, bones + ([end] if end not in bones else []), base)
                pivot = skeleton.head(matrices, name)
                have, want = skeleton.point(matrices, end, where) - pivot, target - pivot
                if np.linalg.norm(have) < 1e-9 or np.linalg.norm(want) < 1e-9:
                    continue
                R = np.array(rotation_between(have, want)) @ matrices[name][:3, :3]
                F = skeleton.frame(name, matrices)[:3, :3]
                pose["rotations"][name] = clamp_rotation(skeleton, name, quaternion(F.T @ R))
            error, matrices = _residual(skeleton, pose, base, bones, end, where, target)
        else:
            matrices = skeleton.fk(pose, bones + ([end] if end not in bones else []), base)
            points = [skeleton.head(matrices, n) for n in bones] + [skeleton.point(matrices, end, where)]
            lengths = [float(np.linalg.norm(b - a)) for a, b in zip(points, points[1:])]
            root = points[0]
            points[-1] = target.copy()
            for i in range(len(points) - 2, -1, -1):
                points[i] = points[i + 1] + _unit(points[i] - points[i + 1], (0, 0, 1)) * lengths[i]
            points[0] = root
            for i in range(len(points) - 1):
                points[i + 1] = points[i] + _unit(points[i + 1] - points[i], (0, 0, 1)) * lengths[i]
            for i, name in enumerate(bones):
                matrices = skeleton.fk(pose, bones + ([end] if end not in bones else []), base)
                after = skeleton.head(matrices, bones[i + 1]) if i + 1 < len(bones) \
                    else skeleton.point(matrices, end, where)
                have = after - skeleton.head(matrices, name)
                want = points[i + 1] - skeleton.head(matrices, name)
                if np.linalg.norm(have) < 1e-9 or np.linalg.norm(want) < 1e-9:
                    continue
                R = np.array(rotation_between(have, want)) @ matrices[name][:3, :3]
                F = skeleton.frame(name, matrices)[:3, :3]
                pose["rotations"][name] = clamp_rotation(skeleton, name, quaternion(F.T @ R))
            error, matrices = _residual(skeleton, pose, base, bones, end, where, target)
        size = float(np.linalg.norm(error))
        if size < best[0]:
            best = (size, copy.deepcopy(pose["rotations"]))
    pose["rotations"] = best[1]
    return {"pose": pose, "error_m": best[0], "iterations": used, "converged": best[0] <= tolerance}


def _catmull_rom(points: np.ndarray, per_segment: int = 64) -> np.ndarray:
    p = np.vstack((2 * points[0] - points[1], points, 2 * points[-1] - points[-2]))
    t = np.linspace(0, 1, per_segment, endpoint=False)[:, None]
    out = []
    for p0, p1, p2, p3 in zip(p, p[1:], p[2:], p[3:]):
        out.append(0.5 * (2 * p1 + (p2 - p0) * t + (2 * p0 - 5 * p1 + 4 * p2 - p3) * t ** 2
                          + (3 * p1 - p0 - 3 * p2 + p3) * t ** 3))
    return np.vstack(out + [points[-1:]])


def solve_spline(skeleton: Skeleton, pose: dict[str, Any], bones: list[str], control_points, *,
                 preserve_length: bool = True, honor_limits: bool = True) -> dict[str, Any]:
    """Lay a tail, spine or wing chain along a curve through ``control_points``.

    With ``preserve_length`` every joint is exactly one bone length from the last
    (the tip stops short or runs on past the curve). Without it joints are spread
    by arc length and the returned ``stretch`` ratios say how much each bone
    would need to scale.
    """
    points = np.asarray(control_points, float)
    need(points.ndim == 2 and points.shape[1] == 3 and len(points) >= 2 and np.isfinite(points).all(),
         "spline IK needs at least two control points")
    for a, b in zip(bones, bones[1:]):
        need(skeleton.bones[b]["parent"] == a, f"spline chain: {b} is not a child of {a}")
    pose = {"rotations": dict(pose["rotations"]), "locations": dict(pose["locations"])}
    curve = _catmull_rom(points)
    arc = np.r_[0, np.cumsum(np.linalg.norm(np.diff(curve, axis=0), axis=1))]
    matrices = skeleton.fk(pose)
    joint = skeleton.head(matrices, bones[0])
    total = sum(skeleton.length[n] for n in bones)
    at = int(np.linalg.norm(curve - joint, axis=1).argmin())
    start_arc, travelled = arc[at], 0.0
    goals = []
    for name in bones:
        length = skeleton.length[name]
        travelled += length
        if preserve_length:
            goal = None
            for i in range(at, len(curve) - 1):
                a, b = curve[i] - joint, curve[i + 1] - joint
                if np.linalg.norm(b) >= length:
                    d = b - a
                    A, B, C = float(d @ d), 2 * float(a @ d), float(a @ a) - length ** 2
                    u = (-B + math.sqrt(max(0.0, B * B - 4 * A * C))) / (2 * A) if A > 0 else 1.0
                    goal, at = curve[i] + d * min(max(u, 0), 1) - 0, i
                    break
            if goal is None:
                goal = joint + _unit(curve[-1] - curve[-2]) * length
                at = len(curve) - 1
        else:
            s = start_arc + (arc[-1] - start_arc) * travelled / total
            goal = np.array([np.interp(s, arc, curve[:, k]) for k in range(3)])
        direction = _unit(goal - joint, matrices[name][:3, 1])
        R = np.array(rotation_between(matrices[name][:3, 1], direction)) @ matrices[name][:3, :3]
        F = skeleton.frame(name, matrices)[:3, :3]
        q = quaternion(F.T @ R)
        pose["rotations"][name] = clamp_rotation(skeleton, name, q) if honor_limits else q
        goals.append(float(np.linalg.norm(goal - joint)) / length)
        matrices = skeleton.fk(pose)
        joint = skeleton.tail(matrices, name)
        if not preserve_length:
            joint = goal
    heads = [skeleton.head(matrices, n) for n in bones] + [skeleton.tail(matrices, bones[-1])]
    off = [float(np.linalg.norm(curve - p, axis=1).min()) for p in heads[1:]]
    return {"pose": pose, "joints": [p.tolist() for p in heads], "max_distance_to_curve_m": max(off),
            "stretch": [round(g, 6) for g in goals]}


# ---------------------------------------------------------------------------
# Legs
# ---------------------------------------------------------------------------

class Leg:
    """Rest measurements of one leg chain."""

    def __init__(self, skeleton: Skeleton, chain_id: str):
        chain = profiles.limb_chain(skeleton.profile, chain_id)
        need(chain["kind"] == "leg", f"{chain_id} is not a leg chain")
        self.id = chain_id
        self.solved, self.foot, where = profiles.chain_effector(chain)
        need(len(self.solved) >= 2, f"leg {chain_id} needs at least two segments")
        rest = skeleton.fk(empty_pose())
        self.ankle = skeleton.point(rest, self.foot, where)
        self.where = where
        self.rolls = "foot_roll" in chain
        if self.rolls:
            self.pivots = {k: np.array(skeleton.bones[chain["foot_roll"][k]]["head_m"], float)
                           for k in ("heel", "ball", "toe")}
        else:
            self.pivots = {"ball": self.ankle.copy()}
        self.toe = next((n for n in skeleton.order if self.rolls and skeleton.bones[n]["parent"] == self.foot
                         and skeleton.bones[n]["deform"]), None)
        pole = np.array(chain.get("ik_pole_hint", (0, -1, 0)), float)
        self.pole = _unit(pole)
        # Which two segments the analytic solve bends, and where their end must go.
        self.swivel, self.hock, self.hock_offset = None, None, np.zeros(3)
        if len(self.solved) == 3 and self.rolls:  # digitigrade: the metatarsus keeps its authored lean
            self.pair, self.hock = self.solved[:2], self.solved[2]
            lean = skeleton.tail(rest, self.hock) - skeleton.head(rest, self.hock)
            self.hock_offset = _unit(lean) * skeleton.length[self.hock]
        elif len(self.solved) >= 3:  # the first segment swivels about up, the next two bend
            self.swivel, self.pair = self.solved[0], self.solved[1:3]
        else:
            self.pair = self.solved[:2]
        self.hip = skeleton.head(rest, self.pair[0])
        self.length = sum(skeleton.length[n] for n in self.pair)
        self.full_length = sum(skeleton.length[n] for n in self.solved)


def leg_chains(profile: dict[str, Any]) -> list[str]:
    return [c["id"] for c in profile.get("limb_chains", []) if c["kind"] == "leg"]


def body_bone(skeleton: Skeleton, legs) -> str | None:
    """Deepest bone carrying every leg: lowering it lowers all hips together.

    A biped's pelvis, an insect's thorax, a quadruped's pelvis (not one scapula).
    """
    def lineage(name):
        out = []
        while name is not None:
            out.append(name)
            name = skeleton.bones[name]["parent"]
        return out

    paths = [lineage(skeleton.bones[leg.solved[0]]["parent"]) for leg in legs]
    shared = set(paths[0]).intersection(*map(set, paths[1:]))
    return next((n for n in paths[0] if n in shared), None)


def solve_leg(skeleton: Skeleton, pose, matrices, leg: Leg, ankle, foot_rotation=None, toe_flex=0.0,
              *, free=False) -> dict[str, Any]:
    """Place one foot. ``foot_rotation`` is applied on top of the rest foot orientation.

    A ``free`` (swinging) foot is kept inside its ankle limits; a planted foot
    follows the ground exactly and any excess is reported instead.

    Chains longer than two bones keep their upper swivel aimed at the target
    (three-segment insect legs) or their lower segment at its rest angle (hocks),
    then solve the remaining pair analytically.
    """
    ankle = np.asarray(ankle, float)
    goal = ankle - leg.hock_offset
    hock = leg.hock
    if leg.swivel:  # swivel the first segment toward the target about the body's own up axis
        first = leg.swivel
        origin = skeleton.head(matrices, first)
        rest = skeleton.frame(first, matrices)[:3, :3]
        up = _unit(rest @ skeleton.rest[first][:3, :3].T @ UP)  # up as carried by a tilted body
        have = rest[:, 1] - up * float(rest[:, 1] @ up)
        want = (ankle - origin) - up * float((ankle - origin) @ up)
        if np.linalg.norm(have) > 1e-6 and np.linalg.norm(want) > 1e-6:
            angle = math.atan2(float(np.cross(have, want) @ up), float(have @ want))
            skeleton.orient(pose, matrices, first, _turn(up, angle) @ rest)
        for n in skeleton.descendants(first)[1:]:
            matrices[n] = skeleton.fk(pose, [n], matrices)[n]
    upper, lower = leg.pair
    for n in (upper, lower):  # measure from an unposed pair so warm poses cannot drift
        pose["rotations"].pop(n, None)
        matrices[n] = skeleton.fk(pose, [n], matrices)[n]
    root = skeleton.head(matrices, upper)
    l1, l2 = skeleton.length[upper], skeleton.length[lower]
    carry = skeleton.frame(upper, matrices)[:3, :3] @ skeleton.rest[upper][:3, :3].T
    pole = root + (goal - root) * 0.5 + carry @ leg.pole * (l1 + l2)
    result = soft_two_bone(root, goal, pole, l1, l2)
    aim_two_bone(skeleton, pose, matrices, upper, lower, result["joint"], result["end"])
    if hock is not None:
        matrices[hock] = skeleton.fk(pose, [hock], matrices)[hock]
        d = _unit(ankle - skeleton.head(matrices, hock))
        R = np.array(rotation_between(matrices[hock][:3, 1], d)) @ matrices[hock][:3, :3]
        skeleton.orient(pose, matrices, hock, R)
    if leg.rolls:
        matrices[leg.foot] = skeleton.fk(pose, [leg.foot], matrices)[leg.foot]
        turn = np.eye(3) if foot_rotation is None else foot_rotation
        skeleton.orient(pose, matrices, leg.foot, turn @ skeleton.rest[leg.foot][:3, :3])
        if free:
            pose["rotations"][leg.foot] = clamp_rotation(skeleton, leg.foot, pose["rotations"][leg.foot])
            matrices[leg.foot] = skeleton.fk(pose, [leg.foot], matrices)[leg.foot]
        if leg.toe:
            pose["rotations"].pop(leg.toe, None)
            matrices[leg.toe] = skeleton.fk(pose, [leg.toe], matrices)[leg.toe]
            if toe_flex:
                axis = matrices[leg.foot][:3, :3] @ skeleton.rest[leg.foot][:3, :3].T @ np.array((1.0, 0, 0))
                skeleton.orient(pose, matrices, leg.toe, _turn(axis, -toe_flex) @ matrices[leg.toe][:3, :3])
    for n in skeleton.descendants(leg.solved[0]):
        matrices[n] = skeleton.fk(pose, [n], matrices)[n]
    foot_point = skeleton.point(matrices, leg.foot, leg.where)
    checked = leg.solved + ([leg.foot] if leg.rolls else [])
    return {"residual_m": float(np.linalg.norm(foot_point - ankle)),
            "limit_violation_deg": max(limit_violation_deg(skeleton, pose, n) for n in checked)}


# ---------------------------------------------------------------------------
# Terrain foot contact
# ---------------------------------------------------------------------------

def _ground(nav_bvh, x, y, z_hint):
    if nav_bvh is None:
        return 0.0, UP.copy()
    hit = nav_bvh.surface_z_at(float(x), float(y), z_hint=float(z_hint), max_drop_m=1.5)
    need(hit is not None, f"no walkable ground under ({x:.3f}, {y:.3f})")
    normal = np.array(hit["normal"], float)
    return float(hit["hit_pos_m"][2]), _unit(normal if normal[2] >= 0 else -normal)


def _smoothstep(u):
    u = min(max(u, 0.0), 1.0)
    return u * u * u * (u * (u * 6 - 15) + 10)


def roll_profile(u: float, strike_deg: float = 14.0, push_deg: float = 28.0) -> tuple[str, float]:
    """``(pivot, angle)`` over stance phase ``u``: heel strike, flat, heel-off over ball then toe.

    Positive angle lifts the heel; negative lifts the toes.
    """
    if u < 0.15:
        return "heel", -math.radians(strike_deg) * (1 - _smoothstep(u / 0.15))
    if u < 0.65:
        return "ball", 0.0
    angle = math.radians(push_deg) * _smoothstep((u - 0.65) / 0.35)
    return ("ball" if u < 0.9 else "toe"), angle


def _footprint(leg, nav_bvh, ankle_world, heading, z_hint):
    """Ground under the sole pivots and whether one flat surface carries them all."""
    points = {k: ankle_world + heading @ (p - leg.ankle) for k, p in leg.pivots.items()}
    z, normal = _ground(nav_bvh, points["ball"][0], points["ball"][1], z_hint)
    heights = {k: _ground(nav_bvh, p[0], p[1], z_hint)[0] for k, p in points.items()}
    ball = points["ball"]
    flat = all(abs(heights[k] - (z - float(normal[:2] @ (p[:2] - ball[:2])) / normal[2])) <= FLAT_SUPPORT_M
               for k, p in points.items())
    return points, z, normal, heights, flat


def _plant(skeleton, leg, nav_bvh, ankle_world, yaw, z_hint):
    """World frame of one stance: rotation, sole pivots and the surface carrying them.

    A footprint that would straddle a step edge is moved along the heading (the
    smallest shift that puts the whole sole on one surface). Where no such spot
    exists the foot stands level on the highest support and is flagged.
    """
    heading = yaw_matrix(yaw)
    forward = heading @ np.array((0.0, -1.0, 0.0))
    length = max(float(np.ptp([p[1] for p in leg.pivots.values()])), 0.05)
    shifts = [0.0] + [sign * d for d in np.arange(0.02, 0.75 * length + 1e-9, 0.02) for sign in (1, -1)]
    chosen = None
    for shift in shifts:
        print_ = _footprint(leg, nav_bvh, ankle_world + forward * shift, heading, z_hint)
        if print_[4]:
            chosen = (shift, print_)
            break
    overhang = chosen is None
    shift, (points, z, normal, heights, _) = chosen or (0.0, _footprint(leg, nav_bvh, ankle_world, heading, z_hint))
    if overhang:  # never sink into a riser
        z, normal = max(heights.values()), UP.copy()
    rotation = np.array(rotation_between(UP, normal)) @ heading
    origin = np.array((points["ball"][0], points["ball"][1], z))
    ankle = origin - rotation @ (leg.pivots["ball"] - leg.ankle)
    return {"rotation": rotation, "ankle": ankle, "normal": normal, "origin": origin, "overhang": overhang,
            "shift_m": float(shift),
            "pivots": {k: ankle + rotation @ (p - leg.ankle) for k, p in leg.pivots.items()}}


def _rolled(plant, leg, u, lift=0.0):
    """Ankle target and foot rotation at stance phase ``u``; ``lift`` raises the heel further."""
    pivot_name, angle = roll_profile(u) if leg.rolls and not plant["overhang"] else ("ball", 0.0)
    if lift > angle:
        angle, pivot_name = lift, "ball" if pivot_name == "heel" else pivot_name
    pivot = plant["pivots"][pivot_name]
    lateral = plant["rotation"] @ np.array((1.0, 0, 0))
    R = _turn(lateral, angle)  # +X turn tips a -Y facing toe down, lifting the heel
    ankle = pivot + R @ (plant["ankle"] - pivot)
    return ankle, R @ plant["rotation"], pivot_name, angle


def solve_foot_contact_terrain(rig_state: dict[str, Any], foot_chain, nav_bvh, stance_windows, *,
                               stride_m: float, limb_length_m: float, hero: bool = False,
                               stance_phases=None) -> dict[str, Any]:
    """Lock stance feet to real geometry and re-solve the legs.

    ``rig_state``: ``{"profile", "frames": [{"pose", "root": [x,y,z], "yaw"}], "pelvis"?}``.
    ``foot_chain``: one leg chain id or a list; ``stance_windows``: ``[[start, end), ...]``
    for one chain or ``{chain_id: windows}``. ``stance_phases`` (same shape, one
    ``[first, last]`` in 0..1 per window) marks stances cut by the clip boundary,
    so no second heel strike happens mid-step. The body follows the supports and
    the pelvis is lowered only as far as reach requires. Returns new frames plus *measured* (not targeted) slide,
    hover and IK residual against the plan limits.
    """
    need(stride_m > 0 and limb_length_m > 0, "stride and limb length must be positive")
    skeleton = Skeleton(rig_state["profile"])
    chains = [foot_chain] if isinstance(foot_chain, str) else list(foot_chain)
    windows = stance_windows if isinstance(stance_windows, dict) else {chains[0]: stance_windows}
    phases = stance_phases if isinstance(stance_phases, dict) else {chains[0]: stance_phases}
    need(set(windows) == set(chains), "stance windows must cover exactly the requested chains")
    frames = copy.deepcopy(rig_state["frames"])
    count = len(frames)
    legs = {c: Leg(skeleton, c) for c in chains}
    pelvis = rig_state.get("pelvis") or body_bone(skeleton, [Leg(skeleton, c) for c in leg_chains(rig_state["profile"])])
    need(pelvis in skeleton.bones, "contact solve needs a body bone above the legs")

    def to_world(f, p):
        return yaw_matrix(f["yaw"]) @ p + np.asarray(f["root"], float)

    def to_armature(f, p):
        return yaw_matrix(f["yaw"]).T @ (p - np.asarray(f["root"], float))

    animated = []
    for f in frames:
        m = skeleton.fk(f["pose"])
        animated.append({c: {"ankle": to_world(f, skeleton.point(m, legs[c].foot, legs[c].where)),
                             "hip": to_world(f, skeleton.head(m, legs[c].pair[0]))} for c in chains})

    targets = [dict() for _ in range(count)]
    plants: list[dict] = []
    for c in chains:
        leg = legs[c]
        previous_end = 0
        fixes = []  # (start, end, start correction, end correction)
        spans = phases.get(c) or [[0.0, 1.0]] * len(windows[c])
        need(len(spans) == len(windows[c]) and all(len(v) == 2 and 0 <= v[0] <= v[1] <= 1 for v in spans),
             f"stance phases for {c} must give one [first, last] in 0..1 per window")
        for (start, end), (u0, u1) in zip(windows[c], spans):
            need(type(start) is int and type(end) is int and previous_end <= start < end <= count,
                 "stance windows must be ordered, non-overlapping [start, end) frame ranges")
            previous_end = end
            mid = (start + end - 1) // 2
            f = frames[mid]
            plant = _plant(skeleton, leg, nav_bvh, animated[mid][c]["ankle"], f["yaw"],
                           animated[mid][c]["ankle"][2] + 0.3)
            plants.append(plant)
            for i in range(start, end):
                u = u0 + (u1 - u0) * (i - start) / max(end - start - 1, 1)
                ankle, rotation, pivot, angle = _rolled(plant, leg, u)
                targets[i][c] = {"ankle": ankle, "rotation": rotation, "pivot": pivot, "angle": angle,
                                 "window": start, "u": u, "plant": plant,
                                 "rise": plant["ankle"][2] - animated[i][c]["ankle"][2]}
            fixes.append((start, end, targets[start][c]["ankle"] - animated[start][c]["ankle"],
                          targets[end - 1][c]["ankle"] - animated[end - 1][c]["ankle"]))
        for i in range(count):
            if c in targets[i]:
                continue
            before = next((w for w in reversed(fixes) if w[1] <= i), None)
            after = next((w for w in fixes if w[0] > i), None)
            if before and after:
                u = _smoothstep((i - before[1] + 1) / (after[0] - before[1] + 1))
                fix = before[3] * (1 - u) + after[2] * u
            else:
                fix = before[3] if before else after[2] if after else np.zeros(3)
            ankle = animated[i][c]["ankle"] + fix
            rise = float(fix[2])
            if nav_bvh is not None:  # swinging feet clear the ground they pass over
                floor = _ground(nav_bvh, ankle[0], ankle[1], ankle[2] + 0.3)[0]
                ankle[2] = max(ankle[2], floor + leg.ankle[2])
            targets[i][c] = {"ankle": ankle, "rotation": yaw_matrix(frames[i]["yaw"]), "pivot": None,
                             "angle": 0.0, "rise": rise}

    trunk = pelvis
    while skeleton.bones[trunk]["parent"] is not None:
        trunk = skeleton.bones[trunk]["parent"]
    _follow_supports(skeleton, frames, legs, chains, targets, trunk, animated, to_world)

    # Pelvis drop: the least lowering that keeps every foot inside soft reach, eased without breaking it.
    raw = np.zeros(count)
    for i in range(count):
        for c in chains:
            leg = legs[c]
            hip = animated[i][c]["hip"]
            ankle = targets[i][c]["ankle"] - yaw_matrix(frames[i]["yaw"]) @ leg.hock_offset
            reach = leg.length * (SOFT_REACH - 0.001)
            flat = float(np.sum((hip[:2] - ankle[:2]) ** 2))
            if np.linalg.norm(hip - ankle) > reach and flat < reach ** 2:
                raw[i] = min(raw[i], ankle[2] + math.sqrt(reach ** 2 - flat) - hip[2])
    half = 3
    low = np.array([raw[max(0, i - half):i + half + 1].min() for i in range(count)])
    drop = np.array([low[max(0, i - half):i + half + 1].mean() for i in range(count)])

    residual, violation = 0.0, 0.0
    lifts: dict[tuple, float] = {}
    measured = [dict() for _ in range(count)]
    for i, f in enumerate(frames):
        pose = f["pose"]
        matrices = skeleton.fk(pose)
        if drop[i]:
            F = skeleton.frame(pelvis, matrices)[:3, :3]
            pose["locations"][pelvis] = list(np.asarray(pose["locations"].get(pelvis, (0, 0, 0)), float)
                                             + F.T @ np.array((0, 0, drop[i])))
            matrices = skeleton.fk(pose)
        for c in chains:
            leg, t = legs[c], targets[i][c]

            def place(t):
                turn = yaw_matrix(f["yaw"]).T @ t["rotation"]
                toe = t["angle"] if t["pivot"] == "ball" and t["angle"] > 0 else 0.0
                return solve_leg(skeleton, pose, matrices, leg, to_armature(f, t["ankle"]), turn, toe,
                                 free=not t["pivot"])

            solved = place(t)
            if t["pivot"] and leg.rolls and not t["plant"]["overhang"]:
                # Heel-off: a planted ankle that would over-bend lifts the heel instead, and keeps it up.
                key = (c, t["window"])
                lift = lifts.get(key, 0.0)
                hi = math.radians(skeleton.bones[leg.foot]["dof_limits_deg"]["x"][1])
                while t["u"] > 0.4 and lift < math.radians(MAX_HEEL_LIFT_DEG) and (
                        lift > t["angle"] or _flexion(pose, leg.foot) > hi):
                    ankle, rotation, pivot, angle = _rolled(t["plant"], leg, t["u"], lift)
                    t.update(ankle=ankle, rotation=rotation, pivot=pivot, angle=angle)
                    solved = place(t)
                    if _flexion(pose, leg.foot) <= hi:
                        break
                    lift += math.radians(3)
                lifts[key] = lift
            violation = max(violation, solved["limit_violation_deg"])
            if t["pivot"]:
                residual = max(residual, solved["residual_m"])
                # The sole point as the posed bones actually carry it.
                owner = leg.foot
                rest_point = leg.pivots[t["pivot"]]
                local = np.linalg.inv(skeleton.rest[owner]) @ np.r_[rest_point, 1.0]
                measured[i][c] = to_world(f, (matrices[owner] @ local)[:3]) if leg.rolls \
                    else to_world(f, skeleton.tail(matrices, leg.foot))

    slide, hover = 0.0, 0.0
    anchors: dict[tuple, np.ndarray] = {}
    for i in range(count):
        for c, p in measured[i].items():
            t = targets[i][c]
            first = anchors.setdefault((c, t["window"], t["pivot"]), p)
            slide = max(slide, float(np.linalg.norm(p - first)))
            plant = t["plant"]
            if plant["overhang"]:  # part of the sole hangs over the edge: measure to the carrying surface
                hover = max(hover, abs(float((p - plant["origin"]) @ plant["normal"])))
            else:
                z, normal = _ground(nav_bvh, p[0], p[1], p[2] + 0.1)
                hover = max(hover, abs(float(p[2] - z) * float(normal[2])))
    limits = {"slide_m": min(0.01 * stride_m, 0.005),
              "hover_m": min(0.005 * limb_length_m, 0.003) if hero else 0.005 * limb_length_m,
              "residual_m": 0.005, "joint_limit_deg": JOINT_LIMIT_TOLERANCE_DEG}
    values = {"slide_m": slide, "hover_m": hover, "residual_m": residual, "joint_limit_deg": violation}
    failures = [k for k in limits if values[k] > limits[k] + 1e-9]
    return {"schema": "foot-contact/v1", "frames": frames, "metrics": values, "limits": limits,
            "max_pelvis_drop_m": float(-drop.min()),
            "footsteps": {"planted": len(plants), "overhanging": sum(p["overhang"] for p in plants),
                          "max_shift_m": max((abs(p["shift_m"]) for p in plants), default=0.0)},
            "ok": not failures, "failures": failures}


def _flexion(pose, name) -> float:
    """Signed local X angle (radians) on the branch nearest rest."""
    branches = euler_xyz(np.array(quat_matrix(pose["rotations"].get(name, (1, 0, 0, 0)))))
    return min(branches, key=lambda e: sum(v * v for v in e))[0]


def _follow_supports(skeleton, frames, legs, chains, targets, body, animated, to_world) -> None:
    """Raise, lower and pitch the body with the ground under its feet.

    Rigs whose hips are spread front to back (quadrupeds, insects) pitch to the
    slope of their supports instead of folding one end's legs to reach it.
    """
    count = len(frames)
    forward = np.array([-legs[c].hip[1] for c in chains])
    pitchable = np.ptp(forward) > 0.25 * float(np.mean([legs[c].length for c in chains]))
    rise, slope = np.zeros(count), np.zeros(count)
    for i in range(count):
        dz = np.array([targets[i][c]["rise"] for c in chains])
        if pitchable:
            slope[i], _ = np.polyfit(forward, dz, 1)
            rise[i] = float(np.mean(dz))
        else:
            rise[i] = float(np.mean(dz))
    half = 3
    ease = lambda a: np.array([a[max(0, i - half):i + half + 1].mean() for i in range(count)])
    rise, slope = ease(rise), ease(slope)
    limit = math.radians(MAX_BODY_PITCH_DEG)
    for i, f in enumerate(frames):
        angle = max(-limit, min(limit, -math.atan(slope[i])))  # +X tips the front down
        if abs(angle) < 1e-9 and abs(rise[i]) < 1e-9:
            continue
        pose = f["pose"]
        matrices = skeleton.fk(pose)
        centre = np.mean([skeleton.head(matrices, legs[c].pair[0]) for c in chains], axis=0)
        head = skeleton.head(matrices, body)
        turn = _turn((1, 0, 0), angle)
        moved = centre + turn @ (head - centre) + (0, 0, rise[i])
        F = skeleton.frame(body, matrices)[:3, :3]
        pose["locations"][body] = list(np.asarray(pose["locations"].get(body, (0, 0, 0)), float) + F.T @ (moved - head))
        skeleton.orient(pose, skeleton.fk(pose), body, turn @ matrices[body][:3, :3])
        matrices = skeleton.fk(pose)
        for c in chains:
            animated[i][c]["hip"] = to_world(f, skeleton.head(matrices, legs[c].pair[0]))


# ---------------------------------------------------------------------------
# Gaits
# ---------------------------------------------------------------------------

# Touch-down phase per (row, side) and the fraction of the cycle each foot is planted.
GAITS = {
    "walk": {"duty": 0.62, "biped": {"l": 0.0, "r": 0.5},
             "quadruped": {"rear_l": 0.0, "front_l": 0.25, "rear_r": 0.5, "front_r": 0.75}},
    "trot": {"duty": 0.5, "quadruped": {"front_l": 0.0, "rear_r": 0.0, "front_r": 0.5, "rear_l": 0.5}},
    "canter": {"duty": 0.38, "quadruped": {"rear_r": 0.0, "rear_l": 0.3, "front_r": 0.3, "front_l": 0.6}},
    "gallop": {"duty": 0.28, "quadruped": {"rear_r": 0.0, "rear_l": 0.12, "front_r": 0.5, "front_l": 0.62}},
    "crawl": {"duty": 0.68, "quadruped": {"rear_l": 0.0, "front_l": 0.25, "rear_r": 0.5, "front_r": 0.75},
              "multi_limb": {"1_l": 0.0, "2_r": 0.0, "3_l": 0.0, "1_r": 0.5, "2_l": 0.5, "3_r": 0.5}},
}
GAITS["walk"]["multi_limb"] = GAITS["crawl"]["multi_limb"]


def generate_gait_cycle(profile: dict[str, Any], gait: str = "walk", speed_mps: float = 1.3,
                        phase_offset: float = 0.0, *, fps: float = 24.0) -> dict[str, Any]:
    """One seamless cycle travelling toward ``-Y`` with exactly planted stance feet.

    Stride length follows Alexander's dynamic-similarity relation
    ``stride / hip_height = 2.3 (v^2 / g h)^0.3``, capped by leg reach.
    """
    need(gait in GAITS, f"gait must be one of {tuple(GAITS)}")
    family = profile["archetype"]
    need(family in GAITS[gait], f"gait {gait!r} is not defined for {family} rigs")
    need(0.01 <= speed_mps <= 40 and 1 <= fps <= 240, "speed or fps out of range")
    table, duty = GAITS[gait][family], GAITS[gait]["duty"]
    skeleton = Skeleton(profile)
    legs = {c: Leg(skeleton, c) for c in leg_chains(profile)}
    phase = {c: table[c[len("leg_"):]] for c in legs if c[len("leg_"):] in table}
    need(set(phase) == set(legs), "rig leg chain ids do not match the gait table (leg_[front_|rear_|N_]l/r)")
    height = float(np.mean([leg.hip[2] - leg.ankle[2] for leg in legs.values()]))
    height = max(height, 0.25 * float(np.mean([leg.full_length for leg in legs.values()])))
    reach = min(leg.length for leg in legs.values())
    stride = 2.3 * height * (speed_mps ** 2 / (9.80665 * height)) ** 0.3
    stride = min(stride, 0.9 * reach / duty)
    frames_per_cycle = max(8, int(round(stride / speed_mps * fps)))
    cycle = frames_per_cycle / fps
    stride = speed_mps * cycle
    need(stride * duty <= 1.15 * reach, f"{speed_mps} m/s is too fast for this rig at {fps} fps in {gait!r}")
    pelvis = body_bone(skeleton, legs.values())
    travel = stride * duty
    lift = 0.14 * height
    # Stand low enough that the trailing and leading feet are both reachable.
    crouch = 0.0
    for leg in legs.values():
        goal = leg.ankle - leg.hock_offset
        flat = np.linalg.norm(leg.hip[:2] - goal[:2]) if family == "multi_limb" else \
            abs(leg.hip[1] - goal[1]) + travel / 2
        reach_now = leg.length * 0.975
        if flat < reach_now:
            crouch = min(crouch, math.sqrt(reach_now ** 2 - flat ** 2) - (leg.hip[2] - goal[2]))
    frames, stance, stance_u = [], {c: [] for c in legs}, {c: [] for c in legs}
    bob = 0.015 * height
    for i in range(frames_per_cycle):
        t = i / fps
        pose = empty_pose()
        matrices = skeleton.fk(pose)
        if pelvis:
            z = crouch - bob * (1 + math.cos(4 * math.pi * i / frames_per_cycle)) / 2
            pose["locations"][pelvis] = list(skeleton.frame(pelvis, matrices)[:3, :3].T @ np.array((0, 0, z)))
            matrices = skeleton.fk(pose)
        root = np.array((0.0, -speed_mps * t, 0.0))
        for c, leg in legs.items():
            u = (i / frames_per_cycle + phase_offset - phase[c]) % 1.0
            planted = u < duty - 1e-9
            if planted:
                forward = travel / 2 - speed_mps * u * cycle
                rise, turn = 0.0, np.eye(3)
            else:
                s = (u - duty) / (1 - duty)
                # World motion from lift-off to the next plant, expressed relative to the moving body.
                forward = -travel / 2 + stride * _smoothstep(s) - speed_mps * s * (1 - duty) * cycle
                rise = lift * math.sin(math.pi * s) ** 2
                turn = _turn((1, 0, 0), math.radians(18) * math.sin(math.pi * s) * (1 - 2 * s))
            ankle = leg.ankle + np.array((0, -forward, rise))
            solve_leg(skeleton, pose, matrices, leg, ankle, turn, free=not planted)
            stance[c].append(planted)
            stance_u[c].append(min(u / duty, 1.0))
        if family == "biped":
            swing = math.radians(min(12 + 10 * speed_mps, 35))
            for side, c in (("L", "leg_l"), ("R", "leg_r")):
                name = f"upper_arm.{side}"
                if name in skeleton.bones:
                    angle = -swing * math.cos(2 * math.pi * (i / frames_per_cycle + phase_offset - phase[c]))
                    pose["rotations"][name] = clamp_rotation(skeleton, name, quat_axis_angle((1, 0, 0), angle))
        frames.append({"time": t, "pose": pose, "root": root.tolist(), "yaw": 0.0})
    windows, spans = {}, {}
    for c, flags in stance.items():
        rows, start = [], None
        for i, on in enumerate(flags + [False]):
            if on and start is None:
                start = i
            elif not on and start is not None:
                rows.append([start, i])
                start = None
        windows[c] = rows
        spans[c] = [[stance_u[c][a], stance_u[c][b - 1]] for a, b in rows]
    return {"schema": "gait-clip/v1", "rig_id": profile["rig_id"], "gait": gait, "fps": fps,
            "speed_mps": speed_mps, "cycle_s": cycle, "stride_m": stride, "duty": duty,
            "phase_offset": phase_offset % 1.0, "frames": frames, "stance_windows": windows, "stance_phases": spans}


def blend_pose(a: dict[str, Any], b: dict[str, Any], weight: float) -> dict[str, Any]:
    """Quaternion slerp and location lerp of two poses (missing entries are rest)."""
    rotations = {n: quat_slerp(a["rotations"].get(n, (1, 0, 0, 0)), b["rotations"].get(n, (1, 0, 0, 0)), weight)
                 for n in sorted(set(a["rotations"]) | set(b["rotations"]))}
    locations = {n: [x + (y - x) * weight for x, y in
                     zip(a["locations"].get(n, (0, 0, 0)), b["locations"].get(n, (0, 0, 0)))]
                 for n in sorted(set(a["locations"]) | set(b["locations"]))}
    return {"rotations": rotations, "locations": locations}


def sample_clip(clip: dict[str, Any], phase: float) -> dict[str, Any]:
    """Pose of a cyclic clip at ``phase`` in [0, 1)."""
    frames = clip["frames"]
    x = (phase % 1.0) * len(frames)
    i = int(x) % len(frames)
    return blend_pose(frames[i]["pose"], frames[(i + 1) % len(frames)]["pose"], x - int(x))


def blend_gaits(first: dict[str, Any], second: dict[str, Any], duration_s: float = 0.3) -> list[dict[str, Any]]:
    """Phase-aligned transition frames from ``first`` into ``second`` (at least 0.15 s).

    Both cycles advance on one shared phase so left and right never swap mid-blend.
    """
    need(duration_s >= 0.15, "gait blends need at least 0.15 s")
    need(first["rig_id"] == second["rig_id"] and first["fps"] == second["fps"], "blend clips must share rig and fps")
    fps = first["fps"]
    count = int(math.ceil(duration_s * fps)) + 1
    frames, phase, y = [], 0.0, 0.0
    for i in range(count):
        w = _smoothstep(i / (count - 1))
        cycle = first["cycle_s"] * (1 - w) + second["cycle_s"] * w
        speed = first["speed_mps"] * (1 - w) + second["speed_mps"] * w
        frames.append({"time": i / fps, "root": [0.0, y, 0.0], "yaw": 0.0, "weight": w,
                       "pose": blend_pose(sample_clip(first, phase), sample_clip(second, phase), w)})
        phase += 1 / (cycle * fps)
        y -= speed / fps
    return frames


def extract_root_motion(clip: dict[str, Any], profile: dict[str, Any], pelvis: str = "pelvis") -> dict[str, Any]:
    """Move travel authored on the pelvis into the root track; keep sway on the body.

    The root follows the straight-line fit of horizontal pelvis travel, so its
    velocity is clean; the residual stays as in-place body motion.
    """
    skeleton = Skeleton(profile)
    need(pelvis in skeleton.bones and len(clip["frames"]) >= 2, "root extraction needs a pelvis and two frames")
    frames = copy.deepcopy(clip["frames"])
    times = np.array([f["time"] for f in frames])
    world = []
    for f in frames:
        head = skeleton.head(skeleton.fk(f["pose"]), pelvis)
        world.append(yaw_matrix(f["yaw"]) @ head + np.asarray(f["root"], float))
    world = np.array(world)
    rest = skeleton.head(skeleton.fk(empty_pose()), pelvis)
    fit = [np.polyfit(times, world[:, k], 1) for k in (0, 1)]
    track = []
    for i, f in enumerate(frames):
        root = np.array((np.polyval(fit[0], f["time"]), np.polyval(fit[1], f["time"]), f["root"][2]))
        root[:2] -= (yaw_matrix(f["yaw"]) @ rest)[:2]
        matrices = skeleton.fk(f["pose"])
        head = skeleton.head(matrices, pelvis)
        keep = yaw_matrix(f["yaw"]).T @ (world[i] - root)
        F = skeleton.frame(pelvis, matrices)[:3, :3]
        f["pose"]["locations"][pelvis] = list(np.asarray(f["pose"]["locations"].get(pelvis, (0, 0, 0)), float)
                                              + F.T @ np.array((keep[0] - head[0], keep[1] - head[1], 0)))
        f["root"] = root.tolist()
        track.append({"time": f["time"], "position": root.tolist(), "yaw": f["yaw"],
                      "velocity_mps": [float(fit[0][0]), float(fit[1][0]), 0.0]})
    return {**clip, "frames": frames, "root_track": track}


def retarget_cross_proportion(src_rig: dict[str, Any], dst_rig: dict[str, Any], clip: dict[str, Any], *,
                              nav_bvh=None) -> dict[str, Any]:
    """Carry a clip to a rig with other proportions and re-solve its contacts.

    Local rotations transfer by bone name; travel and body offsets scale by leg
    length; planted feet are locked again for the new legs.
    """
    src, dst = Skeleton(src_rig), Skeleton(dst_rig)
    chains = leg_chains(dst_rig)
    need(chains and set(chains) <= set(leg_chains(src_rig)), "retargeting needs matching leg chains")
    src_legs = {c: Leg(src, c) for c in chains}
    dst_legs = {c: Leg(dst, c) for c in chains}
    ratio = float(np.mean([dst_legs[c].full_length / src_legs[c].full_length for c in chains]))
    frames = []
    # Only travel scales with leg length. Scaling absolute positions would move
    # the whole take toward the world origin.
    start = [float(v) for v in clip["frames"][0]["root"]]

    def travel(p):
        return [start[0] + (p[0] - start[0]) * ratio, start[1] + (p[1] - start[1]) * ratio, float(p[2])]

    for f in clip["frames"]:
        pose = {"rotations": {n: list(q) for n, q in f["pose"]["rotations"].items() if n in dst.bones},
                "locations": {n: [v * ratio for v in p] for n, p in f["pose"]["locations"].items() if n in dst.bones}}
        source = src.fk(f["pose"])
        matrices = dst.fk(pose)
        for c in chains:
            s, d = src_legs[c], dst_legs[c]
            moved = src.point(source, s.foot, s.where) - s.ankle
            turn = None
            if s.rolls:
                turn = source[s.foot][:3, :3] @ src.rest[s.foot][:3, :3].T
            solve_leg(dst, pose, matrices, d, d.ankle + moved * ratio, turn)
        frames.append({**f, "pose": pose, "root": travel(f["root"])})
    out = {**clip, "rig_id": dst_rig["rig_id"], "frames": frames, "scale_ratio": ratio}
    for key in ("speed_mps", "stride_m"):
        if key in clip:
            out[key] = clip[key] * ratio
    if "root_track" in clip:
        out["root_track"] = [{**row, "position": travel(row["position"]),
                              "velocity_mps": [v * ratio for v in row["velocity_mps"]]} for row in clip["root_track"]]
    if clip.get("stance_windows"):
        limb = float(np.mean([dst_legs[c].full_length for c in chains]))
        windows = {c: clip["stance_windows"][c] for c in chains}
        solved = solve_foot_contact_terrain({"profile": dst_rig, "frames": frames}, chains, nav_bvh, windows,
                                            stride_m=out.get("stride_m", limb), limb_length_m=limb,
                                          stance_phases={c: clip["stance_phases"][c] for c in chains}
                                          if "stance_phases" in clip else None)
        out.update(frames=solved["frames"], contact=solved["metrics"], contact_ok=solved["ok"])
    return out
