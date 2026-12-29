"""Slice 05: Single SubjectGraph shared across cel, voxel, brick & hybrid_2d_25d with live Blender shader checks."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import numpy as np

from director_engine.creative import breakdown, subject_graph
from look_engine import styles as look_styles
from tests_slices import conftest as C
from visual_asset_engine.modeling import stylized_mediums


class Slice05MultiStyleSubjectTests(unittest.TestCase):
    def test_single_subject_graph_across_four_styles(self) -> None:
        sg = subject_graph.validate_subject_graph(C.make_subject_graph("multi_style_01"))
        base_hash = sg.sha256()

        plans = {}
        for med in ("cel", "voxel", "brick", "hybrid_2d_25d"):
            prof = breakdown.resolve_style("realistic_3d", shot_style={"medium": med})
            self.assertEqual(prof.medium, med)
            plans[med] = look_styles.style_plan_from_profile(prof.to_dict())
            self.assertEqual(sg.sha256(), base_hash)  # shared identity hash invariant

        self.assertEqual(plans["cel"]["shading"], "cel")
        self.assertEqual(plans["cel"]["contour"], "inverted_hull")
        self.assertEqual(plans["hybrid_2d_25d"]["contour"], "lineart")
        self.assertTrue(plans["hybrid_2d_25d"]["allow_standard_2d"])

        # Exposure cadence table on-2s
        exp = stylized_mediums.build_exposure_table(12, cadence=2, frame_start=0)
        self.assertEqual(len(exp), 6)
        self.assertEqual([r["frame"] for r in exp], [0, 2, 4, 6, 8, 10])
        self.assertTrue(all(r["hold_frames"] == 2 for r in exp))

        # Pure-python voxel & brick mesh data hygiene
        voxels = np.zeros((3, 3, 3), dtype=np.int32)
        voxels[1, 1, 1] = 1
        vox_res = stylized_mediums.build_voxel_chunk(voxels, voxel_size_m=0.1)
        self.assertEqual(vox_res["quad_count"], 6)
        brick_res = stylized_mediums.build_brick_assembly(
            [{"studs_x": 2, "studs_y": 4, "plates_z": 3, "grid_pos": [0, 0, 0], "color": [0.84, 0.27, 0.25]}]
        )
        self.assertEqual(len(brick_res["instances"]), 1)
        self.assertAlmostEqual(brick_res["stud_diameter_m"], 0.0048, delta=1e-4)

        if not C.has_blender():
            self.skipTest("Blender not installed for live cel/GPv3 verification")
        import blender_runtime

        with tempfile.TemporaryDirectory(prefix="slice05_") as td:
            d = Path(td)
            out_json = d / "style_out.json"
            script = d / "check_styles.py"
            script.write_text(
                f"""
import json, sys, pathlib
import bpy
sys.path.insert(0, {str(C.REPO_ROOT)!r})
from look_engine import styles
from visual_asset_engine.modeling import stylized_mediums

bpy.ops.wm.read_factory_settings(use_empty=True)
mat = styles.build_cel_shader(bpy, 'SliceCel', '#cc4433', coordinates='uv')
findings = styles.temporal_findings(mat, deforming=True)
gp = stylized_mediums.build_gpv3_layer(bpy, 'SliceGP', strokes=[{{'points': [[0,0,0],[1,0,0],[1,0,1]]}}], cadence=2, total_frames=6, frame_start=1)
pathlib.Path({str(out_json)!r}).write_text(json.dumps({{
    'mat_name': mat.name,
    'temporal_findings': findings,
    'gp_name': gp['object'].name,
    'gp_api': gp['api'],
}}))
""",
                encoding="utf-8",
            )
            res = blender_runtime.run_managed(script, project_dir=d, timeout_s=90, capture_output=True)
            self.assertEqual(res["returncode"], 0, res.get("stderr", ""))
            data = json.loads(out_json.read_text(encoding="utf-8"))
            self.assertEqual(data["temporal_findings"], [])
            self.assertEqual(data["gp_name"], "SliceGP")
            self.assertEqual(data["gp_api"], "grease_pencils")


if __name__ == "__main__":
    unittest.main()
