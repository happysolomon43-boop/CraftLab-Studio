"""Regression tests for P04 re-audit hardening items.

Covers:
- Sealed animatic_stats.json provenance (SubjectGraph SHA-256, screen_views.json SHA-256, clock shots).
- StyleProfile child medium override re-basing defaults (no stale pbr_ggx leak into cel).
- Explicit unsupported_render_rules() reporting & strict rejection in apply_to_scene().
- Exact narrative graph shots-to-clock alignment.
- Live Blender 5.3.1 EEVEE cel render proof via blender_runtime.run_managed().
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from director_engine.creative import binding, breakdown, screen_weight as W
from look_engine import shot_style as look_shot_style
from look_engine import styles as look_styles
from studio_core.sealed import digest_of

from tests.core.test_p04_integrity import CLOCK, intent
from tests.core.test_p04_screen_weight import graph, views

ROOT = Path(__file__).resolve().parents[2]


def _beat(beat_id: str, start: int, end: int) -> dict:
    return {
        "beat_id": beat_id,
        "start_frame": start,
        "end_frame": end,
        "objective": "obj",
        "conflict": "conf",
        "subtext": "sub",
        "emotional_arc": {"valence": 0.0, "arousal": 0.5, "turn": "turn"},
        "causal_links": [],
        "audience_knowledge": [],
        "world_state": {},
        "motifs": [],
        "dialogue_meaning": "dm",
        "silence_meaning": "sm",
        "importance": "protected",
    }


class TestAnimaticStatsProvenance(unittest.TestCase):
    def test_seal_required_and_tampering_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            (d / "thing.json").write_text(json.dumps(graph()), encoding="utf-8")
            (d / "production.json").write_text(json.dumps({"title": "p", "style_profile": "cel"}), encoding="utf-8")
            v = views(2.0)
            stats = W.measure(v, d)
            self.assertIn("sha256", stats)
            self.assertIn("source_views_sha256", stats)
            self.assertIn("subject_graph_paths", stats)

            # Valid sealed stats + matching screen_views.json pass
            (d / binding.VIEWS_NAME).write_text(json.dumps(v), encoding="utf-8")
            (d / binding.STATS_NAME).write_text(json.dumps(stats), encoding="utf-8")
            rec = binding.compiled(d, "script", CLOCK)
            self.assertEqual(rec.sw_sources["thing"], "animatic_proxy")

            # Unsealed stats rejected
            unsealed = {k: val for k, val in stats.items() if k != "sha256"}
            (d / binding.STATS_NAME).write_text(json.dumps(unsealed), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "no SHA-256 seal"):
                binding.compiled(d, "script", CLOCK)

            # Tampered stats value rejected
            tampered = dict(stats)
            tampered["assets"] = {"thing": {"sw": 0.99, "min_cam_dist_m": 0.1}}
            (d / binding.STATS_NAME).write_text(json.dumps(tampered), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "digest mismatch"):
                binding.compiled(d, "script", CLOCK)

    def test_stale_subject_graph_and_mismatched_screen_views_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            (d / "thing.json").write_text(json.dumps(graph(height=1.0)), encoding="utf-8")
            (d / "production.json").write_text(json.dumps({"title": "p", "style_profile": "cel"}), encoding="utf-8")
            v = views(2.0)
            stats = W.measure(v, d)
            (d / binding.VIEWS_NAME).write_text(json.dumps(v), encoding="utf-8")
            (d / binding.STATS_NAME).write_text(json.dumps(stats), encoding="utf-8")

            # Modify SubjectGraph on disk without re-measuring
            (d / "thing.json").write_text(json.dumps(graph(height=2.0)), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "subject_graph changed"):
                binding.compiled(d, "script", CLOCK)

            # Restore SubjectGraph, then drift screen_views.json camera distance
            (d / "thing.json").write_text(json.dumps(graph(height=1.0)), encoding="utf-8")
            drifted = views(8.0)
            (d / binding.VIEWS_NAME).write_text(json.dumps(drifted), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "source_views_sha256"):
                binding.compiled(d, "script", CLOCK)

    def test_legacy_untracked_graph_paths_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            (d / "thing.json").write_text(json.dumps(graph()), encoding="utf-8")
            (d / "production.json").write_text(json.dumps({"title": "p"}), encoding="utf-8")
            stats = W.measure(views(2.0), d)
            stats.pop("subject_graph_paths")
            stats["sha256"] = digest_of(stats)
            (d / binding.STATS_NAME).write_text(json.dumps(stats), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "subject_graph_paths"):
                binding.compiled(d, "script", CLOCK)


class TestStyleOverrideAndRules(unittest.TestCase):
    def test_child_medium_override_rebases_defaults(self) -> None:
        prof = breakdown.resolve_style("realistic_3d", shot_style={"medium": "cel"})
        self.assertEqual(prof.medium, "cel")
        self.assertEqual(prof.profile_id, "style_cel")
        self.assertEqual(prof.render_family, "npr_cel")
        self.assertEqual(prof.shading_model, "SHADER_TO_RGB")
        self.assertEqual(prof.framerate_cadence, "on-2s")
        self.assertEqual(prof.texture_regime, "flat_bands")
        self.assertTrue(prof.linework.get("enabled"))
        self.assertEqual(prof.linework.get("ink_thickness_px"), 2.0)
        self.assertFalse(prof.camera_rules.get("physical_dof"))
        self.assertIn("pbr_roughness_realism", prof.exempt_checks)

        # Explicit fields on the same child level still win over the new medium's defaults
        custom = breakdown.resolve_style(
            "realistic_3d",
            shot_style={"medium": "cel", "linework": {"width_px": 3.5}},
        )
        self.assertEqual(custom.shading_model, "SHADER_TO_RGB")
        self.assertTrue(custom.linework.get("enabled"))
        self.assertEqual(custom.linework.get("width_px"), 3.5)

        # Multi-hop switch: realistic_3d -> voxel -> cel
        hopped = breakdown.resolve_style(
            "realistic_3d",
            sequence_style={"medium": "voxel"},
            shot_style={"medium": "cel"},
        )
        self.assertEqual(hopped.medium, "cel")
        self.assertEqual(hopped.shading_model, "SHADER_TO_RGB")
        self.assertNotIn("chunk_grid_size", hopped.palette_rules)

    def test_unsupported_render_rules_reported_and_strictly_rejected(self) -> None:
        self.assertEqual(look_styles.unsupported_render_rules(breakdown.resolve_style("realistic_3d").to_dict()), [])
        self.assertEqual(look_styles.unsupported_render_rules(breakdown.resolve_style("cel").to_dict()), [])

        for medium in ("stylized_3d", "painterly_npr", "voxel", "brick", "stop_motion", "hybrid_2d_25d"):
            prof = breakdown.resolve_style(medium).to_dict()
            gaps = look_styles.unsupported_render_rules(prof)
            self.assertTrue(gaps, f"Expected unsupported render rules reported for {medium}")
            with self.assertRaisesRegex(ValueError, "not implemented"):
                look_shot_style.apply_to_scene(None, object(), prof)

        # Non-strict mode returns the unsupported rules honestly without crashing on realistic-style check
        from types import SimpleNamespace as N

        fake_scene = N(objects=[], camera=None, render=N(resolution_x=64, resolution_y=64))
        rec = look_shot_style.apply_to_scene(
            None, fake_scene, breakdown.resolve_style("brick").to_dict(), strict=False
        )
        self.assertIn("shading_model=abs_plastic_pbr", rec["unsupported_rules"])


class TestNarrativeClockAlignment(unittest.TestCase):
    def test_mismatched_graph_shots_rejected(self) -> None:
        segs = CLOCK["segments"]
        base_graph = {
            "schema": "studio-narrative-graph/v1",
            "beats": [_beat("b0", 0, CLOCK["total_frames"])],
        }
        # Exact match succeeds
        exact = {
            **base_graph,
            "shots": [
                {"shot_id": s["shot_id"], "start_frame": s["start_frame"], "end_frame": s["end_frame"]}
                for s in segs
            ],
        }
        rec = breakdown.compile_breakdown(intent(), exact, clock=CLOCK)
        self.assertEqual(len(rec.shots), len(segs))

        # Wrong shot_id rejected
        wrong_id = {
            **base_graph,
            "shots": [{"shot_id": "wrong_shot", "start_frame": segs[0]["start_frame"], "end_frame": segs[0]["end_frame"]}]
            + [
                {"shot_id": s["shot_id"], "start_frame": s["start_frame"], "end_frame": s["end_frame"]}
                for s in segs[1:]
            ],
        }
        with self.assertRaisesRegex(ValueError, "do not match production clock"):
            breakdown.compile_breakdown(intent(), wrong_id, clock=CLOCK)

        # Shifted end_frame rejected even though <= total_frames
        shifted = {
            **base_graph,
            "shots": [{"shot_id": segs[0]["shot_id"], "start_frame": segs[0]["start_frame"], "end_frame": segs[0]["end_frame"] - 1}]
            + [
                {"shot_id": s["shot_id"], "start_frame": s["start_frame"], "end_frame": s["end_frame"]}
                for s in segs[1:]
            ],
        }
        with self.assertRaisesRegex(ValueError, "do not match production clock"):
            breakdown.compile_breakdown(intent(), shifted, clock=CLOCK)


class TestLiveEeveeCelRender(unittest.TestCase):
    def test_eevee_cel_render_live_blender(self) -> None:
        blender_bin = shutil.which("blender")
        if not blender_bin:
            self.skipTest("Blender not installed")
        import blender_runtime

        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp)
            out_png = out_dir / "cel_eevee.png"
            meta_json = out_dir / "cel_meta.json"
            prof = breakdown.resolve_style("realistic_3d", shot_style={"medium": "cel"}).to_dict()
            script = f"""
