"""P09.2: FK parity, limited N-bone and spline IK, terrain foot lock, gaits, retargeting."""
from __future__ import annotations

import copy
import math
import unittest

import numpy as np

from rigging_engine import ik_contact as ik
from rigging_engine import profiles
from studio_core.types import SchemaError, quat_axis_angle
from tests.rig_motion_fx.rig_fixtures import HAS_BPY, reset_blender
from world_engine.navmesh import NavBVH

BIPED = profiles.preset_template("biped", 1.7)


def ramp(angle_deg, half=1.5, length=20.0):
    """Walkable plane rising toward -Y (uphill for a forward walk)."""
    k = math.tan(math.radians(angle_deg))
    p = [(-half, length / 2, -k * length / 2), (half, length / 2, -k * length / 2),
         (half, -length / 2, k * length / 2), (-half, -length / 2, k * length / 2)]
    tris = [[p[0], p[2], p[1]], [p[0], p[3], p[2]]]
    return NavBVH(tris, [{"walkable": True, "layer": "W0", "zone_id": None}] * 2), k


def pose_of(rotations=None, locations=None):
    return {"rotations": rotations or {}, "locations": locations or {}}


class SolverTests(unittest.TestCase):
    def setUp(self):
        self.sk = ik.Skeleton(BIPED)

    def test_soft_two_bone_eases_into_full_extension(self):
        exact = ik.soft_two_bone((0, 0, 0), (0, 0, -1.5), (0, -1, 0), 1, 1)
        self.assertTrue(exact["reachable"])
        np.testing.assert_allclose(exact["end"], (0, 0, -1.5), atol=1e-6)
        self.assertLess(exact["joint"][1], -0.5)  # knee toward the pole
        ends = [-ik.soft_two_bone((0, 0, 0), (0, 0, -d), (0, -1, 0), 1, 1)["end"][2]
                for d in np.linspace(1.9, 2.4, 40)]
        self.assertTrue(all(b >= a - 1e-9 for a, b in zip(ends, ends[1:])))
        self.assertLess(max(ends), 2.0)

    def test_every_n_bone_method_reaches_within_limits(self):
        quad = ik.Skeleton(profiles.preset_template("quadruped", 1.1))
        chain = ["tail_01", "tail_02", "tail_03"]
        bent = pose_of({n: quat_axis_angle((1, 0, 0), 0.35) for n in chain})
        target = quad.tail(quad.fk(bent), "tail_03")
        for method in ("dls", "ccd", "fabrik"):
            with self.subTest(method=method):
                out = ik.solve_chain(quad, ik.empty_pose(), chain, target, method=method, iterations=200)
                self.assertLess(out["error_m"], 0.005)
                for n in chain:
                    self.assertLess(ik.limit_violation_deg(quad, out["pose"], n), 0.01)

    def test_unreachable_elbow_stops_at_its_limit(self):
        shoulder = self.sk.head(self.sk.fk(ik.empty_pose()), "forearm.L")
        behind = shoulder + (0, 0.25, 0.1)  # would need the elbow to hyperextend
        out = ik.solve_chain(self.sk, ik.empty_pose(), ["forearm.L"], behind)
        self.assertGreater(out["error_m"], 0.05)
        self.assertLess(ik.limit_violation_deg(self.sk, out["pose"], "forearm.L"), 0.01)

    def test_spline_preserves_bone_lengths(self):
        quad = ik.Skeleton(profiles.preset_template("quadruped", 1.1))
        chain = ["tail_01", "tail_02", "tail_03"]
        root = quad.head(quad.fk(ik.empty_pose()), "tail_01")
        curve = [root, root + (0.1, 0.2, 0.08), root + (0.25, 0.35, 0.2), root + (0.35, 0.45, 0.35)]
        out = ik.solve_spline(quad, ik.empty_pose(), chain, curve, honor_limits=False)
        lengths = np.linalg.norm(np.diff(np.array(out["joints"]), axis=0), axis=1)
        np.testing.assert_allclose(lengths, [quad.length[n] for n in chain], atol=1e-9)
        self.assertLess(out["max_distance_to_curve_m"], 0.01)
        stretched = ik.solve_spline(quad, ik.empty_pose(), chain, curve, preserve_length=False)
        self.assertNotAlmostEqual(stretched["stretch"][0], 1.0, places=2)


