"""P05.3: the Blender read/fit/save/verify path on a generated 12-part rig. Skips without bpy."""
import tempfile
import unittest
from pathlib import Path

from visual_asset_engine.modeling.sculpt_pipeline import base_fit, base_fit_blender

from tests.assets.test_base_fit import body, spec

try:
    import bpy
except ImportError:
    bpy = None


def author(path):
    """The synthetic body as a real .blend: meshes, one shape key, a rig and a location key."""
    bpy.ops.wm.read_factory_settings(use_empty=True)
    parts, tris, joints = body()
    for name, points in parts.items():
        mesh = bpy.data.meshes.new(name)
        mesh.from_pydata(points.tolist(), [], tris[name].tolist())
        obj = bpy.data.objects.new(name, mesh)
        bpy.context.scene.collection.objects.link(obj)
        if name == 'Face':
            obj.shape_key_add(name='Basis')
            key = obj.shape_key_add(name='jawOpen')
            key.data[0].co.z -= 0.01
    rig = bpy.data.objects.new('Rig', bpy.data.armatures.new('Rig'))
    bpy.context.scene.collection.objects.link(rig)
    bpy.context.view_layer.objects.active = rig
    bpy.ops.object.mode_set(mode='EDIT')
    for name, point in joints.items():
        bone = rig.data.edit_bones.new(name)
        bone.head = point.tolist()
        bone.tail = (point + [0, 0, 0.01]).tolist()
    bpy.ops.object.mode_set(mode='OBJECT')
    rig.pose.bones['hips_joint'].location = (0, -0.1, 0)
    rig.pose.bones['hips_joint'].keyframe_insert('location', frame=1)
    bpy.ops.wm.save_as_mainfile(filepath=str(path))


@unittest.skipUnless(bpy, 'Blender Python is not available')
class BaseFitBlender(unittest.TestCase):
    def test_fit_saves_a_verified_copy(self):
        with tempfile.TemporaryDirectory() as temp:
            source, output = Path(temp) / 'base.blend', Path(temp) / 'fitted.blend'
            author(source)
            before = source.read_bytes()
            report = base_fit_blender.fit_file(bpy, {'blend': str(source), 'output': str(output),
                                                     'spec': spec(height_m=1.7, ratios={'leg_length': 1.1})})
            self.assertTrue(report['verification']['passed'], report['verification'])
            self.assertEqual(before, source.read_bytes())
            self.assertGreater(report['translation_curves_scaled'], 0)
            keys = bpy.data.objects['Face'].data.shape_keys.key_blocks
            opened = keys['Basis'].data[0].co.z - keys['jawOpen'].data[0].co.z
            self.assertGreater(opened, 0.015)  # the morph grew with the head
            self.assertEqual(set(base_fit.PARTS), {o.name for o in bpy.data.objects if o.type == 'MESH'})


if __name__ == '__main__':
    unittest.main()
