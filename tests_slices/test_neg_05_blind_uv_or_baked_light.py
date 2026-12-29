"""Negative Control 05: Unrebaked/overlapping/OOB UV atlas and baked frontal albedo lighting rejected."""

from __future__ import annotations

import unittest

import numpy as np

from production_engine.verify import metrics
from visual_asset_engine.uv_bake import audit_uv


class Neg05BlindUvOrBakedLightTests(unittest.TestCase):
    def test_bad_uv_and_baked_frontal_light_rejected(self) -> None:
        # 1a. Tile-crossing UV triangle rejected by audit_uv
        cross_uvs = np.array([[[-0.2, 0.1], [1.4, 0.1], [1.4, 0.9]]], dtype=np.float64)
        cross_pos = np.array([[[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [1.0, 1.0, 0.0]]], dtype=np.float64)
        with self.assertRaises(ValueError):
            audit_uv(cross_uvs, cross_pos, resolution=256)

        # 1b. Two overlapping triangles in [0.1, 0.9] UV space rejected via overlap > 0.5
        overlap_uvs = np.array(
            [
                [[0.1, 0.1], [0.9, 0.1], [0.9, 0.9]],
                [[0.1, 0.1], [0.9, 0.1], [0.9, 0.9]],
            ],
            dtype=np.float64,
        )
        overlap_pos = np.array(
            [
                [[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [1.0, 1.0, 0.0]],
                [[0.0, 0.0, 0.1], [1.0, 0.0, 0.1], [1.0, 1.0, 0.1]],
            ],
            dtype=np.float64,
        )
        uv_res = audit_uv(overlap_uvs, overlap_pos, resolution=256)
        self.assertGreater(uv_res["overlap"], 0.5, f"False accept on overlapping UV: {uv_res}")

        # 2. Baked frontal spotlight gradient across albedo texture
        yy, xx = np.mgrid[0:64, 0:64]
        r = np.sqrt(((xx - 32.0) / 32.0) ** 2 + ((yy - 32.0) / 32.0) ** 2)
        spotlight = np.clip(1.0 - 0.85 * r, 0.05, 1.0)
        albedo = np.repeat(spotlight[:, :, None], 3, axis=2)
        lit_res = metrics.detect_baked_albedo_lighting(albedo)
        self.assertTrue(lit_res["baked_lighting_detected"], f"False accept on baked frontal lighting: {lit_res}")


if __name__ == "__main__":
    unittest.main()
