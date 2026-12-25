"""Intrinsic craftsmanship compiler and enforcement tests. Native output fixtures are MOCKS."""
import copy, json, shutil, tempfile, unittest, sys
from pathlib import Path
from unittest.mock import patch
from reference_engine.common import write, digest
from production_engine import kernel as K, craftsmanship as E, tool_selection
from visual_asset_engine.construction import service, techniques
from visual_asset_engine.construction.recipe import KINDS
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'tests_construction'))
import test_service as construction_fixture


class CompilerTests(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup);self.root=Path(t.name)/'production';shutil.copytree(ROOT/'examples/construction/assembly',self.root);self.doc=K.read(self.root/'kernel_contract.json');K.initialize(self.root,self.doc)
    def gen(self):return K.status(self.root)['generation']
    def plan(self):return E.plan(self.root,'construction_request.json')
    def prepare(self):return E.prepare(self.root,'construction_request.json',self.gen())
    def enroll(self):self.prepare();return E.enroll(self.root,{'assembly':'construction_request.json'},self.gen(),'test enrollment')
    def edit(self,name,fn):p=self.root/name;x=K.read(p);fn(x);write(p,x)
    def test_all_104_techniques(self):self.assertEqual(set(E.catalog()),set(techniques.CATALOG));self.assertEqual(len(E.catalog()),104)
    def test_operations_match_native_recipe(self):self.assertEqual(set(E.operation_catalog()),KINDS)
    def test_resolver_no_first_winner(self):
        r=E.instruments('prop',['rights','mesh','sculpt_recipe','shape_recipe','matching_registered_prop']);self.assertEqual(set(r['eligible']),{'visual sculpt','visual model','reuse-prop'});self.assertIsNone(r['selected'])
    def test_legacy_selector_compatibility(self):self.assertEqual(tool_selection.match('prop',['shape_recipe'])['selected'],'visual model')
    def test_typed_donor_span_and_environment(self):
        p=self.plan();self.assertIn('donor-adaptation',p['sections']['assembly']['techniques']);self.assertIn('complex-assembly',p['sections']['assembly']['techniques']);self.assertIn('environment-artist',p['sections']['foundation']['techniques']);self.assertEqual(set(p['native_obligations']['components']),{'floor','left','right','connector'})
    def test_no_unnecessary_sculpting(self):self.assertNotIn('sculpting',self.plan()['sections']['assembly']['techniques'])
    def test_all_dispositions(self):self.assertEqual(set(self.plan()['sections']['foundation']['catalogue_disposition']),set(techniques.CATALOG))
    def test_additive_prepare_and_old_snapshot(self):
        h=digest(self.root/'specification.json');r=self.prepare();self.assertFalse(r['plan']['blockers']);self.assertTrue(r['additions']);self.assertTrue((self.root/K.STORE/'artifacts'/h).is_file());self.assertEqual(self.prepare()['additions'],{})
    def test_missing_techniques_block_enroll(self):self.assertRaisesRegex(ValueError,'missing compulsory',E.enroll,self.root,{'assembly':'construction_request.json'},self.gen(),'test')
    def test_stale_generation(self):self.assertRaises(ValueError,E.prepare,self.root,'construction_request.json',0)
    def test_wrong_subject_mapping(self):self.prepare();self.assertRaises(ValueError,E.enroll,self.root,{'other':'construction_request.json'},self.gen(),'test')
    def test_description_shortcut(self):self.edit('specification.json',lambda x:x['requirements'][0].update(description='easy generic floor'));self.assertTrue(any('description differs' in x for x in self.plan()['blockers']))
    def test_every_subject_compiled(self):
        self.enroll();s,g=K.load(self.root);self.assertEqual(sum(c['kind']==E.CHECK for o in g['obligations'].values() for c in o['checks']),6);self.assertTrue(K.status(self.root)['craftsmanship_enforced'])
    def test_plan_determinism(self):self.assertEqual(self.plan(),self.plan())
    def test_plan_stale_after_recipe_edit(self):
        self.enroll();self.edit('scene.json',lambda x:x['materials']['metal'].update(roughness=.5));self.assertRaisesRegex(ValueError,'stale',E.current_plan,self.root,'assembly')
    def test_amend_cannot_remove_policy(self):
        self.enroll();doc=K.load(self.root)[0]['contract'];doc.pop('craftsmanship');[o.update(checks=[c for c in o['checks'] if c['kind']!=E.CHECK]) for o in doc['obligations']];self.assertRaises(ValueError,K.amend,self.root,doc,self.gen(),'bypass')
    def test_cannot_remove_check(self):
        self.enroll();doc=K.load(self.root)[0]['contract'];next(o for o in doc['obligations'] if o['id']=='m1')['checks'].pop();self.assertRaisesRegex(ValueError,'checks missing',K.validate_contract,doc)
    def test_generic_check_not_substitute(self):
        self.enroll();doc=K.load(self.root)[0]['contract'];c=next(o for o in doc['obligations'] if o['id']=='m1')['checks'][-1];c['kind']='nonempty_file';c.pop('expected');self.assertRaisesRegex(ValueError,'checks missing',K.validate_contract,doc)
    def test_cannot_forge_compiler_hash(self):
        self.enroll();doc=K.load(self.root)[0]['contract'];p=doc['craftsmanship']['plans']['assembly'];p['compiler_sha256']='f'*64
        for o in doc['obligations']:
            for i,c in enumerate(o['checks']):
                if c['kind']==E.CHECK:o['checks'][i]=E.check_row('assembly',o['maturity'],p)
        self.assertRaisesRegex(ValueError,'capability compiler',K.amend,self.root,doc,self.gen(),'bypass')
    def test_recompile_protects_assertions(self):
        self.enroll();self.edit('specification.json',lambda x:x['requirements'][0].update(assertions=[]));self.assertRaisesRegex(ValueError,'protected construction assertion',E.enroll,self.root,{'assembly':'construction_request.json'},self.gen(),'weakening')
    def test_recompile_preserves_existing_scope(self):
        self.enroll();self.edit('scene.json',lambda x:x['materials']['metal'].update(roughness=.5));v=E.enroll(self.root,{'assembly':'construction_request.json'},self.gen(),'surface refinement');self.assertTrue(v['craftsmanship_enforced']);self.assertTrue(E.status(self.root)['subjects']['assembly']['current'])
    def test_gallery_dynamic_rig_and_wall_trigger(self):
        p=self.root.parent/'gallery';shutil.copytree(ROOT/'examples/construction/gallery',p);K.initialize(p,K.read(p/'kernel_contract.json'));r=E.plan(p,'construction_request.json');self.assertIn('measured-architecture',r['sections']['architecture']['techniques']);self.assertIn('exact-graphics',r['sections']['information']['techniques']);self.assertIn('animation',r['sections']['information']['techniques']);self.assertIn('deformation-audit',r['sections']['actor']['techniques']);self.assertTrue(r['sections']['actor']['comparative_review_required']);self.assertEqual(r['native_obligations']['rigs']['mascot_rig']['component'],'mascot')
    def test_gallery_without_rig_assertion_blocked(self):
        p=self.root.parent/'gallery';shutil.copytree(ROOT/'examples/construction/gallery',p);K.initialize(p,K.read(p/'kernel_contract.json'));d=K.read(p/'specification.json');next(x for x in d['requirements'] if x['id']=='check_mascot')['assertions']=[];write(p/'specification.json',d);self.assertTrue(any('requires mandatory rig assertion' in x for x in E.plan(p,'construction_request.json')['blockers']))

    def test_target_export_not_falsely_certified(self):
        self.edit('specification.json',lambda x:x['sections'][0]['techniques'].append('unity-export'))
        self.assertTrue(any('requires verified target runtime' in x for x in self.plan()['blockers']))
    def test_intrinsic_function_needs_functional_evidence(self):
        draft=copy.deepcopy(self.doc);draft['requirements'][0]['kind']='function';r=E.plan(self.root,'construction_request.json',draft)
        self.assertTrue(any('intrinsic function requires' in x for x in r['blockers']))
    def test_intrinsic_content_needs_exact_evidence(self):
        draft=copy.deepcopy(self.doc);draft['requirements'][0]['kind']='content';r=E.plan(self.root,'construction_request.json',draft)
        self.assertTrue(any('content requires exact' in x for x in r['blockers']))
    def test_new_unmapped_intrinsic_requirement_blocks(self):
        draft=copy.deepcopy(self.doc);r=copy.deepcopy(draft['requirements'][0]);r['id']='new_intrinsic';draft['requirements'].append(r);draft['obligations'].append({'id':'new_intrinsic_task','requirement':'new_intrinsic','pass':'manufacture','depends_on':[],'inputs':[],'checks':[{'id':'check','kind':'nonempty_file','path':'unbuilt/new_intrinsic.json'}]});self.assertTrue(any('Unmapped mandatory intrinsic' in x for x in E.plan(self.root,'construction_request.json',draft)['blockers']))
    def test_manifest_has_actual_legacy_and_native_catalogues(self):
        m=E.manifest();self.assertEqual(set(m['legacy_requirement_candidates']),set(tool_selection.WORKFLOWS));self.assertEqual(set(m['construction_operations']),KINDS);self.assertEqual(len(m['techniques']),104)
    def test_draft_cannot_change_authority(self):
        d=copy.deepcopy(self.doc);d['authority']['scope']='different';self.assertRaisesRegex(ValueError,'protected authority',E.plan,self.root,'construction_request.json',d)


