"""Physics takes over a prop: release, free flight, and resumption across a cut.

``acting.ActingStack.evaluate()`` records each release as a pose plus the world
velocity of the prop's *origin*. The rigid solver integrates the *centre of
mass*, so both directions are converted here (``v_com = v_origin + w x r``).

A collider is ``{"vertices": [[x, y, z], ...], "mass": kg}`` in prop space, metres.
The same entry point resumes a flight in the next shot from
``state_delta.initial_conditions()``.
"""
from __future__ import annotations

import math
from typing import Any

import numpy as np
from scipy.spatial.transform import Rotation

from physics_engine import convex
from physics_engine.metric import STANDARD_GRAVITY, clock

MAX_SUBSTEPS = 32
TRAVEL_FRACTION = 0.35  # the solver's own limit: travel per substep over hull width


def _vec(value, label: str) -> np.ndarray:
    out = np.asarray(value, float)
    if out.shape != (3,) or not np.isfinite(out).all():
        raise ValueError("invalid " + label)
    return out


def _rotation(quat_wxyz) -> Rotation:
    q = np.asarray(quat_wxyz, float)
    if q.shape != (4,) or not np.isfinite(q).all() or not np.isclose(np.linalg.norm(q), 1.0, atol=1e-5):
        raise ValueError("orientation must be a unit (w, x, y, z) quaternion")
    return Rotation.from_quat(q[[1, 2, 3, 0]])


def _hull(collider: dict) -> tuple[dict, np.ndarray]:
    """Solver geometry and the centre of mass in prop space."""
    hull = convex.geometry(collider["vertices"], float(collider.get("mass", 1.0)))
    return hull, np.asarray(hull["centroid"])


def _substeps(radius: float, width: float, height: float, velocity, omega, rate: float, gravity: float,
              minimum: int) -> int:
    """Enough substeps for the fastest point the fall can produce."""
    fall = math.sqrt(2 * gravity * max(height, 0.0) + float(velocity[2]) ** 2)
    speed = math.hypot(float(np.linalg.norm(velocity[:2])), fall) + float(np.linalg.norm(omega)) * radius
    needed = math.ceil(speed / (rate * TRAVEL_FRACTION * 0.8 * width)) if speed else 1
    if needed > MAX_SUBSTEPS:
        raise ValueError(f"prop too small or fast for the rigid solver at this frame rate ({needed} substeps)")
    return max(minimum, needed, 2)


