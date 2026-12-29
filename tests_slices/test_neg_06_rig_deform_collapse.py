"""Negative Control 06: Mid-bend ratio < 0.72, foot slide > 1%, and occluded eyeball rejected."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from production_engine.verify import metrics
from tests_slices import conftest as C


class Neg06RigDeformCollapseTests(unittest.TestCase):
    def test_bend_collapse_foot_slide_and_occluded_eye_rejected(self) -> None:
        rep = metrics.rig_contact_metrics(
            {"min_bend_ratio": 0.58, "foot_drift_m": 0.025, "eye_occluded": True},
            stride_m=0.8,
            limb_m=0.5,
        )
        self.assertFalse(rep["passed"], f"False accept on rig collapse: {rep}")
        self.assertFalse(rep["checks"]["bend_ratio"])
        self.assertFalse(rep["checks"]["foot_drift"])
        self.assertFalse(rep["checks"]["eye_visibility"])

        # Live pupil_visibility check inside Blender when a solid occluder sits directly in front of the eye
        if not C.has_blender():
            self.skipTest("Blender not installed for BVHTree pupil_visibility occlusion check")
        import blender_runtime

        with tempfile.TemporaryDirectory(prefix="neg06_") as td:
            d = Path(td)
            out_json = d / "occ.json"
            script = d / "check_occ.py"
            script.write_text(
                f"""
import json, pathlib, sys
from mathutils.bvhtree import BVHTree
sys.path.insert(0, {str(C.REPO_ROOT)!r})
from visual_asset_engine.modeling import character_craft, face_geometry

head = face_geometry.build_head(segments=48, rings=36)
eye = head.eye_centres["L"]
ex, ey, ez = float(eye[0]), float(eye[1]), float(eye[2])
verts = [
    (ex - 0.04, ey - 0.02, ez - 0.04),
    (ex + 0.04, ey - 0.02, ez - 0.04),
    (ex + 0.04, ey - 0.02, ez + 0.04),
    (ex - 0.04, ey - 0.02, ez + 0.04),
]
tree = BVHTree.FromPolygons(verts, [(0, 1, 2, 3)])
vis = float(character_craft.pupil_visibility(tree, eye, head.eye_radius, camera_yaw_deg=0.0))
pathlib.Path({str(out_json)!r}).write_text(json.dumps({{"visible_fraction": vis}}), encoding="utf-8")
""",
                encoding="utf-8",
            )
            res = blender_runtime.run_managed(script, project_dir=d, timeout_s=90, capture_output=True)
            self.assertEqual(res["returncode"], 0, res.get("stderr", ""))
            vis = float(json.loads(out_json.read_text(encoding="utf-8"))["visible_fraction"])
            self.assertLess(vis, 0.1, f"False accept on occluded eyeball: {vis}")


if __name__ == "__main__":
    unittest.main()
