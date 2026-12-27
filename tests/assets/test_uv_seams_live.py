"""Split-UV-seam capture and publication against real Blender meshes."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from physics_engine import assets
from reference_engine.common import read
from visual_asset_engine.modeling import native_blender as native

try:
    import bpy
except ImportError:  # pragma: no cover - host without Blender's module
    bpy = None

METADATA = {'asset': 'seam_cube_v1', 'logical_id': 'seam_cube', 'revision': 1, 'license': 'CC0-1.0',
            'source': 'Synthetic test cube', 'author': 'Studio', 'studs_per_unit': 1, 'operation': 'brush'}


@unittest.skipUnless(bpy, 'Blender module unavailable')
class LiveSeamTests(unittest.TestCase):
    def setUp(self):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        bpy.ops.mesh.primitive_cube_add(size=2)  # ships with a cross-shaped, seamed UV map
        self.cube = bpy.context.object
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        context = patch.object(assets, 'LIB', self.root / 'library')
        context.start()
        self.addCleanup(context.stop)

    def test_capture_splits_only_along_seams(self):
        record, sources = native.capture(bpy, self.cube)
        self.assertEqual(len(record['faces']), 12)
        self.assertEqual(len(record['vertices']), 14)  # 8 corners, 14 distinct corner/UV pairs
        self.assertEqual(len(sources), 6)
        for offset, source in enumerate(sources):
            self.assertEqual(record['vertices'][8 + offset], record['vertices'][source])

    def test_brushed_seamed_cube_publishes_closed_and_replays(self):
        draft = self.root / 'draft.json'
        native.begin(bpy, self.cube, METADATA, draft)
        native.apply_brush(bpy, self.cube, {'center': [1, 1, 1], 'normal': [0, 0, 1], 'radius': 1.5,
                                            'strength': .5})
        manifest = native.commit(bpy, self.cube, draft)
        folder, stored = assets.get(manifest['asset'])  # replays the publication evidence
        self.assertEqual(stored, manifest)
        spec = read(folder / 'native_edit.json')
        self.assertEqual(len(spec['uv_seam_sources']), 6)
        for offset, source in enumerate(spec['uv_seam_sources']):
            self.assertEqual(spec['after']['vertices'][8 + offset], spec['after']['vertices'][source])


if __name__ == '__main__':
    unittest.main()