import json, sys, pathlib
import bpy
sys.path.insert(0, {str(ROOT)!r})
from look_engine.shot_style import apply_to_scene

bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
scene.render.engine = 'BLENDER_EEVEE'
scene.render.resolution_x = 160
scene.render.resolution_y = 120
scene.render.resolution_percentage = 100
scene.render.image_settings.media_type = 'IMAGE'
scene.render.image_settings.file_format = 'PNG'
scene.render.filepath = {str(out_png)!r}

# World background slightly dim so lit cube pops cleanly
world = bpy.data.worlds.new('W')
world.use_nodes = True
bg = world.node_tree.nodes.get('Background')
bg.inputs['Color'].default_value = (0.08, 0.1, 0.14, 1.0)
bg.inputs['Strength'].default_value = 0.6
scene.world = world

bpy.ops.mesh.primitive_cube_add(size=1.4, location=(0.0, 0.0, 0.7))
cube = bpy.context.active_object
cube.name = 'CelCube'
mat = bpy.data.materials.new('CubeBase')
mat.use_nodes = True
bsdf = mat.node_tree.nodes.get('Principled BSDF')
bsdf.inputs['Base Color'].default_value = (0.9, 0.25, 0.2, 1.0)
cube.data.materials.append(mat)

cam_data = bpy.data.cameras.new('Cam')
cam_data.lens = 35.0
cam_data.dof.use_dof = True
cam_obj = bpy.data.objects.new('Cam', cam_data)
cam_obj.location = (3.2, -3.5, 2.2)
direction = cube.location - cam_obj.location
cam_obj.rotation_euler = direction.to_track_quat('-Z', 'Y').to_euler()
scene.collection.objects.link(cam_obj)
scene.camera = cam_obj

