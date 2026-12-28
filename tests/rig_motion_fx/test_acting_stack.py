"""P09.3: acting-stack/v1 blending, cadence, contact, face priority, handoff and bake."""
import copy
import math
import unittest
from fractions import Fraction

import numpy as np

from motion_engine import acting
from rigging_engine import ik_contact as ik
from rigging_engine import profiles
from studio_core.types import SchemaError, quat_axis_angle, quat_mul
from tests.rig_motion_fx.rig_fixtures import HAS_BPY, reset_blender

BIPED = profiles.preset_template("biped", 1.7)
NTSC = "24000/1001"


def x(angle_deg):
    return quat_axis_angle((1, 0, 0), math.radians(angle_deg))


def pose(**bones):
    return {"rotations": {k.replace("__", "."): v for k, v in bones.items()}, "locations": {}}


def walker(actor_id, cadence, frames=96, **kw):
    stack_actor = acting.Actor(actor_id, BIPED, cadence=cadence, **kw)
    clip = ik.generate_gait_cycle(BIPED, "walk", 1.1)
    stack_actor.add("L2_locomotion", acting.locomotion(clip, origin=kw.get("origin", (0, 0, 0)),
                                                       yaw=kw.get("yaw", 0.0)))
    return stack_actor


def planted_drift(actor_result, profile=BIPED):
    """Largest movement of a sole pivot within one stance, measured from the final poses."""
    sk = ik.Skeleton(profile)
    worst = 0.0
    for chain in ik.leg_chains(profile):
        leg = ik.Leg(sk, chain)
        previous = None
        for s in actor_result["samples"]:
            u = s["stance"][chain]
            if u is None or not 0.2 < u < 0.6:  # flat-footed part of stance
                previous = None
                continue
            m = sk.fk(s["pose"])
            local = np.linalg.inv(sk.rest[leg.foot]) @ np.r_[leg.pivots["ball"], 1.0]
            point = ik.yaw_matrix(s["yaw"]) @ (m[leg.foot] @ local)[:3] + s["root"]
            if previous is not None and abs(u - previous[0]) < 0.3:
                worst = max(worst, float(np.linalg.norm(point - previous[1])))
                previous = (u, previous[1])
            else:
                previous = (u, point)
    return worst


class BlendTests(unittest.TestCase):
    def test_override_and_additive_are_quaternion_operations(self):
        below = pose(head=x(30))
        over = acting.blend(below, pose(head=x(70)), 0.5)
        np.testing.assert_allclose(over["rotations"]["head"], x(50), atol=1e-9)
        add = acting.blend(below, pose(head=x(20)), 0.5, "additive")
        np.testing.assert_allclose(add["rotations"]["head"], quat_mul(x(30), x(10)), atol=1e-9)
        flipped = acting.blend(below, pose(head=[-v for v in x(70)]), 0.5)
        np.testing.assert_allclose(flipped["rotations"]["head"], x(50), atol=1e-9)

    def test_settle_overshoots_once_and_rests_on_the_key(self):
        values = [acting.ease("settle", u) for u in np.linspace(0, 1, 101)]
        self.assertAlmostEqual(values[0], 0.0, places=9)
        self.assertAlmostEqual(values[-1], 1.0, places=9)
        self.assertGreater(max(values), 1.03)
        self.assertLess(max(values), 1.12)

    def test_moving_hold_never_freezes(self):
        source = acting.keyed([{"at": 0, "pose": pose(head=x(10))}], moving_hold_deg=1.0)
        a, b = source(1.0)["pose"]["rotations"]["head"], source(1.5)["pose"]["rotations"]["head"]
        self.assertGreater(float(np.abs(np.subtract(a, b)).max()), 1e-4)


class FacePriorityTests(unittest.TestCase):
    def test_bilabial_beats_phoneme_beats_vocal_beats_expression(self):
        idle = {"AU12": 0.8, "AU04": 0.5}
        smile_only = acting.arbitrate_mouth(idle, {}, {}, speaking=0, bilabial=0)
        self.assertEqual(smile_only["AU12"], 0.8)
        talking = acting.arbitrate_mouth(idle, {"AU26": 0.7}, {"AU26": 0.3}, speaking=1, bilabial=0)
        self.assertEqual((talking.get("AU12"), talking["AU26"], talking["AU04"]), (None, 0.3, 0.5))
        closed = acting.arbitrate_mouth(idle, {"AU26": 0.9}, {"AU26": 0.6}, speaking=1, bilabial=1)
        self.assertNotIn("AU26", closed)
        self.assertGreater(closed["AU24"], 0.5)

    def test_lips_close_on_m_during_a_pant(self):
        source = acting.face_source({"schema": "face-performance/v1", "duration": 2.0,
                                     "vocal": [{"channel": "pant", "start": 0.0, "end": 2.0}],
                                     "phonemes": [{"start": 0.8, "end": 1.0, "phoneme": "M"}],
                                     "blinks": {"mode": "none"}})
        self.assertGreater(source(0.4).get("AU26", 0), 0.2)
        self.assertEqual(source(0.9).get("AU26", 0), 0)


