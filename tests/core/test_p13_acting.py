"""P13.5: acting composition, door and prop motion, carried state, and the camera and master guards."""
from __future__ import annotations

import math
import tempfile
import types
import unittest
from pathlib import Path

from motion_engine import acting_pass, choreography as C, living_hold
from production_engine.runtime import scene_compiler as sc
from studio_core.io import GateFailureError, StudioError
from studio_pipeline import masters
from studio_pipeline.backends import _camera_placed
from studio_registry import action_ports as A

FPS = (24, 1)
IDENTITY = [1.0, 0.0, 0.0, 0.0]


def spec(**over):
    hold = {"subject_id": "mia", "start_frame": 0, "end_frame": 48, "true_freeze": False, "seed": 11}
    return {"fps": list(FPS), "start_frame": 0, "end_frame": 48, "step": 1, "holds": [hold], "direction": [], **over}


def base(bones=("chest", "head"), frames=range(48)):
    return {f: {"rotations": {b: list(IDENTITY) for b in bones},
                "scales": {b: [1.0, 1.0, 1.0] for b in bones}} for f in frames}


def plan(verb, object_class):
    port = A.find_port(A.DEFAULT_PORTS, "humanoid", verb, object_class)
    return A.plan_contact(port, 0, 192_000, fps=FPS)


class ActingPassTests(unittest.TestCase):
    def test_breath_scales_only_the_chest_and_never_along_its_length(self):
        out = acting_pass.compose(spec(), "mia", base())
        self.assertEqual(set(out["scales"]), {"chest"})
        self.assertTrue(all(row[1] == 1.0 and row[0] == row[2] for row in out["scales"]["chest"].values()))
        self.assertTrue(any(row[0] > 1.0 for row in out["scales"]["chest"].values()))
        self.assertEqual(out["missing"], [])

    def test_breath_amp_scales_the_breath_and_not_the_authored_pose(self):
        posed = base()
        for row in posed.values():
            row["scales"]["chest"] = [1.2, 1.0, 1.2]
        full = acting_pass.compose(spec(), "mia", posed)["scales"]["chest"]
        half = acting_pass.compose({**spec(), "breath_amp": 0.5}, "mia", posed)["scales"]["chest"]
        for frame, row in full.items():
            self.assertAlmostEqual(half[frame][0] - 1.2, (row[0] - 1.2) * 0.5)

    def test_a_shot_boundary_does_not_ramp_but_a_mid_shot_hold_does(self):
        full = acting_pass.offsets(spec(), "mia", 0)
        inner = spec(holds=[{**spec()["holds"][0], "start_frame": 12, "end_frame": 36}])
        self.assertEqual(acting_pass.offsets(inner, "mia", 12)["hip_shift_m"], 0.0)
        self.assertNotEqual(full["hip_shift_m"], 0.0)

    def test_true_freeze_locks_every_signal_at_the_onset(self):
        frozen = spec(holds=[{**spec()["holds"][0], "start_frame": 6, "true_freeze": True}])
        rows = [acting_pass.offsets(frozen, "mia", f) for f in range(16, 40)]
        self.assertEqual(len({(r["chest_scale"], r["hip_shift_m"], r["hip_bob_m"], r["blink"]) for r in rows}), 1)

    def test_a_rig_without_a_chest_reports_it_instead_of_dropping_breath_silently(self):
        out = acting_pass.compose(spec(), "mia", base(bones=("head",)))
        self.assertEqual(out["missing"], ["chest"])
        self.assertEqual(out["scales"], {})

    def test_a_short_hold_between_weight_shifts_still_moves_the_hips(self):
        for seed in range(40):
            rows = [living_hold.ambient(seed, 2.0 + f / 24, fps=FPS) for f in range(24)]
            path = sum(math.hypot(b["hip_shift_m"] - a["hip_shift_m"], b["hip_bob_m"] - a["hip_bob_m"])
                       for a, b in zip(rows, rows[1:]))
            self.assertGreater(path, 0.002, f"seed {seed} is nearly frozen")
            self.assertTrue(all(abs(r["hip_shift_m"]) <= living_hold.SHIFT_MAX_M for r in rows))
            self.assertTrue(all(-living_hold.BOB_M <= r["hip_bob_m"] <= 0 for r in rows))

    def test_the_motion_floor_is_dropped_only_when_asked(self):
        still = [[(10.0, 10.0)]] * 4
        with self.assertRaises(GateFailureError):
            living_hold.check_hold_motion(still, height_px=1080)
        self.assertFalse(living_hold.check_hold_motion(still, height_px=1080, floor=False)["floor_gated"])
        fast = [[(10.0 * f, 0.0)] for f in range(4)]
        with self.assertRaises(GateFailureError):
            living_hold.check_hold_motion(fast, height_px=1080, floor=False)


