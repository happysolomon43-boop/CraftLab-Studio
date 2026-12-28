"""Carry the world across a cut: capture a shot's end state, re-apply it to the next.

The record is ``state-delta/v1``, owned and validated by
:mod:`world_engine.kits_and_assembly`. This module only reads and writes Blender
scenes; importing it needs neither ``bpy`` nor ``roblox_adapter``.

Entities are found by custom properties, so they survive linking and overrides:

======================  =====================================================
``studio_entity_id``    transform channel (``studio_entity_kind``:
                        actor | prop | kit | door; ``studio_cadence``)
``studio_joint_id``     hinge (``studio_joint_axis``, ``_closed_deg``,
                        ``_open_deg``, optional ``_rest_quat``)
``studio_state_tag``    prop state (``studio_damaged_frac``); children tagged
                        ``studio_variant_state`` are the variants
``studio_light_id``     light (``studio_full_energy``, required, is level 1.0)
``studio_decal_id``     decal (``studio_surface_id``, ``studio_decal_material``)
``studio_residue_id``   debris or cloth left behind (``studio_residue_kind``)
``studio_deform_id``    armature pose or mesh shape carried over
======================  =====================================================

An explicit ``assembly`` dict adds to or replaces discovery. Frames are Blender
scene frames; the record stores the shot-local ``end_frame``. Every value that is
applied is read back and checked, and a mismatch raises :class:`ContinuityError`.
"""
from __future__ import annotations

import hashlib
import math
import os
import tempfile
from fractions import Fraction
from pathlib import Path
from typing import Any, Callable

from studio_core.io import IntegrityError, canonical_json_bytes, read_json_strict, safe_file, sha256_file
from studio_core.types import need, parse_fps, quat_conj, quat_dot, quat_mul, quat_normalize
from world_engine.kits_and_assembly import DELTA_SCHEMA, RESIDUE_KINDS, TRANSFORM_KINDS, validate_state_delta

POSITION_TOLERANCE_M = 1e-4
QUATERNION_DOT_MIN = 0.9999
ANGLE_TOLERANCE_RAD = 1e-3
HINGE_SWING_TOLERANCE_RAD = 2e-3
DECAL_OFFSET_M = 0.002
MESH_SCHEMA = "mesh-residue/v1"
DEFORM_SCHEMA = "deformation-state/v1"
AXES = {"x": (1.0, 0.0, 0.0), "y": (0.0, 1.0, 0.0), "z": (0.0, 0.0, 1.0)}
VARIANT_KEY = "studio_variant_state"
CARRIED_KEY = "studio_carried"


class ContinuityError(IntegrityError):
    """The next shot does not match the state the previous shot ended on."""


# ---------------------------------------------------------------------------
# Pure math
# ---------------------------------------------------------------------------

def _sub(a, b):
    return [x - y for x, y in zip(a, b)]


def _norm(a):
    return math.sqrt(sum(x * x for x in a))


def rotation_vector(q) -> list[float]:
    """Shortest-arc axis times angle (radians) of a unit quaternion."""
    w, x, y, z = q
    if w < 0:
        w, x, y, z = -w, -x, -y, -z
    sine = math.sqrt(x * x + y * y + z * z)
    if sine < 1e-12:
        return [2 * x, 2 * y, 2 * z]
    angle = 2 * math.atan2(sine, w)
    return [x / sine * angle, y / sine * angle, z / sine * angle]


def _backward(newer, older):
    """Second-order backward slope, or first-order across a discontinuity.

    ``newer`` and ``older`` are the last two per-second segment rates. An impact
    or dead stop on the final frame must not be extrapolated through: both
    change the rate by at least its own size, while free fall from rest never
    changes it by more than two thirds.
    """
    if older is None or _norm(_sub(newer, older)) > 0.75 * max(_norm(newer), _norm(older)):
        return list(newer)
    return [1.5 * a - 0.5 * b for a, b in zip(newer, older)]


