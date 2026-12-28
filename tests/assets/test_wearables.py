"""Hair, garments and footwear are continuous solids that respect the body they dress."""
import collections
import unittest

from character_engine import wearables; from roblox_adapter.characters import library


def topology(mesh):
    """(edges not shared by exactly two faces, edges walked twice the same way, signed volume)."""
    ids = {}
    key = [ids.setdefault(tuple(round(x, 5) for x in v), len(ids)) for v in mesh['verts']]
    edges, directed, volume = collections.Counter(), collections.Counter(), 0.0
    for face in mesh['faces']:
        for a, b in ((0, 1), (1, 2), (2, 0)):
            edges[frozenset((key[face[a]], key[face[b]]))] += 1
            directed[key[face[a]], key[face[b]]] += 1
        (ax, ay, az), (bx, by, bz), (cx, cy, cz) = (mesh['verts'][i] for i in face)
        volume += (ax * (by * cz - bz * cy) - ay * (bx * cz - bz * cx) + az * (bx * cy - by * cx)) / 6
    return (sum(n != 2 for n in edges.values()), sum(n > 1 for n in directed.values()), volume)


class Wearables(unittest.TestCase):
    def test_every_piece_is_a_valid_consistently_wound_solid(self):
        for kind in sorted(wearables.HAIR | wearables.CLOTH):
            for part, name, mesh in wearables.build(kind):
                with self.subTest(piece=name, part=part):
                    library.safe_mesh(mesh)
                    open_edges, doubled, volume = topology(mesh)
                    self.assertEqual(doubled, 0, 'inconsistent winding')
                    if name.endswith('_sleeve'):
                        self.assertEqual(open_edges, 48, 'a sleeve is open only at the wrist')
                    else:
                        self.assertEqual(open_edges, 0, 'not watertight')
                        self.assertGreater(volume, 0, 'inside out')

    def test_hair_leaves_the_face_clear_and_falls_behind_the_body(self):
        for kind in sorted(wearables.HAIR):
            (part, _, mesh), = wearables.build(kind)
            self.assertEqual(part, 'Head')
            with self.subTest(kind=kind):
                face = [v for v in mesh['verts'] if abs(v[0]) < .27 and -.45 < v[1] < .27 and v[2] < -.55]
                self.assertEqual(face, [], 'hair crosses the face')
                nape = [v for v in mesh['verts'] if v[1] < -.65]
                self.assertTrue(all(v[2] >= .57 for v in nape), 'hair sinks into the back')

    def test_styles_are_distinct_and_repeatable(self):
        meshes = {kind: wearables.build(kind)[0][2] for kind in sorted(wearables.HAIR)}
        self.assertEqual(len({str(m['verts']) for m in meshes.values()}), len(meshes))
        self.assertEqual(meshes['braids'], wearables.build('braids')[0][2])
        with self.assertRaises(ValueError):
            wearables.build('cape')


if __name__ == '__main__':
    unittest.main()
