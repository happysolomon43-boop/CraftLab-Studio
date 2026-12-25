"""Artistic-method contracts. Worker fixtures are explicitly simulated, not renders."""
import copy, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
from production_engine import art_direction as A, methodology as M, design_exploration as X, progressive as F, progressive_design as D, kernel as K
from reference_engine.common import write
from tests_progressive.test_progressive import design, script_fixture, understanding
from tests_design_selection import test_exploration as T

class MethodTests(unittest.TestCase):
    def test_primitive_variants_are_same_method(self):
        a={'components':[{'id':'torso','kind':'mesh','stage':'structure'},{'id':'head','kind':'sphere','stage':'structure'}]}
        b=copy.deepcopy(a);b['components'][0]['vertices']=[[1,2,3]];b['components'][1]['radius']=10
        self.assertFalse(M.distinct(M.structural(a),M.structural(b)))
    def test_technique_label_is_not_sculpting(self):
        a={'components':[{'id':'torso','kind':'mesh','stage':'structure','foundation':{}}]}
        self.assertEqual(M.structural(a),{'torso':'assembly'})
        self.assertEqual(M.structural(a,edited={'torso':{'evidence':{'operations':[{'tool':'subdivide','input_sha256':'a','output_sha256':'b'}],'base_geometry_sha256':'a','geometry_sha256':'b'}}}),{'torso':'assembly'})
    def test_real_changed_operation_counts(self):
        a={'components':[{'id':'torso','kind':'mesh','stage':'structure','foundation':{}}]}
        e={'torso':{'pass':True,'evidence':{'operations':[{'tool':'inflate','input_sha256':'a','output_sha256':'b'}],'base_geometry_sha256':'a','geometry_sha256':'b'}}}
        self.assertEqual(M.structural(a,edited=e),{'torso':'sculpt'});self.assertTrue(M.distinct(M.structural(a),M.structural(a,edited=e)))
    def test_accessory_does_not_change_primary_method(self):
        a={'components':[{'id':'body','kind':'box','stage':'structure'},{'id':'trim','kind':'lathe','stage':'detail'}]}
        self.assertEqual(M.structural(a,components={'body'}),{'body':'assembly'})
    def test_method_claim_needs_matching_operation(self):
        groups={'assembly':{},'sculpt':{}};r={'assembly':{'decision':'tested','reason':'Tested structural component assembly directly','evidence':['one']},'sculpt':{'decision':'tested','reason':'Claimed an organic surface edit','evidence':['one']}}
        with self.assertRaisesRegex(ValueError,'matching evaluated'):M.review_discovery(r,groups,[{'run':'one','methods':{'body':'assembly'}}])
    def test_actual_methods_cannot_be_hidden(self):
        groups={'assembly':{}};r={'assembly':{'decision':'not_applicable','reason':'Excluded despite actual executed assembly','evidence':[]}}
        with self.assertRaisesRegex(ValueError,'silently excluded'):M.review_discovery(r,groups,[{'run':'one','methods':{'body':'assembly'}}])

class DirectionTests(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup);self.root=Path(t.name);script_fixture(self.root);self.src=D.source(self.root);self.d=design(self.src)
    def test_new_production_needs_direction(self):
        self.d.pop('art_direction');self.assertRaisesRegex(ValueError,'art_direction',F.initialize,self.root,self.d)
    def test_source_based_direction_requires_source(self):
        self.d['art_direction']['visual_identity']['basis']='observed';self.assertRaisesRegex(ValueError,'protected source',D.make_contract,self.d,self.src)
    def test_artistic_language_not_preset(self):
        for style in ('deliberate block stylization','photorealistic soft anatomy','flat abstract shapes'):
            self.d['art_direction']['visual_identity']['description']=style;D.make_contract(self.d,self.src)
    def test_direction_cannot_be_rewritten(self):
        F.initialize(self.root,self.d);self.d['art_direction']['visual_identity']['description']='Different artistic direction'
        with self.assertRaisesRegex(ValueError,'Protected art direction'):F.revise(self.root,K.load(self.root)[0]['generation'],self.d,'fixture change')
    def test_understanding_cannot_approve_missing_criterion(self):
        F.initialize(self.root,self.d);r=understanding(self.d);r['art_direction'].pop('form')
        with self.assertRaisesRegex(ValueError,'every applicable'):F.understanding(self.root,K.load(self.root)[0]['generation'],r)

