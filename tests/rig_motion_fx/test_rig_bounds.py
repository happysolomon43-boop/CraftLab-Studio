"""P09.1: headless-rig bounds, 6-DOF socket anchors and live rig measurement."""
from __future__ import annotations

import json
import math
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

from rigging_engine import anchors, bounds, profiles
from tests.rig_motion_fx.rig_fixtures import HAS_BPY, box_skin, reset_blender

ROOT = Path(__file__).resolve().parents[2]
FILES = {"model.blend": "a", "action.json": "b"}


def headless_report(**extra):
    samples = [{"time": t, "min": [-1, -1, 0], "max": [1, 1, 1], "primary": [0, 0, 0.5],
                "extremities": {"wheel_l": [0.9, 0, 0.1]}} for t in (0, 0.5, 1)]
    return {"schema": "articulated-bounds/v1", "asset": "car", "files": FILES, "fps": 2, "samples": samples,
            "primary_root": "chassis", "extremities": ["wheel_l"], **extra}


class BoundsTests(unittest.TestCase):
    def check(self, report):
        return bounds.validate(report, "car", FILES, 1)

    def test_headless_rig_focuses_on_its_primary_root(self):
        samples = self.check(headless_report())
        out = bounds.world(samples, 0.25, (10, 0, 0), math.pi / 2, 2)
        np.testing.assert_allclose(out["head"], (10, 0, 1.0), atol=1e-9)
        np.testing.assert_allclose(out["extremities"]["wheel_l"], (10, 1.8, 0.2), atol=1e-9)

    def test_rational_clock_and_planar_puppet_are_accepted(self):
        report = headless_report(fps="24000/1001")
        base = report["samples"][0]
        report["samples"] = [dict(base, time=i * 1001 / 24000, min=[-1, 0, 0], max=[1, 0, 1]) for i in range(25)]
        self.check(report)

    def test_rejects_flat_missing_and_outside_points(self):
        for mutate in (lambda r: r["samples"][0].update(min=[0, 0, 0], max=[1, 0, 0]),
                       lambda r: r["samples"][1].pop("primary"),
                       lambda r: r["samples"][1].update(extremities={}),
                       lambda r: r["samples"][1].update(extremities={"wheel_l": [3, 0, 0]}),
                       lambda r: r.pop("primary_root"),
                       lambda r: r.update(fps=0)):
            report = headless_report()
            mutate(report)
            with self.assertRaises(ValueError):
                self.check(report)


class AnchorTests(unittest.TestCase):
    def test_mapping_and_profile_sockets(self):
        rows = anchors.mapping(["grip:DEF_hand.R:socket", "tip:DEF_hand.R:tail"])
        self.assertEqual(rows["grip"]["matrix_4x4"], anchors.IDENTITY16)
        with self.assertRaises(ValueError):
            anchors.mapping(["grip:hand:socket:" + ",".join(["2"] * 16)])
        profile = profiles.preset_template("biped", 1.7)
        self.assertEqual(anchors.from_profile(profile, ["hand_r"])["hand_r"]["bone"], "DEF_hand.R")

    def test_socket_chain_is_actor_then_socket_then_offset(self):
        # Socket turned 90 deg about X, 0.5 m forward of the actor root, one metre up.
        local = anchors.matrix16(anchors.quat_axis_angle((1, 0, 0), math.pi / 2), [0, -0.5, 1])
        world = anchors.attachment_matrix(local, (2, 3, 0), math.pi / 2, 2.0, offset=(0, 0.1, 0))
        # Actor yaw turns -Y into +X; scale doubles the socket but not the prop offset.
        np.testing.assert_allclose([world[3], world[7], world[11]], (3, 3, 2.1), atol=1e-9)
        R = np.reshape(world, (4, 4))[:3, :3]
        np.testing.assert_allclose(R @ (0, 0, 1), (1, 0, 0), atol=1e-9)

    def test_interpolation_slerps_orientation(self):
        a = anchors.matrix16([1, 0, 0, 0], [0, 0, 0])
        b = anchors.matrix16(anchors.quat_axis_angle((0, 0, 1), math.pi / 2), [2, 0, 0])
        samples = [{"time": 0, "anchors": {"g": a}}, {"time": 1, "anchors": {"g": b}}]
        q, p = anchors.split(anchors.local_at(samples, "g", 0.5))
        np.testing.assert_allclose(p, (1, 0, 0), atol=1e-9)
        np.testing.assert_allclose(q, anchors.quat_axis_angle((0, 0, 1), math.pi / 4), atol=1e-9)

    def test_rotation_offset_needs_a_socket(self):
        defs = {"tip": {"bone": "b", "point": "tail"}}
        with self.assertRaises(ValueError):
            anchors.attachments([{"prop": "cup", "anchor": "tip", "rotation_deg": [0, 0, 90]}], defs)