class StackTests(unittest.TestCase):
    def test_mixed_cadence_shares_one_rational_clock(self):
        stack = acting.ActingStack(NTSC, 240)
        stack.add_actor(walker("ones", 1))
        stack.add_actor(walker("twos", 2))
        out = stack.evaluate()
        ones, twos = out["actors"]["ones"]["samples"], out["actors"]["twos"]["samples"]
        self.assertEqual((len(ones), len(twos)), (240, 120))
        self.assertEqual(stack.time_of(240), Fraction(1001, 100))
        for s in twos:  # every held pose equals the on-ones pose at the same instant: zero drift
            twin = ones[s["frame"]]
            self.assertEqual(s["seconds"], twin["seconds"])
            self.assertEqual(s["root"], twin["root"])
            self.assertEqual(s["pose"], twin["pose"])

    def test_locked_feet_stay_put_through_every_layer_above(self):
        for cadence in (1, 2):
            with self.subTest(cadence=cadence):
                stack = acting.ActingStack(NTSC, 96)
                actor = stack.add_actor(walker("a", cadence).lock_feet())
                actor.add("L5_gesture_body_acting",
                          acting.keyed([{"at": 0, "pose": pose(pelvis=x(20), thigh__L=x(40))},
                                        {"at": 2, "pose": pose(pelvis=x(-10), upper_arm__R=x(90))}]))
                actor.look([{"at": 0.5, "yaw_deg": 40, "pitch_deg": 5}])
                out = stack.evaluate()["actors"]["a"]
                self.assertTrue(out["contact"]["ok"], out["contact"])
                self.assertLess(planted_drift(out), 0.005)
                self.assertIn("upper_arm.R", out["samples"][-1]["pose"]["rotations"])

    def test_eyes_lead_head_leads_chest(self):
        stack = acting.ActingStack(24, 48)
        actor = stack.add_actor(acting.Actor("a", BIPED))
        actor.look([{"at": 0.25, "yaw_deg": 45, "pitch_deg": 0}])
        samples = stack.evaluate()["actors"]["a"]["samples"]

        def onset(value):
            final = abs(value(samples[-1]))
            return next(i for i, s in enumerate(samples) if abs(value(s)) > 0.1 * final and abs(value(s)) > 1e-4)

        eyes = next(i for i, s in enumerate(samples) if abs(s["face"]["gaze"]["yaw"]) > 10)
        head = onset(lambda s: s["pose"]["rotations"].get("head", (1, 0, 0, 0))[2])
        chest = onset(lambda s: s["pose"]["rotations"].get("chest", (1, 0, 0, 0))[2])
        self.assertLess(eyes, head)
        self.assertLess(head, chest)
        sk = ik.Skeleton(BIPED)
        facing = sk.fk(samples[-1]["pose"])["head"][:3, :3] @ sk.rest["head"][:3, :3].T @ np.array((0, -1, 0))
        self.assertGreater(facing[0], 0.3, "positive yaw looks to the character's left")

    def test_overlap_lags_then_settles(self):
        quad = profiles.preset_template("quadruped", 1.1)
        chain = ["tail_01", "tail_02", "tail_03"]
        swing = quat_axis_angle((0, 0, 1), 0.6)
        stack = acting.ActingStack(24, 96)
        actor = stack.add_actor(acting.Actor("dog", quad))
        actor.add("L3_pelvis_spine_balance", acting.keyed(
            [{"at": 0.5, "pose": pose()}, {"at": 0.7, "pose": {"rotations": {"pelvis": swing}, "locations": {}}}]))
        actor.overlap(chain, frequency_hz=2.0, damping=0.35)
        samples = stack.evaluate()["actors"]["dog"]["samples"]
        bend = [2 * math.acos(min(1.0, abs(s["pose"]["rotations"].get("tail_01", (1, 0, 0, 0))[0]))) for s in samples]
        self.assertGreater(max(bend[12:24]), 0.1)
        self.assertLess(bend[-1], 0.03)

    def test_handoff_keeps_position_then_releases_with_velocity(self):
        def reach(arm):
            return acting.keyed([{"at": 0, "pose": pose()},
                                 {"at": 1.0, "pose": {"rotations": {arm: x(80)}, "locations": {}}},
                                 {"at": 2.0, "pose": {"rotations": {arm: x(20)}, "locations": {}}}])

        stack = acting.ActingStack(NTSC, 72)
        a = stack.add_actor(acting.Actor("a", BIPED, origin=(0, 0, 0)))
        b = stack.add_actor(acting.Actor("b", BIPED, cadence=2, origin=(0, -0.9, 0), yaw=math.pi))
        a.add("L5_gesture_body_acting", reach("upper_arm.R"))
        b.add("L5_gesture_body_acting", reach("upper_arm.L"))
        stack.add_prop(acting.Prop("cup", [{"frame": 0, "actor": "a", "socket": "hand_r"},
                                           {"frame": 24, "actor": "b", "socket": "hand_l"},
                                           {"frame": 40, "release": True}]))
        out = stack.evaluate()
        track = {r["frame"]: r for r in out["props"]["cup"]}
        self.assertEqual(max(track), 39)
        self.assertEqual(track[24]["holder"], "b")
        self.assertLess(np.linalg.norm(np.subtract(track[24]["pos_m"], track[23]["pos_m"])), 0.05)
        self.assertEqual(track[26]["pos_m"], track[27]["pos_m"], "the prop inherits the holder's twos")
        release = out["releases"][0]
        speed = np.linalg.norm(release["v_release_mps"])
        self.assertGreater(speed, 0.05)
        self.assertGreater(np.linalg.norm(release["omega_release_rps"]), 0.05)
        self.assertIn("gap_m", out["handoffs"][0])

    def test_keys_after_release_are_rejected(self):
        with self.assertRaises(SchemaError):
            acting.Prop("cup", [{"frame": 0, "actor": "a", "socket": "hand_r"}, {"frame": 10, "release": True}],
                        keys=[{"frame": 12}])

    def test_perf_capture_is_inferred_and_weighted_by_confidence(self):
        def frame(i, y, conf):
            return {"frame_idx": i, "pts_num": i, "pts_den": 24,
                    "keypoints": {"sh": [0.0, 0.0, None, conf, "inferred"], "el": [1.0, y, None, conf, "inferred"]}}

        take = {"schema": "perf-capture/v1", "subject_id": "s", "keypoint_names": ["sh", "el"],
                "frames": [frame(0, 0.0, 0.9), frame(12, -0.5, 0.9), frame(24, -0.5, 0.1)]}
        source = acting.perf_layer(BIPED, take, {"upper_arm.L": ("sh", "el")})
        got = source(0.5)
        self.assertEqual(got["provenance"], "inferred")
        self.assertAlmostEqual(got["bone_weights"]["upper_arm.L"], 0.9)
        self.assertEqual(source(1.0)["bone_weights"].get("upper_arm.L", 0.0), 0.0)
        stack = acting.ActingStack(24, 24)
        stack.add_actor(acting.Actor("a", BIPED)).add("L5_gesture_body_acting", source)
        sample = stack.evaluate()["actors"]["a"]["samples"][12]
        self.assertEqual(sample["provenance"]["L5_gesture_body_acting"], "inferred")
        sk = ik.Skeleton(BIPED)
        self.assertGreater(sk.fk(sample["pose"])["upper_arm.L"][2, 1], 0.1, "the arm is raised")


