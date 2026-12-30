"""P13.5: Channel A is measured at kit proof and only owner-confirmed pins reach an episode."""
from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from studio_core.io import StudioError
from studio_pipeline import bundle_runner, channel_a
from tests.core import p13_runner_fixtures as R

FFMPEG = shutil.which("ffmpeg")


def clip_on_twos(path: Path) -> bytes:
    """A dot that moves every second frame over a flat background."""
    subprocess.run([FFMPEG, "-v", "error", "-nostdin", "-f", "lavfi", "-i", "color=c=gray:s=192x108:r=24:d=2",
                    "-f", "lavfi", "-i", "color=c=white:s=16x16:r=12:d=2", "-filter_complex",
                    "[1:v]fps=24[d];[0:v][d]overlay=x='floor(n/2)*6':y=40:eval=frame", "-c:v", "libx264", "-qp", "0",
                    str(path)], check=True)
    return path.read_bytes()


def profile(**over):
    return {"cadence": 2, "shade_bands": 3, "line_px_at_1080": 3.0, "bloom": 0.1, **over}


class PinTests(unittest.TestCase):
    def test_proposals_stay_on_the_registry_scales(self):
        pins = channel_a.propose([profile(), profile(line_px_at_1080=40.0, shade_bands=12)])
        self.assertEqual(pins, {"style.cadence": 2, "style.shade_bands": 8, "style.line_px_at_1080": 8.0,
                                "style.bloom": 0.1})
        self.assertNotIn("style.terminator_softness", pins)          # measured in pixels, not on 0..1
        self.assertEqual(channel_a.confirmed({channel_a.PINS_KEY: pins}), pins)
        self.assertEqual(channel_a.propose([profile(), profile(cadence=1)])["style.cadence"], "mixed")
        self.assertEqual(channel_a.propose([profile(cadence=5)])["style.cadence"], "mixed")

    def test_unknown_or_misplaced_pins_are_refused(self):
        for pins in ({"style.grain": 1}, {"feel.gaze_lead_ms": 100}, {"style.cadence": 4}, []):
            with self.subTest(pins=pins), self.assertRaises(StudioError):
                channel_a.confirmed({channel_a.PINS_KEY: pins})

    def test_pins_the_renderer_cannot_apply_are_declared(self):
        self.assertEqual(channel_a.gaps({"style.cadence": 2, "style.bloom": 0.2, "style.shade_bands": 3,
                                         "style.line_px_at_1080": 2.0, "style.terminator_softness": 0.4}), [])
        self.assertEqual(channel_a.style_overrides({"style.cadence": 2, "style.bloom": 0.2}), {"style.bloom": 0.2})


@unittest.skipUnless(FFMPEG, "ffmpeg required")
class RunnerTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def run_to_end(self, bundle):
        options = R.run_options(self.root, R.PillowBackend())
        first = bundle_runner.run_bundle(bundle, **options)
        R.write_go(self.root, first)
        done = bundle_runner.run_bundle(bundle, **options)
        self.assertEqual(done["state"], "DONE")
        return Path(done["packages"])

    def kit_bundle(self, *, carried: bool = True):
        clip = clip_on_twos(self.root / "ref.mp4")
        refs = [{"id": "ref_1", "sha256": hashlib.sha256(clip).hexdigest()}]
        return R.build_bundle(self.root / "bundle", purpose="kit_proof", refs_a=refs,
                              extra_assets={"assets/ref.mp4": clip} if carried else None)

    def test_kit_proof_publishes_unconfirmed_proposals(self):
        final = self.run_to_end(self.kit_bundle()) / "final"
        doc = json.loads((final / "studio" / "ref_a_profiles.json").read_text())
        self.assertFalse(doc["confirmed"])
        self.assertEqual((doc["profiles"][0]["cadence"], doc["proposed_pins"]["style.cadence"]), (2, 2))
        self.assertTrue((final / "studio" / "turntables" / "ref_1_ab.png").is_file())
        self.assertTrue(doc.get("turntables"))
        self.assertNotIn("assets/ref.mp4", [p.relative_to(final).as_posix() for p in final.rglob("*")])

    def test_a_cited_clip_the_bundle_does_not_carry_fails_closed(self):
        with self.assertRaises(StudioError) as caught:
            self.run_to_end(self.kit_bundle(carried=False))
        self.assertEqual(caught.exception.code, "ERR_REF_DRIFT")

    def test_a_confirmed_cadence_fills_silence_but_never_overrides_the_bundle(self):
        docs = R.contracts()
        docs["studio_contracts/shots.json"]["shots"][1]["exposure_step"] = 1
        bundle = R.build_bundle(self.root / "bundle", docs=docs,
                                view={channel_a.PINS_KEY: {"style.cadence": 2, "style.bloom": 0.2}})
        final = self.run_to_end(bundle) / "final"
        ledger = json.loads((final / "execution_ledger.json").read_text())
        cadence_rows = [r for r in ledger["parameters"] if r["param"] == "style.cadence"]
        self.assertEqual({r["shot"]: (r["value"], r["winning_source"]) for r in cadence_rows},
                         {"sh_a": (2, "channel_a_pins"), "sh_b": (1, "bundle")})
        bloom_rows = [r for r in ledger["parameters"] if r["param"] == "style.bloom"]
        self.assertEqual(bloom_rows, [{"param": "style.bloom", "value": 0.2, "winning_source": "channel_a_pins"}])
        self.assertNotIn("channel_a:style.bloom", [g["id"] for g in ledger["capability_gaps"]])


if __name__ == "__main__":
    unittest.main()
