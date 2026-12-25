"""Engineering exploration contracts. Native worker fixtures are explicitly simulated."""
import copy, tempfile, unittest, shutil
from pathlib import Path
from unittest.mock import patch
from PIL import Image
from production_engine import design_exploration as X, design_selection as S, progressive as F, progressive_design as D, kernel as K, craftsmanship as C
from reference_engine.common import ROOT,write,digest
from tests_progressive.test_progressive import script_fixture, design, design_selection_fixture
from visual_asset_engine.construction import service


class ExplorationTests(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup);self.root=Path(t.name);script_fixture(self.root);self.d=design(D.source(self.root));F.initialize(self.root,self.d);self.s=K.load(self.root)[0];self.r=design_selection_fixture(self.root)
    def actor(self):return self.r['subjects']['actor']
    def test_recurring_actor_and_location_require_trial(self):
        self.assertTrue(X.required(self.s,'actor')['required']);self.assertTrue(X.required(self.s,'stage')['required'])
    def test_consequential_text_only_selection_fails(self):
        with self.assertRaisesRegex(ValueError,'successful authored'):X.validate(self.root,self.s,'actor',self.actor())
    def test_registered_trial_required(self):
        self.actor()['alternatives']['construct']['trials']=['ghost']
        with self.assertRaisesRegex(ValueError,'controller-registered'):X.validate(self.root,self.s,'actor',self.actor())
    def test_registry_inspection_must_be_registered(self):
        self.actor()['alternatives']['reuse']['inspection']='ghost'
        with self.assertRaisesRegex(ValueError,'controller-registered'):X.validate(self.root,self.s,'actor',self.actor())
    def test_source_and_design_identity_stale(self):
        before=X.identity(self.s,'actor');after=copy.deepcopy(self.s);after['contract']['progressive']['design']['subjects'][1]['description']='Another identity';self.assertNotEqual(before,X.identity(after,'actor'))
    def test_route_change_does_not_erase_semantic_trial_identity(self):
        before=X.identity(self.s,'actor');after=copy.deepcopy(self.s);sub=after['contract']['progressive']['design']['subjects'][1];sub.update(route='construct',request='character/request.json');sub.pop('asset');sub.pop('revision');self.assertEqual(before,X.identity(after,'actor'))
    def test_incidental_subject_not_forced(self):
        after=copy.deepcopy(self.s);d=after['contract']['progressive']['design'];d['instances'][1]['interval']=[0,2];d['instances'][1]['keys']=[{'frame':0,'position':[500,500,500]},{'frame':1,'position':[500,500,500]}];self.assertFalse(X.required(after,'actor')['required'])
    def test_registry_bake_exact_revision(self):
        for sub in self.d['subjects']:
            asset={'kind':sub['kind'],'id':sub['asset'],'revision':sub['revision']};b=X.registry_bake(self.s,sub['id'],asset);self.assertEqual(len(b['frames']),3);self.assertEqual(b['requirement_bindings'][0]['dependency']['revision'],asset['revision'])
            with self.assertRaisesRegex(ValueError,'revision changed'):X.registry_bake(self.s,sub['id'],{**asset,'revision':'0'*64})
    def test_inspection_receipts_require_visible_geometry(self):
        path=self.root/'inspection';(path/'frames').mkdir(parents=True);sub=self.d['subjects'][1];asset={'kind':sub['kind'],'id':sub['asset'],'revision':sub['revision']};b=X.registry_bake(self.s,'actor',asset)
        for i in range(3):Image.new('RGB',(540,960),'blue').save(path/'frames'/f'{i+1:04d}.png')
        r={'still_frames':[0,1,2],'image_dependencies':{'missing':[]},'required_features_loaded':[{'id':'design_inspection','kind':'character','instance':'subject','asset_id':asset['id'],'revision':asset['revision']}],'required_camera_observations':[{'id':'design_inspection','local_frame':i,'mesh_count':2,'sampled_vertices':12,'projected_inside':12} for i in range(3)]}
        self.assertEqual(len(X._verify_inspection_outputs(path,b,r)),3);r['required_camera_observations'][0]['sampled_vertices']=0
        with self.assertRaisesRegex(ValueError,'geometry camera'):X._verify_inspection_outputs(path,b,r)
    def test_distinct_trial_requires_geometry_and_pixels(self):
        a={'run':'one','scene_sha256':'a','geometry_sha256':'a','pixels':{'front':'p'},'cameras':{'front':{'position':[1,2,3]}}};b=copy.deepcopy(a);b.update(run='two',scene_sha256='b')
        with self.assertRaisesRegex(ValueError,'distinct evaluated geometry'):X.compare_trials(a,b,geometry=True)
        b['geometry_sha256']='b'
        with self.assertRaisesRegex(ValueError,'decoded pixels'):X.compare_trials(a,b,geometry=True)
        b['pixels']['front']='q';X.compare_trials(a,b,geometry=True);b['cameras']['front']['position']=[3,2,1]
        with self.assertRaisesRegex(ValueError,'shared camera'):X.compare_trials(a,b,geometry=True)


