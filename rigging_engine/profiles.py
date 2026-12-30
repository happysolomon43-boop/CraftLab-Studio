"""``rig-profile/v1``: one schema for every archetype, from biped to vehicle.

Conventions (shared by ``ik_contact`` and ``motion_engine.acting``):

* metres, Z up, characters face ``-Y``, their left (``.L``) is ``+X``;
* each bone's local Y runs head to tail (Blender); presets choose ``roll_rad``
  so local X is the hinge axis and **positive X rotation flexes** the joint;
* ``dof_limits_deg`` are limits on the pose rotation, relative to rest;
* socket matrices are row-major 4x4 in the owning bone's local frame (origin at
  the bone head).

Everything except ``build_armature`` and ``qualify_interop`` is pure Python/NumPy
and runs without Blender.
"""
from __future__ import annotations

import copy
import json
import math
from pathlib import Path
from typing import Any

import numpy as np

from studio_core.types import fields, finite, ident, need, vec

SCHEMA = "rig-profile/v1"
ARCHETYPES = ("biped", "quadruped", "winged", "multi_limb", "vehicle", "mechanical", "hybrid_2d")
CHAIN_KINDS = ("arm", "leg", "wing", "tentacle", "wheel", "piston")
FACE_MODES = ("anatomical_3d", "planar_2d", "hybrid_2d_3d", "none")
FOOT_ROLL_KEYS = ("heel", "ball", "toe", "bank_in", "bank_out")
MAX_BONES = 512
_IDENTITY16 = (1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0)


# ---------------------------------------------------------------------------
# Bone frames (matches Blender's armature math exactly)
# ---------------------------------------------------------------------------

def bone_rotation(head: Any, tail: Any, roll: float = 0.0) -> np.ndarray:
    """Armature-space 3x3 of a bone (columns X, Y, Z), as Blender builds it."""
    d = np.asarray(tail, float) - np.asarray(head, float)
    n = np.linalg.norm(d)
    need(n > 1e-9, "bone has zero length")
    x, y, z = d / n
    theta = 1.0 + y
    theta_alt = x * x + z * z
    if theta > 6.1e-3 or theta_alt > 2.5e-4 ** 2:
        if theta <= 6.1e-3:
            theta = theta_alt / (1.0 - y)  # exact 1 + y without cancellation; keeps R orthonormal
        base = np.column_stack((
            (1 - x * x / theta, -x, -x * z / theta),
            (x, y, z),
            (-x * z / theta, -z, 1 - z * z / theta),
        ))
    else:
        base = np.diag((-1.0, -1.0, 1.0))
    return axis_rotation((x, y, z), roll) @ base


def axis_rotation(axis: Any, angle: float) -> np.ndarray:
    a = np.asarray(axis, float)
    a = a / np.linalg.norm(a)
    K = np.array([[0, -a[2], a[1]], [a[2], 0, -a[0]], [-a[1], a[0], 0]])
    return np.eye(3) + math.sin(angle) * K + (1 - math.cos(angle)) * (K @ K)


def roll_for_x_axis(head: Any, tail: Any, x_axis: Any) -> float:
    """Roll that turns the bone's local X toward ``x_axis`` (projected off the bone)."""
    d = np.asarray(tail, float) - np.asarray(head, float)
    d /= np.linalg.norm(d)
    want = np.asarray(x_axis, float)
    want = want - d * (want @ d)
    need(np.linalg.norm(want) > 1e-6, "requested hinge axis is parallel to the bone")
    want /= np.linalg.norm(want)
    x0 = bone_rotation(head, tail, 0.0)[:, 0]
    return float(math.atan2(np.cross(x0, want) @ d, x0 @ want))


