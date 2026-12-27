import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

from visual_asset_engine import surface


class AtlasTests(unittest.TestCase):
    def test_projection_lands_on_the_right_surface_points(self):
        # A 2x2 quad at z=0 seen head-on; the image is red on the left, green on the right.
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            (root / 'q.obj').write_text('v -1 -1 0\nv 1 -1 0\nv 1 1 0\nv -1 1 0\nf 1 2 3\nf 1 3 4\n')
            image = np.zeros((200, 200, 4), np.uint8)
            image[:, :100] = (255, 0, 0, 255)
            image[:, 100:] = (0, 255, 0, 255)
            Image.fromarray(image).save(root / 'v.png')
            # Camera at (0,0,5) looking down -z, focal 400, principal point (100,100).
            view = {'image': 'v.png', 'center': [0, 0, 5],
                    'projection': [[400, 0, -100, 500], [0, -400, -100, 500], [0, 0, -1, 5]]}
            report = surface.atlas(root / 'q.obj', [view], root, root / 'out', 256)
            self.assertGreater(report['coverage'], .99)
            texture = np.asarray(Image.open(root / 'out' / 'texture.png'))
            rows = (root / 'out' / 'mesh.obj').read_text().splitlines()
            v = np.array([r.split()[1:] for r in rows if r.startswith('v ')], float)
            vt = np.array([r.split()[1:] for r in rows if r.startswith('vt ')], float)
            checked = 0
            for row in (r for r in rows if r.startswith('f ')):
                corners = [tuple(int(x) - 1 for x in c.split('/')) for c in row.split()[1:]]
                for w in ((.6, .2, .2), (.2, .6, .2), (.2, .2, .6)):
                    p = sum(k * v[c[0]] for k, c in zip(w, corners))
                    uv = sum(k * vt[c[1]] for k, c in zip(w, corners))
                    if abs(p[0]) < .1:
                        continue
                    colour = texture[int((1 - uv[1]) * 256), int(uv[0] * 256)]
                    self.assertEqual(int(np.argmax(colour[:3])), 0 if p[0] < 0 else 1)
                    checked += 1
            self.assertGreaterEqual(checked, 4)


if __name__ == '__main__':
    unittest.main()
