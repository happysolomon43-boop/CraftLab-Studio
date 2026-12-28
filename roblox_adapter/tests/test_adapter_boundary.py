"""The capability boundary: core fails closed without the adapter and resolves with it."""
import os
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def run(code, adapters=""):
    env = {**os.environ, "STUDIO_ADAPTERS": adapters}
    return subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env, capture_output=True, text=True, timeout=120)


class AdapterBoundaryTests(unittest.TestCase):
    def test_capability_fails_closed_without_adapter(self):
        done = run("from studio_core import extensions\n"
                   "try: extensions.load('starter_profile')\n"
                   "except extensions.AdapterRequired as e: print(e)")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("STUDIO_ADAPTERS=roblox_adapter", done.stdout)

    def test_every_capability_resolves(self):
        done = run("from studio_core import extensions\n"
                   "extensions.discover()\n"
                   "from roblox_adapter.plugins import CAPABILITIES\n"
                   "[extensions.load(name) for name in CAPABILITIES]\n"
                   "print(len(CAPABILITIES))", adapters="roblox_adapter")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertGreater(int(done.stdout), 15)

    def test_render_gate_ignores_plain_scenes_and_blocks_starter_scenes(self):
        done = run("from studio_core import extensions\n"
                   "extensions.verify_rig_evidence({}, {})\n"
                   "try: extensions.verify_rig_evidence({'articulated': {'a': {'starter': 'x'}}}, {})\n"
                   "except extensions.AdapterRequired: print('closed')")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("closed", done.stdout)


if __name__ == "__main__":
    unittest.main()
