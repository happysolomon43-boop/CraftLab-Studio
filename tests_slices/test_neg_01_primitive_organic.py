"""Negative Control 01: Raw UV-sphere / cube assembly rejected as organic hero."""

from __future__ import annotations

import unittest
from types import SimpleNamespace as N

from production_engine.verify import metrics
from tests_slices import conftest as C
from visual_asset_engine.modeling.sculpt_pipeline import rung_checks


class Neg01PrimitiveOrganicTests(unittest.TestCase):
    def test_raw_cube_and_uv_sphere_rejected(self) -> None:
        cube_v, cube_f = C.make_cube_mesh(0.5)
        cube_res = metrics.check_non_primitive_organic(cube_v, cube_f)
        self.assertFalse(cube_res["passed"], f"False accept on cube: {cube_res}")

        sph_v, sph_f = C.make_uv_sphere(1.0, stacks=12, slices=16)
        sph_res = metrics.check_non_primitive_organic(sph_v, sph_f)
        self.assertFalse(sph_res["passed"], f"False accept on UV sphere: {sph_res}")

        # Triangulated box without seams rejected by topology_report()
        polys = [N(loop_total=3) for _ in range(12)]
        fake_obj = N(name="body", type="MESH", data=N(polygons=polys, edges=[N(use_seam=False)]))
        topo = rung_checks.topology_report([fake_obj], {"body": "deforming_hero"})
        self.assertFalse(topo["passed"], f"False accept on raw primitive topology: {topo}")


if __name__ == "__main__":
    unittest.main()
