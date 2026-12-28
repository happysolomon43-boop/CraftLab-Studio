"""P09.3 ``state-delta/v1`` across a real cut (Blender parts need ``bpy``)."""
from __future__ import annotations

import math
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path

from physics_engine import state_delta as sd
from studio_core.types import quat_axis_angle
from tests.rig_motion_fx.rig_fixtures import HAS_BPY, reset_blender

FPS = "24000/1001"
DT = float(Fraction(1001, 24000))


class RateTests(unittest.TestCase):
    def test_second_order_velocity_is_exact_for_constant_acceleration(self):
        g, dt = 9.80665, 1 / 24
        z = [-0.5 * g * t * t for t in (2 * dt, dt, 0.0)]  # newest first
        velocity, omega = sd.end_rates([[0, 0, v] for v in z], [[1, 0, 0, 0]] * 3, dt)
        self.assertAlmostEqual(velocity[2], -g * 2 * dt, places=9)
        self.assertEqual(omega, [0.0, 0.0, 0.0])

    def test_impact_on_the_last_frame_is_not_extrapolated(self):
        velocity, _ = sd.end_rates([[0, 0, 0.1], [0, 0, 0.0], [0, 0, 0.3]], [[1, 0, 0, 0]] * 3, 0.1)
        self.assertAlmostEqual(velocity[2], 1.0)

    def test_angular_velocity_is_world_radians_per_second(self):
        quats = [quat_axis_angle((0, 0, 1), a) for a in (0.2, 0.1, 0.0)]
        _, omega = sd.end_rates([[0, 0, 0]] * 3, quats, 0.05)
        self.assertAlmostEqual(omega[2], 2.0, places=9)

    def test_hinge_angle_separates_twist_from_swing(self):
        rest = quat_axis_angle((1, 0, 0), 0.4)
        turned = sd.quat_mul(rest, quat_axis_angle((0, 0, 1), 1.2))
        angle, swing = sd.hinge_angle(turned, rest, (0, 0, 1))
        self.assertAlmostEqual(angle, 1.2)
        self.assertLess(swing, 1e-9)
        _, swing = sd.hinge_angle(quat_axis_angle((0, 1, 0), 0.3), [1, 0, 0, 0], (0, 0, 1))
        self.assertAlmostEqual(swing, 0.3)

    def test_light_state_levels(self):
        self.assertEqual(sd.light_state(0.0, 100), ("off", 0.0))
        self.assertEqual(sd.light_state(100.0, 100), ("on", 1.0))
        self.assertEqual(sd.light_state(25.0, 100), ("dim", 0.25))


