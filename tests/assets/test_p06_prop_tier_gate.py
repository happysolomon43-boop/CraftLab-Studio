"""P06.2: a declared prop tier is promoted from content and its budget is enforced."""
import unittest

from fabrication_engine.prop_tiers import TIERS, gate_recipe


def recipe(tier="MIDGROUND", **extra):
    return {"asset": "sign_v1", "prop_tier": {"tier": tier}, **extra}


TILES = {"face": [0, 0, 1024, 800]}


class PropTierGate(unittest.TestCase):
    def test_a_prop_inside_budget_is_recorded(self):
        record = gate_recipe(recipe(), 5_000, [1024, 1024], TILES)
        self.assertEqual((record["declared"], record["tier"]), ("MIDGROUND", "MIDGROUND"))
        self.assertEqual(record["texture_size"], 1024)
        self.assertAlmostEqual(record["atlas_fill"], 0.78125)

    def test_contact_and_reading_promote_to_the_hero_budget(self):
        for extra in ({"attachment": {"a": 1}}, {"interaction": {"a": 1}}, {"mechanisms": [1]}):
            with self.assertRaisesRegex(ValueError, "HERO_INTERACTIVE.*below", msg=extra):
                gate_recipe(recipe("BACKGROUND", **extra), 500, [1024, 1024], TILES)
        read = recipe()
        read["prop_tier"]["read_required"] = True
        record = gate_recipe(read, 500, [2048, 2048], {"face": [0, 0, 2048, 1600]})
        self.assertEqual(record["tier"], "HERO_INTERACTIVE")

    def test_framing_promotes(self):
        near = recipe("BACKGROUND")
        near["prop_tier"]["min_cam_dist_m"] = 6
        self.assertEqual(gate_recipe(near, 500, [1024, 1024], TILES)["tier"], "MIDGROUND")

    def test_each_violation_is_reported(self):
        with self.assertRaisesRegex(ValueError, "tri_count.*texture_size.*uv_fill"):
            gate_recipe(recipe(), TIERS["MIDGROUND"].max_tris + 1, [512, 512], {"face": [0, 0, 8, 8]})

    def test_malformed_declarations_are_refused(self):
        for bad in (None, {}, {"tier": "HUGE"}, {"tier": ""}, {"tier": "HERO", "extra": 1},
                    {"tier": "HERO", "screen_weight": 2}, {"tier": "HERO", "min_cam_dist_m": True},
                    {"tier": "HERO", "read_required": "yes"}):
            with self.assertRaises(ValueError, msg=bad):
                gate_recipe({"asset": "sign_v1", "prop_tier": bad}, 10, [2048, 2048], TILES)


if __name__ == "__main__":
    unittest.main()
