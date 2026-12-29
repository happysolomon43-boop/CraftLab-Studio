"""The Mantaflow acceptance script, checked as far as the ``bpy`` module allows.

The module aborts when a live fluid domain is simulated, sometimes only at exit.
Anything holding real fluid modifiers therefore runs in a throwaway process, and
the bake-to-playback orchestration runs with plain boxes and a stood-in solver.
"""
import runpy
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

try:
    import bpy
except ImportError:
    bpy = None

from physics_engine import vfx_bake as V
from studio_core.io import studio_root
from tests.rig_motion_fx import vfx_fixtures as F
from vfx_engine import caches as C

SCRIPT = studio_root() / 'scripts' / 'verify_mantaflow_bake.py'

# Ends with os._exit so that teardown of the fluid data never runs.
WITH_REAL_DOMAINS = """
import os, runpy, sys
import bpy
from physics_engine import vfx_bake as V
script = runpy.run_path({script!r}, run_name='verify_script')
assert script['main'](['--dry-run']) == 0
name = script['build_set'](bpy, 'volumetric')
first = V._solver_setup(bpy, name)
assert sorted(first['bodies']) == ['inflow'], first
assert first == V._solver_setup(bpy, name)
bpy.data.objects['inflow'].location.x = 0.25
moved = V._solver_setup(bpy, name)
assert moved['bodies'] != first['bodies']
bpy.data.objects['domain'].modifiers['fluid'].domain_settings.resolution_max = 48
assert V._solver_setup(bpy, name)['settings'] != moved['settings']
print('REAL_DOMAINS_OK', flush=True)
os._exit(0)
"""


def boxes(bpy_, builder):
    """The script's set without its fluid modifiers."""
    F.empty_scene(bpy_)
    return F.box(bpy_, 'domain', (2, 2, 2), (0, 0, 1)).name


def stand_in(bpy_, graph, out_dir, *, collider_snapshot, source, node_id, **_):
    """Pins synthetic solver output in the formats Mantaflow writes."""
    node = graph.node(node_id)
    if node['type'] == 'volumetric':
        return F.vdb_cache(out_dir, graph, node_id, lambda n: np.ones((16,) * 3),
                           [[-1, -1, 0], [1, 1, 2]], (16,) * 3)
    with tempfile.TemporaryDirectory() as raw:
        frames = {}
        for number in range(node['start_frame'], node['end_frame']):
            bpy_.context.scene.frame_set(number)
            frames[number] = Path(raw) / f'e_{number:04d}.abc'
            C._export_frame(bpy_, bpy_.context.scene, [source], frames[number])
        return C.pin_frames(frames, out_dir, graph=graph, node_id=node_id, solver_kind='mantaflow',
                            blender_version=bpy_.app.version_string, substeps=2, collider_snapshot=collider_snapshot)


@unittest.skipUnless(bpy and not bpy.app.binary_path, 'checks the script under the bpy module')
class MantaflowScript(unittest.TestCase):
    def setUp(self):
        self.script = runpy.run_path(str(SCRIPT), run_name='verify_script')

    def test_the_real_domains_build_and_every_solver_input_is_hashed(self):
        run = subprocess.run([sys.executable, '-c', WITH_REAL_DOMAINS.format(script=str(SCRIPT))],
                             cwd=studio_root(), capture_output=True, text=True, timeout=200)
        self.assertIn('REAL_DOMAINS_OK', run.stdout, run.stderr[-3000:])

    def test_it_refuses_the_module_instead_of_crashing_it(self):
        self.assertEqual(self.script['main']([]), 2)

    def test_bake_reuse_and_playback_with_the_solver_stood_in(self):
        verify = self.script['verify']
        for builder in ('volumetric', 'liquid'):
            with self.subTest(builder=builder), tempfile.TemporaryDirectory() as folder, \
                    mock.patch.object(C, 'bake_and_pin', stand_in), \
                    mock.patch.object(V, '_solver_setup', lambda _, name: {'name': name}), \
                    mock.patch.dict(verify.__globals__, {'build_set': boxes}):
                report = verify(bpy, builder, Path(folder).resolve())
                self.assertEqual(report['frames'], 8)
                self.assertGreater(report['objects'], 0)


if __name__ == '__main__':
    unittest.main()
