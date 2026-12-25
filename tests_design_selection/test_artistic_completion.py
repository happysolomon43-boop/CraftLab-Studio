"""Source-bound measurements, safe migration, and bounded failed alternatives.
Native-worker fixtures are simulated; this suite is not artistic certification.
"""
import copy,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from PIL import Image
from production_engine import art_direction as A, progressive as F, progressive_design as D, kernel as K, reference_landmarks as L, design_exploration as X, methodology as M
from reference_engine.common import digest,write
from tests_progressive.test_progressive import design,script_fixture,understanding
from tests_design_selection import test_exploration as T
from tests_design_selection.test_artistic_methods import ComparativeSelectionTests

class MigrationTests(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup);self.root=Path(t.name);script_fixture(self.root);self.src=D.source(self.root);self.d=design(self.src);self.direction=self.d.pop('art_direction')
        # Simulate a legitimately enrolled pre-art-direction project. Only the
        # historical enrollment is mocked; migration and authority are real.
        old_validate=A.validate
        with patch.object(A,'validate',side_effect=lambda d,src,**kw:old_validate(d,src,required=False)):
            K.initialize(self.root,D.make_contract(self.d,self.src))
        self.gen=K.load(self.root)[0]['generation']
    def test_legacy_gate_then_migration(self):
        self.assertIn('art_direction',K.status(self.root)['authority_error']);template=F.migration_template(self.root);template['art_direction']=self.direction
        F.migrate_art_direction(self.root,self.gen,template);s,g=K.load(self.root);self.assertIsNone(K.status(self.root)['authority_error']);actual=F.policy(s)['design'];self.assertEqual(actual,{**self.d,'art_direction':self.direction});self.assertEqual(F.policy(s)['source'],self.src);self.assertEqual(set(s['history'][-1]['invalidated']),set(g['obligations']));self.assertFalse(K.status(self.root)['gates']['understand']);F.understanding(self.root,s['generation'],understanding(actual))
    def test_no_hidden_design_rewrite(self):
        d={**self.d,'art_direction':self.direction,'thesis':'Unapproved new thesis'}
        with self.assertRaises(ValueError):F.revise(self.root,self.gen,d,'Try to rewrite legacy identity')
    def test_source_tamper_still_blocks_migration(self):
        (self.root/'original_script.txt').write_text('changed')
        with self.assertRaises(ValueError):F.migrate_art_direction(self.root,self.gen,{'art_direction':self.direction})
    def test_released_project_not_migrated(self):
        write(self.root/'release.json',{'fixture':True})
        with self.assertRaisesRegex(ValueError,'immutable'):F.migrate_art_direction(self.root,self.gen,{'art_direction':self.direction})
    def test_generation_conflict(self):
        with self.assertRaisesRegex(ValueError,'Stale generation'):F.migrate_art_direction(self.root,self.gen-1,{'art_direction':self.direction})

class LandmarkTests(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup);self.root=Path(t.name);Image.new('RGB',(200,100),'white').save(self.root/'ref.png');Image.new('RGB',(100,200),'gray').save(self.root/'native.png');self.spec={'id':'front','image':'ref.png','view':'Comparable neutral frontal view with visible landmarks','points':{'left':[.1,.1],'right':[.3,.1],'chin':[.1,.5]},'ratios':[{'id':'width_height','numerator':['left','right'],'denominator':['left','chin'],'relative_tolerance':.05}]};self.src={'mode':'reference','reference_evidence':{'ref.png':digest(self.root/'ref.png')}};self.d={'subjects':[{'id':'actor'}],'reference_landmarks':{'actor':[self.spec]}};self.s={'contract':{'progressive':{'source':self.src,'design':self.d}}};self.winner={'files':{'native.png':digest(self.root/'native.png')}};self.row={'front':{'candidate_image':'native.png','points':{'left':[.1,.1],'right':[.5,.1],'chin':[.1,.3]},'view_observation':'Both images show comparable frontal landmarks'}}
    def test_aspect_correct_ratio(self):
        result=L.compare(self.root,self.s,'actor',self.winner,self.row)['front']['ratios']['width_height'];self.assertAlmostEqual(result['reference_ratio'],1);self.assertAlmostEqual(result['candidate_ratio'],1);self.assertTrue(result['pass'])
    def test_outside_tolerance(self):
        self.row['front']['points']['right']=[.8,.1]
        with self.assertRaisesRegex(ValueError,'tolerance not achieved'):L.compare(self.root,self.s,'actor',self.winner,self.row)
    def test_degenerate(self):
        self.row['front']['points']['chin']=self.row['front']['points']['left']
        with self.assertRaisesRegex(ValueError,'Degenerate'):L.compare(self.root,self.s,'actor',self.winner,self.row)
    def test_not_candidate_view(self):
        self.row['front']['candidate_image']='ref.png'
        with self.assertRaisesRegex(ValueError,'winning-candidate'):L.compare(self.root,self.s,'actor',self.winner,self.row)
    def test_image_tamper(self):
        Image.new('RGB',(200,100),'red').save(self.root/'ref.png')
        with self.assertRaisesRegex(ValueError,'image changed'):L.compare(self.root,self.s,'actor',self.winner,self.row)
    def test_missing_study(self):
        with self.assertRaisesRegex(ValueError,'every protected'):L.compare(self.root,self.s,'actor',self.winner,{})
    def test_source_reference_required(self):
        self.spec['image']='fabricated.png'
        with self.assertRaisesRegex(ValueError,'protected reference'):L.validate_specs(self.d,self.src)

