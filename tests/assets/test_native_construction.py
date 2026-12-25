"""Actual supported Blender host checks; never replaced by synthetic receipts."""
import shutil,tempfile,unittest
from pathlib import Path
from production_engine import kernel
from visual_asset_engine.construction import service,bridge
from visual_asset_engine.interoperability import host
from reference_engine.common import digest
ROOT=Path(__file__).resolve().parents[2]
class NativeConstructionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import settings
        cls.exe=settings.blender_exe(required=False)
        if not cls.exe:raise unittest.SkipTest('Supported configured Blender unavailable; native construction execution remains unverified')
    def setUp(self):t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup);self.root=Path(t.name)
    def fixture(self,name):
        p=self.root/name;shutil.copytree(ROOT/'examples/construction'/name,p);kernel.initialize(p,kernel.read(p/'kernel_contract.json'));return p
    def build(self,p,stage='final'):
        r=service.build(p,'construction_request.json',stage,'native',timeout=1800);self.assertEqual(r['status'],'construction_candidate',r);self.assertFalse(r['production_accepted']);self.assertTrue(service.verify(p,p.name,'native')['current']);return service.candidate_path(p,p.name,'native')
    def test_measured_donor_and_span_native(self):
        p=self.fixture('assembly');q=self.build(p);r=kernel.read(q/'reopened.json');self.assertTrue(r['donors']['left']['pass']);self.assertTrue(all(r['spans']['connector']['contacts'].values()))
    def test_gallery_native_geometry_content_rig(self):
        p=self.fixture('gallery');q=self.build(p);r=kernel.read(q/'reopened.json');self.assertEqual(r['content']['nameplate']['text'],'FORM GALLERY');self.assertTrue(r['content']['display']['pass']);self.assertEqual(r['rigs']['mascot_rig']['errors'],[])
    def test_gallery_structure_no_rig(self):
        p=self.fixture('gallery');q=self.build(p,'structure');r=kernel.read(q/'native_receipt.json');self.assertEqual(r['state']['rigs'],[])
    def test_static_bridge_and_reopen(self):
        p=self.fixture('assembly');q=self.build(p);before=digest(q/'model.blend');r=bridge.capture(p,'assembly','native','stud_revision',{'source':'original example','license':'original fixture','author':'Studio test fixture'});out=p/r['path'];self.assertFalse(r['production_accepted']);self.assertTrue(host.recheck(out)['native_recheck']);self.assertEqual(digest(q/'model.blend'),before)
