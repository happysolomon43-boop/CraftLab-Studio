"""Tier budgets reject bad or undersized values; referenced surface maps are never skipped."""
import math
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS

from fabrication_engine.blender_backend import install_surfaces, surface_maps
from fabrication_engine.prop_tiers import TIERS, enforce_tier_budget


class TierBudgetInputTests(unittest.TestCase):
    def test_texture_size_is_bounded_on_both_sides(self):
        for tier, budget in TIERS.items():
            for size in (budget.texture_min, budget.texture_max):
                self.assertTrue(enforce_tier_budget(tier, 10, texture_size=size)["passed"], (tier, size))
            low = enforce_tier_budget(tier, 10, texture_size=budget.texture_min - 1)
            self.assertFalse(low["passed"])
            self.assertIn("below", low["violations"][0])
            self.assertFalse(enforce_tier_budget(tier, 10, texture_size=budget.texture_max + 1)["passed"])

    def test_invalid_values_raise_in_every_tier(self):
        for tier in TIERS:
            for fill in (math.nan, math.inf, -math.inf, -0.01, 1.01, True, "0.7"):
                with self.assertRaisesRegex(ValueError, "uv_fill", msg=(tier, fill)):
                    enforce_tier_budget(tier, 10, uv_fill=fill)
            for size in (0, -1, 2048.0, True):
                with self.assertRaisesRegex(ValueError, "texture_size", msg=(tier, size)):
                    enforce_tier_budget(tier, 10, texture_size=size)
        for fill in (0.65, 1):
            self.assertTrue(enforce_tier_budget("HERO_INTERACTIVE", 10, uv_fill=fill)["passed"])


class SurfaceMapTests(unittest.TestCase):
    def test_present_maps_resolve_and_missing_or_escaping_ones_fail(self):
        with tempfile.TemporaryDirectory() as folder:
            d = Path(folder)
            (d / "rough.png").write_bytes(b"x")
            found = surface_maps(d, {"a": {"roughness_map": "rough.png"}})
            self.assertEqual(found, {("a", "roughness_map"): d / "rough.png"})
            for ref in ("gone.png", "../rough.png", str(d / "rough.png"), ".."):
                for key in ("normal_map", "metallic_map", "roughness_map"):
                    with self.assertRaisesRegex(ValueError, "a." + key):
                        surface_maps(d, {"a": {key: ref}})

    def test_a_missing_map_fails_before_materials_change(self):
        materials = ["original"]
        ob = NS(data=NS(polygons=[0], loops=[], uv_layers=NS(active=NS(data=[])), materials=materials))
        evidence = {"face_surfaces": ["a"], "surfaces": {"a": {"normal_map": "gone.png"}}}
        with tempfile.TemporaryDirectory() as folder, self.assertRaisesRegex(ValueError, "missing"):
            install_surfaces(None, None, ob, Path(folder), evidence, {"uvs": []})
        self.assertEqual(materials, ["original"])


if __name__ == "__main__":
    unittest.main()
