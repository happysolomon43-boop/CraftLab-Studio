"""P13.5: Action-Port contact solve (P13-T15)."""
from __future__ import annotations

import math
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from motion_engine import choreography as C  # noqa: E402
from studio_core.io import GateFailureError, SchemaError  # noqa: E402
from studio_registry import action_ports as A  # noqa: E402

FPS = (24, 1)
REST = (0.3, 0.0, 0.9)
HANDLE = (0.5, -0.4, 1.0)
CUE = 61_234                         # falls inside frame 30, between two on-2s drawings


def door_plan(cue: int | None = CUE, verb: str = "open", object_class: str = "door"):
    port = A.find_port(A.DEFAULT_PORTS, "humanoid", verb, object_class)
    return A.plan_contact(port, 0, 192_000, fps=FPS, cue_sample=cue)


def exact(frame, goal):
    return {"frame": frame}, goal


class ChoreographyTests(unittest.TestCase):
    def solve(self, plan=None, **over):
        options = {"fps": FPS, "frames": (0, 96), "rest_at": lambda f: REST, "socket_at": lambda f: HANDLE,
                   "solve": exact, **over}
        return C.solve_action(plan or door_plan(), **options)

    def test_frame_sample_inverts_frame_at(self):
        for fps in ((24, 1), (24000, 1001), (30000, 1001)):
            for frame in (0, 1, 29, 1629):
                self.assertEqual(A.frame_at(C.frame_sample(frame, fps), fps), frame)
                if frame:
                    self.assertEqual(A.frame_at(C.frame_sample(frame, fps) - 1, fps), frame - 1)

    def test_cued_contact_lands_on_the_exact_frame_on_twos(self):
        plan = door_plan()
        self.assertEqual(plan["contact_frame"], 30)
        out = self.solve(plan, step=2, frames=(1, 96))          # odd grid: frame 30 is not on it
        self.assertEqual(out["drawn"][30], 30)
        self.assertEqual(out["drawn"][31], 30)
        self.assertNotEqual(out["drawn"][29], 30)
        self.assertEqual(out["metrics"]["max_gap_m"], 0.0)

    def test_contact_inside_a_frame_shows_contact_on_that_frame(self):
        plan = door_plan(cue=C.frame_sample(30, FPS) + 1999)    # last sample of frame 30
        goal, phase = C.hand_goal(plan, 30, fps=FPS, rest=REST, socket_at=lambda f: HANDLE)
        self.assertEqual(phase, "contact")
        self.assertEqual(goal, HANDLE)

    def test_hand_follows_a_moving_socket_and_releases_where_it_let_go(self):
        plan = door_plan()
        swing = lambda f: (HANDLE[0], HANDLE[1] + 0.005 * max(f - 30, 0), HANDLE[2])
        reached = {}

        def solve(frame, goal):
            reached[frame] = goal
            return {}, goal

        self.solve(plan, socket_at=swing, solve=solve)
        start = plan["phases"]["release"][0]
        let_go = swing(A.frame_at(start - 1, FPS))
        first = A.frame_at(start, FPS) + 1
        u = C.phase_at(plan, C.frame_sample(first, FPS))[1]
        expected = tuple(r + (s - r) * (1 - C.ease(u)) for r, s in zip(REST, let_go))
        for a, b in zip(reached[first], expected):
            self.assertAlmostEqual(a, b)

    def test_unreachable_socket_fails_closed(self):
        def short_arm(frame, goal):
            return {}, (goal[0], goal[1] + 0.0021, goal[2])     # 2.1 mm short

        with self.assertRaises(GateFailureError) as caught:
            self.solve(solve=short_arm)
        self.assertEqual(caught.exception.code, "ERR_CONTACT_GAP")
        self.assertAlmostEqual(caught.exception.details["max_gap_m"], 0.0021)

    def test_authored_pose_is_left_alone_outside_the_move(self):
        out = self.solve()
        self.assertNotIn(95, out["poses"])
        self.assertEqual(C.hand_weight("walk", 0.5), 0.0)
        self.assertEqual(C.hand_weight("settle", 0.5), 0.0)

    def test_contact_frame_outside_the_shot_is_refused(self):
        with self.assertRaises(SchemaError):
            self.solve(frames=(40, 96))

    def test_state_delta_records_completed_actions_only(self):
        plan = door_plan()
        request = {"actor": "mira", "object_id": "door_main"}
        done = C.state_delta([(plan, request)], shot_id="sh010", end_frame=96, fps=FPS)
        self.assertEqual(done["joints_and_doors"],
                         [{"id": "door_main", "angle_rad": math.pi / 2, "open_frac": 1.0}])
        C.verify_state_delta(done, [(plan, request)], fps=FPS)
        early = C.state_delta([(plan, request)], shot_id="sh010", end_frame=31, fps=FPS)
        self.assertEqual(early["joints_and_doors"], [])
        C.verify_state_delta(early, [(plan, request)], fps=FPS)
        with self.assertRaises(GateFailureError):
            C.verify_state_delta({**done, "joints_and_doors": []}, [(plan, request)], fps=FPS)

    def test_hand_over_attaches_to_the_receiver(self):
        plan = door_plan(cue=None, verb="hand_over", object_class="handheld")
        request = {"actor": "mira", "object_id": "cup", "end_pos_m": [0, 0, 1], "receiver": "jon"}
        delta = C.state_delta([(plan, request)], shot_id="sh010", end_frame=96, fps=FPS)
        self.assertEqual(delta["transforms"][0]["attached_to"], "jon:hand_r")
        with self.assertRaises(SchemaError):
            C.state_delta([(plan, {**request, "receiver": "mira"})], shot_id="s", end_frame=96, fps=FPS)


if __name__ == "__main__":
    unittest.main()
