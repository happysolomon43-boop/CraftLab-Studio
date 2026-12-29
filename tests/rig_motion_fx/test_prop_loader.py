"""The managed prop loader still loads a registered mesh after its move out of ``physics_engine``."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

try:
    import bpy
except ImportError:
    bpy = None

from physics_engine import assets
from studio_core.io import studio_root

CUBE = """v -1 -1 0
v 1 -1 0
v 1 1 0
v -1 1 0
v -1 -1 2
v 1 -1 2
v 1 1 2
v -1 1 2
f 1 4 3
f 1 3 2
f 5 6 7
f 5 7 8
f 1 2 6
f 1 6 5
f 2 3 7
f 2 7 6
f 3 4 8
f 3 8 7
f 4 1 5
f 4 5 8
"""


@unittest.skipUnless(bpy, 'needs Blender')
class ManagedProp(unittest.TestCase):
    def test_a_registered_mesh_loads_placed_and_tagged(self):
        with tempfile.TemporaryDirectory() as folder, \
                mock.patch.dict(os.environ, {'STUDIO_ADAPTERS': 'roblox_adapter'}), \
                mock.patch.object(sys, 'path', [str(studio_root() / 'roblox_adapter' / 'blender'), *sys.path]), \
                mock.patch.object(assets, 'LIB', Path(folder) / 'lib'):
            source = Path(folder) / 'cube.obj'
            source.write_text(CUBE)
            assets.register(str(source), 'cube_v1', 'CC0', 'test fixture', 'tests')
            bpy.ops.wm.read_factory_settings(use_empty=True)
            from production_engine.runtime.prop_loader_blender import premium_prop

            obj = premium_prop(assets.placement('cube_v1', 'crate_a', [2, 3, 0]))
            self.assertEqual((obj.name, len(obj.data.polygons)), ('crate_a', 12))
            self.assertEqual([round(v, 4) for v in obj.location], [2, 3, 0])
            self.assertEqual(obj['studio_asset_id'], 'cube_v1')


if __name__ == '__main__':
    unittest.main()
