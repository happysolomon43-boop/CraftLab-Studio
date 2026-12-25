"""Actual Blender execution fixtures for intrinsic craftsmanship. No simulated native evidence here."""
import shutil,tempfile,unittest
from pathlib import Path
from production_engine import kernel as K, craftsmanship as E
from visual_asset_engine.construction import service
ROOT=Path(__file__).resolve().parents[1]

class NativeCraftsmanshipTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import settings
        if not settings.blender_exe(required=False):raise unittest.SkipTest('Supported Blender unavailable; native craftsmanship execution unverified')
    def setUp(self):t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup);self.root=Path(t.name)
    def fixture(self,subject):
        root=self.root/subject;shutil.copytree(ROOT/'examples/construction'/subject,root);K.initialize(root,K.read(root/'kernel_contract.json'));E.prepare(root,'construction_request.json',K.status(root)['generation']);E.enroll(root,{subject:'construction_request.json'},K.status(root)['generation'],'native craftsmanship fixture');return root
    def test_native_measured_assembly_compiled_evidence(self):
        r=self.fixture('assembly');v=service.build(r,'construction_request.json','final','actual',timeout=1800);self.assertEqual(v['status'],'construction_candidate',v);p=service.candidate_path(r,'assembly','actual');m=K.read(p/'manifest.json');checks=E._native_obligations(E.current_plan(r,'assembly'),p,m);self.assertIn('component:connector',checks);self.assertTrue(checks['relation:left_on_floor']);E.registered_candidate(r,'assembly','actual',v['manifest_sha256']);template=E.review_template(r,'assembly','actual',5);self.assertRaises(ValueError,E.record,r,'assembly',5,K.status(r)['generation'],template);self.assertFalse(K.status(r)['release_authorized'])
    def test_native_gallery_compiled_rig_and_content(self):
        r=self.fixture('gallery');v=service.build(r,'construction_request.json','final','actual',timeout=1800);self.assertEqual(v['status'],'construction_candidate',v);p=service.candidate_path(r,'gallery','actual');m=K.read(p/'manifest.json');checks=E._native_obligations(E.current_plan(r,'gallery'),p,m);self.assertTrue(checks['rig:mascot_rig']);self.assertGreater(checks['assertion:check_display'],0);self.assertTrue(E.current_plan(r,'gallery')['sections']['actor']['comparative_review_required']);self.assertFalse(K.status(r)['release_authorized'])