def end_rates(positions, quaternions, dt: float) -> tuple[list[float], list[float]]:
    """``(velocity m/s, world angular velocity rad/s)`` from samples, newest first."""
    need(len(positions) == len(quaternions) and dt > 0, "rates need matching samples and a positive step")
    if len(positions) < 2:
        return [0.0] * 3, [0.0] * 3
    linear = [[v / dt for v in _sub(a, b)] for a, b in zip(positions, positions[1:])]
    angular = [[v / dt for v in rotation_vector(quat_mul(a, quat_conj(b)))]
               for a, b in zip(quaternions, quaternions[1:])]
    return (_backward(linear[0], linear[1] if len(linear) > 1 else None),
            _backward(angular[0], angular[1] if len(angular) > 1 else None))


def hinge_angle(local_quat, rest_quat, axis) -> tuple[float, float]:
    """``(twist about axis, off-axis swing)`` of a hinge relative to its rest pose."""
    q = quat_mul(quat_conj(rest_quat), local_quat)
    if q[0] < 0:
        q = [-v for v in q]
    projected = sum(a * b for a, b in zip(q[1:], axis))
    twist = quat_normalize([q[0], *(projected * a for a in axis)])
    swing = quat_mul(q, quat_conj(twist))
    return 2 * math.atan2(projected, q[0]), _norm(rotation_vector(swing))


def light_state(energy: float, full: float) -> tuple[str, float]:
    level = 0.0 if full <= 0 else min(max(energy / full, 0.0), 1.0)
    if level <= 1e-4:
        return "off", 0.0
    if level >= 1 - 1e-4:
        return "on", 1.0
    return "dim", level


# ---------------------------------------------------------------------------
# Binding
# ---------------------------------------------------------------------------

def _named(scene, name: str, label: str):
    obj = scene.objects.get(name) if isinstance(name, str) else None
    need(obj is not None, f"{label}: object {name!r} is not in the scene")
    return obj


def _claim(table: dict, key, value, label: str) -> None:
    need(isinstance(key, str) and key, f"{label} id must be a non-empty string")
    need(key not in table, f"two objects claim {label} {key!r}")
    table[key] = value


def _entity(obj, kind: str, cadence) -> dict:
    need(kind in TRANSFORM_KINDS, f"{obj.name}: entity kind is one of {TRANSFORM_KINDS}")
    need(type(cadence) is int and 1 <= cadence <= 8, f"{obj.name}: cadence is 1..8")
    return {"object": obj, "kind": kind, "cadence": cadence}


def _light(obj, full_energy) -> dict:
    need(obj.type == "LIGHT", f"{obj.name}: a tracked light must be a light object")
    # Never inferred from the current value: an animated or dimmed light would redefine "on".
    need(full_energy is not None, f"{obj.name}: declare studio_full_energy (the energy that means 'on')")
    full = float(full_energy)
    need(math.isfinite(full) and full > 0, f"{obj.name}: studio_full_energy must be positive")
    return {"object": obj, "full_energy": full}


def _joint(obj, axis, closed_deg, open_deg, rest) -> dict:
    need(str(axis).lower() in AXES, f"{obj.name}: joint axis is x, y or z")
    closed, opened = math.radians(float(closed_deg)), math.radians(float(open_deg))
    need(math.isfinite(closed) and math.isfinite(opened) and abs(opened - closed) > 1e-6,
         f"{obj.name}: closed and open angles must differ")
    rest = [float(v) for v in rest]
    need(len(rest) == 4 and abs(_norm(rest) - 1) < 1e-3, f"{obj.name}: rest quaternion must be unit length")
    return {"object": obj, "axis": AXES[str(axis).lower()], "closed": closed, "open": opened,
            "rest": quat_normalize(rest)}


