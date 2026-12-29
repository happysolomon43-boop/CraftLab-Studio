import unittest

from roblox_adapter.stages.event_fx import build_event_fx, event_bursts

try:
    import bpy
except ImportError:
    bpy = None

EVENTS = [
    {'kind': 'dust', 't': 0.0, 'pos': [1, 2, 0], 'n': 9, 'spread': 2.2},
    {'kind': 'sfx', 't': 0.1, 'name': 'ding'},
    {'kind': 'sparkle', 't': 0.2, 'pos': [0, 0, 4], 'n': 3, 'area': 1.2},
    {'kind': 'impact', 't': 0.3, 'pos': [0, 0, 0], 'style': 'ground'},
    {'kind': 'flash', 't': 0.4},
]


class Translation(unittest.TestCase):
    def test_picture_events_only_and_deterministic(self):
        rows = event_bursts(EVENTS, 30)
        self.assertEqual(rows, event_bursts(EVENTS, 30))
        self.assertEqual(len(rows), 5)                      # dust, 3 glints, impact
        self.assertEqual(len({r['name'] for r in rows}), 5)
        dust, impact = rows[0], rows[-1]
        self.assertEqual((dust['start_frame'], dust['billboard'], dust['params']['strokes']), (1, False, 18))
        self.assertEqual((impact['start_frame'], impact['end_frame'], impact['billboard']), (10, 12, False))
        self.assertAlmostEqual(impact['location'][2], 0.06)

    def test_glints_stagger_and_face_camera(self):
        glints = event_bursts(EVENTS, 30)[1:4]
        starts = [r['start_frame'] for r in glints]
        self.assertEqual(starts, sorted(starts))
        self.assertGreater(starts[-1], starts[0])
        self.assertTrue(all(r['billboard'] and r['params']['strokes'] == 4 for r in glints))


@unittest.skipIf(bpy is None, 'needs bpy')
class Built(unittest.TestCase):
    def test_visible_only_inside_window(self):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        turned = []
        names = build_event_fx(bpy, {'fps': 30, 'effects': EVENTS}, turned.append)
        self.assertEqual(len(names), 5)
        self.assertEqual(len(turned), 3)
        impact = bpy.data.objects[names[-1]]
        seen = {}
        for frame in (9, 10, 11, 12):
            bpy.context.scene.frame_set(frame)
            seen[frame] = not impact.hide_render
        self.assertEqual(seen, {9: False, 10: True, 11: True, 12: False})
        glint = bpy.data.objects[names[1]].data.layers[0].frames[0].drawing
        for stroke in glint.strokes:                        # rays leave the centre and end sharp
            self.assertAlmostEqual(max(abs(c) for c in stroke.points[0].position), 0.0)
            self.assertAlmostEqual(stroke.points[2].radius, 0.0)


if __name__ == '__main__':
    unittest.main()