sun_data = bpy.data.lights.new('Sun', type='SUN')
sun_data.energy = 3.5
sun_obj = bpy.data.objects.new('Sun', sun_data)
sun_obj.rotation_euler = (0.8, 0.2, -0.6)
scene.collection.objects.link(sun_obj)

profile = {prof!r}
applied = apply_to_scene(bpy, scene, profile)
bpy.ops.render.render(write_still=True)
pathlib.Path({str(meta_json)!r}).write_text(json.dumps(applied))
"""
            script_path = out_dir / "render_cel_eevee.py"
            script_path.write_text(script, encoding="utf-8")
            result = blender_runtime.run_managed(
                script_path,
                project_dir=out_dir,
                timeout_s=120,
                allow_network=False,
                capture_output=True,
            )
            self.assertEqual(result["returncode"], 0, f"EEVEE cel render failed: {result.get('stderr', '')}")
            self.assertTrue(out_png.is_file() and out_png.stat().st_size > 100)
            applied = json.loads(meta_json.read_text(encoding="utf-8"))
            self.assertEqual(applied["shading"], "cel")
            self.assertEqual(applied["contour"], "inverted_hull")
            self.assertTrue(applied["dof_disabled"])
            self.assertEqual(applied["unsupported_rules"], [])
            self.assertIn("CelCube", applied["restyled"])
            self.assertIn("CelCube", applied["outlined"])

            import numpy as np
            from PIL import Image

            arr = np.asarray(Image.open(out_png).convert("RGB"))
            self.assertGreater(float(arr.mean()), 5.0, "Rendered EEVEE cel image is nearly black")
            self.assertGreater(float(arr.std()), 10.0, "Rendered EEVEE cel image is flat")


if __name__ == "__main__":
    unittest.main()