class ContactTests(unittest.TestCase):
    def state(self, nav_slope_k, speed=1.0, profile=BIPED, gait="walk"):
        clip = ik.generate_gait_cycle(profile, gait, speed)
        frames = copy.deepcopy(clip["frames"])
        for f in frames:  # the root rides the ramp
            f["root"][2] = -f["root"][1] * nav_slope_k
        return clip, {"profile": profile, "frames": frames}

    def check(self, clip, state, nav, hero=True):
        chains = list(clip["stance_windows"])
        leg = ik.Leg(ik.Skeleton(state["profile"]), chains[0])
        return ik.solve_foot_contact_terrain(state, chains, nav, clip["stance_windows"],
                                             stride_m=clip["stride_m"], limb_length_m=leg.full_length, hero=hero,
                                             stance_phases=clip["stance_phases"])

    def test_15_degree_ramp_foot_lock_meets_plan_limits(self):
        nav, k = ramp(15)
        for slope_nav, slope_k in ((nav, k), (ramp(-15)[0], -k)):
            clip, state = self.state(slope_k)
            out = self.check(clip, state, slope_nav)
            self.assertTrue(out["ok"], (out["failures"], out["metrics"], out["limits"]))
            self.assertLess(out["metrics"]["slide_m"], 0.005)
            self.assertLessEqual(out["metrics"]["hover_m"], 0.003)

    def test_quadruped_and_hexapod_lock_on_ramps(self):
        for archetype, size, gait, speed in (("quadruped", 1.1, "trot", 2.2), ("multi_limb", 0.9, "crawl", 0.25)):
            profile = profiles.preset_template(archetype, size)
            for degrees in (15, -15):
                with self.subTest(archetype=archetype, degrees=degrees):
                    nav, k = ramp(degrees)
                    clip, state = self.state(k, speed, profile, gait)
                    out = self.check(clip, state, nav)
                    self.assertTrue(out["ok"], (out["failures"], out["metrics"]))

    def test_stairs_move_footsteps_off_the_step_edges(self):
        tris = []
        for i in range(-4, 14):
            y0, y1, z = -i * 0.6, -(i + 1) * 0.6, i * 0.15
            a, b, c, d = (-1.5, y0, z), (-1.5, y1, z), (1.5, y1, z), (1.5, y0, z)
            tris += [[a, b, c], [a, c, d]]
        nav = NavBVH(tris, [{"walkable": True, "layer": "W0", "zone_id": None}] * len(tris))
        clip, state = self.state(0.0, 1.2)
        for f in state["frames"]:
            f["root"][2] = -f["root"][1] / 0.6 * 0.15
        out = self.check(clip, state, nav)
        self.assertTrue(out["ok"], (out["failures"], out["metrics"]))
        self.assertEqual(out["footsteps"]["overhanging"], 0)

    def test_uncorrected_animation_would_fail_the_same_limits(self):
        nav, k = ramp(15)
        clip = ik.generate_gait_cycle(BIPED, "walk", 1.0)
        sk = ik.Skeleton(BIPED)
        leg = ik.Leg(sk, "leg_l")
        worst = 0.0
        for start, end in clip["stance_windows"]["leg_l"]:
            for f in clip["frames"][start:end]:
                ankle = sk.point(sk.fk(f["pose"]), leg.foot, leg.where) + f["root"]
                worst = max(worst, abs(ankle[2] - leg.ankle[2] - nav.surface_z_at(ankle[0], ankle[1], 2)["hit_pos_m"][2]))
        self.assertGreater(worst, 0.05)

    def test_roll_uses_heel_ball_and_toe(self):
        pivots = [ik.roll_profile(u)[0] for u in np.linspace(0, 1, 21)]
        self.assertEqual([p for i, p in enumerate(pivots) if i == 0 or p != pivots[i - 1]],
                         ["heel", "ball", "toe"])
        self.assertLess(ik.roll_profile(0)[1], 0)
        self.assertGreater(ik.roll_profile(1)[1], 0.3)