def bind_assembly(scene, assembly: dict | None = None) -> dict[str, Any]:
    """Resolve every tracked thing in ``scene`` to live objects."""
    spec = dict(assembly or {})
    unknown = set(spec) - {"shot_id", "entities", "joints", "props", "lights", "decals", "residues", "deformations"}
    need(not unknown, f"unknown assembly fields: {sorted(unknown)}")
    out: dict[str, Any] = {name: {} for name in ("entities", "joints", "props", "lights", "decals",
                                                  "residues", "deformations")}
    out["shot_id"] = spec.get("shot_id") or scene.get("studio_shot_id") or scene.name

    for obj in sorted(scene.objects, key=lambda o: o.name):
        if VARIANT_KEY in obj.keys():
            continue  # variants belong to their prop
        entity = obj.get("studio_entity_id")
        if entity is not None:
            _claim(out["entities"], entity,
                   _entity(obj, obj.get("studio_entity_kind", "prop"), int(obj.get("studio_cadence", 1))), "entity")
        if obj.get("studio_joint_id") is not None:
            _claim(out["joints"], obj["studio_joint_id"],
                   _joint(obj, obj.get("studio_joint_axis", "z"), obj.get("studio_joint_closed_deg", 0.0),
                          obj.get("studio_joint_open_deg", 90.0),
                          obj.get("studio_joint_rest_quat", (1.0, 0.0, 0.0, 0.0))), "joint")
        if "studio_state_tag" in obj.keys():
            _claim(out["props"], obj.get("studio_prop_id") or entity or obj.name, obj, "prop")
        if obj.get("studio_light_id") is not None:
            _claim(out["lights"], obj["studio_light_id"], _light(obj, obj.get("studio_full_energy")), "light")
        if obj.get("studio_decal_id") is not None:
            _claim(out["decals"], obj["studio_decal_id"], obj, "decal")
        if obj.get("studio_residue_id") is not None:
            _claim(out["residues"], obj["studio_residue_id"],
                   {"object": obj, "kind": obj.get("studio_residue_kind", "debris")}, "residue")
        if obj.get("studio_deform_id") is not None:
            _claim(out["deformations"], obj["studio_deform_id"], obj, "deformation")

    for key, row in spec.get("entities", {}).items():
        out["entities"][key] = _entity(_named(scene, row["object"], key), row.get("kind", "prop"),
                                       row.get("cadence", 1))
    for key, row in spec.get("joints", {}).items():
        out["joints"][key] = _joint(_named(scene, row["object"], key), row.get("axis", "z"),
                                    row.get("closed_deg", 0.0), row.get("open_deg", 90.0),
                                    row.get("rest_quat", (1.0, 0.0, 0.0, 0.0)))
    for key, name in spec.get("props", {}).items():
        out["props"][key] = _named(scene, name, key)
    for key, row in spec.get("lights", {}).items():
        obj = _named(scene, row["object"], key)
        out["lights"][key] = _light(obj, row.get("full_energy", obj.get("studio_full_energy")))
    for key, name in spec.get("decals", {}).items():
        out["decals"][key] = _named(scene, name, key)
    for key, row in spec.get("residues", {}).items():
        out["residues"][key] = {"object": _named(scene, row["object"], key), "kind": row.get("kind", "debris")}
    for key, name in spec.get("deformations", {}).items():
        out["deformations"][key] = _named(scene, name, key)
    for key, row in out["residues"].items():
        need(row["kind"] in RESIDUE_KINDS, f"{key}: residue kind is one of {RESIDUE_KINDS}")
    return out


# ---------------------------------------------------------------------------
# Scene sampling
# ---------------------------------------------------------------------------

def _update():
    import bpy

    bpy.context.view_layer.update()


def _evaluated(obj):
    import bpy

    return obj.evaluated_get(bpy.context.evaluated_depsgraph_get())


def _world_pose(obj) -> tuple[list[float], list[float]]:
    location, rotation, _ = _evaluated(obj).matrix_world.decompose()
    quat = quat_normalize(list(rotation))
    if quat[0] < 0:
        quat = [-v for v in quat]
    return [float(v) for v in location], quat


def _local_quat(obj) -> list[float]:
    return quat_normalize(list(_evaluated(obj).matrix_basis.to_quaternion()))


def _hidden(obj) -> bool:
    return bool(_evaluated(obj).hide_render)


def _attached_to(obj, by_object: dict) -> str | None:
    holder = obj.get("studio_attached_to")
    if holder:
        return str(holder)
    for constraint in obj.constraints:
        if constraint.type == "CHILD_OF" and constraint.influence > 0.5 and not constraint.mute:
            if constraint.target in by_object:
                return by_object[constraint.target]
    parent = obj.parent
    while parent is not None and obj.parent_type == "BONE":
        if parent in by_object:
            return by_object[parent]
        parent = parent.parent
    return None


def _check_clock(scene, rate: Fraction) -> None:
    actual = scene.render.fps / scene.render.fps_base
    need(abs(actual - float(rate)) < 1e-4, f"scene runs at {actual:.6f} fps, the delta says {rate}")


