"""Studio construction transactions. Native success fixtures are explicitly mocked."""
import copy,json,shutil,tempfile,unittest,zipfile,hashlib
from pathlib import Path
from unittest.mock import patch
from production_engine import kernel
from reference_engine.common import write,digest
from visual_asset_engine.construction import service as s,specification as spec,bridge,evidence
from visual_asset_engine.construction.contracts import canonical,STAGES
from tests_construction.test_absorbed_workshop import png
ROOT=Path(__file__).resolve().parents[1]
FIX=ROOT/'examples/construction/assembly'

class ServiceTests(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup);self.root=Path(t.name)/'production';shutil.copytree(FIX,self.root);self.doc=kernel.read(self.root/'kernel_contract.json');kernel.initialize(self.root,self.doc);self.req=kernel.read(self.root/'construction_request.json')
    def ctx(self):return s.load_request(self.root,'construction_request.json')
    def change(self,**v):self.req.update(v);write(self.root/'construction_request.json',self.req)
    def candidate(self,id='test',stage='final',**kw):
        with patch.object(s,'native_worker',side_effect=self.fake):return s.build(self.root,'construction_request.json',stage,id,**kw)
    def fake(self,stage,job,timeout):
        # Deliberately simulated mechanical receipts, never actual Blender evidence.
        d=kernel.read(stage/'inputs/specification.json');c,_,_,_=spec.validate(stage/'inputs',d);local=job['stage'];out=stage
        (out/'model.blend').write_bytes(b'BLENDER simulated test fixture; not a native model')
        (out/'clay_sheet.png').write_bytes(png(8,8))
        if STAGES.index(local)>=2:(out/'shaded_sheet.png').write_bytes(png(8,8))
        views={}
        for x in c['source']['cameras']:
            name='view_'+x['id']+'.png';(out/name).write_bytes(png(*x['size']));views[x['id']]={'file':name,'size':x['size'],'frame':x.get('frame',c['timeline']['start']),'landmarks':[]}
        parts={n for v in c['logical'].values() for n in v};geometry_hash='a'*64
        report={'errors':[],'summary':{'errors':0},'geometry':{'geometry_sha256':geometry_hash},'content':{},'rigs':{},'motion':{},'relations':{x['id']:{'pass':True} for x in c['source']['relations']},'boxes':{'floor':[[0,0,-.1],[1,1,0]],'left':[[0,0,0],[.6,.6,.6]],'right':[[0,0,0],[.6,.6,.6]]},'donors':{'left':{'pass':True,'source_sha256':digest(stage/'inputs/donor.glb')}},'spans':{'connector':{'pass':True,'contacts':{'left':True,'right':True}}},'dialogue':None}
        for n in ('geometry.json','reopened.json'):write(out/n,report)
        write(out/'views.json',views);write(out/'native_receipt.json',{'stage':local,'runtime':[5,2,5],'coordinate_space':'metre','scene_sha256':canonical(c['source']),'geometry_sha256':geometry_hash,'state':{'objects':c['logical'],'rigs':[],'component_ids':{n:n for n in parts}},'views':views,'export_glb':False,'sequence':None})
        return {'version':[5,2,5],'sha256':'b'*64}
    def test_validation_and_clock(self):
        d=s.describe(self.ctx());self.assertEqual(d['components'],4);self.assertEqual(d['clock']['production_interval'],[0,1]);self.assertFalse(d['production_accepted']);self.assertEqual(d['unmapped_kernel_requirements'],[])
    def test_unknown_subject(self):self.change(subject='other');self.assertRaises(ValueError,self.ctx)
    def test_wrong_scale_units(self):self.change(coordinates={**self.req['coordinates'],'unit':'stud','studs_per_unit':1});self.assertRaises(ValueError,self.ctx)
    def test_incomplete_mapping(self):m=self.req['requirement_map'];m.pop('required_floor');self.change(requirement_map=m);self.assertRaisesRegex(ValueError,'Every mandatory',self.ctx)
    def test_wrong_basis_mapping(self):self.change(requirement_map={**self.req['requirement_map'],'required_floor':'fixture_understand'});self.assertRaises(ValueError,self.ctx)
    def test_clock_overrun(self):self.change(clock={'mode':'production','start_frame':1});self.assertRaises(ValueError,self.ctx)
    def test_clock_rate_mismatch(self):self.assertRaises(ValueError,s.check_clock,{'mode':'production','start_frame':0},{'fps':24,'start':1,'end':1},{'fps_num':30,'fps_den':1,'frames':10})
    def test_diagnostic_clock_not_production(self):self.change(clock={'mode':'diagnostic'});self.assertIsNone(self.ctx()['clock']['production_interval'])
    def test_protected_source_change(self):(self.root/'brief.txt').write_text('changed');self.assertRaisesRegex(ValueError,'Protected source changed',self.ctx)
    def test_legacy_history_refused(self):d=kernel.read(self.root/'specification.json');d.update(schema='craft-project/1',runs=[{}],reviews=[]);self.assertRaises(ValueError,spec.normalize,d)
    def test_legacy_empty_history_import(self):d=kernel.read(self.root/'specification.json');d.update(schema='craft-project/1',runs=[],reviews=[]);self.assertEqual(spec.normalize(d)['schema'],'studio-construction-spec/v1')
    def test_candidate_does_not_advance_kernel(self):
        before=kernel.load(self.root)[0];r=self.candidate();self.assertEqual(r['status'],'construction_candidate');self.assertTrue(s.verify(self.root,'assembly','test')['current']);self.assertEqual(kernel.load(self.root)[0],before);self.assertFalse(r['production_accepted'])
    def test_no_overwrite(self):self.candidate();self.assertRaises(ValueError,self.candidate)
    def test_build_failure_is_not_accepted(self):
        with patch.object(s,'native_worker',side_effect=RuntimeError('fixture unavailable')):r=s.build(self.root,'construction_request.json','final','failed')
        self.assertEqual(r['status'],'failed');self.assertEqual(s.verify(self.root,'assembly','failed')['error'],'fixture unavailable');self.assertFalse(r['production_accepted'])
    def test_missing_native_evidence_fails(self):
        with patch.object(s,'native_worker',return_value={'version':[5,2,5],'sha256':'b'*64}):r=s.build(self.root,'construction_request.json','final','bad')
        self.assertEqual(r['status'],'failed')
    def test_wrong_assertion_fails(self):
        def bad(stage,job,timeout):
            r=self.fake(stage,job,timeout)
            for n in ('geometry.json','reopened.json'):
                x=kernel.read(stage/n);x['spans']['connector']['contacts']['left']=False;write(stage/n,x)
            return r
        with patch.object(s,'native_worker',side_effect=bad):r=s.build(self.root,'construction_request.json','final','bad')
        self.assertEqual(r['status'],'failed');self.assertIn('assertion',r['error'])
    def test_wrong_component_mapping_fails(self):
        def bad(stage,job,timeout):
            r=self.fake(stage,job,timeout);x=kernel.read(stage/'native_receipt.json');x['state']['component_ids'].pop('floor');write(stage/'native_receipt.json',x);return r
        with patch.object(s,'native_worker',side_effect=bad):r=s.build(self.root,'construction_request.json','final','bad')
        self.assertEqual(r['status'],'failed');self.assertIn('component identity',r['error'])
    def test_native_runtime_mismatch_fails(self):
        def bad(stage,job,timeout):self.fake(stage,job,timeout);return {'version':[5,2,4],'sha256':'b'*64}
        with patch.object(s,'native_worker',side_effect=bad):r=s.build(self.root,'construction_request.json','final','bad')
        self.assertEqual(r['status'],'failed');self.assertIn('runtime',r['error'])
    def test_snapshot_mutation_fails(self):
        def bad(stage,job,timeout):r=self.fake(stage,job,timeout);(stage/'inputs/brief.txt').write_text('changed');return r
        with patch.object(s,'native_worker',side_effect=bad):r=s.build(self.root,'construction_request.json','final','bad')
        self.assertEqual(r['status'],'failed');self.assertIn('snapshot',r['error'])
    def test_output_tamper(self):self.candidate();(s.candidate_path(self.root,'assembly','test')/'model.blend').write_bytes(b'changed');self.assertRaisesRegex(ValueError,'candidate files changed',s.verify,self.root,'assembly','test')
    def test_input_staleness(self):self.candidate();self.change(clock={'mode':'diagnostic'});self.assertFalse(s.verify(self.root,'assembly','test')['current'])
    def test_original_fingerprint_mapping_tamper(self):
        self.candidate();p=s.candidate_path(self.root,'assembly','test')/'manifest.json';m=kernel.read(p);m['originals'].pop('brief.txt');write(p,m);self.assertRaisesRegex(ValueError,'fingerprint mapping',s.verify,self.root,'assembly','test')
    def review(self):
        v=s.verify(self.root,'assembly','test');p=s.candidate_path(self.root,'assembly','test');return {'reviewer':'simulated reviewer','observation':'Test evidence only','checks':{k:'simulated' for k in v['review_obligations']},'remaining':[],'manifest_sha256':v['manifest_sha256'],'evidence':['clay_sheet.png','shaded_sheet.png',*[x['file'] for x in kernel.read(p/'views.json').values()]]}
    def test_review_valid_not_acceptance(self):self.candidate();self.assertFalse(s.review_evidence(self.root,'assembly','test',self.review())['production_accepted'])
    def test_review_missing_checks(self):self.candidate();r=self.review();r['checks'].pop(next(iter(r['checks'])));self.assertRaises(ValueError,s.review_evidence,self.root,'assembly','test',r)
    def test_review_missing_views(self):self.candidate();r=self.review();r['evidence'].pop();self.assertRaises(ValueError,s.review_evidence,self.root,'assembly','test',r)
    def test_review_wrong_revision(self):self.candidate();r=self.review();r['manifest_sha256']='0'*64;self.assertRaises(ValueError,s.review_evidence,self.root,'assembly','test',r)
    def test_package_unaccepted(self):
        self.candidate();out=self.root.parent/'report.zip';s.package(self.root,'assembly','test',out)
        with zipfile.ZipFile(out) as z:self.assertIn(b'not a production release',z.read('index.html'));self.assertFalse(json.loads(z.read('status.json'))['production_accepted']);self.assertIsNone(z.testzip())
    def test_bridge_reject_animated_and_rigged(self):p=ROOT/'examples/construction/gallery';d=kernel.read(p/'specification.json');c,*_=spec.validate(p,d);self.assertRaisesRegex(ValueError,'Rigged',bridge.eligibility,d,c)
    def test_bridge_static_eligibility(self):c=self.ctx();self.assertTrue(bridge.eligibility(c['spec'],c['compiled']))
    def test_bridge_nonfinal_rejected(self):self.candidate(stage='structure');self.assertRaisesRegex(ValueError,'final construction',bridge.capture,self.root,'assembly','test','revision',{})
    def test_bridge_failed_rejected(self):
        with patch.object(s,'native_worker',side_effect=RuntimeError('blocked')):s.build(self.root,'construction_request.json','final','bad')
        self.assertRaises(ValueError,bridge.capture,self.root,'assembly','bad','rev',{})
    def test_png_truncation(self):p=self.root/'broken.png';p.write_bytes(png(2,2)[:24]);self.assertRaises(ValueError,evidence.png_ok,p)
    def test_png_crc(self):p=self.root/'broken.png';b=bytearray(png(2,2));b[20]^=1;p.write_bytes(b);self.assertRaises(ValueError,evidence.png_ok,p)
    def test_manifest_accounts_all_modules_techniques(self):m=kernel.read(s.PACKAGE/'knowledge/integration.json');self.assertEqual(len(m['modules']),20);self.assertEqual(set(m['techniques']),set(s.techniques.CATALOG));self.assertTrue(all((ROOT/x['target']).is_file() for x in m['modules'].values()));self.assertEqual(len(s.toolkit_hash()),64)
    def test_symlink_input_rejected(self):p=self.root/'linked.json';p.symlink_to(self.root/'construction_request.json');self.assertRaises(ValueError,s.load_request,self.root,'linked.json')
    def test_unenrolled_rejected(self):shutil.rmtree(self.root/'unified_kernel');self.assertRaises(ValueError,self.ctx)
    def test_diagnostics_do_not_waive_unmapped_kernel_requirements(self):
        doc=copy.deepcopy(self.doc);r=copy.deepcopy(doc['requirements'][0]);r.update(id='new_requirement');doc['requirements'].append(r);o=copy.deepcopy(doc['obligations'][-1]);o.update(id='new_task',requirement=r['id']);o['checks'][0]['path']='unbuilt/new.json';doc['obligations'].append(o);kernel.amend(self.root,doc,kernel.load(self.root)[0]['generation'],'test amendment');self.assertIn('new_requirement',s.describe(self.ctx())['unmapped_kernel_requirements'])