class TransactionTests(unittest.TestCase):
    def setUp(self):
        # The existing measured assembly fixture has real recipe inputs and exact
        # requirement mapping. Only the native worker and completed previs boundary
        # are simulated here; the kernel and construction transactions are real.
        from tests_progressive import test_progressive as P
        P.ConstructionWorkflowTests.setUp(self)
        self.request='assembly/construction_request.json';self.options={'generation':K.load(self.root)[0]['generation'],'route':'construct','donor':None,'hypothesis':'Compare a measured original structural assembly against an available reference design.'}
        C.prepare(self.root,self.request,self.options['generation']);self.options['generation']=K.load(self.root)[0]['generation']
    def build(self,run='trial',worker=None):
        from tests_construction.test_service import ServiceTests
        with patch.object(K,'_view',return_value={'gates':{'previsualize':True,'engineer':False}}),patch.object(service,'native_worker',side_effect=worker or (lambda *a:ServiceTests.fake(self,*a))):
            return service.build(self.root,self.request,'structure',run,_trial=self.options)
    def test_previs_and_generation_required(self):
        with self.assertRaisesRegex(ValueError,'previsualization'):service.build(self.root,self.request,'final','early',_trial=self.options)
        self.options['generation']-=1
        with self.assertRaisesRegex(ValueError,'Stale generation'):self.build()
    def test_real_transaction_isolated_from_manufacture(self):
        r=self.build();self.assertEqual(r['status'],'construction_candidate',r.get('error'));s=K.load(self.root)[0];proof=X.trial_proof(self.root,s,'assembly','trial');self.assertEqual(proof['manifest_sha256'],r['manifest_sha256']);self.assertFalse((self.root/'construction_candidates/assembly/trial').exists())
        with self.assertRaises(ValueError):service.verify(self.root,'assembly','trial')
        with self.assertRaises(ValueError):service.input_file(self.root,'engineering_trials/assembly/trial/model.blend')
        self.assertFalse(r['production_accepted']);self.assertEqual(s['history'][-1]['event'],'engineering_trial_recorded')
    def test_failed_trial_cannot_be_credited(self):
        def fail(*args):raise RuntimeError('Native trial fixture failure')
        self.assertEqual(self.build(worker=fail)['status'],'failed')
        with self.assertRaisesRegex(ValueError,'did not execute successfully'):X.trial_proof(self.root,K.load(self.root)[0],'assembly','trial')
    def test_trial_tamper_fails(self):
        self.assertEqual(self.build()['status'],'construction_candidate');(self.root/'engineering_trials/assembly/trial/model.blend').write_bytes(b'tamper')
        with self.assertRaisesRegex(ValueError,'files changed'):X.trial_proof(self.root,K.load(self.root)[0],'assembly','trial')
    def test_unapproved_trial_adoption_fails(self):
        self.assertEqual(self.build()['status'],'construction_candidate');s=K.load(self.root)[0]
        with patch.object(K,'_view',return_value={'gates':{'engineer':False}}):
            with self.assertRaisesRegex(ValueError,'Complete progressive engineering'):service.adopt_trial(self.root,'assembly','trial','candidate',s['generation'])


    def test_adopt_winning_trial_preserves_manufacturing_boundary(self):
        r=self.build();self.assertEqual(r['status'],'construction_candidate',r.get('error'))
        from tests_progressive.test_progressive import understanding, previs_review
        gen=lambda:K.load(self.root)[0]['generation']
        F.understanding(self.root,gen(),understanding(self.design));F.verify_task(self.root,'pf_understand',gen());v=F.previsualize(self.root,'animatic',gen());F.review_previs(self.root,gen(),previs_review(self.design,Path(v['path'])/'report.json'));F.advance(self.root,gen())
        F.enroll_craft(self.root,gen())
        review=design_selection_fixture(self.root);review['subjects']['assembly']['alternatives']['construct']['trials']=['trial'];self._exploration_mock.return_value={'floor':{'required':True},'selected_run':'trial'}
        S.register(self.root,K.load(self.root)[0]['generation'],review)
        # Engineering completion and artistic review are simulated; the compiled
        # contract, candidate copy, verification and provenance remain real.
        with patch.object(K,'_view',return_value={'gates':{'engineer':True}}):
            result=service.adopt_trial(self.root,'assembly','trial','adopted',K.load(self.root)[0]['generation'])
        self.assertFalse(result['production_accepted']);v=service.verify(self.root,'assembly','adopted');self.assertTrue(v['current'],v.get('stale'));self.assertEqual(v['status'],'construction_candidate')
        event=C.registered_candidate(self.root,'assembly','adopted',v['manifest_sha256']);self.assertEqual(event['engineering_trial_sha256'],r['manifest_sha256']);self.assertEqual((self.root/'engineering_trials/assembly/trial/model.blend').read_bytes(),(self.root/'construction_candidates/assembly/adopted/model.blend').read_bytes())

if __name__=='__main__':unittest.main()
