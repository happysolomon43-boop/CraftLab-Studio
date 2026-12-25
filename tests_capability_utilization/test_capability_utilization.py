"""Offline contract and integration tests; mocked native boundaries are not certification."""
import copy,tempfile,unittest,shutil
from pathlib import Path
from unittest.mock import patch
from production_engine import capability_utilization as U, kernel as K, progressive as F, progressive_design as D, elevation as E, tool_selection as T, acceptance as A
from tests_progressive.test_progressive import script_fixture, design, capability_plan_fixture
from reference_engine.common import write

class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        t=tempfile.TemporaryDirectory();cls.addClassCleanup(t.cleanup);cls.base=Path(t.name);script_fixture(cls.base);F.initialize(cls.base,design(D.source(cls.base)))
    def setUp(self):
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup);self.root=Path(t.name);shutil.copytree(self.base,self.root,dirs_exist_ok=True)

class PlanTests(Base):
    def setUp(self):
        super().setUp();self.s=K.load(self.root)[0];self.r=capability_plan_fixture(self.root)
    def check(self):return U.validate_plan(self.s,self.r)
    def row(self,k):return self.r['beats']['0']['capabilities'][k]
    def register(self):return U.register_plan(self.root,K.load(self.root)[0]['generation'],self.r)
    def test_catalogue(self):
        self.assertEqual({v['atlas'] for v in U.ROWS.values()},{f'D{i:02}' for i in range(1,24)});self.assertEqual({v['workflow'] for v in U.ROWS.values() if v['workflow']},set(T.WORKFLOWS));self.assertEqual(len(U.catalog()['construction_methodologies']),104);self.assertEqual(len(U.catalog()['construction_operations']),14)
    def test_valid(self):self.assertEqual(self.check()['schema'],U.PLAN)
    def test_missing_beat(self):
        self.r['beats'].pop('0');self.assertRaisesRegex(ValueError,'every beat',self.check)
    def test_missing_family(self):
        self.r['beats']['0']['capabilities'].pop('camera');self.assertRaisesRegex(ValueError,'every catalogue family',self.check)
    def test_mandatory(self):
        self.row('camera').update(classification='not_applicable',depth='none',routes={});self.assertRaisesRegex(ValueError,'Cannot omit',self.check)
    def test_irrelevant_not_forced(self):self.assertEqual(self.row('liquid')['routes'],{});self.check()
    def test_scanner(self):
        self.assertIn('source_beat',self.r['context']['0']['scanner_hints']['gaze']);self.row('gaze')['basis']=['beat'];self.assertRaisesRegex(ValueError,'SCANNER',self.check)
    def test_generic_waiver(self):
        self.row('liquid')['reason']='not needed';self.assertRaisesRegex(ValueError,'Specific evidence-based',self.check)
    def test_missing_alternative(self):
        routes=self.row('camera')['routes'];routes.pop(next(iter(routes)));self.assertRaisesRegex(ValueError,'Review all alternatives',self.check)
    def test_no_selected(self):
        for v in self.row('camera')['routes'].values():v['decision']='rejected'
        self.assertRaisesRegex(ValueError,'selected route',self.check)
    def test_missing_input(self):
        row=next(v for v in self.row('camera')['routes'].values() if v['inputs']);row['inputs'].pop(next(iter(row['inputs'])));self.assertRaisesRegex(ValueError,'prerequisites',self.check)
    def test_unresolved_input(self):
        row=next(v for v in self.row('camera')['routes'].values() if v['inputs']);row['decision']='selected';next(iter(row['inputs'].values()))['status']='missing';self.assertRaisesRegex(ValueError,'unresolved prerequisites',self.check)
    def test_peak_depth(self):
        self.r=capability_plan_fixture(self.root,heat=3);self.row('camera')['depth']='essential';self.assertRaisesRegex(ValueError,'depth',self.check)
    def test_stale(self):
        self.r['source_sha256']='a'*64;self.assertRaisesRegex(ValueError,'stale',self.check)
    def test_registered_plan(self):
        self.assertRaisesRegex(ValueError,'controller-registered',U.plan_proof,self.root,self.s);self.register();s=K.load(self.root)[0];r,e=U.plan_proof(self.root,s);write(self.root/e['path'],{'fake':True});self.assertRaisesRegex(ValueError,'changed',U.plan_proof,self.root,s)
    def test_no_downgrade(self):
        self.r=capability_plan_fixture(self.root,overrides={('0','liquid'):'required'});self.register();self.r=capability_plan_fixture(self.root);self.assertRaisesRegex(ValueError,'Cannot erase',self.register)
    def test_beneficial_no_erase(self):
        self.r=capability_plan_fixture(self.root,overrides={('0','liquid'):'beneficial'});self.register();self.r=capability_plan_fixture(self.root);self.assertRaisesRegex(ValueError,'explicit audit disposition',self.register)
    def test_stale_generation(self):
        self.register();self.assertRaisesRegex(ValueError,'Stale generation',U.register_plan,self.root,self.s['generation'],self.r)
    def test_protected_reference(self):
        p=copy.deepcopy(self.s['contract']['progressive']);p['source']['mode']='reference';c=U.contexts(p)['0'];self.assertIn('foley',c['forbidden']);self.assertIn('ambience',c['forbidden']);self.assertIn('reference_intelligence',c['required']);self.assertNotIn('speech_preparation',c['required'])
    def test_native_tag_trigger(self):
        p=copy.deepcopy(self.s['contract']['progressive']);p['design']['instances'][1]['capabilities']=['native_authored_motion','native_content','native_bone_deformation'];c=U.contexts(p)['0']['required'];self.assertTrue({'motion','graphics','rigging'}<=set(c))
    def test_release_immutable(self):
        write(self.root/'release.json',{});self.assertRaisesRegex(ValueError,'immutable',self.register)