def _world_mesh(obj) -> dict:
    evaluated = _evaluated(obj)
    mesh = evaluated.to_mesh()
    try:
        mesh.calc_loop_triangles()
        matrix = evaluated.matrix_world
        material = obj.active_material.name if obj.active_material else None
        return {"schema": MESH_SCHEMA, "material": material,
                "vertices": [[round(float(c), 7) for c in matrix @ v.co] for v in mesh.vertices],
                "faces": [list(t.vertices) for t in mesh.loop_triangles]}
    finally:
        evaluated.to_mesh_clear()


def _deformation(obj) -> dict:
    if obj.type == "ARMATURE":
        bones = {}
        for bone in _evaluated(obj).pose.bones:
            location, rotation, scale = bone.matrix_basis.decompose()
            bones[bone.name] = {"location": [round(float(v), 7) for v in location],
                                "rotation_quaternion": [round(float(v), 8) for v in rotation],
                                "scale": [round(float(v), 7) for v in scale]}
        return {"schema": DEFORM_SCHEMA, "type": "armature", "bones": bones}
    need(obj.type == "MESH", f"{obj.name}: only armatures and meshes carry a deformation")
    evaluated = _evaluated(obj)
    mesh = evaluated.to_mesh()
    try:
        need(len(mesh.vertices) == len(obj.data.vertices),
             f"{obj.name}: a modifier changes topology, capture it as a residue instead")
        return {"schema": DEFORM_SCHEMA, "type": "mesh",
                "vertices": [[round(float(c), 7) for c in v.co] for v in mesh.vertices]}
    finally:
        evaluated.to_mesh_clear()


def _publish(root: Path, folder: str, key: str, document: dict) -> tuple[str, str]:
    """Content-addressed and write-once, so a delta can never be edited under a later shot."""
    payload = canonical_json_bytes(document)
    digest = hashlib.sha256(payload).hexdigest()
    safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in key)[:80]
    relative = f"{folder}/{safe}.{digest[:16]}.json"
    target = safe_file(root, relative, must_exist=False)
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        need(sha256_file(target) == digest, f"artifact was modified: {relative}")
        return relative, digest
    handle, staged = tempfile.mkstemp(dir=target.parent, prefix=".delta-")
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(payload)
        os.replace(staged, target)
    finally:
        Path(staged).unlink(missing_ok=True)
    return relative, digest


# ---------------------------------------------------------------------------
# Capture
# ---------------------------------------------------------------------------

