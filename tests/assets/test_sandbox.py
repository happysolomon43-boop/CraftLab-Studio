import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from visual_asset_engine.construction import sandbox
from visual_asset_engine.construction.sandbox import SandboxViolation, execute_sandboxed, validate_script_ast


class StaticValidatorTest(unittest.TestCase):
    def rejects(self, source):
        with self.assertRaises(SandboxViolation, msg=source):
            validate_script_ast(source)

    def test_plan_required_rejections(self):
        for source in ('import os', 'import subprocess', 'import socket', 'from os import path',
                       'from . import x', 'bpy.ops.wm.save_as_mainfile(filepath="x")',
                       '().__class__.__bases__[0].__subclasses__()', 'eval("1")', 'open("x")',
                       '__import__("os")', '__builtins__'):
            self.rejects(source)

    def test_known_escape_routes(self):
        for source in ('import typing\ntyping.sys', 'from typing import sys',
                       'o = bpy.ops\no.wm.quit_blender()', 'from bpy import ops',
                       'bpy.ops.export_scene.gltf()', 'bpy.ops.object.import_x()',
                       'bpy.app.handlers', 'bpy.utils.execfile("x")', 'bpy.data.libraries.write("x", set())',
                       'bpy.data.texts.new("a")', 'img.save()', 'numpy.load("x")',
                       '"{0.__class__}".format(1)', 't = "{}"\nt.format(1)',
                       'getattr(x, "__class__")', 'getattr(x, name)', 'x._private',
                       'match x:\n case object(__class__=c):\n  pass'):
            self.rejects(source)

    def test_limits_and_syntax(self):
        self.rejects('x=1\n' * 25_000)
        self.rejects('#' * (sandbox.MAX_BYTES + 1))
        self.rejects('def (')

    def test_ordinary_builder_code_passes(self):
        validate_script_ast(
            'import math\nimport visual_asset_engine.modeling.construction_modelkit as mk\n'
            'class A:\n def __init__(self):\n  self._n = 1\n'
            'bpy.ops.object.select_all(action="DESELECT")\nx = "{:.2f}".format(math.pi)\n')


class RuntimeTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.inputs = Path(tmp.name) / 'inputs'
        self.scratch = Path(tmp.name) / 'scratch'
        self.inputs.mkdir()
        self.scratch.mkdir()
        self.ctx = {'inputs_dir': self.inputs, 'scratch_dir': self.scratch, 'params': {'n': 3}}

    def run_source(self, source, **extra):
        return execute_sandboxed(source, self.ctx, extra_globals=extra)

    def test_allowed_code_runs(self):
        env = self.run_source(
            'import math, numpy as np\nfrom dataclasses import dataclass\n'
            '@dataclass\nclass P:\n x: int = 2\n'
            'y = P().x * studio.params["n"]\nz = float(np.linalg.norm([3, 4]))\n')
        self.assertEqual((env['y'], env['z']), (6, 5.0))

    def test_module_traversal_blocked_at_runtime(self):
        for source in ('import json\nx = json.decoder', 'import numpy\nx = numpy.lib',
                       'import dataclasses\nx = dataclasses.inspect'):
            with self.assertRaises(SandboxViolation, msg=source):
                self.run_source(source)

    def test_dotted_import_exposes_only_the_leaf(self):
        fake = types.ModuleType('visual_asset_engine.modeling.construction_modelkit')
        fake.answer = 42
        with patch.dict(sys.modules, {fake.__name__: fake}):
            env = self.run_source('import visual_asset_engine.modeling.construction_modelkit\n'
                                  'x = visual_asset_engine.modeling.construction_modelkit.answer\n')
            self.assertEqual(env['x'], 42)
            with self.assertRaises(AttributeError):
                self.run_source('import visual_asset_engine.modeling.construction_modelkit\n'
                                'visual_asset_engine.construction\n')

    def test_handbook_import_form(self):
        fake = types.ModuleType('visual_asset_engine.modeling.construction_modelkit')
        fake.answer = 7
        with patch.dict(sys.modules, {fake.__name__: fake}):
            env = self.run_source('from visual_asset_engine.modeling import construction_modelkit as mk\nx = mk.answer\n')
        self.assertEqual(env['x'], 7)

    def test_context_is_read_only(self):
        with self.assertRaises(SandboxViolation):
            self.run_source('studio.stage = "x"')

    def test_audit_hook_blocks_network_and_outside_writes(self):
        import socket
        outside = self.scratch.parent / 'outside.txt'
        secret = self.scratch.parent / 'secret.txt'
        secret.write_text('s')
        # Trusted callables stand in for any library path reached from a script.
        for call in (lambda: socket.socket(), lambda: outside.write_text('x'), lambda: secret.read_text(),
                     lambda: os.system('true'), lambda: os.remove(secret),
                     lambda: (self.inputs / 'new').write_text('x')):
            with self.assertRaises(SandboxViolation):
                self.run_source('probe()', probe=call)
        self.assertFalse(outside.exists())
        self.assertTrue(secret.exists())

    def test_scratch_write_allowed_and_hook_disarms(self):
        target = self.scratch / 'ok.txt'
        self.run_source('probe()', probe=lambda: target.write_text('ok'))
        self.assertEqual(target.read_text(), 'ok')
        with self.assertRaises(SandboxViolation):
            self.run_source('raise_it()', raise_it=lambda: os.system('true'))
        (self.scratch.parent / 'after.txt').write_text('fine')

    def test_native_custom_builder_uses_sandbox(self):
        from visual_asset_engine.construction.native import run_custom_builder
        (self.inputs / 'good.py').write_text('craft_objects["n"] = str(craft_root / "a")\n')
        (self.inputs / 'bad.py').write_text('import os\n')
        objects = {}
        run_custom_builder(self.inputs, 'good.py', craft_objects=objects)
        self.assertTrue(objects['n'].endswith('a'))
        with self.assertRaises(SandboxViolation):
            run_custom_builder(self.inputs, 'bad.py')