@unittest.skipUnless(HAS_BPY, "needs bpy")
class TwoShotTests(unittest.TestCase):
    """Shot A changes the world; shot B starts from untouched assets and must inherit it."""

    START_A, END_A, START_B = 101, 148, 301

    def build(self):
        import bpy

        reset_blender()
        scene = bpy.context.scene
        scene.render.fps, scene.render.fps_base = 24, 1.001
        scene["studio_shot_id"] = "sh010"

        def cube(name, location, size=0.2, **tags):
            mesh = bpy.data.meshes.new(name)
            h = size / 2
            mesh.from_pydata([(x, y, z) for x in (-h, h) for y in (-h, h) for z in (-h, h)], [],
                             [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4),
                              (1, 5, 7, 3)])
            obj = bpy.data.objects.new(name, mesh)
            obj.location = location
            for key, value in tags.items():
                obj[key] = value
            scene.collection.objects.link(obj)
            return obj

        frame = cube("door_frame", (2, 0, 0), studio_entity_id="door_frame", studio_entity_kind="kit")
        frame.rotation_euler.z = math.radians(30)
        leaf = cube("door_leaf", (0.5, 0, 0), studio_joint_id="door", studio_joint_axis="z",
                    studio_joint_closed_deg=0.0, studio_joint_open_deg=100.0)
        leaf.parent = frame
        cube("ball", (0, 0, 2), studio_entity_id="ball")
        cube("crate", (0, 3, 0.1), studio_entity_id="crate", studio_cadence=2)
        jar = cube("jar", (1, 1, 0.5), studio_entity_id="jar", studio_state_tag="intact")
        for tag in ("intact", "broken"):
            variant = cube("jar_" + tag, (0, 0, 0), studio_variant_state=tag)
            variant.parent = jar
        data = bpy.data.lights.new("lamp", type="POINT")
        data.energy = 80
        lamp = bpy.data.objects.new("lamp", data)
        lamp["studio_light_id"] = "lamp"
        lamp["studio_full_energy"] = 80.0
        scene.collection.objects.link(lamp)
        return scene

    def perform(self, scene):
        """Animate shot A: hinge swings open, ball flies, crate steps on twos, jar breaks, paint spills."""
        objects = scene.objects
        leaf, ball, crate, lamp = (objects[n] for n in ("door_leaf", "ball", "crate", "lamp"))
        for f in range(self.START_A, self.END_A + 1):
            u = (f - self.START_A) / (self.END_A - self.START_A)
            t = (f - self.START_A) * DT
            leaf.rotation_euler.z = math.radians(75) * u
            leaf.keyframe_insert("rotation_euler", frame=f)
            ball.location = (1.5 * t, 0, 2 - 0.5 * 9.80665 * t * t / 10)
            ball.rotation_euler.x = 3.0 * t
            ball.keyframe_insert("location", frame=f)
            ball.keyframe_insert("rotation_euler", frame=f)
            if (f - self.START_A) % 2 == 0:  # authored on twos, held between
                for key_frame in (f, f + 1):
                    crate.location = (0.8 * t, 3, 0.1)
                    crate.keyframe_insert("location", frame=key_frame)
        lamp.data.energy = 80
        lamp.data.keyframe_insert("energy", frame=self.START_A)
        lamp.data.energy = 20
        lamp.data.keyframe_insert("energy", frame=self.END_A)
        objects["jar"]["studio_state_tag"] = "broken"
        objects["jar"]["studio_damaged_frac"] = 0.7

        import bpy

        for name, tags in (("paint", {"studio_decal_id": "paint", "studio_surface_id": "floor",
                                      "studio_decal_material": "red_paint"}),
                           ("shards", {"studio_residue_id": "shards", "studio_residue_kind": "debris"})):
            mesh = bpy.data.meshes.new(name)
            mesh.from_pydata([(-0.2, -0.1, 0), (0.2, -0.1, 0), (0.2, 0.1, 0), (-0.2, 0.1, 0)], [],
                             [(0, 1, 2, 3)])
            obj = bpy.data.objects.new(name, mesh)
            obj.location = (1.0, 1.2, 0.002)
            for key, value in tags.items():
                obj[key] = value
            scene.collection.objects.link(obj)

    def capture(self, folder):
        scene = self.build()
        self.perform(scene)
        return sd.capture_shot_end_state(scene, None, self.END_A, FPS, shot_start_frame=self.START_A,
                                         artifact_root=folder)

    def test_capture_measures_the_last_frame(self):
        with tempfile.TemporaryDirectory() as folder:
            delta = self.capture(folder)
            self.assertEqual((delta["source_shot_id"], delta["end_frame"], delta["fps_rational"]),
                             ("sh010", self.END_A - self.START_A, FPS))
            rows = {r["entity_id"]: r for r in delta["transforms"]}
            t = (self.END_A - self.START_A) * DT
            self.assertAlmostEqual(rows["ball"]["vel_mps"][0], 1.5, places=3)
            self.assertAlmostEqual(rows["ball"]["vel_mps"][2], -9.80665 * t / 10, places=2)
            self.assertAlmostEqual(rows["ball"]["omega_rps"][0], 3.0, places=3)
            # On twos the crate still moves at 0.8 m/s, not alternately 0 and 1.6.
            self.assertAlmostEqual(rows["crate"]["vel_mps"][0], 0.8, places=3)
            door = delta["joints_and_doors"][0]
            self.assertAlmostEqual(math.degrees(door["angle_rad"]), 75, places=3)
            self.assertAlmostEqual(door["open_frac"], 0.75, places=4)
            self.assertEqual(delta["lights"], [{"id": "lamp", "state": "dim", "level": 0.25}])
            self.assertEqual(delta["prop_states"][0]["state_tag"], "broken")
            self.assertAlmostEqual(delta["decals"][0]["size_m"][0], 0.4, places=5)
            self.assertTrue((Path(folder) / delta["sim_residues"][0]["artifact_uri"]).is_file())

    def test_next_shot_inherits_the_world(self):
        with tempfile.TemporaryDirectory() as folder:
            delta = self.capture(folder)
            scene = self.build()
            report = sd.apply_incoming_deltas(scene, None, delta, self.START_B, artifact_root=folder)
            self.assertLessEqual(report["max_pos_diff_m"], 1e-4)
            self.assertGreaterEqual(report["min_quat_dot"], 0.9999)
            scene.frame_set(self.START_B)
            jar = scene.objects["jar"]
            self.assertEqual(jar["studio_state_tag"], "broken")
            self.assertTrue(scene.objects["jar_intact"].hide_render)
            self.assertFalse(scene.objects["jar_broken"].hide_render)
            self.assertAlmostEqual(scene.objects["lamp"].data.energy, 20, places=3)
            paint = scene.objects["decal_paint"]
            self.assertFalse(paint.hide_render)
            self.assertAlmostEqual(paint.matrix_world.translation.z, 0.002, places=5)
            self.assertEqual(len(scene.objects["residue_shards"].data.vertices), 4)
            self.assertIn("ball", report["initial_conditions"])
            self.assertNotIn("jar", report["initial_conditions"])
            # The residue did not exist before the cut.
            scene.frame_set(self.START_B - 1)
            self.assertTrue(scene.objects["residue_shards"].hide_render)
            # A second capture of the untouched first frame reproduces the carried state.
            again = sd.capture_shot_end_state(scene, {"shot_id": "sh020"}, self.START_B, FPS,
                                              shot_start_frame=self.START_B, artifact_root=folder)
            self.assertEqual(again["joints_and_doors"][0]["id"], "door")
            self.assertAlmostEqual(again["joints_and_doors"][0]["angle_rad"],
                                   delta["joints_and_doors"][0]["angle_rad"], places=5)

    def test_scene_worker_applies_every_channel(self):
        """The compiled-shot path must not silently drop decals, lights or residue."""
        import importlib.util

        import bpy

        path = Path(__file__).resolve().parents[2] / "blender" / "studio_scene_worker.py"
        spec = importlib.util.spec_from_file_location("studio_scene_worker_under_test", path)
        worker = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(worker)
        with tempfile.TemporaryDirectory() as folder:
            delta = self.capture(folder)
            scene = self.build()
            scene.frame_start = self.START_B
            result = worker._apply_revision_tracks_and_overrides(
                bpy, {"overrides": {"state_deltas": [delta]}}, Path(folder))
            self.assertLessEqual({"ball", "door", "lamp", "paint", "shards", "jar"}, set(result["state_deltas"]))
            scene.frame_set(self.START_B)
            self.assertAlmostEqual(scene.objects["lamp"].data.energy, 20, places=3)
            self.assertIn("decal_paint", scene.objects)

    def test_a_constraint_that_overrides_the_state_fails_the_cut(self):
        import bpy

        with tempfile.TemporaryDirectory() as folder:
            delta = self.capture(folder)
            scene = self.build()
            anchor = bpy.data.objects.new("anchor", None)
            scene.collection.objects.link(anchor)
            constraint = scene.objects["ball"].constraints.new("COPY_LOCATION")
            constraint.target = anchor
            with self.assertRaisesRegex(sd.ContinuityError, "ball"):
                sd.apply_incoming_deltas(scene, None, delta, self.START_B, artifact_root=folder)

    def test_edited_artifact_and_missing_entity_fail_before_any_change(self):
        with tempfile.TemporaryDirectory() as folder:
            delta = self.capture(folder)
            path = Path(folder) / delta["sim_residues"][0]["artifact_uri"]
            original = path.read_bytes()
            tampered = original.replace(b"1.2", b"1.5", 1)
            self.assertNotEqual(tampered, original)
            path.write_bytes(tampered)
            scene = self.build()
            with self.assertRaisesRegex(sd.ContinuityError, "SHA-256"):
                sd.apply_incoming_deltas(scene, None, delta, self.START_B, artifact_root=folder)
            self.assertIsNone(scene.objects["ball"].animation_data)
            path.write_bytes(original)
            scene.objects["ball"].pop("studio_entity_id")
            with self.assertRaisesRegex(ValueError, "nothing bound to"):
                sd.apply_incoming_deltas(scene, None, delta, self.START_B, artifact_root=folder)

    def test_a_tracked_light_must_declare_what_on_means(self):
        scene = self.build()
        del scene.objects["lamp"]["studio_full_energy"]
        with self.assertRaisesRegex(ValueError, "studio_full_energy"):
            sd.bind_assembly(scene)

    def test_wrong_scene_clock_is_refused(self):
        scene = self.build()
        scene.render.fps, scene.render.fps_base = 30, 1.0
        with self.assertRaisesRegex(ValueError, "fps"):
            sd.capture_shot_end_state(scene, None, 110, FPS, shot_start_frame=101)


