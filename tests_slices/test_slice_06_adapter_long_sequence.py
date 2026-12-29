"""Slice 06: Optional roblox_adapter, >600-frame Master-Linked proxy sequence, 6 HD keyframes, -14 LUFS audio & Cut-Boundary sheet."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
import soundfile as sf

from audio_tools import master
from director_engine.creative import edl, series_bible
from production_engine import inventory, time_contracts
from production_engine.verify import still_preflight
from tests_slices import conftest as C


class Slice06AdapterLongSequenceTests(unittest.TestCase):
    def test_624_frame_master_linked_sequence_with_audio_and_cut_sheet(self) -> None:
        if not C.has_blender():
            self.skipTest("Blender not installed for slice_06 sequence render")
        import blender_runtime

        # Optional roblox_adapter discovery check
        with patch.dict(os.environ, {"STUDIO_ADAPTERS": "roblox_adapter"}):
            inventory.discover_adapters()

        total_frames = 624  # >600 frames per P12.3 contract (26.026 s at 24000/1001)
        fps = "24000/1001"
        duration_s = total_frames * 1001 / 24000.0

        # CastWardrobeManifest continuity contract
        wardrobe = {
            "hero": series_bible.CastWardrobeManifest(
                actor_id="hero",
                identity_bible_sha256="c" * 64,
                outfit_variants={"default": "jacket_navy"},
            ).to_dict()
        }

        with tempfile.TemporaryDirectory(prefix="slice06_") as td:
            d = Path(td)
            proxy_dir = d / "proxy_frames"
            hd_dir = d / "hd_frames"
            proxy_dir.mkdir()
            hd_dir.mkdir()
            meta_json = d / "render_meta.json"

            # Render 624 proxy frames (320x180, 4 samples Cycles CPU JPEG) + 6 HD keyframes (1280x720 PNG) in one managed Blender job
            script = d / "render_slice06.py"
            script.write_text(
                f"""
import json, pathlib
import bpy

bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
scene.render.engine = 'CYCLES'
scene.cycles.device = 'CPU'
scene.cycles.samples = 4
scene.cycles.use_denoising = False
scene.cycles.max_bounces = 1
scene.cycles.diffuse_bounces = 1
scene.cycles.glossy_bounces = 0
scene.cycles.transmission_bounces = 0
scene.cycles.volume_bounces = 0
scene.cycles.transparent_max_bounces = 0
scene.render.image_settings.media_type = 'IMAGE'
scene.render.image_settings.file_format = 'JPEG'
scene.render.resolution_percentage = 100

bpy.ops.mesh.primitive_cube_add(size=1.2, location=(0.0, 0.0, 0.6))
hero = bpy.context.active_object
hero.name = 'HeroMaster'
mat = bpy.data.materials.new('HeroMat')
mat.use_nodes = True
mat.node_tree.nodes['Principled BSDF'].inputs['Base Color'].default_value = (0.2, 0.45, 0.8, 1.0)
hero.data.materials.append(mat)

# Simple animation across 624 frames so cuts show motion
hero.location = (-0.8, 0.0, 0.6)
hero.keyframe_insert(data_path='location', frame=1)
hero.location = (0.8, 0.0, 0.6)
hero.keyframe_insert(data_path='location', frame={total_frames})

cam_data = bpy.data.cameras.new('Cam')
cam_data.lens = 35.0
cam = bpy.data.objects.new('Cam', cam_data)
cam.location = (0.0, -4.0, 1.6)
cam.rotation_euler = (1.32, 0.0, 0.0)
scene.collection.objects.link(cam)
scene.camera = cam

sun_d = bpy.data.lights.new('Sun', type='SUN')
sun_d.energy = 3.0
sun = bpy.data.objects.new('Sun', sun_d)
sun.rotation_euler = (0.7, 0.2, -0.5)
scene.collection.objects.link(sun)

scene.frame_start = 1
scene.frame_end = {total_frames}
scene.render.resolution_x = 320
scene.render.resolution_y = 180
scene.render.filepath = str(pathlib.Path({str(proxy_dir)!r}) / 'frame_')
bpy.ops.render.render(animation=True)

