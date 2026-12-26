import importlib
import sys
import types
import unittest
from unittest.mock import patch

import numpy as np

from visual_asset_engine.modeling.topology_transfer import CorrespondenceError, transfer


def spec(source, target, maximum=0.5):
    face = [[0, 1, 2]]
    return {'schema': 'studio-topology-transfer/v1', 'attributes': {}, 'maximum_distance': maximum,
            'source': {'vertices': source, 'faces': face, 'uvs': None},
            'target': {'vertices': target, 'faces': face, 'uvs': None}}


class TopologyTransferTest(unittest.TestCase):
    def test_sliver_triangle_yields_finite_weights(self):
        sliver = [[0, 0, 0], [5, 0, 0], [2.5, 4e-9, 0]]
        result = transfer(spec(sliver, [[0, 0, 0], [5, 0, 0], [2.5, 0, 0.1]]))
        weights = np.array([row['barycentric'] for row in result['correspondence']])
        self.assertTrue(np.isfinite(weights).all())
        np.testing.assert_allclose(weights.sum(axis=1), 1)

    def test_distance_overflow_raises_typed_error(self):
        base = [[0, 0, 0], [1, 0, 0], [0, 1, 0]]
        far = [[0, 0, 5], [1, 0, 5], [0, 1, 5]]
        with self.assertRaises(CorrespondenceError):
            transfer(spec(base, far))


class CompositeTest(unittest.TestCase):
    def test_alpha_blend_happens_in_linear_light(self):
        name = 'visual_asset_engine.construction.render_views'
        bpy = types.ModuleType('bpy')
        mathutils = types.ModuleType('mathutils')
        mathutils.Quaternion = mathutils.Vector = object
        stubs = {n: types.ModuleType(n) for n in (
            'visual_asset_engine.construction.check_geometry',
            'visual_asset_engine.modeling.construction_modelkit')}
        with patch.dict(sys.modules, {'bpy': bpy, 'mathutils': mathutils, **stubs}):
            sys.modules.pop(name, None)
            try:
                views = importlib.import_module(name)
                white = np.ones((1, 1, 4), np.float32)
                white[..., 3] = 0.5
                views.BG = (0.0, 0.0, 0.0)
                with patch.object(views, '_load_rgba', return_value=white):
                    pixel = views._composite('x.png')
            finally:
                sys.modules.pop(name, None)
        np.testing.assert_allclose(pixel[0, 0], 0.735357, atol=1e-4)


if __name__ == '__main__':
    unittest.main()
