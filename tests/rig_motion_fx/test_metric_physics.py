"""P09.3 metric physics: one SI clock, rational rates, inertia on moving pins."""
from __future__ import annotations

import math
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path

import numpy as np

from physics_engine import cloth, collisions, convex, metric, rigid, rotating, secondary, softbody

NTSC = "24000/1001"


def box(half=0.1):
    return [[x * half, y * half, z * half] for x in (-1, 1) for y in (-1, 1) for z in (-1, 1)]


class ClockTests(unittest.TestCase):
    def test_every_rate_steps_at_240_hz_or_finer_on_an_exact_clock(self):
        for fps in (1, 12, 24, NTSC, 25, "30000/1001", 30, 48, 60, 120, 240):
            timing = metric.clock(fps)
            self.assertLessEqual(Fraction(1) / (timing.rate * timing.substeps), metric.MAX_STEP, fps)
            self.assertGreater(Fraction(1) / (timing.rate * max(timing.substeps - 1, 1)),
                               metric.MAX_STEP if timing.substeps > 1 else 0)
        self.assertEqual(metric.clock(NTSC).time(24000), 1001.0)

    def test_damping_per_second_does_not_depend_on_step_count(self):
        self.assertAlmostEqual(metric.retention(0.03, 10, 4) ** 10, (1 - 0.03) ** 4)

    def test_frame_rate_storage_form(self):
        self.assertEqual(metric.fps_value("48/2"), 24)
        self.assertEqual(metric.fps_value(NTSC), NTSC)


class SolverTests(unittest.TestCase):
    def test_free_fall_uses_standard_gravity_on_ntsc_time(self):
        frames = 25
        t = metric.clock(NTSC).time(frames - 1)
        points, _ = rigid.simulate([0, 0, 50], [1, 0, 0], frames, NTSC)
        expected = 50 - 0.5 * metric.STANDARD_GRAVITY * t * t
        self.assertAlmostEqual(points[-1][2], expected, delta=0.5 * metric.STANDARD_GRAVITY * t * metric.clock(NTSC).step * 1.01)
        self.assertAlmostEqual(points[-1][0], t, places=9)

    def test_sphere_solvers_accept_rational_rates(self):
        bodies = [{"pos": [0, 0, 2], "velocity": [1, 0, 0], "radius": 0.2, "mass": 1},
                  {"pos": [1, 0, 2], "velocity": [-1, 0, 0], "radius": 0.2, "mass": 1}]
        _, stats = collisions.simulate(bodies, 12, NTSC)
        self.assertEqual(stats["substeps_per_frame"], metric.clock(NTSC).substeps)
        _, stats = rotating.simulate(bodies, 12, NTSC)
        self.assertEqual(stats["substeps"], metric.clock(NTSC).substeps)

    def test_convex_and_soft_solvers_never_step_coarser_than_the_metric_clock(self):
        body = {"vertices": box(), "position": [0, 0, 1], "velocity": [0.5, 0, 0]}
        state = convex.prepare({"bodies": [body], "fps": NTSC, "substeps": 2, "frames": 3})
        self.assertEqual(state["sub"], metric.clock(NTSC).substeps)
        tetra = {"vertices": [[0, 0, 1], [1, 0, 1], [0, 1, 1], [0, 0, 2]], "tetrahedra": [[0, 1, 2, 3]],
                 "fps": NTSC, "frames": 3}
        self.assertEqual(softbody.prepare(tetra)["substeps"], metric.clock(NTSC).substeps)

    def test_ntsc_sequences_publish_and_register_with_an_exact_rate(self):
        from physics_engine import mesh_cache

        with tempfile.TemporaryDirectory() as folder:
            result = convex.publish({"bodies": [{"vertices": box(), "position": [0, 0, 1]}],
                                     "fps": NTSC, "frames": 4}, Path(folder) / "out")
            self.assertEqual(result["fps"], NTSC)
            self.assertEqual(mesh_cache._stored_fps(result["fps"]), NTSC)
        with self.assertRaises(ValueError):
            mesh_cache._stored_fps("48/2")  # not canonical
        with self.assertRaises(ValueError):
            mesh_cache._stored_fps(23.976)

    def test_secondary_spring_runs_on_ntsc(self):
        frames = [{"actors": {"a": {"yaw": 0.0, "loc": [i * 0.05, 0, 0], "joints": {}, "vis": True}}}
                  for i in range(12)]
        spec = {"stiffness": 70.0, "damping": 12.0, "amplitude": 0.2, "response": 1.0, "wind": [1, 0, 0],
                "at": 0.0, "until": 10.0, "fade_in": 0.0, "fade_out": 0.0}
        samples = secondary.spring_track(frames, "a", "Head", NTSC, spec)
        self.assertEqual(len(samples), 12)
        self.assertGreater(max(abs(x) for x, _ in samples), 0)


class MovingClothTests(unittest.TestCase):
    def spec(self, **extra):
        return {"origin": [0, 0, 2], "size": [1, 1], "rows": 8, "cols": 8, **extra}

    def test_pins_carry_the_sheet_and_the_free_edge_lags(self):
        keys = [[0, 0, 0, 0, 0], [0.25, 0, 0, 0, 0], [0.75, 0, 0.6, 0, 0], [2.0, 0, 0.6, 0, 0]]
        baked = cloth.simulate(self.spec(root_keys=keys), 40, NTSC)
        mid = metric.clock(NTSC).time(12)
        pins = np.array(baked["vertices"][12][:8])
        self.assertAlmostEqual(pins[:, 1].mean(), np.interp(mid, [0.25, 0.75], [0, 0.6]), places=9)
        hem = np.array(baked["vertices"][12][-8:])
        self.assertLess(hem[:, 1].mean(), pins[:, 1].mean() - 0.1)  # inertia, not a rigid follow
        self.assertLess(baked["max_relative_constraint_error"], 0.25)
        self.assertEqual(baked["substeps"], 11)

    def test_cadence_holds_the_sheet_with_its_owner(self):
        keys = [[0, 0, 0, 0, 0], [1.0, 0.4, 0, 0, 30]]
        ones = cloth.simulate(self.spec(root_keys=keys), 9, 24)["vertices"]
        twos = cloth.simulate(self.spec(root_keys=keys, cadence=2), 9, 24)["vertices"]
        for i in range(9):
            self.assertEqual(twos[i], ones[i - i % 2])

    def test_next_shot_continues_from_the_carried_state(self):
        full = cloth.simulate(self.spec(wind=[0, 4, 0]), 21, 24)
        first = cloth.simulate(self.spec(wind=[0, 4, 0]), 11, 24)
        second = cloth.simulate(self.spec(wind=[0, 4, 0], initial_state=first["final_state"]), 11, 24)
        np.testing.assert_allclose(second["vertices"][0], full["vertices"][10], atol=1e-12)
        np.testing.assert_allclose(second["vertices"][-1], full["vertices"][20], atol=2e-3)

    def test_teleporting_pins_and_bad_keys_are_refused(self):
        with self.assertRaisesRegex(ValueError, "half a grid cell"):
            cloth.simulate(self.spec(root_keys=[[0, 0, 0, 0, 0], [0.05, 9, 0, 0, 0], [2, 9, 0, 0, 0]]), 12, 24)
        with self.assertRaisesRegex(ValueError, "Root keys"):
            cloth.simulate(self.spec(root_keys=[[0, 1, 0, 0, 0], [2, 1, 0, 0, 0]]), 12, 24)


if __name__ == "__main__":
    unittest.main()