class LiveBlenderRegressionTests(unittest.TestCase):
    """Cases that only showed up against real Blender; reproduced here with stand-in modules."""

    def test_geometry_modules_are_not_mistaken_for_bpy(self):
        validate_script_ast('import bmesh\nbmesh.ops.create_cube(None)\nbmesh.utils.face_flip(None)\n')
        validate_script_ast('from mathutils.bvhtree import BVHTree\nimport numpy.linalg\n')

    def test_operator_proxy_allows_scene_editing_only(self):
        ops = types.SimpleNamespace(mesh=types.SimpleNamespace(primitive_cube_add='cube'),
                                    object=types.SimpleNamespace(bake='bake'),
                                    text=types.SimpleNamespace(run_script='run'))
        bpy = sandbox._ModuleProxy(types.SimpleNamespace(ops=ops), 'bpy')
        self.assertEqual(bpy.ops.mesh.primitive_cube_add, 'cube')
        with self.assertRaises(SandboxViolation):
            bpy.ops.text
        with self.assertRaises(SandboxViolation):
            bpy.ops.object.bake

    def test_alias_through_a_bmesh_name_is_stopped_at_runtime(self):
        bpy = sandbox._ModuleProxy(types.SimpleNamespace(ops=types.SimpleNamespace()), 'bpy')
        with self.assertRaises(SandboxViolation):
            bpy.ops.wm

    def test_module_proxy_does_not_hand_out_its_module(self):
        with tempfile.TemporaryDirectory() as temp:
            source = 'import json\ndef f(self):\n    return self._module\nf(json)\n'
            with self.assertRaisesRegex(SandboxViolation, '_module'):
                execute_sandboxed(source, {'inputs_dir': temp, 'scratch_dir': temp})


class RationalRateTests(unittest.TestCase):
    def test_blender_rate(self):
        from visual_asset_engine.construction.native import blender_rate
        for rate, expected in (('24000/1001', 23.976024), ('30000/1001', 29.97003), (48, 48.0), (60, 60.0)):
            fps, base = blender_rate(rate)
            self.assertIsInstance(fps, int)
            self.assertAlmostEqual(fps / base, expected, places=4)


if __name__ == '__main__':
    unittest.main()
