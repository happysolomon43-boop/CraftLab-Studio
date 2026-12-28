"""P09.2: skin solvers, part confinement, live binding, correctives and volume audit."""
from __future__ import annotations

import math
import unittest

import numpy as np

from rigging_engine import profiles, weights
from tests.rig_motion_fx.rig_fixtures import HAS_BPY, reset_blender

RADIUS = 0.05


def tube(z0=0.0, z1=0.6, rings=61, sides=32, radius=RADIUS):
    """Closed, outward-facing capped cylinder along +Z."""
    verts = [(radius * math.cos(2 * math.pi * s / sides), radius * math.sin(2 * math.pi * s / sides),
              z0 + (z1 - z0) * r / (rings - 1)) for r in range(rings) for s in range(sides)]
    faces = [[r * sides + s, r * sides + (s + 1) % sides, (r + 1) * sides + (s + 1) % sides, (r + 1) * sides + s]
             for r in range(rings - 1) for s in range(sides)]
    faces.append([s for s in reversed(range(sides))])
    faces.append([(rings - 1) * sides + s for s in range(sides)])
    return verts, faces


BONES = [("low", (0, 0, 0), (0, 0, 0.3)), ("high", (0, 0, 0.3), (0, 0, 0.6))]


def arm_profile(twist=False):
    def bone(name, parent, z0, z1, roll=0.0):
        return {"name": name, "parent": parent, "head_m": [0, 0, z0], "tail_m": [0, 0, z1], "roll_rad": roll,
                "deform": True, "dof_limits_deg": {a: [-180, 180] for a in "xyz"}}

    return {"schema": profiles.SCHEMA, "rig_id": "tube_arm", "archetype": "mechanical", "units": "metres",
            "up": "Z", "scale_m": 0.6, "bones": [bone("upper", None, 0, 0.3), bone("lower", "upper", 0.3, 0.6),
                                                 *([bone("hand", "lower", 0.6, 0.66)] if twist else [])],
            "twist_chains": [{"parent": "lower", "child": "hand", "segments": 3, "axis": "Y"}] if twist else []}


class SolverTests(unittest.TestCase):
    def setUp(self):
        self.verts, self.faces = tube()
        self.z = np.array(self.verts)[:, 2]

    def test_every_method_is_normalized_local_and_limited(self):
        for method in weights.METHODS:
            with self.subTest(method=method):
                w, names = weights.compute_weights(self.verts, self.faces, BONES, method=method)
                np.testing.assert_allclose(w.sum(axis=1), 1, atol=1e-12)
                self.assertTrue((w >= 0).all())
                if method != "rigid_mask":
                    self.assertGreater(w[self.z < 0.05, names.index("low")].min(), 0.95)
                    self.assertGreater(w[self.z > 0.55, names.index("high")].min(), 0.95)
                    mid = w[np.isclose(self.z, 0.3), 0]
                    np.testing.assert_allclose(mid, 0.5, atol=0.05)

    def test_geodesic_distance_does_not_jump_a_gap(self):
        # A second, unconnected tube 3 cm away from bone "low" but skinned to its own bone.
        other, faces = tube()
        other = [(x + 0.13, y, z) for x, y, z in other]
        verts = self.verts + other
        all_faces = self.faces + [[i + len(self.verts) for i in f] for f in faces]
        bones = [("a", (0, 0, 0), (0, 0, 0.6)), ("b", (0.13, 0, 0), (0.13, 0, 0.6))]
        w, _ = weights.compute_weights(verts, all_faces, bones, method="geodesic_voxel", voxel_resolution=96)
        self.assertGreater(w[:len(self.verts), 0].min(), 0.99)
        self.assertGreater(w[len(self.verts):, 1].min(), 0.99)

    def test_smoothing_stays_inside_parts(self):
        parts = ["sleeve" if z <= 0.3 + 1e-9 else "armor" for z in self.z]
        w0 = np.column_stack([(self.z <= 0.3 + 1e-9), (self.z > 0.3 + 1e-9)]).astype(float)
        edges = weights.mesh_edges(self.faces)
        np.testing.assert_allclose(weights.smooth_weights(w0, edges, 10, parts), w0)
        self.assertGreater(np.abs(weights.smooth_weights(w0, edges, 10) - w0).max(), 0.1)

    def test_rigid_parts_and_bad_input_fail_closed(self):
        parts = ["a" if z < 0.3 else "b" for z in self.z]
        w, _ = weights.compute_weights(self.verts, self.faces, BONES, method="rigid_mask", part_ids=parts,
                                       rigid_parts={"a": "high", "b": "low"})
        self.assertEqual(w[0].tolist(), [0, 1])
        with self.assertRaises(ValueError):
            weights.compute_weights(self.verts, self.faces, BONES, method="rigid_mask", part_ids=parts,
                                    rigid_parts={"a": "high"})
        with self.assertRaises(ValueError):
            weights.compute_weights(self.verts, self.faces, BONES, max_influences=9)

    def test_twist_share_follows_position_along_the_bone(self):
        w = np.ones((5, 1))
        verts = np.array([(0, 0, z) for z in (0, 0.15, 0.3, 0.45, 0.6)], float)
        segments = [(np.zeros(3), np.array((0, 0, 0.6)))]
        out, names = weights.redistribute_twist(w, verts, ["p"], segments, {"p": ["t1", "t2"]})
        shares = out @ np.array([0, 0.5, 1.0])
        np.testing.assert_allclose(shares, (0, 0.25, 0.5, 0.75, 1.0), atol=1e-12)


