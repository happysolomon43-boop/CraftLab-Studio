"""Screen weight is measured from proxy geometry through real cameras, never assumed."""
import json
import math
import tempfile
import unittest
from pathlib import Path

from director_engine.creative import binding, screen_weight as W
from director_engine.creative.breakdown import compile_breakdown
from fabrication_engine import prop_tiers

from tests.core.test_p04_creative_and_registry import _identity_mat
from tests.core.test_p04_integrity import CLOCK, intent


def graph(height=1.0, half_width=0.1, name="thing"):
    """One part whose two sockets give it a box ``height`` tall standing on the origin."""
    socket = lambda z: {"matrix_4x4": _identity_mat(0, 0, z), "radius_m": half_width, "axis_role": "Z"}
    return {"schema": "studio-subject-graph/v1", "subject_id": name, "identity_bible_sha256": "",
            "nodes": [{"part_id": "body", "geometry_role": "rigid_prop",
                       "sockets": {"base": socket(half_width), "top": socket(height - half_width)}}], "edges": []}


def views(distance=5.0, *, asset=(0, 0, 0), target=(0, 0, 0.5), second=None):
    camera = {"position_m": [0, -distance, 0.5], "target_m": list(target), "fov_v_deg": 40}
    shots = {"0": {"camera": camera, "placements": {"thing": {"position_m": list(asset)}}}}
    if second:
        shots["1"] = second
    return {"schema": W.VIEWS_SCHEMA, "frame_size": [1920, 1080],
            "assets": {"thing": {"subject_graph": "thing.json", "tier": "H0"}}, "shots": shots}


class Projection(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        (self.root / "thing.json").write_text(json.dumps(graph()))

    def sw(self, spec):
        return W.measure(spec, self.root)["assets"]["thing"]

    def test_height_follows_the_pinhole_projection(self):
        row = self.sw(views(5.0))
        # a 1 m object whose near face is 4.9 m away, in a 40 degree vertical field
        expected = 1.0 / (2 * 4.9 * math.tan(math.radians(20)))
        self.assertAlmostEqual(row["sw"], expected, places=3)
        self.assertAlmostEqual(row["min_cam_dist_m"], 4.9, places=3)
        self.assertGreater(self.sw(views(2.0))["sw"], 2 * row["sw"])

    def test_off_screen_and_behind_the_camera_count_as_nothing(self):
        for spec in (views(asset=(40, 0, 0)), views(asset=(0, -20, 0))):
            row = self.sw(spec)
            self.assertEqual((row["sw"], row["min_cam_dist_m"]), (0.0, None))

    def test_a_close_up_is_clipped_to_the_frame_and_the_maximum_wins(self):
        close = {"camera": {"position_m": [0, -0.3, 0.5], "target_m": [0, 0, 0.5], "fov_v_deg": 40},
                 "placements": {"thing": {"position_m": [0, 0, 0], "yaw_deg": 30}}}
        stats = W.measure(views(8.0, second=close), self.root)
        self.assertEqual(stats["assets"]["thing"]["sw"], 1.0)
        self.assertLess(stats["proxy_bboxes"]["thing"]["0"]["height_frac"], 0.2)

    def test_measurement_drives_the_breakdown_and_the_prop_tier(self):
        outline = {"shots": [{"shot_id": 0, "start_frame": 0, "end_frame": 96}]}
        tiers = {}
        for label, distance in (("close", 1.5), ("far", 30.0)):
            stats = W.measure(views(distance), self.root)
            record = compile_breakdown(intent(), outline={**outline, "assets": stats["assets_outline"]},
                                       animatic_stats=stats, clock=CLOCK)
            self.assertEqual(record.sw_sources["thing"], "animatic_proxy")
            tiers[label] = prop_tiers.evaluate_tier("thing", record.to_dict(), stats).to_tier
        self.assertEqual(tiers, {"close": "HERO_INTERACTIVE", "far": "BACKGROUND"})

    def test_an_unmeasured_asset_is_labelled_a_prior_not_a_measurement(self):
        record = compile_breakdown(intent(), outline={"assets": [{"asset_id": "vase", "tier": "H1",
                                                                  "proxy_height_frac": 0.9}]}, clock=CLOCK)
        self.assertEqual((record.sw_source, record.sw_sources["vase"]), ("prior", "prior"))
        self.assertEqual(record.screen_weights["vase"], 0.12, "a declared proxy fraction is not a measurement")

    def test_an_edited_breakdown_is_not_used_for_tiers(self):
        stats = W.measure(views(), self.root)
        doc = compile_breakdown(intent(), outline={"assets": stats["assets_outline"]}, animatic_stats=stats,
                                clock=CLOCK).to_dict()
        doc["screen_weights"]["thing"] = 0.99
        with self.assertRaisesRegex(ValueError, "digest mismatch"):
            prop_tiers.evaluate_tier("thing", doc)

    def test_invalid_graphs_are_stopped_at_the_input(self):
        bad = graph()
        bad["nodes"][0]["sockets"]["top"]["matrix_4x4"][0][0] = 2.0
        (self.root / "thing.json").write_text(json.dumps(bad))
        with self.assertRaisesRegex(ValueError, "orthonormal"):
            W.measure(views(), self.root)
        flat = graph()
        flat["nodes"][0]["sockets"] = {}
        (self.root / "thing.json").write_text(json.dumps(flat))
        with self.assertRaisesRegex(ValueError, "nothing to measure"):
            W.measure(views(), self.root)


class Command(unittest.TestCase):
    def test_breakdown_build_measures_and_persists_what_the_director_then_binds(self):
        import shutil
        import subprocess
        import sys

        from reference_engine.common import CLIPS
        from tests.core.test_p04_binding import Project

        case = Project("test_a_direction_persists_the_breakdown_it_names")
        case.setUp()
        self.addCleanup(case.doCleanups)
        root = Path(__file__).resolve().parents[2]
        name = "test_p04_breakdown_build"                      # the command takes a project name, not a path
        folder = CLIPS / name
        self.assertFalse(folder.exists())
        self.addCleanup(shutil.rmtree, folder, True)
        shutil.copytree(case.d, folder)
        case.d = folder
        (case.d / "thing.json").write_text(json.dumps(graph()))
        (case.d / "views.json").write_text(json.dumps(views(2.0)))
        run = subprocess.run([sys.executable, str(root / "studio_tools.py"), "breakdown-build", name,
                              "--views", str(case.d / "views.json")], cwd=root, capture_output=True, text=True,
                             timeout=120)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        stored = json.loads((case.d / binding.BREAKDOWN_NAME).read_text())
        self.assertEqual(stored["sw_sources"]["thing"], "animatic_proxy")
        self.assertEqual(case.context()["bindings"]["breakdown_sha256"], stored["sha256"])


if __name__ == "__main__":
    unittest.main()
