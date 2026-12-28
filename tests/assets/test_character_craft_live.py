"""P08.1 live gate: the anatomical face built, rigged and audited inside Blender."""
import unittest

try:
    import bpy
except ImportError:
    bpy = None


@unittest.skipIf(bpy is None, 'Blender (bpy) is not available')
class LiveFaceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from visual_asset_engine.modeling import character_craft
        cls.craft = character_craft
        bpy.ops.wm.read_factory_settings(use_empty=True)
        cls.face = character_craft.build_face()

    def audit(self):
        face = self.face
        return self.craft.verify_face_anatomy(face.skin, face.eye_objects(), face.oral_objects(), face.rig)

    def test_the_anatomy_audit_passes_every_pose(self):
        report = self.audit()
        self.assertEqual(report.failures, [])
        self.assertTrue(report.passed)

    def test_every_facs_control_moves_the_face(self):
        moved = self.craft.verify_facs_controls(self.face)
        self.assertGreaterEqual(min(moved.values()), 0.1)

    def test_a_buried_eye_fails_the_audit(self):
        eyes = self.face.eyes['L'].objects()
        try:
            for ob in eyes:
                ob.location.y += 0.012
            bpy.context.view_layer.update()
            failed = {row['name'] for row in self.audit().failures}
            self.assertTrue(any(name.startswith('pupil_open.L') for name in failed), failed)
        finally:
            for ob in eyes:
                ob.location.y -= 0.012
            bpy.context.view_layer.update()


if __name__ == '__main__':
    unittest.main()
