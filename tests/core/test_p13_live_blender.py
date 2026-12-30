"""P13 end to end under a real Blender: intake, build, acting, previs, go gate, final render, publish.

Slow, so it runs only with ``STUDIO_LIVE_BLENDER=1`` (and ``BLENDER`` set if it is not on PATH).
"""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

import settings

LIVE = os.environ.get("STUDIO_LIVE_BLENDER") == "1"


@unittest.skipUnless(LIVE, "set STUDIO_LIVE_BLENDER=1 to render with a real Blender")
class LiveBundleTests(unittest.TestCase):
    freeze_second = False
    purpose = "episode"

    @classmethod
    def setUpClass(cls):
        import blender_runtime
        from studio_pipeline import bundle_runner
        from studio_pipeline.backends import BlenderBackend
        from tests.core import p13_live_fixtures as L
        from tests.core import p13_runner_fixtures as R

        cls.temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        root = Path(cls.temp.name)
        blends = root / "blends"
        blender_runtime.run_managed(Path(L.__file__), [blends], project_dir=root / "managed",
                                    executable=settings.blender_exe(required=True))
        bundle = L.build_live_bundle(root / "bundle", blends, freeze_second=cls.freeze_second, purpose=cls.purpose)
        options = R.run_options(root, BlenderBackend(root / "work", netns=False))
        first = bundle_runner.run_bundle(bundle, **options)
        assert first["state"] == "WAITING_GO", first
        R.write_go(root, first)
        cls.result = bundle_runner.run_bundle(bundle, **options)
        cls.packages = Path(cls.result["packages"])

    def test_run_finishes_with_frame_exact_audio_and_picture(self):
        self.assertEqual(self.result["state"], "DONE")
        parity = json.loads((self.packages / "final" / "av_parity.json").read_text())
        self.assertTrue(parity["ok"], parity)

    def test_hand_meets_the_handle_and_the_door_stays_open_after_the_cut(self):
        receipts = {p.name.split(".")[0]: json.loads(p.read_text())
                    for p in (self.packages.parent.parent.parent).rglob("*.acting.receipt.json")}
        action = receipts["sh_a"]["actions"][0]["metrics"]
        self.assertLessEqual(action["measured_max_gap_m"], 0.002)
        self.assertEqual(receipts["sh_a"]["objects"], [{"how": "driven", "object_id": "door"}])
        self.assertEqual(receipts["sh_b"]["objects"], [{"how": "carried", "object_id": "door"}])

    def test_the_picture_is_not_blank(self):
        from PIL import Image, ImageStat

        with Image.open(self.packages / "final" / "still.png") as image:
            self.assertGreater(max(ImageStat.Stat(image.convert("L")).stddev), 8.0)


@unittest.skipUnless(LIVE, "set STUDIO_LIVE_BLENDER=1 to render with a real Blender")
class LiveFrozenShotTests(unittest.TestCase):
    """The same scene with the second shot frozen: one render, identical bytes."""

    def test_a_static_frozen_shot_is_rendered_once_and_duplicated(self):
        class Frozen(LiveBundleTests):
            freeze_second = True

        Frozen.setUpClass()
        self.addCleanup(Frozen.doClassCleanups)
        root = Frozen.packages.parents[4] / "work"
        receipt = json.loads(next(root.rglob("sh_b_final_000048.receipt.json")).read_text())
        self.assertEqual(receipt["static_frames_duplicated"], 23, receipt.get("static_unproven"))
        self.assertEqual(len(set(receipt["sha256_manifest"].values())), 1)


@unittest.skipUnless(LIVE, "set STUDIO_LIVE_BLENDER=1 to render with a real Blender")
class LiveKitProofTests(unittest.TestCase):
    """A kit proof publishes packed, script-free masters that are stored under their own digests."""

    def test_kit_proof_publishes_the_packed_show_masters(self):
        class Kit(LiveBundleTests):
            purpose = "kit_proof"

        Kit.setUpClass()
        self.addCleanup(Kit.doClassCleanups)
        final = Kit.packages / "final"
        manifest = json.loads((final / "masters.json").read_text())
        from studio_pipeline import masters

        masters.verify_show(final, manifest)
        rows = {r["id"]: r for r in manifest["masters"]}
        self.assertEqual(sorted(rows), ["WORLD_room", "hero"])
        self.assertAlmostEqual(rows["hero"]["height_m"], 1.8, delta=0.15)


if __name__ == "__main__":
    unittest.main()
