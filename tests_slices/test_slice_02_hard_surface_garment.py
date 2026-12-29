"""Slice 02: Hard-surface prop tier gate, legible rich-text display, multi-panel garment & UV seam continuity."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

from fabrication_engine import composition, prop_tiers, rich_text
from rigging_engine import native_garment, pattern_drape
from tests_slices import conftest as C
from visual_asset_engine.uv_bake import audit_uv


class Slice02HardSurfaceGarmentTests(unittest.TestCase):
    def test_prop_tier_display_garment_and_uv_audit(self) -> None:
        # 1. Prop tier promotion + budget enforcement
        decision = prop_tiers.evaluate_tier(
            {"asset_id": "plaque_01", "read_required": True, "has_grip": False},
            animatic_stats={"plaque_01": {"sw": 0.04}},
        )
        self.assertEqual(decision.to_tier, "HERO_INTERACTIVE")
        self.assertTrue(prop_tiers.enforce_tier_budget("HERO_INTERACTIVE", 12_500)["passed"])

        # 2. Multi-panel garment validation & mesh build
        pattern = {
            "schema": "studio-garment-pattern/v1",
            "garment_id": "vest_2panel",
            "units": "metres",
            "panels": [
                {
                    "panel_id": "front",
                    "fabric_id": "canvas",
                    "grain_angle_deg": 0.0,
                    "outline_2d_m": [[0.0, 0.0], [0.36, 0.0], [0.36, 0.48], [0.0, 0.48]],
                    "place_3d": {"position": [0.0, -0.15, 1.1], "rotation_euler": [0.0, 0.0, 0.0], "wrap_radius_m": 0.22},
                    "grid_spacing_m": 0.08,
                },
                {
                    "panel_id": "back",
                    "fabric_id": "canvas",
                    "grain_angle_deg": 0.0,
                    "outline_2d_m": [[0.0, 0.0], [0.36, 0.0], [0.36, 0.48], [0.0, 0.48]],
                    "place_3d": {"position": [0.0, 0.15, 1.1], "rotation_euler": [0.0, 0.0, 3.14159], "wrap_radius_m": 0.22},
                    "grid_spacing_m": 0.08,
                },
            ],
            "seams": [
                {"seam_id": "side_l", "panel_a": "front", "edge_a": [3, 0], "panel_b": "back", "edge_b": [1, 2], "kind": "sewn", "ease_ratio": 1.0},
            ],
            "trims": [
                {"trim_id": "hem_stripe", "panel_id": "front", "path_2d_m": [[0.02, 0.05], [0.34, 0.05]], "profile_mm": 3.0, "raised_height_mm": 1.2, "material_id": "trim_brass"}
            ],
            "cache": {
                "format": "abc",
                "rel_path": "caches/vest_2panel.abc",
                "fps_rational": "24/1",
                "preroll_frames": 12,
            },
            "uv_pattern_layer": "UVPattern",
        }
        validated = native_garment.validate_pattern(pattern)
        mesh_data = pattern_drape.build_panel_mesh_data(validated)
        self.assertGreater(len(mesh_data["vertices"]), 12)
        self.assertGreater(len(mesh_data["faces"]), 8)

        # 3. Clean UV seam continuity check on non-overlapping quad sheet (2 triangles)
        uvs = np.array(
            [
                [[0.1, 0.1], [0.9, 0.1], [0.9, 0.9]],
                [[0.1, 0.1], [0.9, 0.9], [0.1, 0.9]],
            ],
            dtype=np.float64,
        )
        pos = np.array(
            [
                [[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [1.0, 1.0, 0.0]],
                [[0.0, 0.0, 0.0], [1.0, 1.0, 0.0], [0.0, 1.0, 0.0]],
            ],
            dtype=np.float64,
        )
        uv_res = audit_uv(uvs, pos, resolution=512)
        self.assertEqual(uv_res["overlap"], 0.0)
        self.assertGreater(uv_res["fill"], 0.5)
        self.assertLessEqual(uv_res["area_stretch_p95"], 1.05)

        # 4. Rich text display surface renders legible non-blank image via composition + rich_text
        with tempfile.TemporaryDirectory(prefix="slice02_") as td:
            out_png = Path(td) / "display.png"
            rs = {
                "title": {
                    "kind": "font",
                    "studio_font": "montserrat_900",
                    "license": "OFL",
                    "source": "Bundled",
                    "author": "Montserrat Project",
                }
            }
            blobs = composition.resources(rs, C.REPO_ROOT)
            layer = {
                "kind": "text",
                "id": "sign",
                "bounds": [16, 16, 224, 96],
                "text": "OPEN",
                "font": "title",
                "font_size": 44,
                "color": "#f4d35e",
                "align": "center",
                "rich": {"runs": [{"text": "OPEN", "font": "title", "size": 44, "color": "#f4d35e"}]},
            }
            im, rep = composition.compose(
                {"size": [256, 128], "background": "#121822", "layers": [layer]},
                rs,
                blobs,
            )
            rich_text.receipt(layer, rep["layers"][0], {k: composition.sha(v) for k, v in blobs.items()})
            im.save(out_png)
            arr = np.asarray(Image.open(out_png).convert("RGB"))
            self.assertGreater(float(arr.std()), 15.0, "Rendered display text is blank/flat")


if __name__ == "__main__":
    unittest.main()
