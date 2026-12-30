"""Tests for P13 governance source hashing, full finish/Channel A render hooks, and A/B turntables."""
from __future__ import annotations

import math
import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from blender import studio_scene_render_worker as W
from motion_engine import acting_pass
from production_engine.memory import governance as G
from studio_pipeline import channel_a


class _Sock:
    def __init__(self, value: float):
        self.default_value = value


class _RampElem:
    def __init__(self, pos: float, color=(0.0, 0.0, 0.0, 1.0)):
        self.position = pos
        self.color = color


class _ElemList(list):
    def new(self, pos: float):
        el = _RampElem(pos)
        self.append(el)
        return el


class _Ramp:
    def __init__(self):
        self.interpolation = "CONSTANT"
        self.elements = _ElemList([_RampElem(0.0, (0.1, 0.1, 0.1, 1.0)), _RampElem(0.5, (0.9, 0.9, 0.9, 1.0))])


class _Node:
    def __init__(self, name: str, ntype: str, **attrs):
        self.name = name
        self.type = ntype
        self.inputs = attrs.pop("inputs", {})
        self.outputs = attrs.pop("outputs", [object()])
        for k, v in attrs.items():
            setattr(self, k, v)


class _NodeList(list):
    def new(self, bl_idname: str):
        node = _Node("new_glare", "GLARE" if "Glare" in bl_idname else bl_idname,
                     inputs=[object()], mix=0.0, threshold=1.0)
        self.append(node)
        return node


class _Tree:
    def __init__(self, nodes):
        self.nodes = _NodeList(nodes)
        self.links = SimpleNamespace(new=lambda a, b: None)


class _PropObj:
    def __init__(self, name: str, otype: str, data=None, modifiers=(), props=None, animation_data=None):
        self.name = name
        self.type = otype
        self.data = data
        self.modifiers = list(modifiers)
        self._props = props or {}
        self.animation_data = animation_data

    def get(self, key, default=None):
        return self._props.get(key, default)


def _fake_scene():
    rim_light = _PropObj("KeyRim", "LIGHT", data=SimpleNamespace(energy=100.0, shadow_soft_size=0.1))
    fill_light = _PropObj("AmbientBox", "LIGHT", data=SimpleNamespace(energy=40.0, shadow_soft_size=0.2),
                          props={"studio_role": "fill"})
    flash_light = _PropObj("MuzzleLight", "LIGHT", data=SimpleNamespace(energy=20.0, shadow_soft_size=0.05))
    hull_mod = SimpleNamespace(type="SOLIDIFY", name="studio_hull", thickness=0.01)
    lineart_mod = SimpleNamespace(type="LINEART", name="LineArt", thickness=4, crease_threshold=2.0)
    mesh = _PropObj("Hero", "MESH", modifiers=[hull_mod, lineart_mod])
    kp = SimpleNamespace(co=(1.0, 0.0), handle_left=(0.0, 0.0), handle_right=(2.0, 0.0))
    fc = SimpleNamespace(keyframe_points=[kp])
    cam = _PropObj("MainCam", "CAMERA", data=SimpleNamespace(shift_y=0.0),
                   animation_data=SimpleNamespace(action=SimpleNamespace(fcurves=[fc], layers=[])))
    ramp_node = _Node("Ramp", "VALTORGB", color_ramp=_Ramp())
    dust_node = _Node("DustVol", "VOLUME_PRINCIPLED", inputs={"Density": _Sock(0.2)})
    flash_node = _Node("FlashEm", "EMISSION", inputs={"Strength": _Sock(5.0)})
    mat_cel = _PropObj("HeroCel", "MATERIAL", data=None)
    mat_cel.node_tree = _Tree([ramp_node])
    mat_dust = _PropObj("RoomDust", "MATERIAL", data=None)
    mat_dust.node_tree = _Tree([dust_node])
    mat_flash = _PropObj("BurstMat", "MATERIAL", data=None)
    mat_flash.node_tree = _Tree([flash_node])
    comp_tree = _Tree([_Node("RenderLayers", "R_LAYERS", inputs=[object()]),
                       _Node("Composite", "COMPOSITE", inputs=[object()])])
    vl = SimpleNamespace(freestyle_settings=SimpleNamespace(crease_angle=2.0))
    scene = SimpleNamespace(
        objects=[rim_light, fill_light, flash_light, mesh, cam],
        camera=cam,
        render=SimpleNamespace(resolution_y=1080, use_freestyle=True, line_thickness=2.0),
        view_layers=[vl],
        node_tree=comp_tree,
        use_nodes=True,
    )
    bpy_mod = SimpleNamespace(data=SimpleNamespace(materials=[mat_cel, mat_dust, mat_flash]))
    return bpy_mod, scene, {
        "rim": rim_light, "fill": fill_light, "flash": flash_light, "hull": hull_mod,
        "lineart": lineart_mod, "cam": cam, "kp": kp, "ramp": ramp_node.color_ramp,
        "dust": dust_node.inputs["Density"], "flash_em": flash_node.inputs["Strength"], "vl": vl,
    }


