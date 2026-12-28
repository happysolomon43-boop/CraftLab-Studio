"""P09.3: rational clocks in contact/liquid solvers, decoupling, binary caches."""
from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from physics_engine import alembic_cache, liquid, mesh_cache, metric

ROOT = Path(__file__).resolve().parents[2]
NTSC = "24000/1001"
TETRA_FACES = [[0, 2, 1], [0, 1, 3], [1, 2, 3], [0, 3, 2]]

try:
    import bpy
except ImportError:
    bpy = None


class SolverClockTests(unittest.TestCase):
    def test_liquid_runs_ntsc_on_the_metric_clock(self):
        state = liquid.prepare({"fps": NTSC, "frames": 3, "spacing": 0.25, "surface_resolution": 24,
                                "domain": [[0, 0, 0], [2, 2, 2]], "fill": [[0.3, 0.3, 0.3], [1.0, 1.0, 1.0]]})
        self.assertEqual(state["sub"], metric.clock(NTSC).substeps)
        self.assertAlmostEqual(state["dt"], metric.clock(NTSC).step)
        self.assertAlmostEqual(state["gravity"][2], -metric.STANDARD_GRAVITY)
        self.assertAlmostEqual((1 - state["smoothing"]) ** state["sub"], (1 - 0.08) ** 4)

    def test_native_relations_imports_without_the_production_layer(self):
        code = ("import sys\nclass B:\n    def find_spec(self,n,p,t=None):\n"
                "        if n.startswith(('production_engine','roblox_adapter','bounce')): raise ImportError(n)\n"
                "sys.meta_path.insert(0,B())\nimport physics_engine.native_relations as R\n"
                "assert R.beat_specs('.',[],0,10,scene_revision={'interfaces':[]})==[]\n")
        done = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)


class ReceiptTests(unittest.TestCase):
    def test_receipt_binds_content_and_rejects_impostors(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "smoke.vdb"
            path.write_bytes(b" BDV\x00\x00\x00\x00payload")
            record = alembic_cache.receipt(path)
            self.assertEqual(alembic_cache.verify_receipt(folder, record), path)
            path.write_bytes(b" BDV\x00\x00\x00\x00changed")
            with self.assertRaisesRegex(ValueError, "differs"):
                alembic_cache.verify_receipt(folder, record)
            fake = Path(folder) / "fake.abc"
            fake.write_text("not alembic")
            with self.assertRaisesRegex(ValueError, "not abc"):
                alembic_cache.receipt(fake)


@unittest.skipUnless(bpy, "needs Blender")
class AlembicTests(unittest.TestCase):
    def test_changing_topology_survives_the_binary_round_trip(self):
        frames = []
        for i in range(6):
            points = [[i * 0.1, 0, 1], [1 + i * 0.1, 0, 1], [0, 1, 1], [0, 0, 2 + i * 0.05]]
            faces = list(TETRA_FACES)
            if i >= 3:  # a second shell appears: topology changes mid-cache
                points += [[x + 3, y, z] for x, y, z in points]
                faces += [[v + 4 for v in f] for f in TETRA_FACES]
            frames.append({"vertices": points, "triangles": faces})
        manifest = {"fps": NTSC, "frame_count": len(frames)}
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / "manifest.json").write_text("{}")
            before = (set(bpy.data.scenes), set(bpy.data.objects))
            with mock.patch.object(mesh_cache, "get", return_value=(Path(folder), manifest)), \
                    mock.patch.object(mesh_cache, "frame_at", side_effect=lambda d, m, i: frames[i]):
                record = alembic_cache.export_alembic(bpy, "tetra_v1", Path(folder) / "tetra.abc")
            self.assertLessEqual(record["max_parity_error_m"], alembic_cache.PARITY_M)
            self.assertEqual((record["fps"], record["frame_count"]), (NTSC, 6))
            alembic_cache.verify_receipt(folder, record)
            self.assertEqual((set(bpy.data.scenes), set(bpy.data.objects)), before)


if __name__ == "__main__":
    unittest.main()
