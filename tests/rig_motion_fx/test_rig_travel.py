"""Audit regressions: retargeted travel stays in place and a stopped walk stands on both feet."""
import unittest

from motion_engine import acting
from rigging_engine import ik_contact as ik, profiles


class RetargetAndStopTests(unittest.TestCase):
    def setUp(self):
        self.tall = profiles.preset_template("biped", 1.8)
        self.clip = ik.generate_gait_cycle(self.tall, "walk", 1.2)

    def test_retarget_keeps_the_start_and_scales_only_travel(self):
        for f in self.clip["frames"]:
            f["root"] = [f["root"][0] + 10.0, f["root"][1] + 5.0, f["root"][2]]
        out = ik.retarget_cross_proportion(self.tall, profiles.preset_template("biped", 1.0), self.clip)
        self.assertEqual(out["frames"][0]["root"][:2], [10.0, 5.0])
        ratio = out["scale_ratio"]
        travel = self.clip["frames"][-1]["root"][1] - self.clip["frames"][0]["root"][1]
        self.assertAlmostEqual(out["frames"][-1]["root"][1] - 5.0, travel * ratio, places=9)

    def test_retarget_rescales_an_extracted_root_track(self):
        source = ik.extract_root_motion(self.clip, self.tall)
        out = ik.retarget_cross_proportion(self.tall, profiles.preset_template("biped", 1.0), source)
        self.assertAlmostEqual(out["root_track"][0]["velocity_mps"][1],
                               source["root_track"][0]["velocity_mps"][1] * out["scale_ratio"], places=9)

    def test_stopped_walk_has_every_foot_down(self):
        count = len(self.clip["frames"])
        for wanted in (0.3, 0.77, 1.1, 1.9):
            stop = acting.planted_stop(self.clip, wanted)
            index = int((stop / self.clip["cycle_s"] % 1.0) * count + 1e-7) % count
            for rows in self.clip["stance_windows"].values():
                self.assertTrue(any(a <= index < b for a, b in rows), (wanted, index))
            self.assertLess(abs(stop - wanted), self.clip["cycle_s"] / 2)


if __name__ == "__main__":
    unittest.main()
