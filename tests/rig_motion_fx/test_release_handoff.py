"""Acting release -> rigid flight -> shot cut -> resumed flight, on one rational clock."""
import math
import tempfile
import unittest
from fractions import Fraction

import numpy as np

from motion_engine import acting
from physics_engine import handoff
from physics_engine.metric import STANDARD_GRAVITY as G

try:
    import bpy
except ImportError:
    bpy = None

NTSC = "24000/1001"
DT = 1001 / 24000


def box(size=0.1, offset=(0.0, 0.0, 0.0)):
    h = size / 2
    return {"vertices": [[offset[0] + x, offset[1] + y, offset[2] + z]
                         for x in (-h, h) for y in (-h, h) for z in (-h, h)], "mass": 0.3}


def start(**over):
    return {"position": [0, 0, 5.0], "quaternion": [1, 0, 0, 0], "velocity": [1.0, 0, 2.0],
            "angular_velocity": [0, 0, 0], **over}


class FlightTests(unittest.TestCase):
    def test_free_flight_is_metric_and_starts_exactly_on_the_release_pose(self):
        out = handoff.simulate_body(start(), box(), NTSC, 13)
        self.assertEqual(out["rows"][0]["pos_m"], [0.0, 0.0, 5.0])
        steps, dt = 12 * out["substeps"], DT / out["substeps"]
        last = out["rows"][-1]
        self.assertAlmostEqual(last["pos_m"][0], 12 * DT, places=9)
        self.assertAlmostEqual(last["pos_m"][2], 5 + 2 * 12 * DT - G * dt * dt * steps * (steps + 1) / 2, places=9)
        self.assertLessEqual(dt, 1 / 240)

    def test_an_off_centre_origin_orbits_the_centre_of_mass(self):
        collider = box(offset=(0.2, 0.0, 0.0))
        com = np.array([0.2, 0, 0])
        omega = [0.0, 0.0, 4.0]
        # Origin velocity that leaves the centre of mass with no velocity at all.
        velocity = (-np.cross(omega, com)).tolist()
        out = handoff.simulate_body(start(velocity=velocity, angular_velocity=omega), collider, 24, 9, gravity=0)
        for row in out["rows"]:
            w, x, y, z = row["quat_wxyz"]
            yaw = 2 * math.atan2(z, w)
            centre = np.add(row["pos_m"], [0.2 * math.cos(yaw), 0.2 * math.sin(yaw), 0])
            np.testing.assert_allclose(centre, [0.2, 0, 5.0], atol=1e-9)
        np.testing.assert_allclose(out["rows"][0]["vel_mps"], velocity, atol=1e-12)

    def test_a_static_table_catches_the_prop(self):
        table = {"vertices": box(1.0)["vertices"], "position": [0, 0, 0.5]}
        out = handoff.simulate_body(start(position=[0, 0, 1.6], velocity=[0, 0, 0]), box(), 24, 48,
                                    statics=[table], restitution=0.0)
        self.assertAlmostEqual(out["rows"][-1]["pos_m"][2], 1.05, delta=0.005)
        self.assertGreater(out["contact_impulses"], 0)

    def test_it_is_deterministic(self):
        spec = start(angular_velocity=[3, 1, 2])
        self.assertEqual(handoff.simulate_body(spec, box(), NTSC, 30), handoff.simulate_body(spec, box(), NTSC, 30))

    def test_a_release_without_a_collider_fails_closed(self):
        result = {"fps": NTSC, "frames": 4, "props": {"cup": []}, "releases": [{"prop": "cup", "frame": 2}]}
        with self.assertRaisesRegex(ValueError, "without a collider"):
            handoff.resolve_releases(result, {})

    def test_mixed_cadence_never_drifts_from_the_audio_clock(self):
        stack = acting.ActingStack(NTSC, 240)
        for frame in range(240):
            self.assertEqual(stack.time_of(frame), Fraction(frame * 1001, 24000))
            held = stack.held_frame(frame, 2)
            self.assertEqual(stack.time_of(held), Fraction((frame - frame % 2) * 1001, 24000))


@unittest.skipUnless(bpy, "needs bpy")
class CutTests(unittest.TestCase):
    """A thrown prop crosses a cut and lands where the uncut take would have put it."""

    def scene(self):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        scene = bpy.context.scene
        scene.render.fps, scene.render.fps_base = 24, 1.001
        scene["studio_shot_id"] = "sh010"
        ball = bpy.data.objects.new("ball", None)
        ball["studio_entity_id"] = "ball"
        scene.collection.objects.link(ball)
        return scene, ball

    def test_release_flight_capture_apply_resume(self):
        from physics_engine import state_delta as sd

        release = {"prop": "ball", "frame": 6, "pos_m": [0, 0, 4.0], "quat_wxyz": [1, 0, 0, 0],
                   "v_release_mps": [1.2, -0.4, 3.0], "omega_release_rps": [2.0, 0.0, 1.0]}
        carried = [{"frame": f, "pos_m": [0, 0, 4.0], "quat_wxyz": [1, 0, 0, 0], "holder": "a", "socket": "hand_r"}
                   for f in range(6)]
        result = {"fps": NTSC, "frames": 18, "props": {"ball": carried}, "releases": [release]}
        track = handoff.resolve_releases(result, {"ball": box()})["ball"]
        self.assertEqual([r["frame"] for r in track], list(range(18)))
        self.assertEqual(track[6]["pos_m"], release["pos_m"])
        self.assertEqual((track[5]["holder"], track[6]["holder"]), ("a", None))
        self.assertEqual(len(result["props"]["ball"]), 6, "the acting result is not modified")

        scene, ball = self.scene()
        handoff.bake_track(ball, track, start_frame=1)
        with tempfile.TemporaryDirectory() as folder:
            delta = sd.capture_shot_end_state(scene, None, 18, NTSC, shot_start_frame=1, artifact_root=folder)
            seeds = sd.initial_conditions(delta)
            scene, ball = self.scene()
            report = sd.apply_incoming_deltas(scene, None, delta, 101, artifact_root=folder)
        self.assertLessEqual(report["max_pos_diff_m"], 1e-4)
        self.assertGreaterEqual(report["min_quat_dot"], 0.9999)

        resumed = handoff.simulate_body(seeds["ball"], box(), NTSC, 10)["rows"]
        uncut = handoff.simulate_body(handoff.release_conditions(release), box(), NTSC, 21)["rows"]
        # The uncut take's frame 11 is the cut pose (release + 11 frames = shot frame 17).
        for after, truth in zip(resumed, uncut[11:]):
            np.testing.assert_allclose(after["pos_m"], truth["pos_m"], atol=0.01)
            self.assertGreaterEqual(abs(float(np.dot(after["quat_wxyz"], truth["quat_wxyz"]))), 0.999)


if __name__ == "__main__":
    unittest.main()
