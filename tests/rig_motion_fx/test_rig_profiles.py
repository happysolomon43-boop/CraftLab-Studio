"""P09.1: ``rig-profile/v1`` schema, presets, Blender armature and GLB/FBX interop."""
from __future__ import annotations

import copy
import math
import unittest

import numpy as np

from rigging_engine import profiles
from studio_core.types import SchemaError
from tests.rig_motion_fx.rig_fixtures import HAS_BPY, SIZES, box_skin, reset_blender


class SchemaTests(unittest.TestCase):
    def test_all_seven_presets_validate_at_small_and_large_scale(self):
        self.assertEqual(set(SIZES), set(profiles.ARCHETYPES))
        for archetype in profiles.ARCHETYPES:
            for size in (0.05, SIZES[archetype], 40.0):
                with self.subTest(archetype=archetype, size=size):
                    p = profiles.preset_template(archetype, size)
                    self.assertEqual(p["archetype"], archetype)
                    self.assertEqual(p["scale_m"], size)

    def test_bone_frames_stay_orthonormal_near_the_singularity(self):
        for x in (1e-6, 3e-4, 1e-3, 1e-2, 0.08, 0.11):
            tail = (x, -math.sqrt(1 - x * x), 0.0)
            R = profiles.bone_rotation((0, 0, 0), tail, 0.3)
            np.testing.assert_allclose(R.T @ R, np.eye(3), atol=1e-9, err_msg=str(x))
            # Below Blender's own threshold it snaps to a half turn, so Y is off by ~x.
            np.testing.assert_allclose(R[:, 1], tail, atol=1e-9 if x >= 2.5e-4 else 2e-6)
            self.assertAlmostEqual(float(np.linalg.det(R)), 1.0, places=9)

    def test_validation_fails_closed(self):
        good = profiles.preset_template("biped", 1.7)
        shin = next(i for i, b in enumerate(good["bones"]) if b["name"] == "shin.L")

        def broken(mutate):
            p = copy.deepcopy(good)
            mutate(p)
            with self.assertRaises(SchemaError):
                profiles.validate_profile(p)

        broken(lambda p: p["bones"][shin].update(tail_m=list(p["bones"][shin]["head_m"])))
        broken(lambda p: p["bones"][shin]["dof_limits_deg"].update(x=[5, 90]))
        broken(lambda p: p["bones"][1].update(parent="head"))  # cycle
        broken(lambda p: p["bones"][shin].update(parent="nope"))
        broken(lambda p: p["bones"].append(copy.deepcopy(p["bones"][shin])))
        broken(lambda p: p["sockets"]["hand_r"].update(bone="nope"))
        broken(lambda p: p["sockets"]["hand_r"]["matrix_4x4"].__setitem__(0, 2.0))
        broken(lambda p: p["sockets"]["hand_r"]["matrix_4x4"].__setitem__(0, -1.0))  # mirrored
        broken(lambda p: p["limb_chains"][0]["bones"].reverse())
        broken(lambda p: p.update(units="studs"))
        broken(lambda p: p.update(surprise=True))


