"""P13.5: living holds (T14) and Channel B direction operators (T17)."""
import math
import unittest

from director_engine.creative import channel_b
from motion_engine import living_hold as lh
from rigging_engine import ik_contact as ik, profiles
from studio_core import wire
from studio_core.io import GateFailureError, SchemaError


def anchor(**changes):
    row = {"id": "a1", "function": "listen", "groups": 1, "covers": [], "events": [],
           "directives": ["listener_micro", "gaze_lead"],
           "dynamics": {"gaze_lead_ms": 120, "reaction_delay_ms": 300, "settle_damping": 0.5,
                        "anticipation_frac": 0.2},
           "applies_to": [], "never": [], "origin": "house", "preview": None}
    row.update(changes)
    return row


def pack(*anchors):
    return {"schema": wire.ANCHOR_PACK_SCHEMA, "show": "s", "mode": "episode", "anchors": list(anchors)}


BEAT = {"id": "b1", "function": "listen", "actor": "mia", "start_s": 1.0, "end_s": 4.0}


class LivingHoldTests(unittest.TestCase):
    def test_ambient_life_is_a_pure_function_of_seed_and_episode_time(self):
        first = [lh.ambient(7, t / 24, fps=(24, 1)) for t in range(0, 480, 7)]
        self.assertEqual(first, [lh.ambient(7, t / 24, fps=(24, 1)) for t in range(0, 480, 7)])
        self.assertNotEqual(lh.breath(7, 2.0), lh.breath(8, 2.0))

    def test_signals_stay_inside_their_limits_and_move_smoothly(self):
        times = [i / 48 for i in range(48 * 30)]
        self.assertTrue(all(0 <= lh.breath(3, t) <= lh.CHEST_SCALE_MAX + 1e-12 for t in times))
        shift = [lh.weight_shift(3, t) for t in times]
        self.assertLessEqual(max(map(abs, shift)), lh.SHIFT_MAX_M)
        self.assertGreater(max(map(abs, shift)), 0.0)
        self.assertLess(max(abs(b - a) for a, b in zip(shift, shift[1:])), 0.002)
        closed = [t for t in times if lh.blink(3, t) > 0.99]
        self.assertTrue(closed)

    def test_characters_on_twos_hold_their_ambient_values(self):
        self.assertEqual(lh.ambient(1, 10 / 24, fps=(24, 1), step=2), lh.ambient(1, 11 / 24, fps=(24, 1), step=2))

    def test_weight_shift_moves_hips_and_keeps_feet_planted(self):
        skeleton = ik.Skeleton(profiles.preset_template("biped", 1.7))
        rest = skeleton.fk(ik.empty_pose())
        moved = lh.apply_weight_shift(skeleton, ik.empty_pose(), 0.018)
        posed = skeleton.fk(moved)
        self.assertAlmostEqual(float(posed["pelvis"][0, 3] - rest["pelvis"][0, 3]), 0.018, places=6)
        for chain in ik.leg_chains(skeleton.profile):
            leg = ik.Leg(skeleton, chain)
            gap = math.dist(skeleton.point(posed, leg.foot, leg.where), skeleton.point(rest, leg.foot, leg.where))
            self.assertLess(gap, 0.002)

    def test_living_hold_band_and_true_freeze(self):
        living = [[(100.0 + 0.3 * f, 200.0)] for f in range(6)]
        self.assertAlmostEqual(lh.check_hold_motion(living, height_px=1080)["mean_px_per_frame_1080"], 0.3)
        still = [[(100.0, 200.0)]] * 6
        lh.check_hold_motion(still, height_px=1080, true_freeze=True)
        for frames, freeze in ((still, False), (living, True)):
            with self.assertRaises(GateFailureError):
                lh.check_hold_motion(frames, height_px=1080, true_freeze=freeze)
        self.assertEqual(set(lh.render_plan(10, 14, true_freeze=True, static_camera=True).values()), {10})
        self.assertEqual(lh.render_plan(10, 12, true_freeze=True, static_camera=False), {10: 10, 11: 11})

    def test_eyes_lead_the_head(self):
        eye, head = lh.eye_head_shift(0.07, 0.0, 30.0)
        self.assertGreater(eye, 25.0)
        self.assertEqual(head, 0.0)
        eye, head = lh.eye_head_shift(2.0, 0.0, 30.0)
        self.assertAlmostEqual(eye + head, 30.0)
        with self.assertRaises(SchemaError):
            lh.breath(1, -1.0)


class ChannelBTests(unittest.TestCase):
    def test_injected_cut_sound_or_unknown_directive_fails_closed(self):
        for bad in (anchor(events=[{"at_ms": 0, "class": "cut", "what": "x"}]),
                    anchor(events=[{"at_ms": 0, "class": "sound_cue", "what": "x"}]),
                    anchor(directives=["teleport"])):
            with self.assertRaises(GateFailureError):
                channel_b.load_pack(pack(bad))

    def test_operators_fill_only_what_the_bundle_left_silent(self):
        rows = channel_b.plan(pack(anchor()), [BEAT])
        self.assertEqual({r["operator"] for r in rows}, {"listener_micro", "gaze_lead"})
        authored = channel_b.plan(pack(anchor()), [{**BEAT, "authored": ["gaze_lead"]}])
        self.assertEqual({r["operator"] for r in authored}, {"listener_micro"})
        self.assertEqual(channel_b.plan(pack(anchor()), [{**BEAT, "authored": ["*"]}]), [])
        self.assertEqual(channel_b.plan(pack(anchor(origin="absent")), [BEAT]), [])
        self.assertEqual(channel_b.plan(pack(), [BEAT]), [])

    def test_output_is_small_returns_to_rest_and_never_touches_feet_or_hands(self):
        everything = anchor(directives=list(channel_b.OPERATORS))
        rows = channel_b.plan(pack(everything), [BEAT])
        source = channel_b.pose_source(rows, "mia")
        for i in range(121):
            t = 1.0 + 3.0 * i / 120
            for pitch, yaw in channel_b.evaluate(rows, "mia", t).values():
                self.assertLessEqual(max(abs(pitch), abs(yaw)), channel_b.MAX_DEG)
            sample = source(t)
            self.assertLessEqual(set(sample["pose"]["rotations"]), set(channel_b.BONES))
            self.assertEqual(sample["pose"]["locations"], {})
        for t in (1.0, 4.0):
            self.assertTrue(all(abs(v) < 1e-9 for pair in channel_b.evaluate(rows, "mia", t).values() for v in pair))
        self.assertEqual(channel_b.evaluate(rows, "other", 2.0), {})


if __name__ == "__main__":
    unittest.main()
