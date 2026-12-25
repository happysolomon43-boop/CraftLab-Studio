"""Actual Blender rendering; diagnostics do not grant production or artistic approval."""
import json,subprocess,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from PIL import Image
from physics_engine import assets
from fabrication_engine import publication
from reference_engine.common import ROOT

class NativeStructuredCarrierTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import settings
        cls.exe=settings.blender_exe(required=False)
        if not cls.exe:raise unittest.SkipTest('Supported Blender unavailable; native carrier rendering remains unverified')
    def test_published_program_native_random_access(self):
        with tempfile.TemporaryDirectory() as temp:
            out=Path(temp)
            with patch.object(assets,'LIB',out/'registry'):
                publication.publish(ROOT/'examples/fabrication/field_console.json')
            worker=ROOT/'tests_fabrication/native_carrier_worker.py'
            result=subprocess.run([str(self.exe),'--background','--factory-startup','--threads','6','--python-exit-code','1','--python',str(worker),'--',str(out)],cwd=ROOT,capture_output=True,text=True,timeout=240)
            self.assertEqual(result.returncode,0,result.stdout[-5000:]+result.stderr[-5000:])
            receipt=json.loads((out/'native_receipt.json').read_text())
            self.assertTrue(receipt['actual_native_render']);self.assertEqual(receipt['triangle_count'],352)
            self.assertAlmostEqual(receipt['materials']['display']['ior'],1.47,places=5)
            self.assertAlmostEqual(receipt['materials']['housing']['anisotropy'],.2,places=5)
            self.assertEqual([x['frame'] for x in receipt['rendered']],[21,0,12,3,12])
            pixels=[]
            for row in receipt['rendered']:
                with Image.open(out/row['file']) as im:pixels.append(im.convert('RGB').tobytes())
            self.assertEqual(pixels[2],pixels[4]);self.assertNotEqual(pixels[0],pixels[1])
            self.assertTrue((out/'field_console.blend').is_file())

if __name__=='__main__':unittest.main()