@unittest.skipUnless(HAS_BPY, "requires Blender (bpy)")
class BakeTests(unittest.TestCase):
    def test_nla_layers_and_flat_curves_both_reproduce_the_stack(self):
        import bpy

        stack = acting.ActingStack(NTSC, 48)
        actor = stack.add_actor(walker("a", 2, hero=False).lock_feet())
        actor.add("L5_gesture_body_acting", acting.keyed([{"at": 0, "pose": pose(upper_arm__R=x(70), spine_01=x(12))}]),
                  mode="additive")
        actor.look([{"at": 0.3, "yaw_deg": -30, "pitch_deg": 10}])
        result = stack.evaluate()["actors"]["a"]
        sk = ik.Skeleton(BIPED)
        names = profiles.blender_names(BIPED)
        for mode in ("fcurves", "nla"):
            with self.subTest(mode=mode):
                arm = profiles.build_armature(BIPED, reset_blender(), controls=False)
                report = acting.bake(arm, BIPED, result, NTSC, mode=mode)
                if mode == "nla":
                    self.assertIn("L5_gesture_body_acting", report["tracks"])
                scene = bpy.context.scene
                self.assertAlmostEqual(scene.render.fps / scene.render.fps_base, 24000 / 1001, places=5)
                for frame in (0, 9, 30, 47):
                    scene.frame_set(frame)
                    sample = result["samples"][frame // 2]
                    for bone, matrix in sk.fk(sample["pose"]).items():
                        np.testing.assert_allclose(np.array(arm.pose.bones[names[bone]].matrix), matrix,
                                                   atol=3e-4, err_msg=f"{mode} {frame} {bone}")
                    np.testing.assert_allclose(arm.matrix_world.translation, sample["root"], atol=1e-5)


if __name__ == "__main__":
    unittest.main()