@unittest.skipUnless(HAS_BPY, "requires Blender (bpy)")
class BlenderRigTests(unittest.TestCase):
    def build(self, archetype, **kw):
        collection = reset_blender()
        profile = profiles.preset_template(archetype, SIZES[archetype])
        return profile, profiles.build_armature(profile, collection, **kw), collection

    def test_rest_frames_and_sockets_match_the_pure_math(self):
        import bpy

        for archetype in profiles.ARCHETYPES:
            with self.subTest(archetype=archetype):
                profile, arm, _ = self.build(archetype)
                names = profiles.blender_names(profile)
                frames = profiles.rest_matrices(profile)
                for name, M in frames.items():
                    got = np.array(arm.data.bones[names[name]].matrix_local)
                    # matrix_local is float32 and drifts up to ~6e-5 from orthonormal.
                    np.testing.assert_allclose(got, M, atol=1e-4, err_msg=name)
                for sname, row in profile["sockets"].items():
                    want = frames[row["bone"]] @ profiles.matrix4(row["matrix_4x4"])
                    got = np.array(bpy.data.objects["SOCKET_" + sname].matrix_world)
                    np.testing.assert_allclose(got, want, atol=1e-4, err_msg=sname)
                self.assertEqual([p.name for p in arm.pose.bones if p.constraints
                                  and any(not c.is_valid for c in p.constraints)], [])

    def test_bone_rotation_matches_blender_near_the_singularity(self):
        import bpy
        from mathutils import Vector

        for x, z in ((0, 0), (1e-6, 0), (3e-4, 0), (0, 1e-3), (7e-3, 7e-3), (0.08, 0), (0.11, 0.02), (0.4, -0.5)):
            tail = Vector((x, -math.sqrt(1 - x * x - z * z), z))
            want = np.array(bpy.types.Bone.MatrixFromAxisRoll(tail, 0.7))
            np.testing.assert_allclose(profiles.bone_rotation((0, 0, 0), tail, 0.7), want, atol=3e-4 if 0 < x + abs(z) < 3e-2 else 1e-5,
                                       err_msg=f"{x},{z}")

    def test_positive_x_flexes_knee_backward_and_elbow_forward(self):
        import bpy

        profile, arm, _ = self.build("biped")
        for bone, tip, sign in (("DEF_shin.L", "DEF_foot.L", 1), ("DEF_forearm.L", "DEF_hand.L", -1)):
            before = (arm.matrix_world @ arm.pose.bones[tip].head).copy()
            pb = arm.pose.bones[bone]
            pb.rotation_quaternion = (math.cos(0.4), math.sin(0.4), 0, 0)
            bpy.context.view_layer.update()
            moved = (arm.matrix_world @ arm.pose.bones[tip].head) - before
            self.assertGreater(sign * moved.y, 0.05, bone)
            pb.rotation_quaternion = (1, 0, 0, 0)

    def test_dof_limits_clamp_hyperextension(self):
        import bpy

        _, arm, _ = self.build("biped")
        pb = arm.pose.bones["DEF_shin.L"]
        pb.rotation_quaternion = (math.cos(-0.5), math.sin(-0.5), 0, 0)  # -57 deg knee
        bpy.context.view_layer.update()
        rel = pb.parent.matrix.inverted() @ pb.matrix
        rest = pb.parent.bone.matrix_local.inverted() @ pb.bone.matrix_local
        angle = (rest.inverted() @ rel).to_quaternion().angle
        self.assertLessEqual(math.degrees(angle), 2.05)

    def test_twist_helpers_and_foot_roll_drivers_evaluate(self):
        import bpy

        profile, arm, _ = self.build("biped")
        hand = arm.pose.bones["DEF_hand.L"]
        hand.rotation_quaternion = (math.cos(0.2), 0, math.sin(0.2), 0)  # 0.4 rad, inside the +-30 deg limit
        arm.pose.bones["CTRL_ik_leg_l"]["roll"] = 45.0
        arm.update_tag()
        bpy.context.view_layer.update()
        dg = bpy.context.evaluated_depsgraph_get()
        posed = arm.evaluated_get(dg).pose.bones
        for i, share in ((1, 0.5), (2, 1.0)):
            self.assertAlmostEqual(posed[f"DEF_forearm.L_twist_{i:02d}"].rotation_euler.y, 0.4 * share, places=3)
        for key, degrees in (("heel", 0), ("ball", 30), ("toe", 15)):
            self.assertAlmostEqual(math.degrees(posed[f"MCH_roll_{key}_leg_l"].rotation_euler.x), degrees, places=3)
        failed = [d.data_path for d in arm.animation_data.drivers if not d.driver.is_valid]
        self.assertEqual(failed, [])

    def test_four_archetype_glb_and_fbx_roundtrip(self):
        import bpy

        for archetype in ("biped", "quadruped", "winged", "mechanical"):
            for fmt in ("glb", "fbx"):
                with self.subTest(archetype=archetype, fmt=fmt):
                    profile, arm, collection = self.build(archetype, controls=False)
                    skin = box_skin(profile, arm, collection)
                    before = len(bpy.data.objects)
                    report = profiles.qualify_interop(arm, [skin], fmt)
                    self.assertLessEqual(report["rest_vertex_error_m"], 1e-4)
                    self.assertLessEqual(report["max_weight_sum_error"], 1e-5)
                    self.assertEqual(len(bpy.data.objects), before)  # import cleaned up

    def test_interop_rejects_unnormalized_weights(self):
        profile, arm, collection = self.build("mechanical", controls=False)
        skin = box_skin(profile, arm, collection)
        skin.vertex_groups[0].add([0], 0.5, "REPLACE")
        with self.assertRaises(SchemaError):
            profiles.qualify_interop(arm, [skin], "glb")


if __name__ == "__main__":
    unittest.main()