@unittest.skipUnless(HAS_BPY, "needs bpy")
class PoseCarryTests(unittest.TestCase):
    def test_armature_pose_and_cloth_shape_carry_over(self):
        import bpy

        def build():
            reset_blender()
            scene = bpy.context.scene
            armature = bpy.data.armatures.new("rig")
            obj = bpy.data.objects.new("rig", armature)
            scene.collection.objects.link(obj)
            bpy.context.view_layer.objects.active = obj
            bpy.ops.object.mode_set(mode="EDIT")
            bone = armature.edit_bones.new("spine")
            bone.head, bone.tail = (0, 0, 0), (0, 0, 1)
            bpy.ops.object.mode_set(mode="OBJECT")
            obj["studio_deform_id"] = "rig"
            mesh = bpy.data.meshes.new("flag")
            mesh.from_pydata([(0, 0, 1), (1, 0, 1), (1, 0, 0), (0, 0, 0)], [], [(0, 1, 2, 3)])
            flag = bpy.data.objects.new("flag", mesh)
            flag["studio_deform_id"] = "flag"
            scene.collection.objects.link(flag)
            return scene

        with tempfile.TemporaryDirectory() as folder:
            scene = build()
            bone = scene.objects["rig"].pose.bones["spine"]
            bone.rotation_mode = "QUATERNION"
            bone.rotation_quaternion = quat_axis_angle((1, 0, 0), 0.5)
            scene.objects["flag"].data.vertices[2].co = (1.3, 0.2, 0.1)
            delta = sd.capture_shot_end_state(scene, {"shot_id": "s1"}, 1, "24/1", artifact_root=folder,
                                              shot_start_frame=1)
            fresh = build()
            sd.apply_incoming_deltas(fresh, None, delta, 5, artifact_root=folder)
            fresh.frame_set(5)
            carried = fresh.objects["rig"].pose.bones["spine"].rotation_quaternion
            self.assertAlmostEqual(carried[0], math.cos(0.25), places=6)
            graph = bpy.context.evaluated_depsgraph_get()
            posed = fresh.objects["flag"].evaluated_get(graph).to_mesh()
            self.assertAlmostEqual(posed.vertices[2].co.x, 1.3, places=5)
            self.assertAlmostEqual(fresh.objects["flag"].data.vertices[2].co.x, 1.0, places=6)


if __name__ == "__main__":
    unittest.main()