def bone_map(profile: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {b["name"]: b for b in profile["bones"]}


def parent_first(profile: dict[str, Any]) -> list[dict[str, Any]]:
    """Bones ordered so every parent precedes its children (stable)."""
    by_name = bone_map(profile)
    out: list[dict[str, Any]] = []
    seen: set[str] = set()

    def add(name: str, trail: tuple[str, ...]) -> None:
        if name in seen:
            return
        need(name not in trail, "bone hierarchy has a cycle at " + name)
        b = by_name[name]
        if b["parent"] is not None:
            need(b["parent"] in by_name, f"bone {name}: unknown parent {b['parent']}")
            add(b["parent"], trail + (name,))
        seen.add(name)
        out.append(b)

    for b in profile["bones"]:
        add(b["name"], ())
    return out


def rest_matrices(profile: dict[str, Any]) -> dict[str, np.ndarray]:
    """4x4 armature-space rest matrix per bone, identical to ``bone.matrix_local``."""
    out = {}
    for b in profile["bones"]:
        M = np.eye(4)
        M[:3, :3] = bone_rotation(b["head_m"], b["tail_m"], b["roll_rad"])
        M[:3, 3] = b["head_m"]
        out[b["name"]] = M
    return out


def bone_length(bone: dict[str, Any]) -> float:
    return float(np.linalg.norm(np.subtract(bone["tail_m"], bone["head_m"])))


def matrix4(values: Any, label: str = "socket matrix") -> np.ndarray:
    """Validate a row-major rigid 4x4 (orthonormal, right-handed rotation)."""
    need(isinstance(values, (list, tuple)) and len(values) == 16 and all(finite(v) for v in values),
         f"{label}: 16 finite numbers required")
    M = np.asarray(values, float).reshape(4, 4)
    R = M[:3, :3]
    need(np.allclose(R.T @ R, np.eye(3), atol=1e-5) and abs(np.linalg.det(R) - 1) < 1e-5,
         f"{label}: rotation block must be orthonormal and right-handed")
    need(np.allclose(M[3], (0, 0, 0, 1), atol=1e-9), f"{label}: last row must be 0 0 0 1")
    return M


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------

def validate_profile(profile: dict[str, Any]) -> dict[str, Any]:
    """Fail closed on anything that would later make a solver or export lie."""
    fields(profile, ("schema", "rig_id", "archetype", "units", "up", "scale_m", "bones"),
           ("twist_chains", "limb_chains", "sockets", "face_rig"), "rig profile")
    need(profile["schema"] == SCHEMA, f"expected {SCHEMA}")
    ident(profile["rig_id"], "rig_id")
    need(profile["archetype"] in ARCHETYPES, f"archetype must be one of {ARCHETYPES}")
    need(profile["units"] == "metres" and profile["up"] == "Z", "rig profiles are metres, Z up")
    need(finite(profile["scale_m"]) and 0 < profile["scale_m"] <= 1000, "scale_m out of range")
    bones = profile["bones"]
    need(isinstance(bones, list) and 1 <= len(bones) <= MAX_BONES, "1..512 bones required")
    names: set[str] = set()
    for b in bones:
        fields(b, ("name", "parent", "head_m", "tail_m", "roll_rad", "deform", "dof_limits_deg"), (), "bone")
        name = b["name"]
        need(isinstance(name, str) and 1 <= len(name) <= 48 and name.strip() == name and name not in names,
             f"invalid or duplicate bone name {name!r}")
        names.add(name)
        vec(b["head_m"], 3, lo=-1000, hi=1000, label=name + ".head_m")
        vec(b["tail_m"], 3, lo=-1000, hi=1000, label=name + ".tail_m")
        need(bone_length(b) >= 1e-5, f"bone {name} has zero length")
        need(finite(b["roll_rad"]) and abs(b["roll_rad"]) <= 2 * math.pi, f"bone {name}: bad roll")
        need(type(b["deform"]) is bool, f"bone {name}: deform must be boolean")
        limits = b["dof_limits_deg"]
        fields(limits, ("x", "y", "z"), (), name + ".dof_limits_deg")
        for axis in "xyz":
            lo, hi = vec(limits[axis], 2, lo=-360, hi=360, label=f"{name}.{axis}")
            need(lo <= 0 <= hi, f"bone {name}: {axis} limits must contain the rest angle 0")
    need(any(b["parent"] is None for b in bones), "profile needs a root bone")
    by_name = bone_map(profile)
    parent_first(profile)  # rejects unknown parents and cycles

    for row in profile.get("twist_chains", []):
        fields(row, ("parent", "child", "segments", "axis"), (), "twist chain")
        need(row["parent"] in by_name and row["child"] in by_name, "twist chain references unknown bone")
        need(by_name[row["child"]]["parent"] == row["parent"], "twist child must be parented to its twist parent")
        need(type(row["segments"]) is int and 1 <= row["segments"] <= 8 and row["axis"] in ("X", "Y", "Z"),
             "twist chain needs 1..8 segments about X, Y or Z")

    chain_ids: set[str] = set()
    for chain in profile.get("limb_chains", []):
        fields(chain, ("id", "kind", "bones"), ("ik_pole_hint", "foot_roll"), "limb chain")
        cid = chain["id"]
        ident(cid, "limb chain id")
        need(cid not in chain_ids, "duplicate limb chain " + cid)
        chain_ids.add(cid)
        need(chain["kind"] in CHAIN_KINDS, f"limb chain kind must be one of {CHAIN_KINDS}")
        seq = chain["bones"]
        need(isinstance(seq, list) and 1 <= len(seq) <= 64 and len(set(seq)) == len(seq)
             and all(n in by_name for n in seq), f"limb chain {cid}: unknown or repeated bone")
        for a, b in zip(seq, seq[1:]):
            need(by_name[b]["parent"] == a, f"limb chain {cid}: {b} is not a child of {a}")
        if "ik_pole_hint" in chain:
            need(np.linalg.norm(vec(chain["ik_pole_hint"], 3, label="ik_pole_hint")) > 1e-6,
                 f"limb chain {cid}: zero pole hint")
        if "foot_roll" in chain:
            need(chain["kind"] == "leg", "foot_roll is only meaningful on legs")
            fields(chain["foot_roll"], FOOT_ROLL_KEYS, (), "foot_roll")
            need(all(chain["foot_roll"][k] in by_name for k in FOOT_ROLL_KEYS),
                 f"limb chain {cid}: foot_roll pivots must name bones (head marks the pivot)")

    for name, row in profile.get("sockets", {}).items():
        ident(name, "socket name")
        fields(row, ("bone", "matrix_4x4"), (), "socket " + name)
        need(row["bone"] in by_name, f"socket {name}: unknown bone {row['bone']}")
        matrix4(row["matrix_4x4"], "socket " + name)
    if "face_rig" in profile:
        face = profile["face_rig"]
        fields(face, ("mode", "spec_ref"), (), "face_rig")
        need(face["mode"] in FACE_MODES, f"face_rig.mode must be one of {FACE_MODES}")
        need(face["spec_ref"] is None or isinstance(face["spec_ref"], str) and face["spec_ref"],
             "face_rig.spec_ref must be a string or null")
    return profile


# ---------------------------------------------------------------------------
# Presets
# ---------------------------------------------------------------------------

_FWD, _BACK, _UP = (0.0, -1.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)


class _Builder:
    def __init__(self, scale: float):
        self.s = scale
        self.bones: list[dict[str, Any]] = []
        self.chains: list[dict[str, Any]] = []
        self.twists: list[dict[str, Any]] = []
        self.sockets: dict[str, dict[str, Any]] = {}

    def p(self, xyz: tuple[float, float, float]) -> list[float]:
        return [round(float(c) * self.s, 6) + 0.0 for c in xyz]

    def bone(self, name, parent, head, tail, *, flex=None, x=(0, 0), y=(0, 0), z=(0, 0),
             deform=True, hinge=None):
        h, t = self.p(head), self.p(tail)
        d = np.subtract(t, h) / np.linalg.norm(np.subtract(t, h))
        if hinge is None and flex is not None:
            f = np.asarray(flex, float) - d * (np.asarray(flex, float) @ d)
            if np.linalg.norm(f) < 0.2:  # flexion nearly along the bone: fall back to up
                f = np.asarray(_UP) - d * (np.asarray(_UP) @ d)
            hinge = np.cross(d, f)
        if hinge is None:
            hinge = (1.0, 0.0, 0.0) if abs(d[0]) < 0.9 else (0.0, 0.0, 1.0)
        roll = roll_for_x_axis(h, t, hinge)
        self.bones.append({"name": name, "parent": parent, "head_m": h, "tail_m": t,
                           "roll_rad": round(roll, 9) + 0.0, "deform": deform,
                           "dof_limits_deg": {"x": list(x), "y": list(y), "z": list(z)}})
        return name

    def root(self):
        self.bone("root", None, (0, 0, 0), (0, 0.06, 0), deform=False,
                  x=(-180, 180), y=(-180, 180), z=(-180, 180), hinge=(1, 0, 0))

    def chain(self, cid, kind, bones, pole=None, roll=None):
        row = {"id": cid, "kind": kind, "bones": list(bones)}
        if pole is not None:
            row["ik_pole_hint"] = list(pole)
        if roll is not None:
            row["foot_roll"] = roll
        self.chains.append(row)

    def socket(self, name, bone, offset=(0, 0, 0)):
        M = list(_IDENTITY16)
        M[3], M[7], M[11] = self.p(offset)
        self.sockets[name] = {"bone": bone, "matrix_4x4": M}

    def foot_helpers(self, side, parent, x, ball_y, heel_y, width):
        roll = {}
        for key, pos in (("heel", (x, heel_y, 0.0)), ("ball", (x, ball_y, 0.0)),
                         ("toe", (x, ball_y - 0.035, 0.0)),
                         ("bank_in", (x - math.copysign(width, x), ball_y, 0.0)),
                         ("bank_out", (x + math.copysign(width, x), ball_y, 0.0))):
            name = f"{key}_pivot.{side}"
            self.bone(name, parent, pos, (pos[0], pos[1] - 0.02, pos[2]), deform=False, hinge=(1, 0, 0),
                      x=(-60, 90), z=(-30, 30))
            roll[key] = name
        return roll


_BIPED_SIDES = (("L", 1.0), ("R", -1.0))


def _biped(b: _Builder):
    b.root()
    b.bone("pelvis", "root", (0, 0, 0.530), (0, 0, 0.585), flex=_FWD, x=(-30, 30), y=(-45, 45), z=(-25, 25))
    b.bone("spine_01", "pelvis", (0, 0, 0.585), (0, 0.004, 0.655), flex=_FWD, x=(-20, 40), y=(-25, 25), z=(-25, 25))
    b.bone("spine_02", "spine_01", (0, 0.004, 0.655), (0, 0.006, 0.720), flex=_FWD, x=(-20, 30), y=(-20, 20), z=(-20, 20))
    b.bone("chest", "spine_02", (0, 0.006, 0.720), (0, 0.002, 0.818), flex=_FWD, x=(-15, 25), y=(-20, 20), z=(-15, 15))
    b.bone("neck", "chest", (0, 0.002, 0.818), (0, -0.004, 0.868), flex=_FWD, x=(-30, 40), y=(-45, 45), z=(-25, 25))
    b.bone("head", "neck", (0, -0.004, 0.868), (0, -0.004, 1.0), flex=_FWD, x=(-30, 35), y=(-45, 45), z=(-25, 25))
    b.socket("head_top", "head", (0, 0.132, 0))
    b.socket("back", "chest", (0, 0.05, 0.085))
    b.socket("hip", "pelvis", (0.09, 0, 0))
    for side, k in _BIPED_SIDES:
        b.bone(f"clavicle.{side}", "chest", (0.018 * k, 0, 0.805), (0.105 * k, 0.004, 0.802),
               flex=_UP, x=(-10, 40), y=(-10, 10), z=(-30, 30))
        ua = b.bone(f"upper_arm.{side}", f"clavicle.{side}", (0.105 * k, 0.004, 0.802), (0.215 * k, 0.012, 0.645),
                    flex=_FWD, x=(-60, 170), y=(-90, 90), z=(-150, 150))
        fa = b.bone(f"forearm.{side}", ua, (0.215 * k, 0.012, 0.645), (0.300 * k, 0.002, 0.495),
                    flex=_FWD, x=(-2, 150), y=(-90, 90), z=(-5, 5))
        ha = b.bone(f"hand.{side}", fa, (0.300 * k, 0.002, 0.495), (0.335 * k, -0.004, 0.430),
                    flex=_FWD, x=(-80, 80), y=(-30, 30), z=(-35, 35))
        b.twists.append({"parent": fa, "child": ha, "segments": 2, "axis": "Y"})
        b.chain(f"arm_{side.lower()}", "arm", [ua, fa, ha], pole=(0, 1, 0))
        b.socket("hand_" + side.lower(), ha, (0, 0.035, 0))
        th = b.bone(f"thigh.{side}", "pelvis", (0.055 * k, 0, 0.522), (0.057 * k, -0.008, 0.285),
                    flex=_FWD, x=(-30, 125), y=(-45, 45), z=(-45, 45))
        sh = b.bone(f"shin.{side}", th, (0.057 * k, -0.008, 0.285), (0.060 * k, 0.008, 0.045),
                    flex=_BACK, x=(-2, 155), y=(-10, 10), z=(-5, 5))
        ft = b.bone(f"foot.{side}", sh, (0.060 * k, 0.008, 0.045), (0.062 * k, -0.072, 0.012),
                    flex=_UP, x=(-55, 35), y=(-20, 20), z=(-30, 30))
        b.bone(f"toe.{side}", ft, (0.062 * k, -0.072, 0.012), (0.063 * k, -0.115, 0.012),
               flex=_UP, x=(-30, 60), z=(-10, 10))
        roll = b.foot_helpers(side, ft, 0.061 * k, -0.072, 0.040, 0.028)
        b.chain(f"leg_{side.lower()}", "leg", [th, sh, ft], pole=(0, -1, 0), roll=roll)


def _quadruped(b: _Builder):
    # scale = height at the withers
    b.root()
    b.bone("pelvis", "root", (0, 0.50, 0.90), (0, 0.30, 0.91), flex=_UP, x=(-20, 20), y=(-20, 20), z=(-20, 20))
    b.bone("spine_01", "pelvis", (0, 0.30, 0.91), (0, 0.02, 0.90), flex=_UP, x=(-25, 25), y=(-20, 20), z=(-20, 20))
    b.bone("chest", "spine_01", (0, 0.02, 0.90), (0, -0.40, 0.90), flex=_UP, x=(-20, 20), y=(-20, 20), z=(-20, 20))
    b.bone("neck", "chest", (0, -0.40, 0.90), (0, -0.60, 1.10), flex=_UP, x=(-50, 50), y=(-45, 45), z=(-45, 45))
    b.bone("head", "neck", (0, -0.60, 1.10), (0, -0.86, 1.08), flex=_UP, x=(-40, 45), y=(-30, 30), z=(-40, 40))
    b.bone("jaw", "head", (0, -0.66, 1.03), (0, -0.84, 1.00), flex=(0, 0, -1), x=(0, 40))
    parent = "pelvis"
    tail = [(0, 0.50, 0.92), (0, 0.68, 0.93), (0, 0.84, 0.90), (0, 0.99, 0.84)]
    names = []
    for i in range(3):
        parent = b.bone(f"tail_{i + 1:02d}", parent, tail[i], tail[i + 1], flex=_UP,
                        x=(-60, 80), y=(-20, 20), z=(-60, 60))
        names.append(parent)
    b.chain("tail", "tentacle", names)
    b.socket("back", "spine_01", (0, 0.14, 0.12))
    b.socket("mouth", "jaw", (0, 0.14, 0))
    for side, k in _BIPED_SIDES:
        x = 0.14 * k
        sc = b.bone(f"scapula.{side}", "chest", (0.10 * k, -0.30, 0.86), (x, -0.36, 0.66), flex=_FWD, x=(-25, 25))
        ua = b.bone(f"front_upper.{side}", sc, (x, -0.36, 0.66), (x, -0.27, 0.45),
                    flex=_FWD, x=(-90, 90), y=(-10, 10), z=(-20, 20))
        la = b.bone(f"front_lower.{side}", ua, (x, -0.27, 0.45), (x, -0.34, 0.10),
                    flex=_FWD, x=(-35, 120), z=(-5, 5))
        pw = b.bone(f"front_paw.{side}", la, (x, -0.34, 0.10), (x, -0.45, 0.015), flex=_BACK, x=(-40, 90))
        roll = b.foot_helpers("f" + side, pw, x, -0.42, -0.33, 0.05)
        b.chain(f"leg_front_{side.lower()}", "leg", [ua, la, pw], pole=(0, 1, 0), roll=roll)
        th = b.bone(f"thigh.{side}", "pelvis", (x, 0.46, 0.84), (x, 0.32, 0.55),
                    flex=_FWD, x=(-60, 90), y=(-10, 10), z=(-20, 20))
        sk = b.bone(f"shank.{side}", th, (x, 0.32, 0.55), (x, 0.52, 0.28),
                    flex=_BACK, x=(-55, 100), z=(-5, 5))
        mt = b.bone(f"metatarsus.{side}", sk, (x, 0.52, 0.28), (x, 0.48, 0.07),
                    flex=_FWD, x=(-60, 60), z=(-5, 5))
        rp = b.bone(f"rear_paw.{side}", mt, (x, 0.48, 0.07), (x, 0.37, 0.015), flex=_BACK, x=(-60, 90))
        roll = b.foot_helpers("r" + side, rp, x, 0.40, 0.49, 0.05)
        b.chain(f"leg_rear_{side.lower()}", "leg", [th, sk, mt, rp], pole=(0, -1, 0), roll=roll)


def _winged(b: _Builder):
    # scale = wingspan
    b.root()
    b.bone("pelvis", "root", (0, 0.06, 0.18), (0, 0.00, 0.20), flex=_UP, x=(-20, 20), y=(-15, 15), z=(-20, 20))
    b.bone("chest", "pelvis", (0, 0.00, 0.20), (0, -0.08, 0.22), flex=_UP, x=(-20, 20), y=(-15, 15), z=(-20, 20))
    b.bone("neck", "chest", (0, -0.08, 0.22), (0, -0.14, 0.28), flex=_UP, x=(-60, 60), y=(-60, 60), z=(-45, 45))
    b.bone("head", "neck", (0, -0.14, 0.28), (0, -0.20, 0.28), flex=_UP, x=(-45, 45), y=(-45, 45), z=(-45, 45))
    b.bone("tail_01", "pelvis", (0, 0.06, 0.18), (0, 0.16, 0.16), flex=_UP, x=(-40, 40), z=(-30, 30))
    b.bone("tail_02", "tail_01", (0, 0.16, 0.16), (0, 0.24, 0.14), flex=_UP, x=(-40, 40), z=(-30, 30))
    b.chain("tail", "tentacle", ["tail_01", "tail_02"])
    b.socket("back", "chest", (0, 0.04, 0.05))
    for side, k in _BIPED_SIDES:
        # Positive X raises the wing (upstroke); the elbow folds backwards.
        wu = b.bone(f"wing_upper.{side}", "chest", (0.040 * k, -0.04, 0.23), (0.180 * k, -0.01, 0.23),
                    flex=_UP, x=(-70, 100), y=(-40, 40), z=(-60, 30))
        wf = b.bone(f"wing_fore.{side}", wu, (0.180 * k, -0.01, 0.23), (0.340 * k, -0.04, 0.23),
                    flex=_BACK, x=(-10, 140), y=(-30, 30), z=(-10, 10))
        wh = b.bone(f"wing_hand.{side}", wf, (0.340 * k, -0.04, 0.23), (0.500 * k, -0.01, 0.23),
                    flex=_BACK, x=(-20, 110), y=(-30, 30), z=(-20, 20))
        b.twists.append({"parent": wf, "child": wh, "segments": 2, "axis": "Y"})
        b.chain(f"wing_{side.lower()}", "wing", [wu, wf, wh], pole=(0, 1, 0))
        b.socket("wingtip_" + side.lower(), wh, (0, 0.16, 0))
        th = b.bone(f"thigh.{side}", "pelvis", (0.035 * k, 0.04, 0.17), (0.040 * k, 0.00, 0.11),
                    flex=_FWD, x=(-60, 90), z=(-20, 20))
        sk = b.bone(f"shank.{side}", th, (0.040 * k, 0.00, 0.11), (0.040 * k, 0.04, 0.03),
                    flex=_BACK, x=(-5, 120))
        ft = b.bone(f"foot.{side}", sk, (0.040 * k, 0.04, 0.03), (0.040 * k, -0.02, 0.008), flex=_UP, x=(-60, 60))
        roll = b.foot_helpers(side, ft, 0.040 * k, -0.01, 0.035, 0.015)
        b.chain(f"leg_{side.lower()}", "leg", [th, sk, ft], pole=(0, -1, 0), roll=roll)


def _multi_limb(b: _Builder):
    # scale = leg span tip to tip (hexapod)
    b.root()
    b.bone("thorax", "root", (0, 0.04, 0.16), (0, -0.08, 0.17), flex=_UP, x=(-20, 20), y=(-20, 20), z=(-30, 30))
    b.bone("head", "thorax", (0, -0.08, 0.17), (0, -0.20, 0.17), flex=_UP, x=(-30, 30), y=(-30, 30), z=(-45, 45))
    b.bone("abdomen", "thorax", (0, 0.04, 0.16), (0, 0.24, 0.18), flex=_UP, x=(-30, 30), z=(-20, 20))
    for side, k in _BIPED_SIDES:
        for i, (y0, dy) in enumerate(((-0.05, -0.20), (0.00, 0.01), (0.05, 0.22)), 1):
            tag = f"{i}.{side}"
            cx = b.bone(f"coxa_{tag}", "thorax", (0.05 * k, y0, 0.16), (0.14 * k, y0 + dy * 0.35, 0.18),
                        flex=_UP, x=(-30, 30), y=(-10, 10), z=(-45, 45))
            fe = b.bone(f"femur_{tag}", cx, (0.14 * k, y0 + dy * 0.35, 0.18), (0.29 * k, y0 + dy * 0.7, 0.24),
                        flex=_UP, x=(-70, 60), z=(-10, 10))
            ti = b.bone(f"tibia_{tag}", fe, (0.29 * k, y0 + dy * 0.7, 0.24), (0.40 * k, y0 + dy, 0.0),
                        flex=_UP, x=(-60, 80), z=(-10, 10))
            b.chain(f"leg_{i}_{side.lower()}", "leg", [cx, fe, ti], pole=(0, 0, 1))


def _vehicle(b: _Builder):
    # scale = overall length
    b.root()
    b.bone("chassis", "root", (0, 0.0, 0.14), (0, -0.20, 0.14), hinge=(1, 0, 0), x=(-15, 15), y=(-15, 15), z=(-180, 180))
    for tag, y in (("front", -0.31), ("rear", 0.31)):
        for side, k in _BIPED_SIDES:
            parent = "chassis"
            if tag == "front":
                # Steering about world Z: the knuckle points up so its Y axis is vertical.
                parent = b.bone(f"knuckle_{tag}.{side}", "chassis", (0.165 * k, y, 0.075), (0.165 * k, y, 0.125),
                                hinge=(1, 0, 0), y=(-40, 40), deform=False)
            wheel = b.bone(f"wheel_{tag}.{side}", parent, (0.165 * k, y, 0.075), (0.225 * k, y, 0.075),
                           hinge=(0, 0, 1), y=(-360, 360))
            b.chain(f"wheel_{tag}_{side.lower()}", "wheel", [wheel])
    for side, k in _BIPED_SIDES:
        b.bone(f"door.{side}", "chassis", (0.205 * k, -0.14, 0.17), (0.205 * k, -0.14, 0.26),
               hinge=(1, 0, 0), y=(-75 if k < 0 else 0, 0 if k < 0 else 75))
    b.socket("driver_seat", "chassis", (0.08, 0.02, 0.05))
    b.socket("roof", "chassis", (0, 0, 0.24))


def _mechanical(b: _Builder):
    # scale = overall reach
    b.root()
    b.bone("pedestal", "root", (0, 0, 0), (0, 0, 0.14), hinge=(1, 0, 0))
    b.bone("turret", "pedestal", (0, 0, 0.14), (0, 0, 0.22), hinge=(1, 0, 0), y=(-180, 180))
    boom = b.bone("boom", "turret", (0, 0, 0.22), (0, -0.04, 0.55), flex=_FWD, x=(-60, 90))
    stick = b.bone("stick", boom, (0, -0.04, 0.55), (0, -0.40, 0.55), flex=(0, 0, -1), x=(-90, 100))
    wrist = b.bone("wrist", stick, (0, -0.40, 0.55), (0, -0.52, 0.55), flex=(0, 0, -1), x=(-110, 110), y=(-180, 180))
    for side, k in _BIPED_SIDES:
        b.bone(f"jaw.{side}", wrist, (0.02 * k, -0.52, 0.55), (0.03 * k, -0.62, 0.55),
               hinge=(0, 0, k), x=(-5, 35))
    b.chain("arm", "arm", [boom, stick, wrist], pole=(0, 0, 1))
    cyl = b.bone("piston_cylinder", "turret", (0, -0.07, 0.19), (0, -0.075, 0.33), flex=_FWD, x=(-60, 60))
    rod = b.bone("piston_rod", cyl, (0, -0.075, 0.33), (0, -0.08, 0.45), flex=_FWD)
    b.chain("lift_piston", "piston", [cyl, rod])
    b.socket("tool", wrist, (0, 0.12, 0))


def _hybrid_2d(b: _Builder):
    # A flat puppet in the XZ plane: every joint turns about world Y only.
    b.root()

    def flat(name, parent, head, tail, lim=(-180, 180)):
        return b.bone(name, parent, head, tail, hinge=(0, 1, 0), x=lim)

    flat("pelvis", "root", (0, 0, 0.45), (0, 0, 0.52), (-30, 30))
    flat("torso", "pelvis", (0, 0, 0.52), (0, 0, 0.78), (-30, 30))
    flat("head", "torso", (0, 0, 0.78), (0, 0, 1.0), (-45, 45))
    for side, k in _BIPED_SIDES:
        ua = flat(f"upper_arm.{side}", "torso", (0.09 * k, 0, 0.74), (0.20 * k, 0, 0.60))
        fa = flat(f"forearm.{side}", ua, (0.20 * k, 0, 0.60), (0.28 * k, 0, 0.47), (-150, 150))
        b.chain(f"arm_{side.lower()}", "arm", [ua, fa], pole=(k, 0, 0))
        th = flat(f"thigh.{side}", "pelvis", (0.05 * k, 0, 0.45), (0.06 * k, 0, 0.24), (-90, 90))
        sh = flat(f"shin.{side}", th, (0.06 * k, 0, 0.24), (0.065 * k, 0, 0.02), (-150, 150))
        b.chain(f"leg_{side.lower()}", "leg", [th, sh], pole=(k, 0, 0))
        b.socket("hand_" + side.lower(), fa, (0, 0.13, 0))


_PRESETS = {"biped": _biped, "quadruped": _quadruped, "winged": _winged, "multi_limb": _multi_limb,
            "vehicle": _vehicle, "mechanical": _mechanical, "hybrid_2d": _hybrid_2d}
_FACE_DEFAULT = {"biped": "anatomical_3d", "quadruped": "anatomical_3d", "winged": "none", "multi_limb": "none",
                 "vehicle": "none", "mechanical": "none", "hybrid_2d": "planar_2d"}


def preset_template(archetype: str, height_or_span_m: float, rig_id: str | None = None) -> dict[str, Any]:
    """A valid starting profile.

    The size means: standing height (biped, hybrid_2d), withers height
    (quadruped), wingspan (winged), leg span (multi_limb), length (vehicle),
    reach (mechanical). Edit proportions to match the actual character.
    """
    need(archetype in ARCHETYPES, f"archetype must be one of {ARCHETYPES}")
    need(finite(height_or_span_m) and 0.01 <= height_or_span_m <= 200, "size must be 0.01..200 m")
    b = _Builder(float(height_or_span_m))
    _PRESETS[archetype](b)
    profile = {"schema": SCHEMA, "rig_id": rig_id or f"{archetype}_preset", "archetype": archetype,
               "units": "metres", "up": "Z", "scale_m": float(height_or_span_m), "bones": b.bones,
               "twist_chains": b.twists, "limb_chains": b.chains, "sockets": b.sockets,
               "face_rig": {"mode": _FACE_DEFAULT[archetype], "spec_ref": None}}
    return validate_profile(profile)


def limb_chain(profile: dict[str, Any], chain_id: str) -> dict[str, Any]:
    found = [c for c in profile.get("limb_chains", []) if c["id"] == chain_id]
    need(found, f"profile {profile['rig_id']} has no limb chain {chain_id!r}")
    return copy.deepcopy(found[0])


def chain_effector(chain: dict[str, Any]) -> tuple[list[str], str, str]:
    """``(solved_bones, effector_bone, "head_m"|"tail_m")`` for a limb chain.

    A hand or a rolling foot is carried by the chain, not solved: the target is its
    head (wrist, ankle). Every other limb solves all bones to the last tip.
    """
    bones = list(chain["bones"])
    if len(bones) >= 3 and (chain["kind"] == "arm" or "foot_roll" in chain):
        return bones[:-1], bones[-1], "head_m"
    return bones, bones[-1], "tail_m"


def deform_bones(profile: dict[str, Any]) -> list[str]:
    return [b["name"] for b in profile["bones"] if b["deform"]]


def blender_names(profile: dict[str, Any]) -> dict[str, str]:
    """Profile bone name -> armature bone name (``DEF_`` deforming, ``MCH_`` helpers)."""
    helpers = {n for c in profile.get("limb_chains", []) for n in c.get("foot_roll", {}).values()}
    out = {}
    for b in profile["bones"]:
        n = b["name"]
        out[n] = "DEF_" + n if b["deform"] else ("MCH_" + n if n in helpers else n)
    return out


# ---------------------------------------------------------------------------
# Blender
# ---------------------------------------------------------------------------

def build_armature(profile: dict[str, Any], collection: Any, *, name: str | None = None,
                   controls: bool = True) -> Any:
    """Create the armature, twist helpers, roll pivots, controls, sockets and DOF limits.

    ``controls=False`` builds only deform/structural bones with no constraints or
    drivers, the form expected by game-engine export and the native registry.
    """
    import bpy
    from mathutils import Matrix, Vector

    validate_profile(profile)
    names = blender_names(profile)
    bones = bone_map(profile)
    base = name or profile["rig_id"]
    data = bpy.data.armatures.new(base)
    arm = bpy.data.objects.new(base, data)
    collection.objects.link(arm)
    view = bpy.context.view_layer
    view.update()  # a fresh link is not listed until the view layer syncs
    if arm.name not in view.objects:  # target collection is excluded or unlinked
        bpy.context.scene.collection.objects.link(arm)
    view.objects.active = arm
    for o in view.objects:
        o.select_set(o is arm)
    bpy.ops.object.mode_set(mode="EDIT")
    edit = data.edit_bones

    def add(bname, head, tail, roll, parent=None, deform=False):
        eb = edit.new(bname)
        eb.head, eb.tail, eb.roll, eb.use_deform = Vector(head), Vector(tail), roll, deform
        if parent is not None:
            eb.parent = edit[parent]
        eb.use_connect = False
        return eb

    for b in parent_first(profile):
        add(names[b["name"]], b["head_m"], b["tail_m"], b["roll_rad"],
            names[b["parent"]] if b["parent"] else None, b["deform"])

    twists = []
    for row in profile.get("twist_chains", []):
        p = bones[row["parent"]]
        h, t = Vector(p["head_m"]), Vector(p["tail_m"])
        n = row["segments"]
        for i in range(n):
            tw = f"DEF_{row['parent']}_twist_{i + 1:02d}"
            add(tw, h.lerp(t, i / n), h.lerp(t, (i + 1) / n), p["roll_rad"], names[row["parent"]], True)
            twists.append((tw, names[row["child"]], row["axis"], (i + 1) / n))

    control_rows = []
    size = profile["scale_m"]
    if controls:
        for chain in profile.get("limb_chains", []):
            if chain["kind"] not in ("arm", "leg", "wing") or len(chain["bones"]) < 2:
                continue
            solved, end_name, point = chain_effector(chain)
            target = bones[end_name][point]
            ctrl = "CTRL_ik_" + chain["id"]
            add(ctrl, target, Vector(target) + Vector((0, 0, 0.05 * size)), 0.0)
            pole = None
            if "ik_pole_hint" in chain:
                mid = Vector(bones[solved[-1]]["head_m"])
                pole = "CTRL_pole_" + chain["id"]
                at = mid + Vector(chain["ik_pole_hint"]).normalized() * 0.25 * size
                add(pole, at, at + Vector((0, 0, 0.03 * size)), 0.0)
            roll_bones = None
            if "foot_roll" in chain:
                pivots = chain["foot_roll"]
                parent = ctrl
                roll_bones = {}
                for key in ("heel", "bank_out", "bank_in", "toe", "ball"):
                    at = Vector(bones[pivots[key]]["head_m"])
                    mch = f"MCH_roll_{key}_{chain['id']}"
                    add(mch, at, at + Vector((0, -0.02 * size, 0)), 0.0, parent)
                    roll_bones[key] = mch
                    parent = mch
                add("MCH_ik_" + chain["id"], target, Vector(target) + Vector((0, 0, 0.03 * size)), 0.0, parent)
            control_rows.append((chain, ctrl, pole, names[solved[-1]], len(solved), roll_bones))

    bpy.ops.object.mode_set(mode="OBJECT")

    for b in profile["bones"]:
        pb = arm.pose.bones[names[b["name"]]]
        pb.rotation_mode = "QUATERNION"
        pb["studio_profile_bone"] = b["name"]
        if not controls:
            continue
        limits = b["dof_limits_deg"]
        if all(limits[a][0] <= -180 and limits[a][1] >= 180 for a in "xyz") or not b["deform"]:
            continue
        c = pb.constraints.new("LIMIT_ROTATION")
        c.name = "studio_dof"
        c.owner_space = "LOCAL"
        c.euler_order = "AUTO"
        for a in "xyz":
            setattr(c, "use_limit_" + a, True)
            setattr(c, "min_" + a, math.radians(limits[a][0]))
            setattr(c, "max_" + a, math.radians(limits[a][1]))

    # Twist bones take a fraction of the child's twist (swing-twist decomposition).
    for tw, child, axis, share in twists:
        pb = arm.pose.bones[tw]
        pb.rotation_mode = "XYZ"
        index = "XYZ".index(axis)
        curve = pb.driver_add("rotation_euler", index)
        drv = curve.driver
        drv.type = "SCRIPTED"
        var = drv.variables.new()
        var.name = "twist"
        var.type = "TRANSFORMS"
        target = var.targets[0]
        target.id = arm
        target.bone_target = child
        target.transform_type = "ROT_" + axis
        target.rotation_mode = "SWING_TWIST_" + axis
        target.transform_space = "LOCAL_SPACE"
        drv.expression = f"twist*{share:.6f}"

    for chain, ctrl, pole, last, count, roll_bones in control_rows:
        pb = arm.pose.bones[last]
        ik = pb.constraints.new("IK")
        ik.name = "studio_ik"
        ik.target = arm
        ik.subtarget = "MCH_ik_" + chain["id"] if roll_bones else ctrl
        ik.chain_count = count
        ik.use_tail = True
        ik.influence = 0.0  # opt-in: baked FK performance stays authoritative
        if pole:
            ik.pole_target = arm
            ik.pole_subtarget = pole
        if roll_bones:
            handle = arm.pose.bones[ctrl]
            handle["roll"] = 0.0
            ui = handle.id_properties_ui("roll")
            ui.update(min=-60.0, max=90.0, description="Foot roll in degrees: heel<0<ball<30<toe")
            exprs = {"heel": "radians(min(roll, 0))", "ball": "radians(max(min(roll, 30), 0))",
                     "toe": "radians(max(roll - 30, 0))"}
            for key, expr in exprs.items():
                pivot = arm.pose.bones[roll_bones[key]]
                pivot.rotation_mode = "XYZ"
                curve = pivot.driver_add("rotation_euler", 0)
                drv = curve.driver
                drv.type = "SCRIPTED"
                var = drv.variables.new()
                var.name = "roll"
                var.type = "SINGLE_PROP"
                var.targets[0].id = arm
                var.targets[0].data_path = f'pose.bones["{ctrl}"]["roll"]'
                drv.expression = expr

    for sname, row in profile.get("sockets", {}).items():
        empty = bpy.data.objects.new(f"SOCKET_{sname}", None)
        collection.objects.link(empty)
        empty.empty_display_size = 0.03 * size
        bone = data.bones[names[row["bone"]]]
        empty.parent = arm
        empty.parent_type = "BONE"
        empty.parent_bone = bone.name
        empty.matrix_parent_inverse = Matrix.Identity(4)
        local = Matrix([row["matrix_4x4"][i:i + 4] for i in (0, 4, 8, 12)])
        empty.matrix_basis = Matrix.Translation((0.0, -bone.length, 0.0)) @ local
        empty["studio_socket"] = sname

    arm["studio_rig_profile"] = profile["rig_id"]
    arm["studio_rig_profile_json"] = json.dumps(profile, sort_keys=True)   # IK and weight shift need the bones
    arm["studio_rig_archetype"] = profile["archetype"]
    view.update()
    return arm


def qualify_interop(arm_obj: Any, mesh_objs: list[Any], fmt: str = "glb",
                    tmp_dir: str | Path | None = None, *, rest_tol_m: float = 1e-4,
                    weight_tol: float = 1e-5) -> dict[str, Any]:
    """Export to GLB/FBX, re-import, and prove units, axes, weights and rest shape survive.

    Raises ``SchemaError`` on the first violation; returns the measurements otherwise.
    """
    import tempfile

    import bpy
    from mathutils.kdtree import KDTree

    need(fmt in ("glb", "fbx"), "fmt must be glb or fbx")
    need(mesh_objs and all(o.type == "MESH" for o in mesh_objs) and arm_obj.type == "ARMATURE",
         "qualify_interop needs one armature and at least one mesh")
    view = bpy.context.view_layer
    deform = {b.name for b in arm_obj.data.bones if b.use_deform}
    influences = 4
    for o in mesh_objs:
        groups = {g.index: g.name for g in o.vertex_groups}
        for v in o.data.vertices:
            weights = [g.weight for g in v.groups if groups.get(g.group) in deform and g.weight > 0]
            need(abs(sum(weights) - 1.0) <= weight_tol, f"{o.name} vertex {v.index}: weights sum to {sum(weights):.8f}")
            influences = max(influences, len(weights))

    def rest_points(objects, armature):
        old = armature.data.pose_position
        armature.data.pose_position = "REST"
        view.update()
        dg = bpy.context.evaluated_depsgraph_get()
        points = []
        for o in objects:
            ev = o.evaluated_get(dg)
            mesh = ev.to_mesh()
            points += [tuple(ev.matrix_world @ v.co) for v in mesh.vertices]
            ev.to_mesh_clear()
        armature.data.pose_position = old
        view.update()
        return points

    before = rest_points(mesh_objs, arm_obj)
    own_tmp = tempfile.TemporaryDirectory() if tmp_dir is None else None
    folder = Path(own_tmp.name if own_tmp else tmp_dir)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"interop.{fmt}"
    selected = [o for o in view.objects if o.select_get()]
    active = view.objects.active
    for o in view.objects:
        o.select_set(o is arm_obj or o in mesh_objs)
    view.objects.active = arm_obj
    existing_objects = set(bpy.data.objects)
    existing_actions = set(bpy.data.actions)
    try:
        if fmt == "glb":
            bpy.ops.export_scene.gltf(filepath=str(path), export_format="GLB", use_selection=True,
                                      export_skins=True, export_animations=False, export_yup=True,
                                      export_influence_nb=influences, export_apply=False,
                                      export_def_bones=False, export_rest_position_armature=True)
            bpy.ops.import_scene.gltf(filepath=str(path))
        else:
            bpy.ops.export_scene.fbx(filepath=str(path), use_selection=True, add_leaf_bones=False,
                                     bake_anim=False, apply_unit_scale=True, axis_forward="-Z", axis_up="Y",
                                     object_types={"ARMATURE", "MESH"}, use_mesh_modifiers=False)
            bpy.ops.import_scene.fbx(filepath=str(path), use_anim=False)
        imported = [o for o in bpy.data.objects if o not in existing_objects]
        arms = [o for o in imported if o.type == "ARMATURE"]
        meshes = [o for o in imported if o.type == "MESH" and any(m.type == "ARMATURE" for m in o.modifiers)]
        need(len(arms) == 1 and len(meshes) == len(mesh_objs),
             f"{fmt} re-import produced {len(arms)} armatures and {len(meshes)} skinned meshes")
        imp = arms[0]
        imp_deform = {b.name for b in imp.data.bones}
        missing = sorted(deform - imp_deform)
        need(not missing, f"{fmt} re-import lost deform bones: {missing[:6]}")
        worst_sum = 0.0
        for o in meshes:
            groups = {g.index: g.name for g in o.vertex_groups}
            for v in o.data.vertices:
                total = sum(g.weight for g in v.groups if groups.get(g.group) in imp_deform)
                worst_sum = max(worst_sum, abs(total - 1.0))
        need(worst_sum <= weight_tol, f"{fmt} re-import weight sum error {worst_sum:.2e}")
        after = rest_points(meshes, imp)

        def farthest(src, dst):
            tree = KDTree(len(dst))
            for i, p in enumerate(dst):
                tree.insert(p, i)
            tree.balance()
            return max(tree.find(p)[2] for p in src)

        error = max(farthest(before, after), farthest(after, before))
        need(error <= rest_tol_m, f"{fmt} re-import moved rest geometry by {error:.6f} m (Z-up metres required)")
        report = {"format": fmt, "bytes": path.stat().st_size, "rest_vertex_error_m": error,
                  "max_weight_sum_error": worst_sum, "influences": influences,
                  "deform_bones": len(deform), "meshes": len(meshes), "up": "Z", "units": "metres"}
    finally:
        for o in [o for o in bpy.data.objects if o not in existing_objects]:
            bpy.data.objects.remove(o, do_unlink=True)
        for a in [a for a in bpy.data.actions if a not in existing_actions]:
            bpy.data.actions.remove(a)
        view.update()  # drop the removed import from the view layer before reselecting
        for o in view.objects:
            o.select_set(o in selected)
        view.objects.active = active
        if own_tmp:
            own_tmp.cleanup()
    return report