# 6 full-resolution HD keyframes (cut openings & ends across 3 shots)
hd_indices = [1, 208, 209, 416, 417, {total_frames}]
scene.render.image_settings.file_format = 'PNG'
scene.render.resolution_x = 1280
scene.render.resolution_y = 720
for fi in hd_indices:
    scene.frame_set(fi)
    scene.render.filepath = str(pathlib.Path({str(hd_dir)!r}) / f'key_{{fi:04d}}.png')
    bpy.ops.render.render(write_still=True)

pathlib.Path({str(meta_json)!r}).write_text(json.dumps({{
    'proxy_count': len(list(pathlib.Path({str(proxy_dir)!r}).glob('*.jpg'))),
    'hd_indices': hd_indices,
}}))
""",
                encoding="utf-8",
            )
            res = blender_runtime.run_managed(script, project_dir=d, timeout_s=300, capture_output=True)
            self.assertEqual(res["returncode"], 0, res.get("stderr", ""))
            meta = json.loads(meta_json.read_text(encoding="utf-8"))
            self.assertEqual(meta["proxy_count"], total_frames)
            for fi in meta["hd_indices"]:
                self.assertTrue((hd_dir / f"key_{fi:04d}.png").is_file())

            # Master 48 kHz audio to -14.0 +/- 0.5 LUFS with exact sample count
            expected_samples = time_contracts.exact_audio_samples(total_frames, fps, 48000)
            stem = C.write_stub_wave(d / "stem_amb.wav", freq_hz=180.0, duration_s=duration_s, amp=0.18)
            out_wav = d / "master.wav"
            cues = {
                "schema": "audio-cues/v1",
                "clock": {
                    "fps_num": 24000,
                    "fps_den": 1001,
                    "total_frames": total_frames,
                    "total_samples": expected_samples,
                },
                "ambience": [
                    {
                        "file": stem.name,
                        "start_sample": 0,
                        "end_sample": expected_samples,
                        "gain_db": 0.0,
                        "fade_ms": 20.0,
                    }
                ],
            }
            m_res = master.master_cues(cues, d, out_wav, verify_tolerance_samples=0)
            self.assertAlmostEqual(float(m_res["ebur128"]["integrated_lufs"]), -14.0, delta=0.5)
            pcm_check = time_contracts.verify_decoded_pcm(out_wav, 48000, 2, expected_samples=expected_samples, tolerance_samples=0)
            self.assertTrue(pcm_check["passed"])
            self.assertEqual(pcm_check["drift_samples"], 0)

            # Cut-Boundary sheet & 5-dim cut audit
            cut_sheet = d / "cut_sheet.jpg"
            still_preflight.render_cut_boundary_sheet(
                [
                    {
                        "cut_id": "sh01_to_sh02",
                        "frame_a": 207,
                        "frame_b": 208,
                        "image_a": str(hd_dir / "key_0208.png"),
                        "image_b": str(hd_dir / "key_0209.png"),
                    },
                    {
                        "cut_id": "sh02_to_sh03",
                        "frame_a": 415,
                        "frame_b": 416,
                        "image_a": str(hd_dir / "key_0416.png"),
                        "image_b": str(hd_dir / "key_0417.png"),
                    },
                ],
                cut_sheet,
                fps=fps,
            )
            self.assertTrue(cut_sheet.is_file() and cut_sheet.stat().st_size > 1000)

            sd = {"schema": "state-delta/v1", "source_shot_id": "sh01", "end_frame": 207, "fps_rational": fps}
            audit_res = edl.audit_cut_boundaries(
                [
                    {"id": "sh01", "start_frame": 0, "end_frame": 208, "state_delta_out": sd, "wardrobe": {"hero": "default"}, "end_poses_m": {"hero": [0, 0, 0]}},
                    {"id": "sh02", "start_frame": 208, "end_frame": 416, "state_delta_in": sd, "wardrobe": {"hero": "default"}, "start_poses_m": {"hero": [0.01, 0, 0]}},
                ],
                wardrobe_manifests=wardrobe,
            )
            self.assertTrue(audit_res["passed"], audit_res)


if __name__ == "__main__":
    unittest.main()
