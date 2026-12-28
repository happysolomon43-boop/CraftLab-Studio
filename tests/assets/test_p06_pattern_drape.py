"""Panel meshing and sewing rules that need no Blender. Live drape: ``blender_p06_smoke.py``."""
import copy
import math
import unittest

from rigging_engine.pattern_drape import build_panel_mesh_data, weld_map


def pattern(outline=None):
    radius = 0.19

    def panel(pid, phi, width):
        return {"panel_id": pid, "fabric_id": "twill", "grain_angle_deg": 0.0, "grid_spacing_m": 0.04,
                "outline_2d_m": [[0, 0], [width, 0], [width, 0.5], [0, 0.5]], "pin_edges": [[2, 3]],
                "place_3d": {"position": [radius * math.sin(phi), -radius * math.cos(phi), 1.1],
                             "rotation_euler": [0, 0, phi], "wrap_radius_m": radius}}

    front, back = panel("front", 0.0, 0.54), panel("back", math.pi, 0.54)
    if outline:
        front["outline_2d_m"] = outline
        front.pop("pin_edges")
    return {"schema": "studio-garment-pattern/v1", "garment_id": "g", "units": "metres", "panels": [front, back],
            "seams": [] if outline else [
                {"seam_id": s, "panel_a": "front", "edge_a": a, "panel_b": "back", "edge_b": b, "kind": "sewn",
                 "ease_ratio": 1.0} for s, a, b in (("left", [3, 0], [1, 2]), ("right", [1, 2], [3, 0]))],
            "cache": {"format": "abc", "rel_path": "g.abc", "fps_rational": "24/1", "preroll_frames": 12}}


class PatternMeshTests(unittest.TestCase):
    def test_panels_curl_towards_the_body_and_seams_are_not_twisted(self):
        data = build_panel_mesh_data(pattern())
        for x, y, _ in data["vertices"]:
            self.assertAlmostEqual(math.hypot(x, y), 0.19, places=6)       # one tube round the body
        self.assertTrue(data["sewing_edges"])
        for a, b in data["sewing_edges"]:
            self.assertAlmostEqual(data["vertices"][a][2], data["vertices"][b][2], places=6)
            self.assertLess(math.dist(data["vertices"][a], data["vertices"][b]), 0.1)

    def test_sewn_corners_stay_free_and_weld_one_to_one(self):
        data = build_panel_mesh_data(pattern())
        sewn = {i for pair in data["sewing_edges"] for i in pair}
        self.assertTrue(data["pinned"])
        self.assertFalse(sewn & set(data["pinned"]))
        remap, groups = weld_map(len(data["vertices"]), data["sewing_edges"])
        self.assertEqual(len(groups), len(data["vertices"]) - len(data["sewing_edges"]))
        self.assertTrue(all(remap[a] == remap[b] for a, b in data["sewing_edges"]))

    def test_concave_outlines_keep_their_shape_with_no_loose_vertices(self):
        notched = [[0, 0], [0.4, 0], [0.4, 0.5], [0.28, 0.5], [0.2, 0.35], [0.12, 0.5], [0, 0.5]]
        spec = pattern(notched)
        data = build_panel_mesh_data(spec)
        front = sum(1 for _, y, _ in data["vertices"] if y < 0.02)
        used = {i for face in data["faces"] for i in face}
        self.assertEqual(used, set(range(len(data["vertices"]))))
        self.assertGreater(front, 40)

    def test_bad_edges_are_refused(self):
        bad = copy.deepcopy(pattern())
        bad["seams"][0]["edge_a"] = [0, 2]
        with self.assertRaisesRegex(ValueError, "neighbouring"):
            build_panel_mesh_data(bad)
        bad = copy.deepcopy(pattern())
        bad["panels"][0]["pin_edges"] = [[0, 2]]
        with self.assertRaisesRegex(ValueError, "pin_edges"):
            build_panel_mesh_data(bad)


if __name__ == "__main__":
    unittest.main()
