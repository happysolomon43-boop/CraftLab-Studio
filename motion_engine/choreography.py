"""Action-Port choreography: where the hand is aimed on every frame, and what the action leaves behind.

A plan from :func:`studio_registry.action_ports.plan_contact` gives the phases in samples.  This module
turns it into per-frame hand goals (reach eases in, contact and operate stay on the socket, release
eases back to the authored pose), solves them with a caller-supplied IK function, gates the contact gap
on every *shown* frame, and writes the ``state-delta/v1`` record of the actions that completed.

Nothing here touches Blender.  Positions are armature space, frames are canonical episode frames.
"""
from __future__ import annotations

import math
from typing import Any, Callable, Sequence

from studio_core.io import GateFailureError, SchemaError
from studio_core.shot_style import held_frame_anchored
from studio_core.types import quat_slerp
from studio_registry import action_ports as A
from world_engine.kits_and_assembly import DELTA_SCHEMA, validate_state_delta

HAND_SOCKETS = ("hand_r", "index_r")
STICKING = ("contact", "operate")                       # phases where the hand is on the socket
SOLVE_TOLERANCE_M = 0.0005
TRANSFORM_VERBS = ("pick_up", "put_down", "hand_over")
JOINT_VERBS = ("open", "close")
KEEPING_VERBS = ("pick_up",)                            # the hand keeps hold after the operate phase
OPEN_ANGLE_RAD = math.pi / 2
UPRIGHT = (1.0, 0.0, 0.0, 0.0)
Point = tuple[float, float, float]