class GaitTests(unittest.TestCase):
    def planted_drift(self, profile, clip):
        sk = ik.Skeleton(profile)
        worst = 0.0
        for chain, rows in clip["stance_windows"].items():
            leg = ik.Leg(sk, chain)
            for start, end in rows:
                points = [sk.point(sk.fk(f["pose"]), leg.foot, leg.where) + f["root"]
                          for f in clip["frames"][start:end]]
                worst = max(worst, *(float(np.linalg.norm(p - points[0])) for p in points))
        return worst

    def test_every_gait_family_plants_its_feet(self):
        for archetype, size, gait, speed in (("biped", 1.7, "walk", 1.4), ("quadruped", 1.1, "walk", 1.2),
                                             ("quadruped", 1.1, "trot", 2.6), ("quadruped", 1.1, "canter", 3.5),
                                             ("quadruped", 1.1, "gallop", 4.5), ("multi_limb", 0.9, "crawl", 0.3)):
            with self.subTest(gait=gait, archetype=archetype):
                profile = profiles.preset_template(archetype, size)
                clip = ik.generate_gait_cycle(profile, gait, speed)
                self.assertLess(self.planted_drift(profile, clip), 0.005)
                self.assertTrue(all(clip["stance_windows"].values()))

    def test_unsupported_combinations_fail_closed(self):
        with self.assertRaises(SchemaError):
            ik.generate_gait_cycle(BIPED, "gallop", 3)
        with self.assertRaises(SchemaError):
            ik.generate_gait_cycle(profiles.preset_template("vehicle", 4), "walk", 1)

    def test_blend_is_continuous_and_long_enough(self):
        slow, fast = ik.generate_gait_cycle(BIPED, "walk", 0.8), ik.generate_gait_cycle(BIPED, "walk", 1.6)
        frames = ik.blend_gaits(slow, fast, 0.5)
        self.assertEqual((frames[0]["weight"], frames[-1]["weight"]), (0.0, 1.0))
        sk = ik.Skeleton(BIPED)
        feet = np.array([sk.head(sk.fk(f["pose"]), "foot.L") for f in frames])
        self.assertLess(np.linalg.norm(np.diff(feet, axis=0), axis=1).max(), 0.2)
        with self.assertRaises(SchemaError):
            ik.blend_gaits(slow, fast, 0.1)

    def test_root_extraction_keeps_world_motion(self):
        clip = ik.generate_gait_cycle(BIPED, "walk", 1.2)
        sk = ik.Skeleton(BIPED)
        baked = copy.deepcopy(clip)
        for f in baked["frames"]:  # travel authored on the pelvis, root left at the origin
            m = sk.fk(f["pose"])
            F = sk.frame("pelvis", m)[:3, :3]
            f["pose"]["locations"]["pelvis"] = list(np.array(f["pose"]["locations"]["pelvis"]) + F.T @ f["root"])
            f["root"] = [0, 0, 0]
        out = ik.extract_root_motion(baked, BIPED)
        np.testing.assert_allclose(out["root_track"][0]["velocity_mps"], (0, -1.2, 0), atol=0.02)
        for before, after in zip(baked["frames"], out["frames"]):
            a = sk.head(sk.fk(before["pose"]), "head") + before["root"]
            b = sk.head(sk.fk(after["pose"]), "head") + after["root"]
            np.testing.assert_allclose(a, b, atol=1e-9)

    def test_retarget_to_short_legs_relocks_contacts(self):
        short = copy.deepcopy(BIPED)
        short["rig_id"] = "short_legs"
        for b in short["bones"]:
            for key in ("head_m", "tail_m"):
                b[key] = [v * 0.6 for v in b[key]]
        clip = ik.generate_gait_cycle(BIPED, "walk", 1.2)
        out = ik.retarget_cross_proportion(BIPED, short, clip)
        self.assertAlmostEqual(out["scale_ratio"], 0.6, places=6)
        self.assertTrue(out["contact_ok"], out["contact"])


@unittest.skipUnless(HAS_BPY, "requires Blender (bpy)")
class BlenderParityTests(unittest.TestCase):
    def test_solved_poses_evaluate_identically_in_blender(self):
        import bpy

        for archetype, size, gait, speed in (("biped", 1.7, "walk", 1.3), ("quadruped", 1.1, "trot", 2.4)):
            profile = profiles.preset_template(archetype, size)
            sk = ik.Skeleton(profile)
            collection = reset_blender()
            arm = profiles.build_armature(profile, collection, controls=False)
            names = profiles.blender_names(profile)
            pose = ik.generate_gait_cycle(profile, gait, speed)["frames"][5]["pose"]
            for bone, q in pose["rotations"].items():
                arm.pose.bones[names[bone]].rotation_quaternion = q
            for bone, p in pose["locations"].items():
                arm.pose.bones[names[bone]].location = p
            bpy.context.view_layer.update()
            want = sk.fk(pose)
            for bone, M in want.items():
                got = np.array(arm.pose.bones[names[bone]].matrix)
                np.testing.assert_allclose(got, M, atol=2e-4, err_msg=bone)


if __name__ == "__main__":
    unittest.main()