class TrialReviewTests(unittest.TestCase):
    def setUp(self):T.TransactionTests.setUp(self)
    def build(self,run='trial',stage='structure'):
        self.options['generation']=K.load(self.root)[0]['generation']
        from tests_construction.test_service import ServiceTests
        from visual_asset_engine.construction import service
        with patch.object(K,'_view',return_value={'gates':{'previsualize':True,'engineer':False}}),patch.object(service,'native_worker',side_effect=lambda *a:ServiceTests.fake(self,*a)):
            return service.build(self.root,self.request,stage,run,_trial=self.options)
    def review(self,run='trial',disposition='viable',defect=None):
        r=X.trial_review_template(self.root,'assembly',run);r['reviewer']='Synthetic contract fixture';r['disposition']=disposition
        for k,v in r['criteria'].items():v.update(status='satisfies',observation='Synthetic criterion observation for '+k)
        if defect:
            r['criteria']['form']['status']='deficit';r['defects']['form']={'level':defect,'cause':'Synthetic unsuitable primary structural foundation','next_action':'Investigate another compatible structural method'}
        return r
    def register(self,r):return X.register_trial_review(self.root,'assembly',r['run'],K.load(self.root)[0]['generation'],r)
    def test_unreviewed_trial_blocks_new_trial(self):
        self.assertEqual(self.build()['status'],'construction_candidate')
        with self.assertRaisesRegex(ValueError,'Review the previous'):self.build('next')
    def test_superseded_toolkit_trial_does_not_deadlock_current_investigation(self):
        from visual_asset_engine.construction import service
        with patch.object(service,'toolkit_hash',return_value='a'*64):
            self.assertEqual(self.build()['status'],'construction_candidate')
        s=K.load(self.root)[0];self.assertEqual(X.current_trial_events(self.root,s,'assembly'),[])
        with self.assertRaisesRegex(ValueError,'toolkit changed|stale'):
            X.trial_proof(self.root,s,'assembly','trial',historical=True)
        self.assertEqual(self.build('fresh')['status'],'construction_candidate')
        self.assertEqual([e['run'] for e in X.current_trial_events(self.root,K.load(self.root)[0],'assembly')],['fresh'])
    def test_superseded_manifest_cannot_be_silently_altered(self):
        from visual_asset_engine.construction import service
        with patch.object(service,'toolkit_hash',return_value='a'*64):
            self.assertEqual(self.build()['status'],'construction_candidate')
        path=self.root/'engineering_trials/assembly/trial/manifest.json';m=K.read(path);m['toolkit_sha256']='b'*64;write(path,m)
        with self.assertRaisesRegex(ValueError,'manifest changed'):
            X.current_trial_events(self.root,K.load(self.root)[0],'assembly')
    def test_deep_trial_requires_reviewed_structure(self):
        with patch.object(X,'required',return_value={'required':True,'stage':'performance'}):
            with self.assertRaisesRegex(ValueError,'viable structure-stage'):self.build('deep','final')
    def test_rejected_method_cannot_repeat(self):
        self.assertEqual(self.build()['status'],'construction_candidate');self.register(self.review(disposition='reject',defect='foundation'))
        with self.assertRaisesRegex(ValueError,'genuinely different approach'):self.build('next')
    def test_foundation_defect_not_local_refinement(self):
        self.assertEqual(self.build()['status'],'construction_candidate')
        with self.assertRaisesRegex(ValueError,'foundation defect'):self.register(self.review(disposition='refine',defect='foundation'))
    def test_local_defect_blocks_deeper_work(self):
        self.assertEqual(self.build()['status'],'construction_candidate');self.register(self.review(disposition='refine',defect='local'))
        with self.assertRaisesRegex(ValueError,'before deeper investment'):self.build('next','detail')
    def test_artistic_review_is_bound_and_immutable(self):
        self.assertEqual(self.build()['status'],'construction_candidate');r=self.review();self.register(r)
        with self.assertRaisesRegex(ValueError,'immutable'):self.register(r)
        s=K.load(self.root)[0];p=X.trial_proof(self.root,s,'assembly','trial');self.assertEqual(X.review_proof(self.root,s,'assembly',p)['disposition'],'viable')
        write(self.root/'progressive/engineering_reviews/assembly/trial.json',{})
        with self.assertRaisesRegex(ValueError,'changed'):X.review_proof(self.root,s,'assembly',p)
    def test_early_trial_defers_later_intrinsic_requirement_only(self):
        from production_engine import craftsmanship as C
        from visual_asset_engine.construction import service
        d=copy.deepcopy(self.design);rid='assembly_later_function';d['requirements'].append({'id':rid,'kind':'function','description':'Later assembly function must be demonstrated','basis':'authored','source_ids':[],'subject':'assembly','interval':[0,96]})
        for beat in d['beats']:beat['requirements'].append(rid)
        F.revise(self.root,K.load(self.root)[0]['generation'],d,'Add mandatory later functional behavior')
        ctx=service.load_request(self.root,self.request)
        self.assertTrue(any(rid in b for b in C.derive(ctx)['blockers']))
        shallow=C.derive(ctx,trial_stage='structure');self.assertIn(rid,shallow['deferred_requirements']);self.assertFalse(any(rid in b for b in shallow['blockers']))
        self.assertTrue(any(rid in b for b in C.derive(ctx,trial_stage='performance')['blockers']))
    def test_viable_structure_unlocks_deeper_trial(self):
        self.assertEqual(self.build()['status'],'construction_candidate');self.register(self.review());self.assertEqual(self.build('deeper','detail')['status'],'construction_candidate')