class FailedMethodTests(unittest.TestCase):
    def setUp(self):T.TransactionTests.setUp(self)
    def test_generic_worker_failure_not_accepted(self):
        from visual_asset_engine.construction import service
        with patch.object(K,'_view',return_value={'gates':{'previsualize':True,'engineer':False}}),patch.object(service,'native_worker',side_effect=RuntimeError('out of memory')):
            r=service.build(self.root,self.request,'structure','failed',_trial=self.options)
        self.assertEqual(r['status'],'failed')
        with self.assertRaisesRegex(ValueError,'completed native trial'):X.failed_method_proof(self.root,K.load(self.root)[0],'assembly','failed')
    def test_mapped_assertion_failure_record(self):
        from visual_asset_engine.construction import service
        from tests_construction.test_service import ServiceTests
        def bad(stage,job,timeout):
            r=ServiceTests.fake(self,stage,job,timeout)
            for n in ('geometry.json','reopened.json'):
                x=K.read(stage/n);x['spans']['connector']['contacts']['left']=False;write(stage/n,x)
            return r
        with patch.object(K,'_view',return_value={'gates':{'previsualize':True,'engineer':False}}),patch.object(service,'native_worker',side_effect=bad):
            r=service.build(self.root,self.request,'structure','failed',_trial=self.options)
        self.assertEqual(r['status'],'failed',r)
        s=K.load(self.root)[0];p=X.failed_method_proof(self.root,s,'assembly','failed');self.assertTrue(p['failed_requirement']);self.assertTrue(p['methods'])
    def test_failed_proof_cannot_be_claimed_as_success(self):
        groups={'sculpt':{}};rows={'sculpt':{'decision':'tested','reason':'Synthetic comparison of actual outputs','evidence':['failed']}}
        with self.assertRaisesRegex(ValueError,'matching evaluated'):M.review_discovery(rows,groups,[],failed=[{'run':'failed','methods':{'body':'sculpt'}}])

class LimitedComparisonTests(unittest.TestCase):
    def setUp(self):ComparativeSelectionTests.setUp(self);self.row['registry_alternatives']=[];self.row['methodology_review']['calibrated_foundation']['evidence']=['base'];self.row['failed_method_trials']=['failed'];self.row['methodology_review']['sculpt']={'decision':'blocked','reason':'The native alternative fails a protected structural assertion','evidence':['failed']};self.row['alternatives']['adapt']['status']='blocked';self.row['alternatives']['construct']['status']='blocked'
    def test_limited_path_records_failed_evidence_not_superiority(self):
        with patch.object(X,'failed_method_proof',return_value={'run':'failed','methods':{'body':'sculpt'},'failed_requirement':'actor_geometry'}):
            p=X.validate(self.root,self.s,'actor',self.row)
        self.assertEqual(p['comparison_scope'],'limited_by_demonstrated_native_failure');self.assertEqual(p['compared_runs'],[])
    def test_untested_equivalence_cannot_use_limited_path(self):
        self.row['alternatives']['adapt']['status']='alternative'
        with patch.object(X,'failed_method_proof',return_value={'run':'failed','methods':{'body':'sculpt'},'failed_requirement':'actor_geometry'}):
            with self.assertRaisesRegex(ValueError,'blocked alternative routes'):X.validate(self.root,self.s,'actor',self.row)

if __name__=='__main__':unittest.main()