@unittest.skipUnless(HAS_BPY, "requires Blender (bpy)")
class LiveSkinTests(unittest.TestCase):
    def rig(self, twist=False, method="bone_heat", z1=0.6):
        import bpy

        collection = reset_blender()
        arm = profiles.build_armature(arm_profile(twist), collection, controls=False)
        if twist:
            curve_owner = arm  # twist drivers are part of the profile armature
            self.assertTrue(curve_owner.animation_data.drivers)
        verts, faces = tube(z1=z1)
        mesh = bpy.data.meshes.new("tube")
        mesh.from_pydata(verts, [], faces)
        obj = bpy.data.objects.new("tube", mesh)
        collection.objects.link(obj)
        report = weights.bind_weights(arm, obj, method=method, smooth_iters=12)
        self.assertLessEqual(report["max_weight_sum_error"], 1e-6)
        self.assertLessEqual(report["max_influences"], 4)
        self.assertTrue(obj.modifiers["Armature"].use_deform_preserve_volume)
        return arm, obj

    def test_elbow_sweep_keeps_volume(self):
        for method in ("bone_heat", "geodesic_voxel"):
            with self.subTest(method=method):
                arm, obj = self.rig(method=method)
                report = weights.audit_deformation_volume(obj, arm, ["DEF_lower"], (0, 45, 90, 120))
                self.assertTrue(report.ok, report.failures)
                self.assertEqual([r["angle_deg"] for r in report.rows], [0, 45, 90, 120])

    def test_narrow_falloff_pinches_and_is_reported(self):
        import bpy

        arm, obj = self.rig()
        weights.bind_weights(arm, obj, joint_blend=0, smooth_iters=0)
        report = weights.audit_deformation_volume(obj, arm, ["DEF_lower"], (120,))
        self.assertIn("stretch", report.rows[-1]["problems"])

    def test_linear_blend_half_turn_twist_is_rejected(self):
        arm, obj = self.rig()
        obj.modifiers["Armature"].use_deform_preserve_volume = False
        report = weights.audit_deformation_volume(obj, arm, [("DEF_lower", "Y")], (180,))
        self.assertFalse(report.ok)
        self.assertLess(report.rows[-1]["area_ratio"], 0.2)
        self.assertEqual(tuple(arm.pose.bones["DEF_lower"].rotation_quaternion), (1, 0, 0, 0))

    def test_psd_corrective_follows_swing_not_twist(self):
        import bpy

        arm, obj = self.rig()
        label = weights.install_psd_corrective(obj, arm, "DEF_lower", "X", 90, {0: (0.01, 0, 0)})
        bone = arm.pose.bones["DEF_lower"]
        for quat, want in (((1, 0, 0, 0), 0.0), ((math.cos(math.pi / 8), math.sin(math.pi / 8), 0, 0), 0.5),
                           ((math.cos(math.pi / 4), 0, math.sin(math.pi / 4), 0), 0.0)):
            bone.rotation_quaternion = quat
            arm.update_tag()
            bpy.context.view_layer.update()
            dg = bpy.context.evaluated_depsgraph_get()
            value = obj.data.shape_keys.evaluated_get(dg).key_blocks[label].value
            self.assertAlmostEqual(value, want, places=3)


if __name__ == "__main__":
    unittest.main()