class ComparativeSelectionTests(unittest.TestCase):
    def setUp(self):
        T.ExplorationTests.setUp(self);self.row=self.r['subjects']['actor'];reuse=self.row['alternatives']['reuse'];reuse['inspection']='base'
        def review():return {k:{'status':'satisfies','observation':'Synthetic observed artistic fit for '+k} for k in A.criteria(self.s,'actor','surface')}
        self.row['reuse_artistic_review']=review();self.row['registry_alternatives']=[{'asset':{'kind':'character','id':'alternative_fixture','revision':'f'*64},'inspection':'alternative','assessment':review(),'comparison':'inferior','reason':'Synthetic comparison of two calibrated anatomical foundations'}]
        self.row['methodology_review']={k:{'decision':'not_applicable','reason':'Synthetic explicit method exclusion rationale','evidence':[]} for k in M.discover(self.s,'actor',include_foundations=False)}
        self.row['methodology_review']['calibrated_foundation']={'decision':'tested','reason':'Synthetic comparison of evaluated calibrated foundations','evidence':['base','alternative']}
        self.foundation='girl';self.shared_camera=True
        def asset(a,*args,**kwargs):return {'atelier':{'starter':'boy' if a['id']!='alternative_fixture' else self.foundation},'capabilities':[],'files':{},'revision':a['revision']}
        def inspect(root,s,sid,run,a):return {'run':run,'manifest_sha256':('a' if run=='base' else 'b')*64,'pixels':{'front':run},'cameras':{'front':'same' if run=='base' or self.shared_camera else 'different'},'files':{reuse['views'][0]['path']:'c'*64}}
        from production_engine import design_selection as S
        for obj,name,fn in [(S,'_asset',asset),(X,'inspection_proof',inspect)]:
            q=patch.object(obj,name,side_effect=fn);q.start();self.addCleanup(q.stop)
    def check(self):return X.validate(self.root,self.s,'actor',self.row)
    def test_two_distinct_calibrated_foundations_can_win_without_forced_construction(self):
        p=self.check();self.assertEqual(p['selected_run'],'base');self.assertEqual(p['compared_runs'],['alternative']);self.assertEqual(p['trials'],{})
    def test_cosmetic_variations_on_same_foundation_do_not_count(self):
        self.foundation='boy';self.assertRaisesRegex(ValueError,'not parameter variants',self.check)
    def test_registry_comparison_requires_shared_camera(self):
        self.shared_camera=False;self.assertRaisesRegex(ValueError,'not parameter variants',self.check)

if __name__=='__main__':unittest.main()