def frame_sample(frame: int, fps: tuple[int, int]) -> int:
    """First audio sample that :func:`action_ports.frame_at` maps to ``frame``."""
    num, den = fps
    return -(-int(frame) * A.SAMPLE_RATE * int(den) // int(num))


def ease(u: float) -> float:
    u = min(max(u, 0.0), 1.0)
    return u * u * (3 - 2 * u)


def phase_at(plan: dict[str, Any], sample: int) -> tuple[str | None, float]:
    """``(phase, progress 0..1)`` at ``sample``; ``(None, 0.0)`` outside the action."""
    for name, (start, end) in plan["phases"].items():
        if start <= sample < end:
            return name, (sample - start) / (end - start)
    return None, 0.0


def hand_weight(phase: str | None, u: float, keeps: bool = False) -> float:
    """How much of the way from the authored hand to the socket."""
    if keeps and phase in ("release", "settle"):
        return 1.0
    if phase == "reach":
        return ease(u)
    if phase in STICKING:
        return 1.0
    if phase == "release":
        return 1.0 - ease(u)
    return 0.0


def require_solvable(port: dict[str, Any]) -> None:
    """Only right-hand contacts are solved; anything else must fail before a build, not look wrong."""
    if port["sockets"][0] not in HAND_SOCKETS:
        raise GateFailureError(f"{port['verb']}: the {port['sockets'][0]!r} contact has no solver yet",
                               code="ERR_CAPABILITY")


def check_request(port: dict[str, Any], request: dict[str, Any]) -> None:
    """Everything the state record will need, checked in the CPU dry run."""
    require_solvable(port)
    verb = port["verb"]
    for key in ("actor", "object_id", "socket"):
        if key in request and not str(request[key]).strip():
            raise SchemaError(f"action {key} must not be empty")
    if verb in TRANSFORM_VERBS:
        pos = request.get("end_pos_m")
        if not (isinstance(pos, (list, tuple)) and len(pos) == 3):
            raise SchemaError(f"{verb}: end_pos_m [x, y, z] says where the object ends up")
    if verb == "hand_over" and (not request.get("receiver") or request["receiver"] == request.get("actor")):
        raise SchemaError("hand_over needs a receiver other than the giver")


def hand_goal(plan: dict[str, Any], frame: int, *, fps: tuple[int, int], rest: Point,
              socket_at: Callable[[int], Point], holding: bool = False) -> tuple[Point | None, str | None]:
    """Where the hand should be on ``frame``, or ``(None, phase)`` when the authored pose stands.

    The frame that contains the contact sample shows contact, even if the sample falls late inside it:
    the sound and the touch land on the same picture.  ``holding`` means the hand already has the object
    when the action starts; a keeping verb (``pick_up``) never lets go.
    """
    keeps = plan["verb"] in KEEPING_VERBS
    if frame == plan["contact_frame"]:
        phase, u = "contact", 0.0
    else:
        phase, u = phase_at(plan, frame_sample(frame, fps))
    if (holding and frame < plan["contact_frame"]) or (keeps and frame > plan["contact_frame"]):
        return tuple(socket_at(frame)), phase
    weight = hand_weight(phase, u, keeps)
    if weight <= 0.0:
        return None, phase
    if phase == "release" and not keeps:      # ease back from where the socket was when it let go
        target = socket_at(A.frame_at(plan["phases"]["release"][0] - 1, fps))
    else:
        target = socket_at(frame)
    if weight >= 1.0:
        return tuple(target), phase
    return tuple(r + (t - r) * weight for r, t in zip(rest, target)), phase


def on_socket(plan: dict[str, Any], frame: int, *, fps: tuple[int, int], holding: bool = False) -> bool:
    """Whether the contact gap is gated on ``frame``."""
    contact = plan["contact_frame"]
    if frame == contact or (holding and frame < contact) or (plan["verb"] in KEEPING_VERBS and frame > contact):
        return True
    return phase_at(plan, frame_sample(frame, fps))[0] in STICKING


def solve_action(plan: dict[str, Any], *, fps: tuple[int, int], frames: tuple[int, int],
                 rest_at: Callable[[int], Point], socket_at: Callable[[int], Point],
                 solve: Callable[[int, Point], tuple[dict[str, Any], Point]], step: int = 1,
                 anchors: Sequence[int] = (), holding: bool = False) -> dict[str, Any]:
    """Solve one action inside ``frames`` and gate its contact gap.

    ``step`` holds each drawing for that many frames; the grid restarts at the shot start, the contact
    frame and every entry of ``anchors`` so a touch is never delayed to the next drawing.  While the
    hand is on a socket that moves more than the gap limit during a hold, that frame is drawn afresh.

    Returns ``{"drawn": {frame: drawing}, "poses": {drawing: pose}, "gated": [frames], "metrics": {...}}``.
    """
    start, end = frames
    contact = plan["contact_frame"]
    if not start <= contact < end:
        raise SchemaError(f"contact frame {contact} is outside the shot [{start}, {end})")
    limit = float(plan.get("max_gap_m", A.MAX_CONTACT_GAP_M))
    grid = sorted({start, contact, *(int(a) for a in anchors if start <= a < end)})
    drawn: dict[int, int] = {}
    poses: dict[int, dict[str, Any]] = {}
    reached: dict[int, Point] = {}
    gated: list[int] = []
    worst, worst_frame, previous = 0.0, None, start
    for frame in range(start, end):
        held = held_frame_anchored(frame, grid, step)
        sticking = on_socket(plan, frame, fps=fps, holding=holding)
        if sticking and held != frame:
            held = max(held, previous)            # a fresh drawing may already exist inside this hold
            if held not in reached or math.dist(reached[held], socket_at(frame)) > limit:
                held = frame
        if held not in poses:
            goal, _phase = hand_goal(plan, held, fps=fps, rest=rest_at(held), socket_at=socket_at,
                                     holding=holding)
            if goal is not None:
                poses[held], point = solve(held, goal)
                reached[held] = tuple(float(v) for v in point)
        drawn[frame], previous = held, held
        if sticking:
            gated.append(frame)
            gap = math.dist(reached[held], socket_at(frame))
            if gap > worst or worst_frame is None:
                worst, worst_frame = gap, frame
    metrics = {"max_gap_m": worst, "limit_m": limit, "worst_frame": worst_frame, "contact_frame": contact,
               "solved_drawings": len(poses)}
    if worst > limit + 1e-9:
        raise GateFailureError(
            f"{plan['verb']}: the hand misses the socket by {worst * 1000:.1f} mm on frame {worst_frame} "
            f"(limit {limit * 1000:.1f} mm)", code="ERR_CONTACT_GAP", details=metrics)
    return {"drawn": drawn, "poses": poses, "gated": gated, "metrics": metrics}


# ---- what the action does to the object --------------------------------------------------------------
def object_progress(plan: dict[str, Any], frame: int, *, fps: tuple[int, int], shot_start: int,
                    step: int = 1) -> float:
    """``0..1`` through the operate phase, on the same held-drawing grid as the hand."""
    shown = held_frame_anchored(frame, sorted({shot_start, plan["contact_frame"]}), step)
    start, end = plan["phases"]["operate"]
    return ease((frame_sample(shown, fps) - start) / (end - start))


def joint_angle(plan: dict[str, Any], request: dict[str, Any], progress: float, before: float | None) -> float:
    """Hinge angle of a door (``0`` is closed) ``progress`` of the way through ``open``/``close``."""
    swing = float(request.get("angle_rad", OPEN_ANGLE_RAD))
    if plan["verb"] == "open":
        first, last = (0.0 if before is None else before), swing
    else:
        first, last = (swing if before is None else before), 0.0
    return first + (last - first) * progress


def prop_transform(request: dict[str, Any], progress: float, before: tuple[Sequence[float], Sequence[float]]
                   ) -> tuple[list[float], list[float]]:
    """``(pos_m, quat_wxyz)`` on the way from ``before`` to where the action says the object ends up."""
    pos, quat = before
    goal = request["end_pos_m"]
    return ([float(a) + (float(b) - float(a)) * progress for a, b in zip(pos, goal)],
            [float(v) for v in quat_slerp(list(quat), list(request.get("end_quat_wxyz", UPRIGHT)), progress)])


def carry_forward(carried: dict[str, dict[str, Any]], delta: dict[str, Any],
                  pairs: Sequence[tuple[dict[str, Any], dict[str, Any]]]) -> dict[str, dict[str, Any]]:
    """The world a later shot inherits: earlier state with this shot's ``state-delta/v1`` on top."""
    sockets = {str(request["object_id"]): request.get("socket") for _plan, request in pairs}
    out = dict(carried)
    for row in delta["joints_and_doors"]:
        out[row["id"]] = {"object_id": row["id"], "angle_rad": row["angle_rad"]}
    for row in delta["transforms"]:
        out[row["entity_id"]] = {"object_id": row["entity_id"], "pos_m": row["pos_m"],
                                 "quat_wxyz": row["quat_wxyz"], "attached_to": row["attached_to"],
                                 "socket": sockets.get(row["entity_id"])}
    return out


def ik_solver(skeleton: Any, pose_at: Callable[[int], dict[str, Any]], bones: list[str],
              effector: tuple[str, str], *, palm_m: Sequence[float] | None = None,
              tolerance: float = SOLVE_TOLERANCE_M) -> Callable[[int, Point], tuple[dict[str, Any], Point]]:
    """A ``solve`` function over :func:`rigging_engine.ik_contact.solve_chain`.

    ``effector`` is ``(bone, "head_m"|"tail_m")``.  ``palm_m`` moves the contact point to an offset in
    that bone's own space (the profile's hand socket), so the palm meets the handle, not the wrist.
    Each solve starts from the last solution for a continuous elbow, then falls back to the authored pose.
    """
    from rigging_engine import ik_contact as ik

    last: dict[str, list[float]] = {}
    end, where = effector

    def contact_point(matrices: dict[str, Any]):
        if palm_m is None:
            return skeleton.point(matrices, end, where)
        return matrices[end][:3, 3] + matrices[end][:3, :3] @ [float(v) for v in palm_m]

    def attempt(pose: dict[str, Any], goal: Point) -> tuple[float, dict[str, Any], Any]:
        target = [float(v) for v in goal]
        best: tuple[float, dict[str, Any], Any] | None = None
        for _ in range(8):                               # the palm offset turns with the arm: iterate
            solved = ik.solve_chain(skeleton, pose, bones, target, effector=effector, iterations=80,
                                    tolerance=tolerance * 0.5)["pose"]
            matrices = skeleton.fk(solved)
            got = contact_point(matrices)
            miss = math.dist(got, goal)
            if best is None or miss < best[0]:
                best = (miss, solved, got)
            if miss <= tolerance:
                break
            wrist = skeleton.point(matrices, end, where)
            target = [float(g - (p - w)) for g, p, w in zip(goal, got, wrist)]
            pose = solved
        assert best is not None
        return best

    def solve(frame: int, goal: Point) -> tuple[dict[str, Any], Point]:
        authored = pose_at(frame)
        starts = [authored]
        if last:
            starts.insert(0, {"rotations": {**authored["rotations"], **last}, "locations": authored["locations"]})
        best = None
        for seed in starts:
            result = attempt(seed, goal)
            if best is None or result[0] < best[0]:
                best = result
            if best[0] <= tolerance:
                break
        _miss, pose, point = best
        last.clear()
        last.update({b: list(pose["rotations"][b]) for b in bones})
        return pose, (float(point[0]), float(point[1]), float(point[2]))

    return solve


# ---- what the action leaves behind -----------------------------------------------------------------
def _completed(pairs: Sequence[tuple[dict[str, Any], dict[str, Any]]], end_sample: int):
    """Actions whose operate phase finished before the shot ended, in the order they finished."""
    done = [(plan, request) for plan, request in pairs if plan["phases"]["operate"][1] <= end_sample]
    return sorted(done, key=lambda pair: pair[0]["phases"]["operate"][1])


def state_delta(pairs: Sequence[tuple[dict[str, Any], dict[str, Any]]], *, shot_id: str, end_frame: int,
                fps: tuple[int, int]) -> dict[str, Any]:
    """``state-delta/v1`` for a shot ending at (exclusive) ``end_frame``.

    Only finished actions change the world: a door still swinging at the cut is not recorded as open.
    """
    joints: dict[str, dict[str, Any]] = {}
    transforms: dict[str, dict[str, Any]] = {}
    props: dict[str, dict[str, Any]] = {}
    for plan, request in _completed(pairs, frame_sample(end_frame, fps)):
        verb, key = plan["verb"], str(request["object_id"])
        if verb in ("open", "close"):
            angle = float(request.get("angle_rad", math.pi / 2)) if verb == "open" else 0.0
            joints[key] = {"id": key, "angle_rad": angle, "open_frac": 1.0 if verb == "open" else 0.0}
        elif verb in TRANSFORM_VERBS:
            check_request(plan, request)
            holder = {"pick_up": request.get("actor"), "hand_over": request.get("receiver"), "put_down": None}[verb]
            transforms[key] = {"entity_id": key, "kind": "prop", "pos_m": list(request["end_pos_m"]),
                               "quat_wxyz": list(request.get("end_quat_wxyz", (1.0, 0.0, 0.0, 0.0))),
                               "attached_to": None if holder is None else f"{holder}:hand_r"}
        else:
            props[key] = {"id": key, "state_tag": "pressed", "damaged_frac": 0.0}
    return validate_state_delta({
        "schema": DELTA_SCHEMA, "source_shot_id": shot_id, "end_frame": end_frame - 1,
        "fps_rational": f"{fps[0]}/{fps[1]}", "joints_and_doors": [joints[k] for k in sorted(joints)],
        "transforms": [transforms[k] for k in sorted(transforms)], "prop_states": [props[k] for k in sorted(props)]})


def verify_state_delta(delta: dict[str, Any], pairs: Sequence[tuple[dict[str, Any], dict[str, Any]]], *,
                       fps: tuple[int, int]) -> None:
    """Independent check: every finished action is visible in ``delta`` and nothing else is."""
    delta = validate_state_delta(delta)
    end_sample = frame_sample(delta["end_frame"] + 1, fps)
    expected: dict[tuple[str, str], Any] = {}
    for plan, request in _completed(pairs, end_sample):
        verb, key = plan["verb"], str(request["object_id"])
        if verb in ("open", "close"):
            expected["joints_and_doors", key] = 1.0 if verb == "open" else 0.0
        elif verb in TRANSFORM_VERBS:
            holder = {"pick_up": request.get("actor"), "hand_over": request.get("receiver"), "put_down": None}[verb]
            expected["transforms", key] = None if holder is None else f"{holder}:hand_r"
        else:
            expected["prop_states", key] = "pressed"
    found: dict[tuple[str, str], Any] = {}
    found.update({("joints_and_doors", r["id"]): r["open_frac"] for r in delta["joints_and_doors"]})
    found.update({("transforms", r["entity_id"]): r["attached_to"] for r in delta["transforms"]})
    found.update({("prop_states", r["id"]): r["state_tag"] for r in delta["prop_states"]})
    if found != expected:
        raise GateFailureError("state-delta does not match the completed actions", code="ERR_STATE_DELTA",
                               details={"expected": sorted(map(str, expected.items())),
                                        "found": sorted(map(str, found.items()))})