class GovernanceSourceHashTests(unittest.TestCase):
    def test_tampering_with_governed_source_raises_drift(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "src"
            src.mkdir()
            for name in G.GOVERNED_SOURCES:
                shutil.copyfile(Path(G.__file__).parent / name, src / name)
            lock = root / "governance.lock"
            G.write_lock(lock, source_dir=src)
            G.verify_lock(lock, source_dir=src)
            (src / "trials.py").write_text((src / "trials.py").read_text() + "\n# tampered\n")
            with self.assertRaises(G.GovernanceError) as caught:
                G.verify_lock(lock, source_dir=src)
            self.assertEqual(caught.exception.code, "ERR_GOVERNANCE_DRIFT")
            self.assertIn("trials.py", caught.exception.details["changed"])


class RenderWorkerHookTests(unittest.TestCase):
    def test_all_finish_hooks_apply(self):
        bpy_mod, scene, h = _fake_scene()
        res = W.apply_finish_to_scene(bpy_mod, scene, {
            "lighting.rim_gain": 1.25,
            "lighting.fill_ratio_mult": 0.8,
            "look_comp.bloom_thresh": 1.2,
            "look_comp.terminator_softness": 1.2,
            "linework.width_mult": 1.5,
            "linework.crease_deg": 0.9,
            "camera.headroom_bias": 1.1,
            "camera.ease_curve": 1.5,
            "vfx.dust_density_mult": 0.5,
            "vfx.flash_gain": 1.2,
        })
        self.assertEqual(len(res["applied"]), 10)
        self.assertAlmostEqual(h["rim"].data.energy, 125.0)
        self.assertAlmostEqual(h["fill"].data.energy, 32.0)
        self.assertAlmostEqual(h["flash"].data.energy, 24.0)
        self.assertAlmostEqual(h["hull"].thickness, 0.015)
        self.assertEqual(h["lineart"].thickness, 6)
        self.assertAlmostEqual(h["cam"].data.shift_y, 0.015)
        self.assertEqual(h["kp"].handle_left, (-0.5, 0.0))
        self.assertEqual(h["kp"].handle_right, (2.5, 0.0))
        self.assertAlmostEqual(h["dust"].default_value, 0.1)
        self.assertAlmostEqual(h["flash_em"].default_value, 6.0)
        self.assertEqual(h["ramp"].interpolation, "LINEAR")
        self.assertTrue(any(n.name == "studio_bloom" for n in scene.node_tree.nodes))

    def test_all_channel_a_pins_apply(self):
        bpy_mod, scene, h = _fake_scene()
        res = W.apply_channel_a_to_scene(bpy_mod, scene, {
            "style.shade_bands": 4,
            "style.line_px_at_1080": 2.5,
            "style.terminator_softness": 0.8,
            "style.bloom": 0.5,
        })
        self.assertEqual(len(res["applied"]), 4)
        self.assertEqual(len(h["ramp"].elements), 4)
        self.assertEqual(h["ramp"].interpolation, "EASE")
        self.assertAlmostEqual(h["hull"].thickness, 0.005)
        self.assertAlmostEqual(scene.render.line_thickness, 2.5)
        glare = next(n for n in scene.node_tree.nodes if n.name == "studio_bloom")
        self.assertAlmostEqual(glare.mix, -0.5)
        self.assertAlmostEqual(glare.threshold, 1.3)


class ActingMotionReleaseTests(unittest.TestCase):
    def test_motion_overshoot_and_damping_scale_directed_rotation(self):
        base_spec = {
            "fps": [24, 1], "start_frame": 0, "end_frame": 48, "step": 1, "holds": [],
            "direction": [{"actor": "a", "operator": "listener_micro", "start_s": 0.0, "end_s": 2.0,
                           "part": "head", "deg": 4.0,
                           "dynamics": {"gaze_lead_ms": 120.0, "reaction_delay_ms": 200.0,
                                        "settle_damping": 0.6, "anticipation_frac": 0.15}}],
        }
        plain = acting_pass.offsets(base_spec, "a", 24)["rotations"]
        boosted = acting_pass.offsets({**base_spec, "motion_overshoot": 1.3, "settle_damping_mult": 0.8},
                                      "a", 24)["rotations"]
        if "head" in plain:
            ang_plain = 2.0 * math.acos(max(-1.0, min(1.0, plain["head"][0])))
            ang_boost = 2.0 * math.acos(max(-1.0, min(1.0, boosted["head"][0])))
            self.assertGreater(ang_boost, ang_plain)


class TurntableTests(unittest.TestCase):
    def test_build_ab_turntable_emits_sheet_and_video(self):
        from PIL import Image

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ref = root / "ref.png"
            cand = root / "cand.png"
            Image.new("RGB", (128, 72), (180, 40, 40)).save(ref)
            Image.new("RGB", (128, 72), (40, 80, 200)).save(cand)
            out_png = root / "ab.png"
            out_mp4 = root / "ab.mp4"
            res = channel_a.build_ab_turntable(ref, cand, out_png, out_mp4=out_mp4)
            self.assertTrue(out_png.is_file())
            self.assertEqual(res["size"][0], 256)
            if shutil.which("ffmpeg"):
                self.assertTrue(out_mp4.is_file())
                self.assertIn("video", res)


if __name__ == "__main__":
    unittest.main()