@unittest.skipUnless(HAS_BPY, "requires Blender (bpy)")
class LiveMeasurementTests(unittest.TestCase):
    """register -> measure -> validate on a headless mechanical rig at 24000/1001."""

    def test_measure_headless_rig_with_socket_anchor(self):
        import bpy

        from rigging_engine import native_armature

        name = "p09_test_mechanical"
        directory = native_armature.LIB / name
        self.addCleanup(lambda: subprocess.run(["rm", "-rf", str(directory)], check=True))
        self.assertFalse(directory.exists())
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            collection = reset_blender()
            rig = bpy.data.collections.new("Rig")
            collection.children.link(rig)
            profile = profiles.preset_template("mechanical", 2.0)
            arm = profiles.build_armature(profile, rig, controls=False)
            for o in list(rig.objects):
                if o.type == "EMPTY":
                    bpy.data.objects.remove(o)
            box_skin(profile, arm, rig)
            bpy.ops.wm.save_as_mainfile(filepath=str(tmp / "model.blend"))
            names = profiles.blender_names(profile)
            bones = [{"name": names[b["name"]], "parent": names[b["parent"]] if b["parent"] else None,
                      "rest_rotation": np.array(arm.data.bones[names[b["name"]]].matrix_local.to_3x3()
                                                .normalized()).tolist()}
                     for b in profiles.parent_first(profile)]
            turn = math.pi / 6
            frames = [{"time": t, "missing_bones": [],
                       "rotation_quaternions": {b["name"]: [1, 0, 0, 0] for b in bones}} for t in (0, 0.5)]
            frames[1]["rotation_quaternions"]["DEF_turret"] = [math.cos(turn / 2), 0, math.sin(turn / 2), 0]
            action = {"schema": "skeletal-action/v1", "rig": {"bones": bones}, "frames": frames}
            (tmp / "action.json").write_text(json.dumps(action))
            native_armature.register(name, tmp / "model.blend", tmp / "action.json", rig.name, arm.name,
                                     "CC0", "test", "test")
            out = tmp / "bounds.json"
            from blender_runtime import run_managed

            run = run_managed(
                ROOT / "rigging_engine/blender_bounds.py",
                [name, "-", "24000/1001", str(out), "tool:DEF_wrist:socket",
                 "--primary-root", "DEF_turret", "--extremity", "DEF_wrist"],
                cwd=ROOT,
                capture_output=True,
            )
            self.assertEqual(run["returncode"], 0, (run.get("stderr") or "")[-3000:])
            report = json.loads(out.read_text())
            _, manifest, _ = native_armature.get(name)
            samples = bounds.validate(report, name, manifest["files"], 0.5)
            self.assertEqual(report["fps"], "24000/1001")
            first, last = (anchors.split(s["anchors"]["tool"])[1] for s in (samples[0], samples[-1]))
            # A 30 deg turret yaw swings the tool about the vertical axis at constant height and radius.
            self.assertAlmostEqual(first[2], last[2], places=4)
            self.assertAlmostEqual(math.hypot(*first[:2]), math.hypot(*last[:2]), places=4)
            swung = math.atan2(last[1], last[0]) - math.atan2(first[1], first[0])
            self.assertAlmostEqual(math.degrees(swung), 30.0, places=2)


if __name__ == "__main__":
    unittest.main()
