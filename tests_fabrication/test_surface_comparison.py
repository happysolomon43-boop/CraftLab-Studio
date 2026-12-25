import tempfile,unittest
from pathlib import Path
from PIL import Image,ImageDraw
from reference_engine.common import digest
from production_engine.surface_comparison import compare

class SurfaceComparisonTests(unittest.TestCase):
    def test_exact_and_changed_images(self):
        with tempfile.TemporaryDirectory() as d:
            a=Path(d)/'a.png';b=Path(d)/'b.png'
            im=Image.new('RGB',(128,96),'#faf5e8');dr=ImageDraw.Draw(im)
            dr.rectangle((12,10,100,25),fill='#126963');dr.line((12,50,100,50),fill='#101010',width=3)
            im.save(a);im.save(b)
            points={'tl':[0,0],'tr':[1,0],'br':[1,1],'bl':[0,1]}
            cfg={'corners':['tl','tr','br','bl'],'size':[128,96],'minimum_ssim':.98,'maximum_mean_delta_e':2}
            def run():return compare(a,digest(a),[0,0,1,1],points,b,digest(b),[0,0,1,1],points,cfg)
            self.assertTrue(run()['pass']);self.assertEqual(run()['ssim'],1.)
            Image.new('RGB',(128,96),'#a00000').save(b);self.assertFalse(run()['pass'])
            with self.assertRaises(ValueError):compare(a,'0'*64,[0,0,1,1],points,b,digest(b),[0,0,1,1],points,cfg)
