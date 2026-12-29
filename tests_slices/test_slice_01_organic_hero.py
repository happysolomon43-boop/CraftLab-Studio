"""Slice 01: Organic hero S0-S5 rung progression, anatomical head/eye visibility, weights & Identity Bible sheet."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from production_engine.verify import metrics
from studio_core.io import write_json_atomic
from tests_slices import conftest as C
from visual_asset_engine.modeling import face_geometry
from visual_asset_engine.modeling.sculpt_pipeline import rungs


class Slice01OrganicHeroTests(unittest.TestCase):
    def test_s0_to_s5_organic_hero_with_face_visibility_and_metrics(self) -> None:
        head = face_geometry.build_head(segments=48, rings=36)
        verts = np.asarray(head.skin.vertices, dtype=np.float64)
        tris = []
        for f in head.skin.faces:
            if len(f) == 3:
                tris.append([f[0], f[1], f[2]])
            elif len(f) == 4:
                tris.append([f[0], f[1], f[2]])
                tris.append([f[0], f[2], f[3]])
        faces = np.asarray(tris, dtype=np.int64)
        # Validate non-primitive organic density and silhouette departure from pure sphere/box
        org = metrics.check_non_primitive_organic(verts, faces, min_vertices=128, min_primitive_residual=0.02)
        self.assertTrue(org["passed"], org)

        # Eye blink/yaw visibility check on real anatomical head geometry inside Blender BVHTree
        if C.has_blender():
            import blender_runtime

            with tempfile.TemporaryDirectory(prefix="slice01_vis_") as vtd:
                vd = Path(vtd)
                vis_json = vd / "vis.json"
                vis_script = vd / "check_vis.py"
                vis_script.write_text(
                    f"""
import json, pathlib, sys
from mathutils.bvhtree import BVHTree
sys.path.insert(0, {str(C.REPO_ROOT)!r})
from visual_asset_engine.modeling import character_craft, face_geometry

head = face_geometry.build_head(segments=48, rings=36)
tree = BVHTree.FromPolygons(head.skin.vertices.tolist(), head.skin.faces)
vis = float(character_craft.pupil_visibility(tree, head.eye_centres["L"], head.eye_radius, camera_yaw_deg=0.0))
pathlib.Path({str(vis_json)!r}).write_text(json.dumps({{"visible_fraction": vis}}), encoding="utf-8")
""",
                    encoding="utf-8",
                )
                res = blender_runtime.run_managed(vis_script, project_dir=vd, timeout_s=90, capture_output=True)
                self.assertEqual(res["returncode"], 0, res.get("stderr", ""))
                vis_front = float(json.loads(vis_json.read_text(encoding="utf-8"))["visible_fraction"])
                self.assertGreater(vis_front, 0.5)

        # Synthetic weight-sum check against <=1e-3 rig test tolerance
        rig_check = metrics.rig_contact_metrics(
            {"weight_sum_err": 2e-4, "foot_drift_m": 0.002, "hover_m": 0.001, "penetration_m": 0.001,
             "min_bend_ratio": 0.85, "eye_occluded": False},
            stride_m=0.8,
            limb_m=0.5,
            mode="test",
        )
        self.assertTrue(rig_check["passed"], rig_check)

        # Landmark NME & 4-value silhouette IoU
        lm = np.array([[0.0, 0.0], [10.0, 0.0], [5.0, 6.0], [3.0, 9.0]])
        self.assertLess(metrics.landmark_nme(lm, lm, mode="face", inter_ocular_px=10.0)["nme"], 1e-3)
        gt = np.zeros((64, 64), dtype=np.uint8)
        gt[16:48, 16:48] = 255
        self.assertEqual(metrics.silhouette_iou_dice(gt, gt)["iou"], 1.0)

        # Progress S0 -> S5 through real sculpt_pipeline.rungs manifest gate
        with tempfile.TemporaryDirectory(prefix="slice01_") as td:
            d = Path(td)
            brief = d / "brief.json"
            sg = d / "subject_graph.json"
            blend = d / "hero.blend"
            geo = d / "geometry_report.json"
            clay = d / "clay_sheet.png"
            uv = d / "uv_audit.json"
            topo = d / "topology_audit.json"
            fit = d / "fit_report.json"
            bake = d / "bake_report.json"
            bible = d / "identity_bible.png"
            pose = d / "pose_clearance.json"

            write_json_atomic(brief, {"schema": rungs.BRIEF_SCHEMA, "description": "Organic hero sculptor test subject", "height_m": 1.72})
            write_json_atomic(sg, C.make_subject_graph("hero_01"))
            blend.write_bytes(b"BLENDER-placeholder-for-rung-hash")
            write_json_atomic(geo, {"summary": {"errors": 0, "warnings": 0}})
            write_json_atomic(uv, {"passed": True})
            write_json_atomic(topo, {"passed": True})
            write_json_atomic(fit, {"passed": True})
            write_json_atomic(bake, {"passed": True})
            write_json_atomic(pose, {"passed": True})

            im = Image.new("RGB", (512, 256), (40, 44, 52))
            draw = ImageDraw.Draw(im)
            draw.ellipse([180, 40, 332, 216], fill=(195, 165, 145))
            im.save(clay)
            im.save(bible)

            ev = {
                "brief": brief,
                "subject_graph": sg,
                "blend": blend,
                "geometry_report": geo,
                "clay_sheet": clay,
                "uv_audit": uv,
                "topology_audit": topo,
                "fit_report": fit,
                "bake_report": bake,
                "bible_sheet": bible,
                "pose_clearance": pose,
            }
            for rung in ("S0", "S1", "S2", "S3", "S4", "S5"):
                rec = rungs.submit_rung(d, "hero_01", rung, ev)
                self.assertTrue(rec["passed"], f"Rung {rung} failed: {rec}")
            self.assertEqual(rungs.load_manifest(d, "hero_01")["current_rung"], "S5")


if __name__ == "__main__":
    unittest.main()