def capture_shot_end_state(scene, assembly: dict | None, end_frame: int, fps_rational: str, *,
                           shot_start_frame: int | None = None, artifact_root=None) -> dict:
    """Snapshot the last rendered frame of a shot (``end_frame``, a scene frame).

    Velocities come from backward differences on the entity's own cadence, so an
    actor on twos is not reported as alternately stopped and doubled.
    """
    rate = parse_fps(fps_rational).as_fraction()
    start = scene.frame_start if shot_start_frame is None else shot_start_frame
    need(type(end_frame) is int and type(start) is int and end_frame >= start, "end_frame precedes the shot")
    _check_clock(scene, rate)
    binding = bind_assembly(scene, assembly)
    by_object = {row["object"]: key for key, row in binding["entities"].items()}
    needs_files = binding["residues"] or binding["deformations"]
    need(not needs_files or artifact_root is not None, "residues and deformations need an artifact_root")
    previous = scene.frame_current
    document: dict[str, Any] = {
        "schema": DELTA_SCHEMA, "source_shot_id": binding["shot_id"], "end_frame": end_frame - start,
        "fps_rational": f"{rate.numerator}/{rate.denominator}",
    }
    try:
        # History first: each cadence has its own held frame and step.
        history: dict[str, list] = {key: [] for key in binding["entities"]}
        for key, row in binding["entities"].items():
            step = row["cadence"]
            held = start + (end_frame - start) // step * step
            for frame in (held, held - step, held - 2 * step):
                if frame < start:
                    break
                scene.frame_set(frame)
                history[key].append(_world_pose(row["object"]))
        scene.frame_set(start)
        visible_at_start = {key: not _hidden(row["object"]) for key, row in binding["entities"].items()}
        scene.frame_set(end_frame)

        transforms, spawned, removed = [], [], []
        for key, row in binding["entities"].items():
            obj, samples = row["object"], history[key]
            shown = not _hidden(obj)
            if shown and not visible_at_start[key]:
                spawned.append(key)
            elif not shown and visible_at_start[key]:
                removed.append(key)
            position, quat = _world_pose(obj)
            velocity, omega = end_rates([p for p, _ in samples], [q for _, q in samples],
                                        float(row["cadence"] / rate))
            entry = {"entity_id": key, "kind": row["kind"], "pos_m": position, "quat_wxyz": quat,
                     "vel_mps": velocity, "omega_rps": omega}
            attached = _attached_to(obj, by_object)
            if attached:
                entry["attached_to"] = attached
            transforms.append(entry)

        joints = []
        for key, row in binding["joints"].items():
            angle, swing = hinge_angle(_local_quat(row["object"]), row["rest"], row["axis"])
            need(swing <= HINGE_SWING_TOLERANCE_RAD, f"joint {key} rotates off its hinge axis")
            fraction = (angle - row["closed"]) / (row["open"] - row["closed"])
            joints.append({"id": key, "angle_rad": angle, "open_frac": min(max(fraction, 0.0), 1.0)})

        props = [{"id": key, "state_tag": str(obj["studio_state_tag"]),
                  "damaged_frac": float(obj.get("studio_damaged_frac", 0.0))}
                 for key, obj in binding["props"].items()]

        lights = []
        for key, row in binding["lights"].items():
            energy = 0.0 if _hidden(row["object"]) else _evaluated(row["object"]).data.energy
            state, level = light_state(energy, row["full_energy"])
            lights.append({"id": key, "state": state, "level": level})

        decals = []
        for key, obj in binding["decals"].items():
            if _hidden(obj):
                continue
            matrix = _evaluated(obj).matrix_world
            normal = (matrix.to_3x3().inverted_safe().transposed() @ _vector((0, 0, 1))).normalized()
            offset = float(obj.get("studio_decal_offset_m", DECAL_OFFSET_M))
            scale = matrix.to_scale()
            corners = list(obj.bound_box)
            size = [max(c[i] for c in corners) - min(c[i] for c in corners) for i in (0, 1)]
            decals.append({"id": key, "surface_id": str(obj.get("studio_surface_id", "world")),
                           "pos_m": [float(v) for v in matrix.translation - normal * offset],
                           "normal": [float(v) for v in normal],
                           "size_m": [max(0.001, size[i] * abs(scale[i])) for i in (0, 1)],
                           "material": str(obj.get("studio_decal_material", "residue"))})

        residues = []
        for key, row in binding["residues"].items():
            if _hidden(row["object"]):
                continue
            uri, digest = _publish(Path(artifact_root), "residues", key, _world_mesh(row["object"]))
            residues.append({"id": key, "kind": row["kind"], "artifact_uri": uri, "sha256": digest})

        deformations = []
        for key, obj in binding["deformations"].items():
            uri, digest = _publish(Path(artifact_root), "deformations", key, _deformation(obj))
            deformations.append({"id": key, "artifact_uri": uri, "sha256": digest})
    finally:
        scene.frame_set(previous)

    document.update({"transforms": transforms, "joints_and_doors": joints, "prop_states": props,
                     "lights": lights, "decals": decals, "sim_residues": residues,
                     "deformations": deformations, "spawned": spawned, "removed": removed})
    return validate_state_delta(document)


def _vector(values):
    from mathutils import Vector

    return Vector(values)


# ---------------------------------------------------------------------------
# Apply
# ---------------------------------------------------------------------------

def _rotation_path(obj) -> str:
    return {"QUATERNION": "rotation_quaternion", "AXIS_ANGLE": "rotation_axis_angle"}.get(
        obj.rotation_mode, "rotation_euler")


def _set_local_rotation(obj, quat) -> None:
    from mathutils import Quaternion

    rotation = Quaternion(quat)
    if obj.rotation_mode == "QUATERNION":
        obj.rotation_quaternion = rotation
    elif obj.rotation_mode == "AXIS_ANGLE":
        axis, angle = rotation.to_axis_angle()
        obj.rotation_axis_angle = (angle, *axis)
    else:
        obj.rotation_euler = rotation.to_euler(obj.rotation_mode, obj.rotation_euler)