class EvidenceTests(CompilerTests):
    # Inherit fixture helpers only; CompilerTests methods are removed from this subclass's
    # discovered suite below via separate class construction, not duplicate executions.
    def setUp(self):super().setUp();self.enroll();self.color=1
    def fake(self,stage,job,timeout):
        r=construction_fixture.ServiceTests.fake(self,stage,job,timeout)
        for n in ('geometry.json','reopened.json'):
            x=K.read(stage/n);x['boxes']['connector']=[[0,0,0],[1,.1,.1]];write(stage/n,x)
        # Explicit synthetic rendered pixels; these are not native Blender output.
        from PIL import Image
        for v in K.read(stage/'views.json').values():Image.new('RGB',tuple(v['size']),(self.color,40,50)).save(stage/v['file'])
        return r
    def build(self,run='trial',stage='final'):
        with patch.object(service,'native_worker',side_effect=self.fake):r=service.build(self.root,'construction_request.json',stage,run)
        self.assertEqual(r['status'],'construction_candidate',r);return r
    def review(self,run='trial',m=5):
        r=E.review_template(self.root,'assembly',run,m);r['review'].update(reviewer='offline fixture',observation='Simulated observation, not native certification');r['review']['checks']={k:'Simulated inspection' for k in r['review']['checks']}
        for a in r['verdicts'].values():a.update(verdict='pass',observation='Simulated inspection of named artifacts')
        for s in r.get('frontier',{}).values():
            s['observation']='Simulated comparison scan'
            for a in s['assessments'].values():a['observation']='Simulated discipline review found no remaining material opportunity'
        return r
    def record(self,m,r=None):return E.record(self.root,'assembly',m,self.gen(),r)
    def task(self,k):
        s,g=K.load(self.root);o=g['obligations'][k];
        for c in o['checks']:
            if c['kind']=='nonempty_file':write(self.root/c['path'],{'fixture':k})
        return K.verify_task(self.root,k,self.gen())
    def before_m1(self):self.task('fixture_understand');self.task('fixture_previsualize');self.record(0);self.task('m0')
    def finish_intrinsic(self,run='trial'):
        self.before_m1()
        for m in range(1,6):self.record(m,self.review(run,m));self.task('m'+str(m))
        for k in ('ob_required_left','ob_required_right','ob_required_connector'):self.task(k)
        return K.status(self.root)
    def test_e_m0_generated_and_verified(self):self.before_m1();self.assertEqual(K.status(self.root)['subject_maturity']['assembly'],0)
    def test_e_generic_artifact_cannot_advance(self):self.before_m1();self.assertRaisesRegex(ValueError,'Missing/empty artifact',self.task,'m1');self.assertEqual(K.status(self.root)['subject_maturity']['assembly'],0)
    def test_e_stages_require_native_depth(self):self.build(stage='structure');self.assertRaisesRegex(ValueError,'insufficient',E.review_template,self.root,'assembly','trial',5)
    def test_e_template_pending_does_not_pass(self):self.build();r=E.review_template(self.root,'assembly','trial',1);self.assertRaises(ValueError,self.record,1,r)
    def test_e_wrong_run_hash(self):self.build();r=self.review(m=1);r['manifest_sha256']='0'*64;self.assertRaisesRegex(ValueError,'mismatched',self.record,1,r)
    def test_e_missing_specialist_review(self):self.build();r=self.review(m=1);r['verdicts'].pop(next(iter(r['verdicts'])));self.assertRaisesRegex(ValueError,'Missing compiled',self.record,1,r)
    def test_e_failed_specialist_review(self):self.build();r=self.review(m=1);next(iter(r['verdicts'].values()))['verdict']='blocked';self.assertRaisesRegex(ValueError,'failed or remains blocked',self.record,1,r)
    def test_e_requires_native_report(self):self.build();r=self.review(m=1);r['verdicts']['foundation:blender-modeler']['evidence']=['clay_sheet.png'];self.assertRaisesRegex(ValueError,'evaluated native report',self.record,1,r)
    def test_e_requires_visual_evidence(self):self.build();r=self.review(m=1);next(iter(r['verdicts'].values()))['evidence']=['reopened.json'];self.assertRaisesRegex(ValueError,'rendered views',self.record,1,r)
    def test_e_unresolved_review_findings(self):self.build();r=self.review(m=1);r['review']['remaining']=['missing detail'];self.assertRaisesRegex(ValueError,'Unresolved construction',self.record,1,r)
    def test_e_native_bounds_required(self):
        def fake(stage,job,timeout):
            r=self.fake(stage,job,timeout)
            for n in ('geometry.json','reopened.json'):
                x=K.read(stage/n);x['boxes'].pop('connector');write(stage/n,x)
            return r
        with patch.object(service,'native_worker',side_effect=fake):self.assertEqual(service.build(self.root,'construction_request.json','final','trial')['status'],'construction_candidate')
        self.assertRaisesRegex(ValueError,'evaluated bounds',self.record,1,self.review(m=1))
    def test_e_native_relation_required(self):
        def fake(stage,job,timeout):
            r=self.fake(stage,job,timeout)
            for n in ('geometry.json','reopened.json'):
                x=K.read(stage/n);x['relations']['left_on_floor']['pass']=False;write(stage/n,x)
            return r
        with patch.object(service,'native_worker',side_effect=fake):self.assertEqual(service.build(self.root,'construction_request.json','final','trial')['status'],'failed')
    def test_e_discipline_saturation_required(self):self.build();r=self.review();r['frontier']['assembly']['assessments'].pop('complex-assembly');self.assertRaisesRegex(ValueError,'Every compiled discipline',self.record,5,r)
    def test_e_missing_section_scan(self):self.build();r=self.review();r['frontier'].pop('foundation');self.assertRaisesRegex(ValueError,'every compiled section',self.record,5,r)
    def test_e_m5_only_intrinsic_not_m6(self):self.build();v=self.finish_intrinsic();self.assertEqual(v['subject_maturity']['assembly'],5);self.assertTrue(v['gates']['manufacture']);self.assertFalse(v['gates']['integrate']);self.assertFalse(v['release_authorized']);self.assertEqual(v['tasks']['m6'],'blocked')
    def test_e_tamper_invalidates_verified_stage(self):
        self.build();self.before_m1();self.record(1,self.review(m=1));self.task('m1');p=service.candidate_path(self.root,'assembly','trial')/'model.blend';p.write_bytes(b'tampered');self.assertEqual(K.status(self.root)['tasks']['m1'],'stale')
    def test_e_spec_change_invalidates_m0(self):
        self.before_m1();self.edit('scene.json',lambda x:x['materials']['metal'].update(roughness=.5));self.assertEqual(K.status(self.root)['tasks']['m0'],'stale')
    def test_e_refinement_retains_prior_candidate(self):
        self.build('prior');before=digest(service.candidate_path(self.root,'assembly','prior')/'manifest.json');self.edit('scene.json',lambda x:x['materials']['metal'].update(roughness=.6));E.enroll(self.root,{'assembly':'construction_request.json'},self.gen(),'refine finish');self.color=2;self.build();self.assertEqual(digest(service.candidate_path(self.root,'assembly','prior')/'manifest.json'),before);self.assertFalse(service.verify(self.root,'assembly','prior')['current'])
    def open(self,run='trial'):
        p=service.candidate_path(self.root,'assembly',run);v=service.verify(self.root,'assembly',run);return E.open_finding(self.root,'assembly',self.gen(),{'id':'finish_issue','section':'assembly','discipline':'materials','description':'Improve material definition','kind':'defect','candidate':run,'manifest_sha256':v['manifest_sha256'],'evidence':['shaded_sheet.png']})
    def add_comparison(self,r,run='prior',outcome='improved'):
        p=service.candidate_path(self.root,'assembly',run);v=service.verify(self.root,'assembly',run);view=next(iter(K.read(p/'views.json')));section=r['frontier']['assembly'];section['opportunities'].append({'id':'finish_issue','discipline':'materials','description':'Improve material definition','outcome':outcome,'comparison':{'run':run,'manifest_sha256':v['manifest_sha256'],'view':view,'observation':'Synthetic test comparison'}});section['assessments']['materials']['opportunities']=['finish_issue']
    def test_e_open_finding_blocks_saturation(self):self.build();self.open();self.assertRaisesRegex(ValueError,'remain unresolved',self.record,5,self.review())
    def test_e_new_finding_invalidates_m5(self):
        self.build();self.finish_intrinsic();self.open();self.assertEqual(K.status(self.root)['tasks']['m5'],'stale')
    def test_e_comparison_rejects_same_candidate(self):self.build();r=self.review();self.add_comparison(r,'trial');self.assertRaisesRegex(ValueError,'itself',self.record,5,r)
    def test_e_comparison_rejects_same_state(self):self.build('prior');self.color=2;self.build();r=self.review();self.add_comparison(r);self.assertRaisesRegex(ValueError,'no distinct construction state',self.record,5,r)
    def test_e_comparison_rejects_identical_pixels(self):
        self.build('prior');self.edit('scene.json',lambda x:x['materials']['metal'].update(roughness=.6));E.enroll(self.root,{'assembly':'construction_request.json'},self.gen(),'refine');self.build();r=self.review();self.add_comparison(r);self.assertRaisesRegex(ValueError,'identical rendered pixels',self.record,5,r)
    def test_e_registered_finding_resolves_against_prior(self):
        self.build('prior');self.open('prior');self.edit('scene.json',lambda x:x['materials']['metal'].update(roughness=.6));E.enroll(self.root,{'assembly':'construction_request.json'},self.gen(),'refine');self.color=2;self.build();r=self.review();self.add_comparison(r);result=self.record(5,r);self.assertEqual(len(result['evidence']['refinement_frontier']['assembly']['comparisons']),1)
    def test_e_blocked_refinement_not_saturation(self):
        self.build('prior');self.edit('scene.json',lambda x:x['materials']['metal'].update(roughness=.6));E.enroll(self.root,{'assembly':'construction_request.json'},self.gen(),'refine');self.color=2;self.build();r=self.review();self.add_comparison(r,outcome='blocked');self.assertRaisesRegex(ValueError,'cannot establish saturation',self.record,5,r)
    def test_e_unrelated_amendment_preserves_native_candidate(self):
        self.build();doc=K.load(self.root)[0]['contract'];next(o for o in doc['obligations'] if o['id']=='fixture_accept')['checks'][0]['path']='unbuilt/revised_accept.json';K.amend(self.root,doc,self.gen(),'unrelated fixture change');self.assertTrue(service.verify(self.root,'assembly','trial')['current'])
    def test_e_build_refuses_stale_plan(self):
        self.edit('scene.json',lambda x:x['materials']['metal'].update(roughness=.6));self.assertRaisesRegex(ValueError,'stale',service.build,self.root,'construction_request.json','final','bad')

    def test_e_manually_written_m0_cannot_pass(self):
        self.task('fixture_understand');self.task('fixture_previsualize');p=E.current_plan(self.root,'assembly');write(self.root/E.plan_path('assembly',0),{'schema':E.EVIDENCE_SCHEMA,'subject':'assembly','maturity':0,'plan_sha256':K.canonical(p)});self.assertRaisesRegex(ValueError,'not registered',self.task,'m0')
    def test_e_manually_edited_registered_review_is_stale(self):
        self.build();self.before_m1();r=self.review(m=1);self.record(1,r);self.task('m1');r['review']['observation']='Different observation without registration';write(self.root/E.plan_path('assembly',1),r);self.assertEqual(K.status(self.root)['tasks']['m1'],'stale')
    def test_e_unregistered_candidate_copy_rejected(self):
        self.build();src=service.candidate_path(self.root,'assembly','trial');dst=service.candidate_path(self.root,'assembly','forged');shutil.copytree(src,dst);m=K.read(dst/'manifest.json');m['run']='forged';write(dst/'manifest.json',m);self.assertTrue(service.verify(self.root,'assembly','forged')['current']);self.assertRaisesRegex(ValueError,'execution provenance',self.record,1,self.review('forged',1))
    def test_e_failed_build_provenance_not_acceptance(self):
        with patch.object(service,'native_worker',side_effect=RuntimeError('offline runtime fixture')):r=service.build(self.root,'construction_request.json','final','failure')
        self.assertEqual(r['status'],'failed');events=K.load(self.root)[0]['history'];self.assertEqual(events[-1]['event'],'construction_candidate_recorded');self.assertEqual(events[-1]['status'],'failed');self.assertRaises(ValueError,E.review_template,self.root,'assembly','failure',1)
    def test_e_registered_defect_cannot_close_no_gain(self):
        self.build('prior');self.open('prior');self.edit('scene.json',lambda x:x['materials']['metal'].update(roughness=.6));E.enroll(self.root,{'assembly':'construction_request.json'},self.gen(),'refine');self.color=2;self.build();r=self.review();self.add_comparison(r,outcome='no_gain');self.assertRaisesRegex(ValueError,'requires corrective improvement',self.record,5,r)
    def test_e_high_consequence_requires_comparison(self):
        self.root=self.root.parent/'critical';shutil.copytree(ROOT/'examples/construction/assembly',self.root);d=K.read(self.root/'kernel_contract.json');d['requirements'][0]['kind']='identity';K.initialize(self.root,d);self.enroll();self.build();self.assertRaisesRegex(ValueError,'High-consequence section',self.record,5,self.review())
    def test_e_add_subject_atomically_preserves_unchanged_candidate(self):
        self.build();self.before_m1();before=E.current_plan(self.root,'assembly');old=K.load(self.root)[0]['contract'];draft=E.base_contract(old)
        second=self.root/'second';shutil.copytree(ROOT/'examples/construction/assembly',second);request=K.read(second/'construction_request.json');request['subject']='second';request['specification']='second/specification.json';request['requirement_map']={k:'s_'+v for k,v in request['requirement_map'].items()};write(second/'construction_request.json',request)
        draft['subjects'].append({'id':'second','kind':'assembly','description':'Independent second measured assembly'})
        rids={r['id'] for r in draft['requirements'] if r.get('subject')=='assembly'}
        for r in list(draft['requirements']):
            if r['id'] in rids:draft['requirements'].append({**r,'id':'s_'+r['id'],'subject':'second'})
        for o in list(draft['obligations']):
            if o['requirement'] not in rids:continue
            q=copy.deepcopy(o);q['id']='s_'+q['id'];q['requirement']='s_'+q['requirement'];q['depends_on']=[{**e,'producer':'s_'+e['producer']} for e in q['depends_on']];q['checks']=[{**c,'path':'second/'+c['path']} for c in q['checks']];draft['obligations'].append(q)
        E.prepare(self.root,'second/construction_request.json',self.gen(),draft);v=E.enroll(self.root,{'assembly':'construction_request.json','second':'second/construction_request.json'},self.gen(),'add independent late subject',draft)
        self.assertEqual(E.current_plan(self.root,'assembly'),before);self.assertTrue(service.verify(self.root,'assembly','trial')['current']);self.assertEqual(v['tasks']['m0'],'verified');self.assertEqual(v['tasks']['s_m0'],'ready');self.assertEqual(set(K.load(self.root)[0]['contract']['craftsmanship']['plans']),{'assembly','second'})
    def test_e_same_pixels_metadata_do_not_count_as_improvement(self):
        from PIL import Image,PngImagePlugin
        a=self.root/'a.png';b=self.root/'b.png';im=Image.new('RGB',(3,3),(2,3,4));im.save(a);meta=PngImagePlugin.PngInfo();meta.add_text('note','different bytes');im.save(b,pnginfo=meta);self.assertNotEqual(digest(a),digest(b));self.assertEqual(E._pixel_hash(a),E._pixel_hash(b))

# Do not run inherited compiler cases a second time on the already-enrolled fixture.
for _name in list(CompilerTests.__dict__):
    if _name.startswith('test_'):setattr(EvidenceTests,_name,None)
# unittest's default loader treats any test-prefixed callable as a test; None is ignored.
