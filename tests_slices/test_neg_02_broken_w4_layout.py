"""Negative Control 02: Floating prop, wall-clipping actor & keep-out hit rejected by W4 & contact audits."""

from __future__ import annotations

import unittest

from production_engine.verify import metrics
from tests_slices import conftest as C
from world_engine import dressing


class Neg02BrokenW4LayoutTests(unittest.TestCase):
    def test_floating_prop_wall_clip_and_keepout_hit_rejected(self) -> None:
        # Keep-out overlap
        keepout = C.make_obb((0.0, 0.0, 0.0), (2.0, 2.0, 2.2))
        prop = C.make_obb((1.5, 1.0, 0.0), (2.5, 1.8, 0.9))
        self.assertTrue(dressing.boxes_overlap(keepout, prop), "False accept on keep-out collision")

        # Wall-clipping actor box intersecting wall triangle
        wall_tris = [
            ((2.0, -1.0, 0.0), (2.0, 3.0, 0.0), (2.0, 3.0, 3.0)),
            ((2.0, -1.0, 0.0), (2.0, 3.0, 3.0), (2.0, -1.0, 3.0)),
        ]
        actor_box = C.make_obb((1.8, 0.5, 0.0), (2.2, 1.1, 1.75))
        self.assertTrue(dressing.box_hits_triangles(actor_box, wall_tris), "False accept on wall clipping")

        # Floating prop (hover > 0.5% limb length)
        contact = metrics.rig_contact_metrics({"hover_m": 0.08, "penetration_m": 0.0}, stride_m=0.8, limb_m=0.5)
        self.assertFalse(contact["passed"], f"False accept on floating prop: {contact}")


if __name__ == "__main__":
    unittest.main()