def _depth(obj) -> int:
    n = 0
    while obj.parent is not None:
        obj, n = obj.parent, n + 1
    return n


def _visibility(obj, visible: bool, frame: int) -> None:
    for path in ("hide_render", "hide_viewport"):
        setattr(obj, path, not visible)
        obj.keyframe_insert(path, frame=frame)


def _load(root, entry: dict, schema: str) -> dict:
    need(root is not None, "residues and deformations need an artifact_root")
    path = safe_file(root, entry["artifact_uri"])
    if sha256_file(path) != entry["sha256"]:
        raise ContinuityError(f"{entry['id']}: artifact no longer matches its recorded SHA-256")
    document = read_json_strict(path)
    need(document.get("schema") == schema, f"{entry['id']}: expected {schema}")
    return document


def _material(name: str | None):
    import bpy

    if not name:
        return None
    return bpy.data.materials.get(name) or bpy.data.materials.new(name)


def _new_object(scene, name: str, vertices, faces, material: str | None):
    import bpy

    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(vertices, [], faces)
    mesh.update()
    surface = _material(material)
    if surface is not None:
        mesh.materials.append(surface)
    obj = bpy.data.objects.new(name, mesh)
    scene.collection.objects.link(obj)
    return obj


def _apply_decal(scene, binding: dict, row: dict, frame: int):
    from mathutils import Matrix

    normal = _vector(row["normal"]).normalized()
    obj = binding["decals"].get(row["id"])
    if obj is None:
        w, h = row["size_m"][0] / 2, row["size_m"][1] / 2
        obj = _new_object(scene, "decal_" + row["id"], [(-w, -h, 0), (w, -h, 0), (w, h, 0), (-w, h, 0)],
                          [(0, 1, 2, 3)], row["material"])
        obj["studio_decal_id"] = row["id"]
        obj["studio_surface_id"] = row["surface_id"]
        obj["studio_decal_material"] = row["material"]
        obj["studio_decal_offset_m"] = DECAL_OFFSET_M
        _visibility(obj, False, frame - 1)  # it did not exist before this shot's first frame
        binding["decals"][row["id"]] = obj
        rotation = normal.to_track_quat("Z", "Y")
    else:
        rotation = obj.matrix_world.to_quaternion()  # keep its spin when the surface has not turned
        if (rotation @ _vector((0, 0, 1))).dot(normal) <= 0.9999:
            rotation = normal.to_track_quat("Z", "Y")
    offset = float(obj.get("studio_decal_offset_m", DECAL_OFFSET_M))
    position = _vector(row["pos_m"]) + normal * offset
    obj.matrix_world = Matrix.LocRotScale(position, rotation, obj.matrix_world.to_scale())
    for path in ("location", _rotation_path(obj)):
        obj.keyframe_insert(path, frame=frame)
    _visibility(obj, True, frame)
    return obj


def _apply_residue(scene, binding: dict, row: dict, root, frame: int):
    from mathutils import Matrix

    mesh = _load(root, row, MESH_SCHEMA)
    bound = binding["residues"].get(row["id"])
    if bound is None:
        obj = _new_object(scene, "residue_" + row["id"], mesh["vertices"], mesh["faces"], mesh["material"])
        obj["studio_residue_id"] = row["id"]
        obj["studio_residue_kind"] = row["kind"]
        _visibility(obj, False, frame - 1)
        binding["residues"][row["id"]] = {"object": obj, "kind": row["kind"]}
    else:
        obj = bound["object"]
        inverse = obj.matrix_world.inverted_safe()
        local = [inverse @ _vector(v) for v in mesh["vertices"]]
        need(obj.type == "MESH" and len(obj.data.vertices) == len(local),
             f"residue {row['id']}: the next shot's mesh has different topology")
        _shape(obj, local, frame)
    _visibility(obj, True, frame)
    return obj


def _shape(obj, coordinates, frame: int) -> None:
    """Pose a mesh through a keyed shape key, leaving shared mesh data untouched."""
    if obj.data.shape_keys is None:
        obj.shape_key_add(name="Basis", from_mix=False)
    keys = obj.data.shape_keys.key_blocks
    block = keys.get(CARRIED_KEY) or obj.shape_key_add(name=CARRIED_KEY, from_mix=False)
    for point, co in zip(block.data, coordinates):
        point.co = co
    block.value = 0.0
    block.keyframe_insert("value", frame=frame - 1)
    block.value = 1.0
    block.keyframe_insert("value", frame=frame)