class AuditTests(Base):
    def setUp(self):
        super().setUp();self.plan=capability_plan_fixture(self.root);self.register_plan();self.c={'id':'fixture','files':{'film.mp4':'c'*64,'frames/0.png':'a'*64,'frames/48.png':'b'*64},'audio':'synthetic audio','pixels':'synthetic pixels'};self.e={'sha256':'d'*64};self.p={'candidate':'fixture','critique_sha256':'e'*64};self.findings={};self.closed={};self.heat=0
        for obj,name,fn in [(U,'_current',lambda *a:(self.c,self.e,self.p)),(U,'_native_context',lambda *a:self.native()),(E,'_read',lambda *a:{'review':{'beats':[{'index':0,'heat':self.heat},{'index':1,'heat':self.heat}]}}),(E,'_frontier',lambda *a:(self.findings,self.closed))]:
            q=patch.object(obj,name,side_effect=fn);q.start();self.addCleanup(q.stop)
        self.r=self.audit()
    def register_plan(self):
        U.register_plan(self.root,K.load(self.root)[0]['generation'],self.plan);self.s=K.load(self.root)[0]
    def native(self):
        return ({'plan.json':{'cast':{'mira':'ben'},'beats':[{'set':'baseplate','place':{'mira':[0,0,0]},'do':[{'actor':'mira'}],'shots':[{'at':0}]} for _ in range(2)]},'direction.json':{'score':'fixture'},'preview_report.json':{'audit':'fixture'},'preview_review.json':{'review':'fixture'},'cinematic.json':{'defaults':{'engine':'fixture'}}},{'beats':[{'beat':0},{'beat':1}],'interfaces':{}},{'report_sha256':'f'*64},[{'start_frame':0,'end_frame':96,'id':'actor_instance'}],{})
    def audit(self):
        r=U.audit_template(self.root,'fixture');r['reviewer']='synthetic distinct auditor'
        for i,b in r['beats'].items():
            for k,x in b.items():
                y=self.plan['beats'][i]['capabilities'][k];cl=y['classification'];x.update(observation='Synthetic observation '+k,saturation='Synthetic saturation '+k,disposition='used' if cl in ('required','beneficial') else cl,depth_achieved=y['depth'])
                for n,u in x['uses'].items():
                    a=set(r['available_evidence'][i][k]);a&=U.ROUTE_ANCHORS.get(n,a);u.update(anchor=sorted(a)[0] if a else 'missing',observation='Synthetic route observation '+n)
        return r
    def check(self):return U.validate_audit(self.root,self.s,self.r)
    def row(self,k):return self.r['beats']['0'][k]
    def test_full_calculation(self):
        v=self.check()['summary'];self.assertEqual(v['coverage_percent'],100);self.assertEqual(v['required_used'],v['applicable']);self.assertTrue(v['target_met']);self.assertEqual(v['instruments']['coverage_percent'],100)
    def test_missing_family(self):
        self.r['beats']['0'].pop('camera');self.assertRaisesRegex(ValueError,'rescan every',self.check)
    def test_no_mandatory_waiver(self):
        self.row('camera')['disposition']='waived';self.assertRaisesRegex(ValueError,'cannot be waived',self.check)
    def test_missing_proof(self):
        self.row('camera')['uses']={};self.assertRaisesRegex(ValueError,'selected routes',self.check)
    def test_invalid_anchor(self):
        next(iter(self.row('camera')['uses'].values()))['anchor']='arbitrary_file';self.assertRaisesRegex(ValueError,'Missing relevant',self.check)
    def test_fake_frame(self):
        self.row('camera')['frames']=[47];self.assertRaisesRegex(ValueError,'actual registered',self.check)
    def test_cross_beat(self):
        self.row('camera')['frames']=[48];self.assertRaisesRegex(ValueError,'inside beat',self.check)
    def test_depth(self):
        self.row('camera')['depth_achieved']='none';self.assertRaisesRegex(ValueError,'planned depth',self.check)
    def test_remaining(self):
        self.row('camera')['remaining']=['unresolved'];self.assertRaisesRegex(ValueError,'Unresolved capability',self.check)
    def test_heat(self):
        self.heat=3;self.assertRaisesRegex(ValueError,'heat exceeds',self.check)
    def test_candidate_changed(self):
        self.e['sha256']='0'*64;self.assertRaisesRegex(ValueError,'current candidate',self.check)
    def test_critique_changed(self):
        self.p['critique_sha256']='0'*64;self.assertRaisesRegex(ValueError,'current candidate',self.check)
    def test_distinct_reviewer(self):
        self.r['reviewer']=self.plan['reviewer'];self.assertRaisesRegex(ValueError,'distinct reviewer',self.check)
    def test_audit_registration(self):
        U.register_audit(self.root,self.s['generation'],self.r);s=K.load(self.root)[0];self.assertEqual(U.proof(self.root,s)['summary']['coverage_percent'],100);_,e=U._record(self.root,s,'capability_audit');write(self.root/e['path'],{'fake':True});self.assertRaisesRegex(ValueError,'changed',U.proof,self.root,s)
    def test_missing_report(self):self.assertRaisesRegex(ValueError,'controller-registered',U.proof,self.root,self.s)
    def test_waiver(self):
        self.plan=capability_plan_fixture(self.root,overrides={('0','liquid'):'beneficial'});self.register_plan();self.r=self.audit();x=self.row('liquid');x.update(disposition='waived',uses={},depth_achieved='none');selected=[n for n,v in self.plan['beats']['0']['capabilities']['liquid']['routes'].items() if v['decision']=='selected'];x['route_waivers']={n:{'observation':'Synthetic waiver reason','finding_ids':[]} for n in selected};self.assertRaisesRegex(ValueError,'waiver needs',self.check);self.findings['f1']={'finding':{'interval':[0,48],'kind':'opportunity','severity':'optional'}};self.closed['f1']={'candidate':'fixture','disposition':'resource_limited'};x['finding_ids']=['f1'];
        for w in x['route_waivers'].values():w['finding_ids']=['f1']
        v=self.check()['summary'];self.assertEqual(v['waived'],1);self.assertLess(v['coverage_percent'],100)
    def test_unsupported_not_silent(self):
        self.plan=capability_plan_fixture(self.root,overrides={('0','liquid'):'unsupported'});self.register_plan();self.r=self.audit();self.row('liquid').update(disposition='waived',uses={},depth_achieved='none');
        for w in self.row('liquid')['route_waivers'].values():w['observation']='Synthetic unsupported constraint'
        self.assertRaisesRegex(ValueError,'waiver needs',self.check)
    def test_final_requires_utilization(self):
        with patch.object(K,'_view',return_value={'gates':{'elevate':True}}),patch.object(F,'authorize_preview',return_value=self.s),patch.object(F.N,'verify_preview',return_value=({'runtime':'native fixture'},{})),patch.object(A,'runtime_identity',return_value='native fixture'),patch.object(E,'proof',return_value={}):self.assertRaisesRegex(ValueError,'capability_audit',A.authorize_final,self.root)

class EmpiricalTests(unittest.TestCase):
    def test_relevant_local_comparison(self):
        findings={'test':{'finding':{'axis':'camera','interval':[2,24]}}};closed={'test':{'experiment_scope':{'axis':'camera','interval':[2,24],'changed_inputs':{'beat/0/shots':['a','b']},'before':{'video':'a'},'after':{'video':'b'}}}};ctx={'interval':[0,48]}
        def check():return U.empirical_evidence('camera',['test'],findings,closed,ctx,{'native camera'})
        self.assertEqual(check(),['test']);closed['test']['experiment_scope']['changed_inputs']={'beat/0/props':['a','b']};self.assertEqual(check(),[])
        closed['test']['experiment_scope']['changed_inputs']={'beat/0/shots':['a','b']};ctx['interval']=[0,12];self.assertEqual(check(),[])
        ctx['interval']=[0,48];closed['test']['experiment_scope']['after']={'video':'a'};self.assertEqual(check(),[])

    def test_protected_soundtrack_exemption(self):
        self.assertEqual(U.empirical_evidence('sound',[],{},{},{'interval':[0,48]},{'protected soundtrack'}),[])

if __name__=='__main__':unittest.main()
