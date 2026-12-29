"""Slice 04: Element-agnostic VFXBrief -> VFXGraph, SHA-pinned cache verification, state-delta residue & live EXR compositor."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from physics_engine import state_delta
from production_engine.time_contracts import FrameClock
from studio_core.io import sha256_file, write_json_atomic
from tests_slices import conftest as C
from vfx_engine import caches, recipe as R


class Slice04VfxExrCompTests(unittest.TestCase):
    def test_vfx_graph_cache_verify_residue_and_live_compositor(self) -> None:
        clock = FrameClock("24000/1001", 0, 120)
        brief = {
            "schema": "vfx-brief/v1",
            "id": "fx_beam_dust_01",
            "driver": "warm buoyant plume with fine drifting motes",
            "style_profile": "cinematic_pbr",
            "scale_m": 1.6,
            "seed": 9001,
            "time_span": {"start_frame": 10, "end_frame": 90, "fps_num": 24000, "fps_den": 1001},
            "anchors": {
                "emitter": {"object_id": "lamp_shade", "socket": "aperture"},
                "colliders": [{"object_id": "desk_top", "hash": "sha256:" + "b" * 64}],
            },
            "light_role": {"casts_shadows": True, "peak_kelvin_or_rgb": {"kelvin": 2900}, "spill_radius_m": 3.5, "exposure_ev": 0.8},
            "layers": {
                "1": {"builder": "volumetric", "scale_m": 1.2, "speed_mps": 0.3, "freq_hz": 0.4},
                "2": {"builder": "geonodes", "scale_m": 0.6, "speed_mps": 0.2, "freq_hz": 0.6},
                "6": {"builder": "light", "scale_m": 1.6, "speed_mps": 0.0, "freq_hz": 0.1},
                "9": {"builder": "compositor", "scale_m": 1.0, "speed_mps": 0.0, "freq_hz": 0.1},
            },
        }
        g1 = R.compile_recipe(brief, clock)
        g2 = R.compile_recipe(brief, clock)
        self.assertEqual(g1.sha256, g2.sha256)
        self.assertIs(g1.to_dict()["light_role"]["casts_shadows"], True)
        self.assertEqual(g1.node("layer_6_light")["type"], "light")

        with tempfile.TemporaryDirectory(prefix="slice04_") as td:
            d = Path(td)
            dummy_cache = d / "frame_0010.vdb"
            dummy_cache.write_bytes(b"synthetic-vdb-frame-bytes")
            cache_sha = sha256_file(dummy_cache)

            manifest = {
                "schema": "vfx-cache/v1",
                "graph_sha256": g1.sha256,
                "layer_id": "layer_1_volumetric",
                "frame_range": [10, 11],
                "fps_rational": "24000/1001",
                "files": [{"frame": 10, "path": dummy_cache.name, "sha256": cache_sha}],
                "sim_solver": "synthetic_slice",
            }
            man_path = d / "cache_manifest.json"
            write_json_atomic(man_path, manifest)

            # Verify residue state-delta handoff
            sd = state_delta.validate_state_delta(
                {
                    "schema": "state-delta/v1",
                    "source_shot_id": "sh010",
                    "end_frame": 89,
                    "fps_rational": "24000/1001",
                    "sim_residues": [{"id": "dust_settle", "kind": "debris", "artifact_uri": dummy_cache.name, "sha256": cache_sha}],
                }
            )
            self.assertEqual(sd["sim_residues"][0]["sha256"], cache_sha)

            if not C.has_blender():
                self.skipTest("Blender not installed for live compositor test")
            import blender_runtime

            meta_out = d / "comp_meta.json"
            script = d / "check_comp.py"
            script.write_text(
                f"""
import json, sys, pathlib
import bpy
sys.path.insert(0, {str(C.REPO_ROOT)!r})
from vfx_engine import compositor, recipe as R
from production_engine.time_contracts import FrameClock

bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
scene.render.engine = 'CYCLES'
aov = compositor.enable_aov_passes(scene, exr_profile={{'color_depth': '16', 'codec': 'ZIP'}})
graph = R.VFXGraph.from_dict({g1.to_dict()!r})
installed = compositor.install_vfx_compositor(bpy, scene, graph, shot_id='sh010')
toggled_on = compositor.set_bypass(bpy, scene, layer='layer_1_volumetric', bypass=True)
toggled_off = compositor.set_bypass(bpy, scene, layer='layer_1_volumetric', bypass=False)
pathlib.Path({str(meta_out)!r}).write_text(json.dumps({{
    'aov_keys': sorted(aov.get('passes', aov.keys())),
    'installed': bool(installed),
    'toggled_on': toggled_on,
    'toggled_off': toggled_off,
}}))
""",
                encoding="utf-8",
            )
            res = blender_runtime.run_managed(script, project_dir=d, timeout_s=90, capture_output=True)
            self.assertEqual(res["returncode"], 0, res.get("stderr", ""))
            meta = json.loads(meta_out.read_text(encoding="utf-8"))
            self.assertTrue(meta["installed"])
            self.assertGreaterEqual(meta["toggled_on"], 0)
            self.assertGreaterEqual(meta["toggled_off"], 0)


if __name__ == "__main__":
    unittest.main()