def _apply_deformation(obj, document: dict, frame: int) -> None:
    if document["type"] == "mesh":
        need(obj.type == "MESH" and len(obj.data.vertices) == len(document["vertices"]),
             f"{obj.name}: deformation topology differs")
        _shape(obj, document["vertices"], frame)
        return
    need(obj.type == "ARMATURE", f"{obj.name}: a pose needs an armature")
    missing = sorted(set(document["bones"]) - set(obj.pose.bones.keys()))
    need(not missing, f"{obj.name}: rig is missing bones {missing[:5]}")
    for name, pose in document["bones"].items():
        bone = obj.pose.bones[name]
        bone.rotation_mode = "QUATERNION"
        bone.location, bone.rotation_quaternion = pose["location"], pose["rotation_quaternion"]
        bone.scale = pose["scale"]
        for path in ("location", "rotation_quaternion", "scale"):
            bone.keyframe_insert(path, frame=frame)


def apply_incoming_deltas(scene, assembly: dict | None, delta_doc: dict, start_frame: int, *,
                          artifact_root=None, prepare: Callable | None = None, verify: bool = True) -> dict:
    """Key the previous shot's end state onto ``start_frame`` and prove it took.

    ``prepare(obj)`` runs before an object is written (library overrides). A
    tracked thing missing from this scene is an error; decals and residues are
    created when absent. The returned ``initial_conditions`` seed simulation.
    """
    delta = validate_state_delta(delta_doc)
    need(type(start_frame) is int, "start_frame is a scene frame")
    binding = bind_assembly(scene, assembly)
    for channel, table in (("transforms", "entities"), ("joints_and_doors", "joints"), ("prop_states", "props"),
                           ("lights", "lights"), ("deformations", "deformations")):
        ids = [r.get("entity_id", r.get("id")) for r in delta[channel]]
        absent = sorted(set(ids) - set(binding[table]))
        need(not absent, f"{channel}: this shot has nothing bound to {absent[:5]}")
    absent = sorted(set(delta["spawned"] + delta["removed"]) - set(binding["entities"]))
    need(not absent, f"spawned/removed: this shot has nothing bound to {absent[:5]}")
    loaded = {row["id"]: _load(artifact_root, row, DEFORM_SCHEMA) for row in delta["deformations"]}
    for row in delta["sim_residues"]:
        _load(artifact_root, row, MESH_SCHEMA)  # fail before anything is modified

    _check_clock(scene, parse_fps(delta["fps_rational"]).as_fraction())
    from mathutils import Matrix, Quaternion

    previous = scene.frame_current
    scene.frame_set(start_frame)
    touch = prepare or (lambda obj: None)
    try:
        for row in sorted(delta["transforms"],
                          key=lambda r: (_depth(binding["entities"][r["entity_id"]]["object"]), r["entity_id"])):
            obj = binding["entities"][row["entity_id"]]["object"]
            touch(obj)
            _update()  # a parent moved above must be evaluated before its child is solved
            obj.matrix_world = Matrix.LocRotScale(_vector(row["pos_m"]), Quaternion(row["quat_wxyz"]),
                                                  obj.matrix_world.to_scale())
            for path in ("location", _rotation_path(obj), "scale"):
                obj.keyframe_insert(path, frame=start_frame)

        for row in delta["joints_and_doors"]:
            joint = binding["joints"][row["id"]]
            obj = joint["object"]
            touch(obj)
            half = row["angle_rad"] / 2
            turn = [math.cos(half), *(a * math.sin(half) for a in joint["axis"])]
            _set_local_rotation(obj, quat_mul(joint["rest"], turn))
            obj.keyframe_insert(_rotation_path(obj), frame=start_frame)

        for row in delta["prop_states"]:
            obj = binding["props"][row["id"]]
            touch(obj)
            obj["studio_state_tag"] = row["state_tag"]
            obj["studio_damaged_frac"] = row["damaged_frac"]
            variants = [c for c in obj.children_recursive if VARIANT_KEY in c.keys()]
            if variants:
                need(any(c[VARIANT_KEY] == row["state_tag"] for c in variants),
                     f"prop {row['id']}: no variant for state {row['state_tag']!r}")
                for child in variants:
                    touch(child)
                    _visibility(child, child[VARIANT_KEY] == row["state_tag"], start_frame)

        for row in delta["lights"]:
            light = binding["lights"][row["id"]]
            obj = light["object"]
            touch(obj)
            obj.data.energy = row["level"] * light["full_energy"]
            obj.data.keyframe_insert("energy", frame=start_frame)
            _visibility(obj, row["state"] != "off", start_frame)

        for row in delta["decals"]:
            if row["id"] in binding["decals"]:
                touch(binding["decals"][row["id"]])
            _apply_decal(scene, binding, row, start_frame)
        for row in delta["sim_residues"]:
            if row["id"] in binding["residues"]:
                touch(binding["residues"][row["id"]]["object"])
            _apply_residue(scene, binding, row, artifact_root, start_frame)
        for row in delta["deformations"]:
            obj = binding["deformations"][row["id"]]
            touch(obj)
            _apply_deformation(obj, loaded[row["id"]], start_frame)

        for key in delta["removed"] + delta["spawned"]:
            obj = binding["entities"][key]["object"]
            touch(obj)
            _visibility(obj, key in delta["spawned"], start_frame)

        report = _verify(scene, binding, delta, start_frame) if verify else {"verified": False}
    finally:
        scene.frame_set(previous)
    report["initial_conditions"] = initial_conditions(delta)
    return report


