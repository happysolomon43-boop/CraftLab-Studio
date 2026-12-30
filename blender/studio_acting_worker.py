"""Key one built shot's acting into its .blend, once, during ``build`` and before the sim bake.

    blender --background ... --python blender/studio_acting_worker.py -- <job.json> <receipt.json>

In order: audit the loaded file (show masters may not carry scripts), restore what earlier shots changed,
swing doors and move props for this shot's actions, sample the authored pose on every shot frame, add
living holds and Channel B direction, solve Action-Port contacts, key every touched bone on every frame,
then measure the hand-to-socket gap on the evaluated armature. Cloth and hair are baked afterwards, so
they follow this motion.

A master needs a ``studio_rig_profile_json`` custom property (``rig-profile/v1``) on its armature for hip
weight shifts and hand contacts; ``rigging_engine.profiles.build_armature`` writes it. Without it breath,
blink and direction still apply, the weight shift is reported in ``not_applied`` and an action fails closed.

An object that the master or world already animates is left alone: authored motion wins.
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from motion_engine import acting_pass, choreography, living_hold
from studio_core.io import GateFailureError, parse_json_strict, read_json_strict, sha256_file, write_json_atomic
from studio_core.types import need
from studio_pipeline import masters

JOB_SCHEMA = "studio-acting-job/v1"
RECEIPT_SCHEMA = "studio-acting-receipt/v1"
PROFILE_PROPERTIES = ("studio_rig_profile_json", "studio_rig_profile")
BLINK_KEYS = ("blink", "eyeBlink")
MAX_HERO_VERTICES = 200
REST_TOLERANCE_M = 0.005


def _gap(message: str) -> None:
    raise GateFailureError(message, code="ERR_CAPABILITY")


def _editable(block: Any) -> Any:
    """A library override made by the scene compiler must be a *user* override before it takes keys."""
    override = getattr(block, "override_library", None)
    if override is not None and hasattr(override, "is_system_override"):
        override.is_system_override = False
    return block


def _local_data(obj: Any) -> Any | None:
    """``obj.data`` as something this file may change, or ``None`` when Blender will not allow it."""
    data = obj.data
    if data is None:
        return None
    if data.library is not None:
        try:
            data = data.override_create(remap_local_usages=True)
        except (RuntimeError, TypeError, AttributeError):
            return None
    return None if data is None or data.library is not None else _editable(data)


def _local_action(block: Any) -> None:
    """Keys cannot be added to a linked action: give the owner its own copy first."""
    anim = block.animation_data or block.animation_data_create()
    action = anim.action
    if action is None or action.library is None:
        return
    slot = getattr(anim, "action_slot", None)
    wanted = None if slot is None else slot.identifier
    anim.action = action.copy()
    if wanted is not None:
        anim.action_slot = next(s for s in anim.action.slots if s.identifier == wanted)


# ---- armatures ---------------------------------------------------------------------------------------
def find_armature(bpy: Any, subject: str) -> Any:
    """The editable (override) armature of ``MASTER_<subject>``."""
    name = f"MASTER_{subject}"
    for coll in sorted(bpy.data.collections, key=lambda c: c.library is not None):
        if coll.name == name or coll.name.startswith(name + "."):
            for obj in coll.all_objects:
                if obj.type == "ARMATURE" and obj.library is None:
                    return _editable(obj)
    _gap(f"no editable armature in collection {name!r}")


def rig_profile(armature: Any) -> dict[str, Any] | None:
    for key in PROFILE_PROPERTIES:
        raw = armature.get(key) or armature.data.get(key)
        if isinstance(raw, str) and raw.lstrip().startswith("{"):      # a bare rig id is not a profile
            return parse_json_strict(raw, label=key)
    return None


def bone_names(armature: Any, profile: dict[str, Any] | None) -> dict[str, str]:
    """``{profile bone name: armature bone name}`` (studio rigs prefix ``DEF_`` / ``MCH_``)."""
    present = [b.name for b in armature.pose.bones]
    mapping: dict[str, str] = {}
    if profile is not None:
        from rigging_engine import profiles

        mapping = {k: v for k, v in profiles.blender_names(profile).items() if v in present}
    taken = set(mapping.values())
    for actual in present:
        if actual in taken:
            continue
        plain = actual[4:] if actual[:4] in ("DEF_", "MCH_") else actual
        mapping[actual if plain != actual and (plain in present or plain in mapping) else plain] = actual
    return mapping


def check_rest(armature: Any, profile: dict[str, Any], names: dict[str, str]) -> None:
    """The stored profile must still describe the armature, or the solver would aim a different arm."""
    scale = armature.matrix_world.to_scale()
    need(max(scale) - min(scale) < 1e-4 and abs(scale[0] - 1.0) < 1e-3,
         f"{armature.name}: apply the object scale before using it as a master", exc=GateFailureError)
    for bone in profile["bones"]:
        actual = names.get(bone["name"])
        if actual is None:
            continue
        head = armature.data.bones[actual].head_local
        if max(abs(a - b) for a, b in zip(head, bone["head_m"])) > REST_TOLERANCE_M:
            _gap(f"{armature.name}: bone {actual!r} no longer matches the rig profile on the master")


def sample_base(bpy: Any, armature: Any, spec: dict[str, Any], names: dict[str, str]) -> dict[int, dict[str, Any]]:
    """The authored pose on every shot frame, read *before* any key is inserted."""
    out: dict[int, dict[str, Any]] = {}
    for frame in range(spec["start_frame"], spec["end_frame"]):
        bpy.context.scene.frame_set(spec["frame_offset"] + frame)
        row: dict[str, Any] = {"rotations": {}, "locations": {}, "scales": {}}
        for canonical, actual in names.items():
            bone = armature.pose.bones[actual]
            q = bone.rotation_quaternion if bone.rotation_mode == "QUATERNION" else bone.matrix_basis.to_quaternion()
            row["rotations"][canonical] = [float(v) for v in q]
            row["locations"][canonical] = [float(v) for v in bone.location]
            row["scales"][canonical] = [float(v) for v in bone.scale]
        out[frame] = row
    return out


def _copy(row: dict[str, Any]) -> dict[str, Any]:
    return {kind: {bone: list(v) for bone, v in values.items()} for kind, values in row.items()}


def _skeleton_pose(skeleton: Any, row: dict[str, Any]) -> dict[str, Any]:
    return {"rotations": {b: q for b, q in row["rotations"].items() if b in skeleton.bones},
            "locations": {b: v for b, v in row["locations"].items() if b in skeleton.bones}}


def _shift_weight(profile: dict[str, Any], posed: dict, hips: dict[int, float], bobs: dict[int, float]) -> None:
    from rigging_engine import ik_contact as ik

    skeleton = ik.Skeleton(profile)
    for frame, row in posed.items():
        shifted = living_hold.apply_weight_shift(skeleton, _skeleton_pose(skeleton, row), hips[frame], bobs[frame])
        row["rotations"].update(shifted["rotations"])
        row["locations"].update(shifted["locations"])


def _right_hand(profile: dict[str, Any], verb_socket: str) -> tuple[list[str], tuple[str, str], Any]:
    """``(solved bones, (hand bone, head|tail), palm offset in the hand's space or None)``."""
    from rigging_engine import profiles

    for chain in profile.get("limb_chains", []):
        if chain["kind"] == "arm" and chain["id"].lower().endswith(("_r", ".r")):
            solved, hand, where = profiles.chain_effector(chain)
            if verb_socket == "index_r":
                return list(solved), (hand, "tail_m"), None
            socket = profile.get("sockets", {}).get("hand_r")
            palm = None
            if socket is not None and socket["bone"] == hand:
                palm = [socket["matrix_4x4"][i] for i in (3, 7, 11)]
            return list(solved), (hand, where), palm
    _gap("the rig profile has no right arm chain")


def write_keys(armature: Any, spec: dict[str, Any], base: dict, posed: dict, names: dict[str, str]) -> list[str]:
    """Key every bone that differs anywhere, on every frame. Returns ``bone:channel`` names."""
    touched: list[str] = []
    for kind, path in (("rotations", "rotation_quaternion"), ("locations", "location"), ("scales", "scale")):
        changed = sorted({bone for frame in posed for bone, value in posed[frame][kind].items()
                          if any(abs(a - b) > 1e-9 for a, b in zip(value, base[frame][kind][bone]))})
        if changed:
            _local_action(armature)
        for name in changed:
            bone = armature.pose.bones[names[name]]
            if kind == "rotations":
                bone.rotation_mode = "QUATERNION"
            for frame in sorted(posed):
                setattr(bone, path, tuple(posed[frame][kind][name]))
                bone.keyframe_insert(data_path=path, frame=spec["frame_offset"] + frame)
            touched.append(f"{name}:{path}")
    return touched


def _detach_chest_scale(armature: Any, names: dict[str, str]) -> bool:
    data = _local_data(armature)
    chest = names.get("chest")
    if data is None or chest is None:
        return False
    for child in data.bones[chest].children:
        child.inherit_scale = "NONE"
    return True


def _meshes(bpy: Any, armature: Any) -> list[Any]:
    return [o for o in bpy.context.scene.objects if o.type == "MESH"
            and any(m.type == "ARMATURE" and m.object == armature for m in o.modifiers)]


def _key_blink(bpy: Any, armature: Any, spec: dict[str, Any], values: dict[int, float]) -> bool:
    keyed = False
    for mesh in _meshes(bpy, armature):
        keys = getattr(mesh.data, "shape_keys", None)
        if keys is None or not any(n in keys.key_blocks for n in BLINK_KEYS):
            continue
        _editable(mesh)
        data = _local_data(mesh)
        keys = None if data is None else data.shape_keys
        if keys is None or keys.library is not None:
            continue
        _editable(keys)
        _local_action(keys)
        block = next(keys.key_blocks[n] for n in BLINK_KEYS if n in keys.key_blocks)
        for frame, value in sorted(values.items()):
            block.value = value
            block.keyframe_insert(data_path="value", frame=spec["frame_offset"] + frame)
        keyed = True
    return keyed


# ---- objects -----------------------------------------------------------------------------------------
class Prop:
    """One scene object an action moves, with what it looked like before this worker touched it."""

    def __init__(self, bpy: Any, obj: Any):
        self.bpy, self.obj = bpy, _editable(obj)
        anim = obj.animation_data
        self.authored = bool(anim and (anim.action or len(anim.nla_tracks) or len(anim.drivers)))
        self.rest_euler = obj.matrix_basis.to_euler("XYZ")

    def world(self) -> tuple[list[float], list[float]]:
        pos, quat, _scale = self.obj.matrix_world.decompose()
        return [float(v) for v in pos], [float(v) for v in quat]

    def key_angle(self, frame: int, angle: float) -> None:
        """Turn about the object's own Z: a door's origin is its hinge."""
        self.obj.rotation_mode = "XYZ"
        self.obj.rotation_euler = (self.rest_euler[0], self.rest_euler[1], self.rest_euler[2] + angle)
        self.obj.keyframe_insert(data_path="rotation_euler", frame=frame)

    def key_world(self, frame: int, pos: list[float], quat: list[float]) -> None:
        from mathutils import Matrix, Quaternion, Vector

        scale = self.obj.matrix_world.to_scale()
        self.obj.rotation_mode = "QUATERNION"
        self.obj.matrix_world = Matrix.LocRotScale(Vector(pos), Quaternion(quat), scale)
        self.obj.keyframe_insert(data_path="location", frame=frame)
        self.obj.keyframe_insert(data_path="rotation_quaternion", frame=frame)


def _object(bpy: Any, name: str) -> Any | None:
    return bpy.context.scene.objects.get(name)


def _collect_props(bpy: Any, spec: dict[str, Any]) -> dict[str, Prop]:
    props: dict[str, Prop] = {}
    for row in [*spec.get("carry", ()), *spec["actions"]]:
        name = str(row["object_id"])
        obj = _object(bpy, name)
        if obj is not None:
            props.setdefault(name, Prop(bpy, obj))
    for action in spec["actions"]:
        moves = action["plan"]["verb"] in (*choreography.JOINT_VERBS, *choreography.TRANSFORM_VERBS)
        if moves and str(action["object_id"]) not in props:
            _gap(f"action {action['id']}: object {action['object_id']!r} is not in the shot")
    return props


def _stage_props(bpy: Any, spec: dict[str, Any], props: dict[str, Prop]) -> list[dict[str, Any]]:
    """Inherited state first, then this shot's door swings and prop moves on the drawing grid."""
    scene, offset = bpy.context.scene, spec["frame_offset"]
    first, last = spec["start_frame"], spec["end_frame"] - 1
    fps, step = tuple(spec["fps"]), spec.get("step", 1)
    angles: dict[str, float] = {}
    places: dict[str, tuple[list[float], list[float]]] = {}
    done: dict[str, str] = {}
    for row in spec.get("carry", ()):
        name, prop = str(row["object_id"]), props.get(str(row["object_id"]))
        if prop is None or prop.authored:
            continue
        for frame in (first, last):
            if "angle_rad" in row:
                angles[name] = row["angle_rad"]
                prop.key_angle(offset + frame, row["angle_rad"])
            else:
                places[name] = (row["pos_m"], row["quat_wxyz"])
                prop.key_world(offset + frame, row["pos_m"], row["quat_wxyz"])
        done[name] = "carried"
    ordered = sorted(spec["actions"], key=lambda a: a["plan"]["contact_sample"])
    by_object: dict[str, list[dict[str, Any]]] = {}
    for action in ordered:
        if action["plan"]["verb"] != "press":
            by_object.setdefault(str(action["object_id"]), []).append(action)
    for name, actions in sorted(by_object.items()):
        prop = props[name]
        if prop.authored:
            done[name] = "authored"
            continue
        scene.frame_set(offset + first)
        before_angle = angles.get(name)
        before_place = places.get(name) or prop.world()
        for frame in range(first, last + 1):
            angle, place = before_angle, before_place
            for action in actions:
                plan = action["plan"]
                if frame < plan["contact_frame"]:
                    break
                progress = choreography.object_progress(plan, frame, fps=fps, shot_start=first, step=step)
                if plan["verb"] in choreography.JOINT_VERBS:
                    angle = choreography.joint_angle(plan, action, progress, angle)
                else:
                    place = choreography.prop_transform(action, progress, place)
            if actions[0]["plan"]["verb"] in choreography.JOINT_VERBS:
                if angle is None:                                   # not touched yet: closed unless closing
                    angle = choreography.joint_angle(actions[0]["plan"], actions[0], 0.0, None)
                prop.key_angle(offset + frame, angle)
            else:
                prop.key_world(offset + frame, *place)
        done[name] = "driven"
    return [{"object_id": k, "how": v} for k, v in sorted(done.items())]


# ---- actions -----------------------------------------------------------------------------------------
def _solve_actions(bpy: Any, armature: Any, spec: dict[str, Any], actions: list[dict[str, Any]],
                   profile: dict[str, Any], posed: dict) -> list[dict[str, Any]]:
    from rigging_engine import ik_contact as ik

    skeleton = ik.Skeleton(profile)
    scene = bpy.context.scene
    fps = tuple(spec["fps"])
    ordered = sorted(actions, key=lambda a: a["plan"]["contact_sample"])
    carried = {str(r["object_id"]) for r in spec.get("carry", ())
               if str(r.get("attached_to") or "").startswith(actions[0]["subject_id"] + ":")}
    out, holding_since = [], {}
    for index, action in enumerate(ordered):
        plan, name = action["plan"], str(action["object_id"])
        socket = _object(bpy, action["socket"])
        if socket is None:
            _gap(f"action {action['id']}: socket object {action['socket']!r} is not in the shot")
        bones, effector, palm = _right_hand(profile, plan["sockets"][0])

        def pose_at(frame: int, _skeleton: Any = skeleton) -> dict[str, Any]:
            return _skeleton_pose(_skeleton, posed[frame])

        def socket_at(frame: int, _socket: Any = socket) -> tuple[float, float, float]:
            frame = min(max(frame, spec["start_frame"]), spec["end_frame"] - 1)
            scene.frame_set(spec["frame_offset"] + frame)
            local = armature.matrix_world.inverted() @ _socket.matrix_world.translation
            return (float(local[0]), float(local[1]), float(local[2]))

        def rest_at(frame: int) -> tuple[float, float, float]:
            matrices = skeleton.fk(pose_at(frame))
            if palm is None:
                point = skeleton.point(matrices, *effector)
            else:
                point = matrices[effector[0]][:3, 3] + matrices[effector[0]][:3, :3] @ palm
            return tuple(float(v) for v in point)

        # A hand that picked something up keeps it until the next action on the same object takes over.
        holding = name in holding_since or (name in carried and plan["verb"] in ("put_down", "hand_over"))
        low = holding_since.pop(name, spec["start_frame"])
        high = spec["end_frame"]
        for later in ordered[index + 1:]:
            if str(later["object_id"]) == name:
                high = max(plan["contact_frame"] + 1, later["start_frame"])
                break
        if plan["verb"] in choreography.KEEPING_VERBS:
            holding_since[name] = high
        result = choreography.solve_action(
            plan, fps=fps, frames=(low, high), rest_at=rest_at, socket_at=socket_at,
            solve=choreography.ik_solver(skeleton, pose_at, bones, effector, palm_m=palm),
            step=spec.get("step", 1), holding=holding)
        for frame, drawn in result["drawn"].items():
            if drawn in result["poses"]:
                for bone in bones:
                    posed[frame]["rotations"][bone] = list(result["poses"][drawn]["rotations"][bone])
        out.append({"id": action["id"], "subject_id": action["subject_id"], "metrics": result["metrics"],
                    "_measure": {"gated": result["gated"], "socket": action["socket"], "hand": effector,
                                 "palm": palm}})
    return out


def measure_gaps(bpy: Any, armature: Any, spec: dict[str, Any], names: dict[str, str],
                 actions: list[dict[str, Any]]) -> None:
    """The gap Blender will actually render: evaluated bones (constraints included) against the socket."""
    from mathutils import Vector

    scene = bpy.context.scene
    for action in actions:
        plan = action.pop("_measure")
        bone_name, where = plan["hand"]
        worst, worst_frame = 0.0, None
        for frame in plan["gated"]:
            scene.frame_set(spec["frame_offset"] + frame)
            evaluated = armature.evaluated_get(bpy.context.evaluated_depsgraph_get())
            bone = evaluated.pose.bones[names[bone_name]]
            if plan["palm"] is not None:
                local = bone.matrix @ Vector(plan["palm"])
            else:
                local = bone.head if where == "head_m" else bone.tail
            gap = (evaluated.matrix_world @ local - _object(bpy, plan["socket"]).matrix_world.translation).length
            if gap >= worst:
                worst, worst_frame = gap, frame
        metrics = action["metrics"]
        metrics["measured_max_gap_m"], metrics["measured_worst_frame"] = worst, worst_frame
        if worst > metrics["limit_m"] + 1e-9:
            raise GateFailureError(
                f"action {action['id']}: the rendered hand is {worst * 1000:.1f} mm from the socket on frame "
                f"{worst_frame}; check constraints and scale on the master", code="ERR_CONTACT_GAP",
                details=metrics)


def _follow_holders(bpy: Any, spec: dict[str, Any], props: dict[str, Prop], rigs: dict[str, tuple]) -> None:
    """A prop carried over from an earlier shot rides its holder's palm until an action takes it."""
    from mathutils import Vector

    scene = bpy.context.scene
    for row in spec.get("carry", ()):
        holder = str(row.get("attached_to") or "").partition(":")[0]
        name = str(row["object_id"])
        prop = props.get(name)
        if not holder or holder not in rigs or prop is None or prop.authored:
            continue
        armature, profile, names = rigs[holder]
        if profile is None:
            _gap(f"{holder}: carrying {name!r} needs a rig profile on the master")
        _bones, (hand, _where), palm = _right_hand(profile, "hand_r")
        stop = min([a["plan"]["contact_frame"] for a in spec["actions"] if str(a["object_id"]) == name],
                   default=spec["end_frame"])
        grip = _object(bpy, row.get("socket") or name) or prop.obj
        for frame in range(spec["start_frame"], stop):
            scene.frame_set(spec["frame_offset"] + frame)
            bone = armature.pose.bones[names[hand]]
            point = armature.matrix_world @ (bone.matrix @ Vector(palm or (0.0, 0.0, 0.0)))
            pos, quat = prop.world()
            shift = point - grip.matrix_world.translation
            prop.key_world(spec["frame_offset"] + frame, list(Vector(pos) + shift), quat)


def hold_regions(bpy: Any, armature: Any, spec: dict[str, Any], subject: str) -> list[dict[str, Any]]:
    """Project the hero's vertices over each hold; gate the motion band when the camera is still."""
    from bpy_extras.object_utils import world_to_camera_view

    scene = bpy.context.scene
    size = (scene.render.resolution_x, scene.render.resolution_y)
    meshes = _meshes(bpy, armature)
    rows = []
    for hold in (h for h in spec["holds"] if h["subject_id"] == subject):
        if not meshes or hold["end_frame"] - hold["start_frame"] < 2:
            continue
        projected, cameras = [], set()
        for frame in range(hold["start_frame"], hold["end_frame"]):
            scene.frame_set(spec["frame_offset"] + frame)
            graph = bpy.context.evaluated_depsgraph_get()
            cameras.add(tuple(round(float(v), 6) for row in scene.camera.matrix_world for v in row))
            points = []
            for mesh in meshes:
                evaluated = mesh.evaluated_get(graph)
                vertices = evaluated.data.vertices
                stride = max(1, len(vertices) // MAX_HERO_VERTICES)
                for index in range(0, len(vertices), stride):
                    view = world_to_camera_view(scene, scene.camera, evaluated.matrix_world @ vertices[index].co)
                    points.append((view[0] * size[0], (1.0 - view[1]) * size[1]))
            projected.append(points)
        row = living_hold.hold_region(spec["shot"], subject, projected, start_frame=hold["start_frame"], size=size)
        if len(cameras) == 1:
            fps = spec["fps"]
            seconds = (hold["end_frame"] - hold["start_frame"]) * fps[1] / fps[0]
            hero = (row["bbox"][3] - row["bbox"][1] >= living_hold.HERO_FRAME_HEIGHT
                    and seconds >= living_hold.MIN_GATED_HOLD_S)
            row["motion"] = living_hold.check_hold_motion(projected, height_px=size[1],
                                                          true_freeze=hold["true_freeze"], floor=hero)
        else:
            row["motion"] = {"not_gated": "camera moves during the hold"}
        rows.append(row)
    return rows


def run(bpy: Any, job: dict[str, Any]) -> dict[str, Any]:
    blend = Path(job["blend_path"]).resolve(strict=True)
    need(sha256_file(blend) == job["blend_sha256"], f"Scene .blend digest mismatch: {blend}")
    bpy.ops.wm.open_mainfile(filepath=str(blend), load_ui=False, use_scripts=False)
    masters.audit(bpy)
    spec = job
    actions_by_subject: dict[str, list] = {}
    for action in job["actions"]:
        actions_by_subject.setdefault(action["subject_id"], []).append(action)
    bpy.context.scene.frame_set(spec["frame_offset"] + spec["start_frame"])
    props = _collect_props(bpy, spec)
    objects = _stage_props(bpy, spec, props)
    holders = {str(r.get("attached_to") or "").partition(":")[0] for r in spec.get("carry", ())} - {""}
    done, regions, not_applied, keyed = [], [], [], []
    rigs: dict[str, tuple] = {}
    for subject in sorted(set(acting_pass.subjects(spec)) | set(actions_by_subject) | holders):
        if subject in holders and subject not in actions_by_subject and subject not in acting_pass.subjects(spec) \
                and not any(c.name.startswith(f"MASTER_{subject}") for c in bpy.data.collections):
            continue                                             # the holder is not in this shot
        armature = find_armature(bpy, subject)
        profile = rig_profile(armature)
        names = bone_names(armature, profile)
        if profile is not None:
            check_rest(armature, profile, names)
        rigs[subject] = (armature, profile, names)
        base = sample_base(bpy, armature, spec, names)
        acting = acting_pass.compose(spec, subject, base)
        amp = float(job.get("breath_amp", 1.0))              # a studio release scales the breath only
        if amp != 1.0:
            acting["scales"] = {bone: {f: [1.0 + (v - 1.0) * amp for v in value] for f, value in frames.items()}
                                for bone, frames in acting["scales"].items()}
        if acting["scales"] and not _detach_chest_scale(armature, names):
            acting["scales"] = {}
            not_applied.append({"subject": subject, "what": "breath", "why": "linked armature data is read-only"})
        posed = {f: _copy(row) for f, row in base.items()}
        for kind in ("rotations", "scales"):
            for bone, frames in acting[kind].items():
                for frame, value in frames.items():
                    posed[frame][kind][bone] = list(value)
        not_applied += [{"subject": subject, "what": part, "why": "the rig has no such bone"}
                        for part in acting["missing"]]
        if any(acting["hip_shift_m"].values()) or any(acting["hip_bob_m"].values()):
            if profile is None:
                not_applied.append({"subject": subject, "what": "hip_shift", "why": "no rig profile on the master"})
            else:
                _shift_weight(profile, posed, acting["hip_shift_m"], acting["hip_bob_m"])
        solved = []
        if subject in actions_by_subject:
            if profile is None:
                _gap(f"{subject}: hand contacts need {PROFILE_PROPERTIES[0]} on the master armature")
            solved = _solve_actions(bpy, armature, spec, actions_by_subject[subject], profile, posed)
        keyed += [f"{subject}:{name}" for name in write_keys(armature, spec, base, posed, names)]
        if solved:
            measure_gaps(bpy, armature, spec, names, solved)
            done += solved
        if any(acting["blink"].values()) and not _key_blink(bpy, armature, spec, acting["blink"]):
            not_applied.append({"subject": subject, "what": "blink", "why": "no editable blink shape key"})
        regions += hold_regions(bpy, armature, spec, subject)
    _follow_holders(bpy, spec, props, rigs)
    masters.audit(bpy)
    bpy.context.scene.frame_set(spec["frame_offset"] + spec["start_frame"])
    bpy.ops.wm.save_as_mainfile(filepath=str(blend), check_existing=False, relative_remap=False)
    return {"schema": RECEIPT_SCHEMA, "out_blend_sha256": sha256_file(blend), "keyed": keyed,
            "actions": done, "hold_regions": regions, "objects": objects, "not_applied": not_applied}


def main(argv: list[str] | None = None) -> int:
    raw = sys.argv if argv is None else argv
    job_path, receipt_path = raw[raw.index("--") + 1 : raw.index("--") + 3]
    job = read_json_strict(job_path)
    need(job.get("schema") == JOB_SCHEMA, f"Unsupported acting job schema: {job.get('schema')!r}")
    import bpy

    write_json_atomic(receipt_path, run(bpy, job), sort_keys=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