def simulate_body(initial: dict, collider: dict, fps, frames: int, *, floor: float = 0.0,
                  gravity: float = STANDARD_GRAVITY, restitution: float = 0.2, friction: float = 0.4,
                  statics=()) -> dict[str, Any]:
    """Fly one body for ``frames`` frames, frame 0 being ``initial`` exactly.

    ``initial`` is ``{"position", "quaternion", "velocity", "angular_velocity"}``
    for the prop origin. ``statics`` are fixed bodies (tables, ledges) as
    ``{"vertices", "position", "quaternion"?}``.
    """
    if type(frames) is not int or frames < 1:
        raise ValueError("frames must be a positive integer")
    position = _vec(initial["position"], "position")
    velocity = _vec(initial.get("velocity", (0, 0, 0)), "velocity")
    omega = _vec(initial.get("angular_velocity", (0, 0, 0)), "angular velocity")
    rotation = _rotation(initial.get("quaternion", (1, 0, 0, 0)))
    hull, com = _hull(collider)
    lever = rotation.apply(com)

    def row(frame, centre, quat, v_com, w):
        r = _rotation(quat).apply(com)
        return {"frame": frame, "pos_m": (np.asarray(centre) - r).tolist(), "quat_wxyz": list(map(float, quat)),
                "vel_mps": (np.asarray(v_com) - np.cross(w, r)).tolist(), "omega_rps": list(map(float, w))}

    quat = rotation.as_quat()[[3, 0, 1, 2]]
    centre, v_com = position + lever, velocity + np.cross(omega, lever)
    if frames == 1:
        return {"rows": [row(0, centre, quat, v_com, omega)], "contact_impulses": 0, "substeps": 0}

    timing = clock(fps)
    fixed = [(static, *_hull(static)) for static in statics]
    width = min([hull["minimum_width"]] + [h["minimum_width"] for _, h, _ in fixed])
    substeps = _substeps(hull["radius"], width, centre[2] - floor, v_com, omega, timing.fps, gravity, timing.substeps)
    bodies = [{"vertices": collider["vertices"], "mass": float(collider.get("mass", 1.0)),
               "position": centre.tolist(), "velocity": v_com.tolist(), "angular_velocity": omega.tolist(),
               "quaternion": quat.tolist()}]
    for static, _, offset in fixed:
        # A static's position is its origin; the solver wants its centre.
        turned = _rotation(static.get("quaternion", (1, 0, 0, 0)))
        bodies.append({"vertices": static["vertices"], "fixed": True, "quaternion": turned.as_quat()[[3, 0, 1, 2]].tolist(),
                       "position": (_vec(static["position"], "static position") + turned.apply(offset)).tolist()})
    doc = {"bodies": bodies, "fps": fps, "frames": frames, "substeps": substeps, "gravity": gravity,
           "floor": floor, "restitution": restitution, "friction": friction}
    rows, stats = [], {}
    for frame, (_, stats) in enumerate(convex.simulate(doc)):
        rows.append(row(frame, stats["centers"][0], stats["quaternions"][0],
                        stats["linear_velocities"][0], stats["angular_velocities"][0]))
    return {"rows": rows, "contact_impulses": stats["contact_impulses"], "substeps": substeps}


def release_conditions(release: dict) -> dict[str, list]:
    """An acting release record as solver initial conditions."""
    return {"position": release["pos_m"], "quaternion": release["quat_wxyz"],
            "velocity": release["v_release_mps"], "angular_velocity": release["omega_release_rps"]}


def resolve_releases(result: dict, colliders: dict[str, dict], **world) -> dict[str, list]:
    """Complete prop tracks for an ``acting-stack/v1`` result: carried, then simulated.

    Every released prop needs a collider; a release with no physics would freeze
    or vanish on screen, so it fails instead. ``result`` is not modified.
    """
    releases = {r["prop"]: r for r in result["releases"]}
    missing = sorted(set(releases) - set(colliders))
    if missing:
        raise ValueError(f"released props without a collider: {missing}")
    tracks = {}
    for prop, carried in result["props"].items():
        release = releases.get(prop)
        if release is None:
            tracks[prop] = [dict(r) for r in carried]
            continue
        start = release["frame"]
        flight = simulate_body(release_conditions(release), colliders[prop], result["fps"],
                               result["frames"] - start, **world)
        tracks[prop] = [dict(r) for r in carried if r["frame"] < start] + [
            {**r, "frame": r["frame"] + start, "holder": None, "socket": None} for r in flight["rows"]]
    return tracks


def bake_track(obj, rows: list[dict], *, start_frame: int = 0) -> None:
    """Key a prop track onto an unparented Blender object, linear between frames."""
    if obj.parent is not None or obj.constraints:
        raise ValueError(f"{obj.name}: a world-space track needs an unparented, unconstrained object")
    obj.rotation_mode = "QUATERNION"
    previous = None
    for r in rows:
        quat = np.asarray(r["quat_wxyz"], float)
        if previous is not None and float(quat @ previous) < 0:
            quat = -quat
        previous = quat
        obj.location, obj.rotation_quaternion = r["pos_m"], quat
        for path in ("location", "rotation_quaternion"):
            obj.keyframe_insert(path, frame=start_frame + r["frame"])
    action = obj.animation_data.action
    for layer in action.layers:
        for strip in layer.strips:
            for bag in strip.channelbags:
                for curve in bag.fcurves:
                    for key in curve.keyframe_points:
                        key.interpolation = "LINEAR"