def _verify(scene, binding: dict, delta: dict, frame: int) -> dict:
    scene.frame_set(frame)
    _update()
    worst_position, worst_dot, failures = 0.0, 1.0, []
    for row in delta["transforms"]:
        position, quat = _world_pose(binding["entities"][row["entity_id"]]["object"])
        error = _norm(_sub(position, row["pos_m"]))
        dot = abs(quat_dot(quat, quat_normalize(row["quat_wxyz"])))
        worst_position, worst_dot = max(worst_position, error), min(worst_dot, dot)
        if error > POSITION_TOLERANCE_M or dot < QUATERNION_DOT_MIN:
            failures.append(f"{row['entity_id']}: {error * 1000:.4f} mm, |dot| {dot:.6f}")
    for row in delta["joints_and_doors"]:
        joint = binding["joints"][row["id"]]
        angle, swing = hinge_angle(_local_quat(joint["object"]), joint["rest"], joint["axis"])
        difference = math.atan2(math.sin(angle - row["angle_rad"]), math.cos(angle - row["angle_rad"]))
        if abs(difference) > ANGLE_TOLERANCE_RAD or swing > HINGE_SWING_TOLERANCE_RAD:
            failures.append(f"joint {row['id']}: off by {math.degrees(difference):.3f} deg")
    for row in delta["lights"]:
        light = binding["lights"][row["id"]]
        energy = 0.0 if _hidden(light["object"]) else _evaluated(light["object"]).data.energy
        if abs(energy - row["level"] * light["full_energy"]) > 1e-4 * max(1.0, light["full_energy"]):
            failures.append(f"light {row['id']}: energy {energy}")
    for key in delta["removed"]:
        if not _hidden(binding["entities"][key]["object"]):
            failures.append(f"{key}: removed entity is still rendered")
    if failures:
        raise ContinuityError("state did not carry across the cut: " + "; ".join(failures[:8]))
    return {"verified": True, "frame": frame, "max_pos_diff_m": worst_position, "min_quat_dot": worst_dot,
            "applied": {name: len(delta[name]) for name in
                        ("transforms", "joints_and_doors", "prop_states", "lights", "decals",
                         "sim_residues", "deformations", "spawned", "removed")}}


def initial_conditions(delta_doc: dict) -> dict[str, dict]:
    """Solver seeds for everything still moving at the cut (held items excluded)."""
    delta = validate_state_delta(delta_doc)
    moving = {}
    for row in delta["transforms"]:
        if row["attached_to"] is None and (_norm(row["vel_mps"]) > 1e-4 or _norm(row["omega_rps"]) > 1e-4):
            moving[row["entity_id"]] = {"position": row["pos_m"], "quaternion": row["quat_wxyz"],
                                        "velocity": row["vel_mps"], "angular_velocity": row["omega_rps"]}
    return moving
