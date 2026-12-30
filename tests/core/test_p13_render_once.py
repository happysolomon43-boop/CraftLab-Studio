"""P13.5: a ``true_freeze`` hold renders once only when the picture is measurably still."""
from __future__ import annotations

import importlib.util
import json
import os
import tempfile
import unittest
from pathlib import Path

import settings
from studio_core.io import sha256_file
from studio_pipeline.backends import freeze_spans

LIVE = os.environ.get("STUDIO_LIVE_BLENDER") == "1"
ROOT = Path(__file__).resolve().parents[2]
WORKER = ROOT / "blender" / "studio_scene_render_worker.py"
_spec = importlib.util.spec_from_file_location("p13_render_worker", WORKER)
worker = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(worker)

# Each case keys one input of an otherwise static scene over frames 0..5.
SCENES = """
import sys, bpy
from pathlib import Path
out = Path(sys.argv[sys.argv.index("--") + 1])
for case in ("constant_keys", "material", "hidden"):
    bpy.ops.wm.read_factory_settings()
    cube = bpy.data.objects["Cube"]
    socket = cube.active_material.node_tree.nodes["Principled BSDF"].inputs["Base Color"]
    camera = bpy.context.scene.camera.data
    for frame in (0, 5):
        camera.lens = 50.0
        camera.keyframe_insert("lens", frame=frame)
        socket.default_value = (0.9, 0.1, 0.1, 1.0) if case == "material" and frame else (0.1, 0.1, 0.9, 1.0)
        socket.keyframe_insert("default_value", frame=frame)
        cube.hide_render = case == "hidden" and frame == 5
        cube.keyframe_insert("hide_render", frame=frame)
    bpy.ops.wm.save_as_mainfile(filepath=str(out / (case + ".blend")))
"""


def hold(start, end, freeze=True):
    return {"subject_id": "hero", "start_frame": start, "end_frame": end, "true_freeze": freeze}


def shot(*holds, freeze=False):
    return {"start_frame": 0, "end_frame": 100, "true_freeze": freeze, "acting": {"holds": list(holds)}}


class RenderOnceTests(unittest.TestCase):
    def test_frozen_holds_merge_and_a_frozen_shot_covers_everything(self):
        self.assertEqual(freeze_spans(shot(hold(10, 20), hold(15, 30), hold(40, 50), hold(60, 70, False))),
                         [[10, 30], [40, 50]])
        self.assertEqual(freeze_spans(shot(freeze=True)), [[0, 100]])
        self.assertEqual(freeze_spans({**shot(), "acting": None}), [])

    def test_each_still_run_inside_a_span_is_found_and_clipped_to_the_job(self):
        moving = lambda frame: "a" if frame < 55 else ("b" if frame < 58 else "c")
        self.assertEqual(worker.static_spans([(10, 30), (50, 70)], (20, 100), moving),
                         [(20, 30), (50, 55), (55, 58), (58, 70)])
        self.assertEqual(worker.static_spans([(10, 11)], (0, 100), moving), [])

    def test_motion_blur_trims_the_edges_and_an_unreadable_frame_breaks_the_run(self):
        self.assertEqual(worker.static_spans([(0, 10)], (0, 10), lambda f: "a", motion_blur=True), [(1, 9)])
        self.assertEqual(worker.static_spans([(0, 3)], (0, 3), lambda f: "a", motion_blur=True), [])
        self.assertEqual(worker.static_spans([(0, 8)], (0, 8), lambda f: None if f == 4 else "a"),
                         [(0, 4), (5, 8)])


@unittest.skipUnless(LIVE, "set STUDIO_LIVE_BLENDER=1 to render with a real Blender")
class LiveRenderOnceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import blender_runtime

        cls.temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        cls.root = Path(cls.temp.name)
        script = cls.root / "scenes.py"
        script.write_text(SCENES)
        cls.run_blender = staticmethod(lambda s, args: blender_runtime.run_managed(
            s, args, project_dir=cls.root / "managed", executable=settings.blender_exe(required=True)))
        cls.run_blender(script, [cls.root])

    def render(self, case):
        out = self.root / case
        blend = self.root / f"{case}.blend"
        job = {"schema": "scene-render-job/v1", "blend_path": str(blend), "blend_sha256": sha256_file(blend),
               "out_dir": str(out / "frames"), "engine": "CYCLES", "samples": 2, "device_preference": ["CPU"],
               "format": {"width": 64, "height": 36}, "frames": [0, 6], "true_freeze": True, "shot_seed": 7}
        out.mkdir(exist_ok=True)
        (out / "job.json").write_text(json.dumps(job))
        self.run_blender(WORKER, [out / "job.json", out / "receipt.json"])
        return json.loads((out / "receipt.json").read_text())

    def test_constant_keys_do_not_stop_a_single_render(self):
        receipt = self.render("constant_keys")
        self.assertEqual(receipt["static_frames_duplicated"], 5, receipt.get("static_unproven"))
        self.assertEqual(len(set(receipt["sha256_manifest"].values())), 1)

    def test_a_change_that_moves_nothing_is_still_rendered(self):
        for case in ("material", "hidden"):
            with self.subTest(case=case):
                receipt = self.render(case)
                # frames 0..4 and frame 5 differ, whatever the interpolation does in between
                manifest = list(receipt["sha256_manifest"].values())
                self.assertNotEqual(manifest[0], manifest[-1])


if __name__ == "__main__":
    unittest.main()