class ObjectMotionTests(unittest.TestCase):
    def test_door_opens_from_closed_during_operate_and_closes_from_where_it_was(self):
        opening, closing = plan("open", "door"), plan("close", "door")
        start, end = opening["phases"]["operate"]
        seen = [C.joint_angle(opening, {"angle_rad": 1.2}, C.object_progress(opening, f, fps=FPS, shot_start=0), None)
                for f in range(A.frame_at(start, FPS), A.frame_at(end, FPS) + 2)]
        self.assertEqual(seen[0], 0.0)
        self.assertAlmostEqual(seen[-1], 1.2)
        self.assertEqual(seen, sorted(seen))
        self.assertAlmostEqual(C.joint_angle(closing, {}, 0.0, 1.2), 1.2)
        self.assertAlmostEqual(C.joint_angle(closing, {}, 1.0, 1.2), 0.0)

    def test_props_travel_to_their_end_pose(self):
        request = {"end_pos_m": [1.0, 2.0, 3.0]}
        before = ([0.0, 0.0, 0.0], IDENTITY)
        self.assertEqual(C.prop_transform(request, 0.0, before)[0], [0.0, 0.0, 0.0])
        self.assertEqual(C.prop_transform(request, 0.5, before)[0], [0.5, 1.0, 1.5])
        self.assertEqual(C.prop_transform(request, 1.0, before)[0], [1.0, 2.0, 3.0])

    def test_an_opened_door_is_carried_until_something_closes_it(self):
        def delta_for(verb, carried):
            pairs = [(plan(verb, "door"), {"object_id": "door", "socket": "handle", "actor": "mia"})]
            delta = C.state_delta(pairs, shot_id="s", end_frame=96, fps=FPS)
            return C.carry_forward(carried, delta, pairs)

        opened = delta_for("open", {})
        self.assertAlmostEqual(opened["door"]["angle_rad"], math.pi / 2)
        self.assertEqual(delta_for("close", opened)["door"]["angle_rad"], 0.0)


class SceneGuardTests(unittest.TestCase):
    def compile(self, camera):
        with tempfile.TemporaryDirectory() as tmp:
            return sc.compile_scene_revision(Path(tmp), "sh_a", frame_range=[0, 24], cameras=[camera])

    def test_static_camera_placement_and_optics_survive_compilation(self):
        given = {"id": "CAM_PROD_main", "location": [0, -3, 1.5], "rotation_euler": [1.57, 0, 0], "lens": 40,
                 "dof": {"focus_distance": 3.0}}
        kept = self.compile(given).cameras[0]
        self.assertEqual(kept["location"], [0.0, -3.0, 1.5])
        self.assertEqual(kept["lens"], 40.0)
        self.assertEqual(kept["dof"], {"focus_distance": 3.0})
        self.assertNotIn("location", self.compile({"id": "CAM_PROD_main"}).cameras[0])

    def test_malformed_camera_values_are_refused(self):
        for bad in ({"location": [0, 1]}, {"lens": 0}, {"rotation_euler": [float("nan"), 0, 0]}):
            with self.assertRaises(StudioError):
                self.compile({"id": "CAM_PROD_main", **bad})

    def test_a_camera_that_is_not_where_the_bundle_put_it_fails_verification(self):
        matrix = [[1, 0, 0, 0.0], [0, 1, 0, -3.0], [0, 0, 1, 1.5], [0, 0, 0, 1]]
        self.assertTrue(_camera_placed(matrix, [0.0, -3.0, 1.5]))
        self.assertFalse(_camera_placed(matrix, [0.0, -3.0, 1.6]))
        self.assertTrue(_camera_placed(matrix, None))

    def test_a_driver_reachable_twice_is_removed_once_and_plain_structs_are_skipped(self):
        curve = types.SimpleNamespace(data_path="value", driver=types.SimpleNamespace(type="SCRIPTED"))
        keys = types.SimpleNamespace(name="Key", animation_data=types.SimpleNamespace(drivers=[curve]))
        mesh = types.SimpleNamespace(name="body", shape_keys=keys)

        class PlainStruct:
            def values(self):
                raise TypeError("this type doesn't support IDProperties")

        data = types.SimpleNamespace(meshes={"body": mesh}, shape_keys={"Key": keys}, prefs=PlainStruct())
        self.assertEqual(len(list(masters._scripted_drivers(types.SimpleNamespace(data=data)))), 1)


if __name__ == "__main__":
    unittest.main()
