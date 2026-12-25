"""Production workflow structural, real media and native CPU scene rehearsal tests.
No Blender execution is substituted with simulated render evidence.
"""
import copy, tempfile, unittest, wave, shutil, subprocess
from pathlib import Path
from unittest.mock import patch
from production_engine import progressive as F, progressive_design as D, progressive_native as N, progressive_previs as P, kernel as K, workflow
from reference_engine.common import ROOT,B,write,digest
from director_engine.creative import atelier
from director_engine.creative.requirements import revision
from tests_creative.test_creative import fixture


def script_fixture(d):
    d=Path(d);(d/'audio').mkdir();orig,ctx,score=fixture();write(d/'plan.json',orig)
    (d/'story.py').write_text('import sys\nsys.path.insert(0,'+repr(str(B/'tools'))+')\nimport plan_story\nFPS, SEGMENTS, frames_of, build = plan_story.load('+repr(str(d))+')\n');(d/'script.txt').write_text('Mira waits. She sees the chair.');(d/'original_script.txt').write_text('Mira waits. She sees the chair.');write(d/'production.json',{'schema':1,'mode':'script','source_sha256':digest(d/'original_script.txt')});write(d/'timings.json',{'words':['Mira','waits.','She','sees','the','chair.'],'times':[[0,.6],[.7,1.3],[2,2.3],[2.4,2.7],[2.8,3],[3.1,3.8]],'duration':4})
    with wave.open(str(d/'audio/vo.wav'),'wb') as w:w.setparams((1,2,16000,0,'NONE','not compressed'));w.writeframes(b'\x00\x00'*64000)
    return orig,ctx,score


def design(src):
    n=src['clock']['total_frames'];q=[];subjects=[];instances=[]
    for sid,k,asset,instance,size,position in [('stage','set','baseplate','baseplate',[10,10,.2],[0,0,-.1]),('actor','character','ben','mira',[2,1,4],[0,0,2])]:
        subjects.append({'id':sid,'kind':k,'description':sid+' specified geometry','route':'reuse','asset':asset,'revision':revision(k,asset)['revision']});q.append({'id':sid+'_geometry','kind':'geometry','description':sid+' specified geometry','basis':'authored','source_ids':[],'subject':sid,'interval':[0,n]});instances.append({'id':sid+'_instance','subject':sid,'instance':instance,'interval':[0,n],'size':size,'keys':[{'frame':0,'position':position},{'frame':n-1,'position':position}],'capabilities':[]})
    beats=[]
    for i,s in enumerate(src['beats']):
        a,z=s['start_frame'],s['end_frame'];rid='beat_'+str(i);q.append({'id':rid,'kind':'narrative','description':'Interpret source beat '+str(i),'basis':'stated' if src['mode']!='reference' else 'observed','source_ids':['primary'],'interval':[a,z]});beats.append({'index':i,'intent':'Source intent','performance':'Character blocking','light':'Soft light','sound':'Source audio','requirements':['stage_geometry','actor_geometry',rid],'shots':[{'id':'shot_'+str(i),'interval':[a,z],'camera':[{'frame':f,'eye':[7,-10,6],'target':[0,0,2],'fov':55} for f in (a,z-1)],'purpose':'Frame planned character'}]})
    if src['mode']=='hybrid':
        q.append({'id':'visual_style','kind':'lighting','description':'Reference informed look','basis':'observed','source_ids':['visual_reference'],'interval':[0,n]});[b['requirements'].append('visual_style') for b in beats]
    return {'schema':D.SCHEMA,'scope':'Development test','rights':'Synthetic fixture','thesis':'Waiting and recognition','art_direction':{k:{'description':'Synthetic fixture direction for '+k,'basis':'authored','source_ids':[]} for k in ('visual_identity','form','surface','performance','cinematic','fidelity','craftsmanship')},'subjects':subjects,'requirements':q,'instances':instances,'beats':beats,'interfaces':[]}


def art_review(d,keys=None):
    return {k:{'status':'satisfies','observation':'Synthetic fixture assessment for '+k} for k in (keys or d['art_direction'])}

def understanding(d):
    return {'reviewer':'test fixture','remaining':[],'art_direction':art_review(d),'beats':[{'index':b['index'],'requirements':b['requirements'],'observation':'Synthetic source review fixture'} for b in d['beats']]}


def previs_review(d,report):
    return {'reviewer':'test fixture','remaining':[],'art_direction':art_review(d,('visual_identity','form','cinematic','performance')),'report_sha256':digest(report),'audio_review':'verified_by_listening','shots':{s['id']:{'observation':'Synthetic review input; not an actual artistic judgment','frames':F._frames(*s['interval'])} for b in d['beats'] for s in b['shots']}}


def capability_plan_fixture(root, *, heat=0, overrides=None):
    """Synthetic authored decisions for isolated tests, not production evidence."""
    from production_engine import capability_utilization as U
    r=U.plan_template(root);r['reviewer']='synthetic planning fixture'
    for i,b in r['beats'].items():
        b['heat']=heat;b['heat_reason']='Synthetic fixture heat, not an artistic assessment.'
        for k,x in b['capabilities'].items():
            cl='required' if k in r['context'][i]['required'] else 'not_applicable'
            cl=(overrides or {}).get((i,k),cl);x['classification']=cl
            x['reason']='Synthetic test specification for '+k;x['depth']=U.DEPTH[U._depth(k,heat,r['context'][i])] if cl in ('required','beneficial') else 'none'
            if cl in ('required','beneficial','unsupported'):
                names=list(U.ROWS[k]['routes']);chosen=names[0]
                if r['context'][i]['facts']['source_mode']=='reference' and k in ('sound','speech_preparation'):chosen='protected soundtrack'
                x['routes']={n:{'decision':('deferred' if cl=='unsupported' and n==chosen else 'selected' if cl!='unsupported' and n==chosen else 'rejected'),'reason':'Synthetic candidate selection rationale for '+n,'inputs':{f:{'status':'available','basis':['beat'],'observation':'Synthetic prerequisite fixture for '+f} for f in U.ROWS[k]['routes'][n]}} for n in names}
    return r


def design_selection_fixture(root):
    """Synthetic image and route assertions for contract tests only."""
    from PIL import Image
    from production_engine import design_selection as S
    r=S.template(root);r['reviewer']='Synthetic comparative design fixture'
    for sid,row in r['subjects'].items():
        c=r['context'][sid];sub=c['subject'];selected='reuse' if sub['route']=='reuse' else 'construct'
        row.update(queries=[sub.get('asset','unmatched_synthetic_assembly_subject')],discovery='Synthetic fixture discovery for '+sid,selection=selected,decision='Synthetic comparative selection of '+selected+' for '+sid)
        for route,x in row['alternatives'].items():
            blocked=route=='reuse' and selected!='reuse'
            x.update(status='selected' if route==selected else 'blocked' if blocked else 'alternative',comparison='selected' if route==selected else 'blocked' if blocked else 'equivalent',blocker='missing_input' if blocked else None,proposal='Synthetic '+route+' proposal for '+sid,gain='Synthetic visual and functional gain observation',cost_risk='Synthetic preparation cost assessment',reason='Synthetic comparison rationale for '+route)
            for fact,y in x['fit'].items():y.update(status='unverified' if blocked else 'satisfies',observation='Synthetic '+route+' fit observation for '+fact)
            if route==selected=='reuse':
                x['asset']={'kind':sub['kind'],'id':sub['asset'],'revision':sub['revision']}
                path='fixture_'+sid+'.png';Image.new('RGB',(8,8),(42,73,105)).save(Path(root)/path)
                x['views']=[{'path':path,'kind':'inspection','observation':'Synthetic image fixture; not an actual asset inspection'}]
    return r


def mock_exploration(test):
    """Isolated workflow fixture; native exploration is separately tested."""
    from production_engine import design_exploration as X
    q=patch.object(X,"validate",return_value={"simulated_native_exploration":True});test._exploration_mock=q.start();test.addCleanup(q.stop)


def register_capability_fixture(root):
    from production_engine import capability_utilization as U, design_selection as S
    S.register(root,K.load(root)[0]['generation'],design_selection_fixture(root))
    return U.register_plan(root,K.load(root)[0]['generation'],capability_plan_fixture(root))


class DesignTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.t=tempfile.TemporaryDirectory();cls.d=Path(cls.t.name);script_fixture(cls.d);cls.src=D.source(cls.d);cls.template=design(cls.src)
    @classmethod
    def tearDownClass(cls):cls.t.cleanup()
    def setUp(self):self.plan=copy.deepcopy(self.template)
    def reject(self,pattern):
        with self.assertRaisesRegex(ValueError,pattern):D.make_contract(self.plan,self.src)
    def test_graph(self):
        d=D.make_contract(self.plan,self.src);g=K.validate_contract(d);self.assertEqual(len(g['subjects']),2);self.assertEqual(g['obligations']['pf_m6_actor']['pass'],'integrate');self.assertEqual(g['obligations']['pf_m7_actor']['pass'],'realize');self.assertEqual(g['obligations']['pf_m5_actor']['pass'],'manufacture');self.assertIn('pf_integrate',g['dependencies']['pf_m6_actor'])
    def test_omitted_beat(self):self.plan['beats'].pop();self.reject('Every source beat')
    def test_uncovered_subject(self):self.plan['instances'].pop();self.reject('Unused managed subject')
    def test_uncovered_requirement(self):self.plan['beats'][0]['requirements'].pop();self.reject('exactly cover')
    def test_missing_narrative(self):self.plan['requirements']=[x for x in self.plan['requirements'] if x['id']!='beat_0'];self.plan['beats'][0]['requirements'].remove('beat_0');self.reject('narrative outcome')
    def test_unpinned_reuse(self):del self.plan['subjects'][0]['revision'];self.reject('exact registry revision')
    def test_missing_camera_end(self):self.plan['beats'][0]['shots'][0]['camera'].pop();self.reject('cover first and last')
    def test_duplicate_instance(self):x=copy.deepcopy(self.plan['instances'][0]);x['id']='other';self.plan['instances'].append(x);self.reject('Overlapping')
    def test_content_assertions_required(self):self.plan['requirements'][1]['kind']='content';self.reject('Subject/content interval')
    def test_missing_interface(self):self.plan['requirements'][1]['kind']='interaction';self.plan['requirements'].append({'id':'actor_identity','kind':'identity','description':'Actor','basis':'authored','source_ids':[],'subject':'actor','interval':[0,96]});[b['requirements'].append('actor_identity') for b in self.plan['beats']];self.reject('Every interaction')
    def test_generated_policy_cannot_weaken(self):
        d=D.make_contract(self.plan,self.src);d['obligations'][0]['checks']=[{'id':'fake','kind':'nonempty_file','path':'fake.txt'}]
        with self.assertRaisesRegex(ValueError,'generated'):K.validate_contract(d)
    def test_full_pass_elevation_blocked(self):
        d=D.make_contract(self.plan,self.src);self.assertTrue(any(o['id']=='pf_elevate' for o in d['obligations']))
    def test_frame_image(self):
        im,metrics=P.frame_image(self.plan,self.src,self.plan['beats'][0],self.plan['beats'][0]['shots'][0],0);self.assertEqual(im.size,P.SIZE);self.assertGreater(metrics['actor_instance']['proxy_bbox_area_fraction'],0)


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        mock_exploration(self)
        self.t=tempfile.TemporaryDirectory();self.addCleanup(self.t.cleanup);self.d=Path(self.t.name);self.orig,self.ctx,self.score=script_fixture(self.d);self.src=D.source(self.d);self.design=design(self.src);F.initialize(self.d,self.design)
    def generation(self):return K.status(self.d)['generation']
    def understand(self):
        F.understanding(self.d,self.generation(),understanding(self.design));F.verify_task(self.d,'pf_understand',self.generation())
    def test_legacy_guard(self):
        self.assertEqual(K.require_production(self.d)[0]["contract"]["progressive"],K.load(self.d)[0]["contract"]["progressive"])
    def test_no_fake_proof(self):
        p=self.d/'progressive/evidence';p.mkdir(parents=True);write(p/'pf_understand.json',{'fake':True})
        with self.assertRaisesRegex(ValueError,'not registered'):K.verify_task(self.d,'pf_understand',self.generation())
    def test_no_review(self):
        with self.assertRaisesRegex(ValueError,'registered'):F.verify_task(self.d,'pf_understand',self.generation())
    def test_no_early_previs(self):
        with self.assertRaisesRegex(ValueError,'Understanding gate'):F.previsualize(self.d,'bad',self.generation())
    def test_source_change(self):
        self.understand();(self.d/'script.txt').write_text('different');self.assertTrue(K.status(self.d)['authority_error']);self.assertFalse(K.status(self.d)['gates']['understand'])
    def test_understanding_stale(self):
        self.understand();write(self.d/'progressive/reviews/understanding.json',{'changed':True});self.assertEqual(K.status(self.d)['tasks']['pf_understand'],'stale')
    def test_native_clock_forgery(self):
        with tempfile.TemporaryDirectory() as t:
            script_fixture(Path(t));src=D.source(Path(t));d=D.make_contract(design(src),src);d['progressive']['source']['audio']['present']=False;
            with self.assertRaisesRegex(ValueError,'Native source or canonical clock'):K.initialize(Path(t),d)
    def test_final_never_authorized(self):self.assertFalse(K.status(self.d)['release_authorized'])
    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'),'FFmpeg unavailable')
    def test_real_animatic_and_cpu_native_rehearsal(self):
        self.understand();v=F.previsualize(self.d,'animatic',self.generation());p=Path(v['path'])/'report.json';self.assertEqual(v['report']['video']['frames'],96);self.assertTrue(v['report']['video']['audio_present']);r=previs_review(self.design,p);F.review_previs(self.d,self.generation(),r);register_capability_fixture(self.d);res=F.advance(self.d,self.generation());self.assertTrue(res['kernel']['gates']['engineer']);self.assertEqual(res['kernel']['subject_maturity'],{'stage':0,'actor':0});self.assertFalse(res['kernel']['gates']['manufacture']);self.assertFalse(res['kernel']['release_authorized']);
        # Actual creative compiler and CPU scene builder, not a synthetic native receipt.
        ctx=atelier.source_context(self.d,self.src['clock'],catalog=self.ctx['catalog']);self.score['source_token']=ctx['source_token']
        with patch.object(atelier.inventory,'catalog',return_value=self.ctx['catalog']):N.apply(self.d,self.score)
        F.review_direction(self.d,self.generation(),{'reviewer':'fixture','remaining':[],'direction_sha256':digest(self.d/'creative_direction.json'),'beats':[{'index':i,'observation':'Synthetic staging observation'} for i in range(2)]});r=F.rehearse(self.d,'rehearsal',self.generation());self.assertEqual([b['frames'] for b in r['report']['beats']],[48,48]);F.authorize_preview(self.d);self.assertFalse(K.status(self.d)['gates']['integrate']);self.assertFalse(K.status(self.d)['release_authorized']);
        # Explicit contract-only preview test. No simulated result is claimed as
        # native rendering: the mock checks progression *after* native evidence is supplied.
        review_file=self.d/'creative_review/preview/report.json';write(review_file,{'test_fixture':True});report={'audit':{'audio_present':True,'size':[360,640]},'flags':[],'creative_review_sha256':digest(review_file)};event={'report_sha256':'1'*64}
        with patch.object(N,'verify_preview',return_value=(report,event)),patch.object(F,'_shot_review',return_value=None):
            def rows(items):return {key:{'observation':'Synthetic contract test, not artistic evidence','frames':frames} for key,frames in items}
            r={'reviewer':'synthetic contract test','remaining':[],'report_sha256':event['report_sha256'],'audio_review':'verified_by_listening','art_direction':art_review(self.design),'continuous_playback_review':'Contract fixture only','shots':{},'flag_reviews':{},'requirements':rows((x['id'],F._frames(*x['interval'])) for x in self.design['requirements']),'instances':rows((x['id'],F._frames(*x['interval'])) for x in self.design['instances']),'reuse':{sid:rows((k,[0,47,95]) for k in ('foundation','structure','refinement','surface','function')) for sid in ('stage','actor')}}
            bad=copy.deepcopy(r);bad['reuse'].pop('actor');self.assertRaisesRegex(ValueError,'every reused subject',F.review_preview,self.d,self.generation(),bad)
            F.review_preview(self.d,self.generation(),r);state=F.advance(self.d,self.generation())['kernel'];self.assertTrue(state['gates']['realize'],state);self.assertEqual(state['subject_maturity'],{'stage':7,'actor':7});self.assertFalse(state['gates']['elevate']);self.assertFalse(state['release_authorized'])
        self.assertFalse(K.status(self.d)['gates']['realize']) # mock native evidence no longer exists
        (self.d/'progressive/rehearsal/rehearsal/beat_0000.json').write_text('{}')
        with self.assertRaisesRegex(ValueError,'artifact changed'):F.authorize_preview(self.d)

    def test_proof_cache_is_snapshot_local(self):
        s=K.load(self.d)[0];counter=[]
        def observed():counter.append(1);return len(counter)
        with F.proof_scope():
            self.assertEqual(F._once(self.d,s,'test',observed),1);self.assertEqual(F._once(self.d,s,'test',observed),1)
        with F.proof_scope():self.assertEqual(F._once(self.d,s,'test',observed),2)
        self.assertEqual(F._once(self.d,s,'test',observed),3)

    def test_shot_review_requires_every_sample(self):
        from director_engine.creative import review
        report={'shots':[{'id':'shot_a','samples':[0,4,7]}]}
        with patch.object(review,'verified_report',return_value=report),patch.object(review,'accept',return_value=True) as accepted:
            self.assertRaisesRegex(ValueError,'every native creative shot',F._shot_review,self.d,{'shots':{}},[360,640])
            self.assertRaisesRegex(ValueError,'every required sample',F._shot_review,self.d,{'shots':{'shot_a':{'frames':[0,7]}}},[360,640]);accepted.assert_not_called()
            F._shot_review(self.d,{'shots':{'shot_a':{'frames':[0,4,7]}}},[360,640]);accepted.assert_called_once()

    def test_revision_requires_fresh_coverage(self):
        self.understand();d=copy.deepcopy(self.design);d['beats'][0]['intent']='Revised composition intent';r=F.revise(self.d,self.generation(),d,'Refine planned camera purpose');self.assertEqual(r['tasks']['pf_understand'],'stale');self.assertFalse(r['gates']['previsualize']);self.assertFalse(r['release_authorized'])
    def test_revision_cannot_remove_requirement(self):
        d=copy.deepcopy(self.design);d['requirements']=[x for x in d['requirements'] if x['id']!='stage_geometry'];d['requirements'].append({'id':'replacement','kind':'geometry','description':'Replacement','basis':'authored','source_ids':[],'subject':'stage','interval':[0,96]});[b['requirements'].__setitem__(0,'replacement') for b in d['beats']];self.assertRaisesRegex(ValueError,'Cannot remove or rewrite',F.revise,self.d,self.generation(),d,'Replace mandatory requirement')
    def test_revision_cannot_change_pinned_identity(self):
        d=copy.deepcopy(self.design);d['subjects'][1]['revision']='0'*64;self.assertRaisesRegex(ValueError,'Cannot replace existing subject',F.revise,self.d,self.generation(),d,'Replace identity')
    def test_native_extra_occurrence_cannot_hide(self):
        p=copy.deepcopy(self.orig);p['cast']={'mira':'ben'}
        for b in p['beats']:b.update(set='baseplate',place={'mira':[0,0,0]},props=[])
        p['beats'][0]['props']=[{'name':'undeclared','prop':'chair'}];s=K.load(self.d)[0];rows=N.bindings(self.d,s)
        from director_engine.creative.requirements import bind
        p['requirement_bindings']=bind(rows,p,self.src['clock']);self.assertRaisesRegex(ValueError,'Unenrolled native occurrence',N.check_plan,self.d,s,p,self.src['clock'],rows)
    def test_publish_rejects_unaccepted_reuse(self):
        self.assertRaisesRegex(ValueError,'Only constructed subjects',N.publish,self.d,'actor','test_v1',{'license':'fixture','source':'fixture','author':'fixture'},self.generation())


class ConstructionWorkflowTests(unittest.TestCase):
    def setUp(self):
        mock_exploration(self)
        self.t=tempfile.TemporaryDirectory();self.addCleanup(self.t.cleanup);self.root=Path(self.t.name);script_fixture(self.root);self.src=D.source(self.root);self.design=design(self.src);target=self.root/'assembly';shutil.copytree(ROOT/'examples/construction/assembly',target);sp=K.read(target/'specification.json');req=K.read(target/'construction_request.json');req['specification']='assembly/specification.json';req['clock']={'mode':'diagnostic'};write(target/'construction_request.json',req)
        self.design['subjects'].append({'id':'assembly','kind':'prop','description':'Measured donor assembly','route':'construct','request':'assembly/construction_request.json'});self.design['instances'].append({'id':'assembly_instance','subject':'assembly','instance':'assembly','interval':[0,96],'size':[2,2,1],'keys':[{'frame':0,'position':[2,1,0]},{'frame':95,'position':[2,1,0]}],'capabilities':[]})
        for r in sp['requirements']:
            r.update(basis='authored',disposition='accepted');self.design['requirements'].append({'id':r['id'],'kind':'geometry','description':r['description'],'basis':'authored','source_ids':[],'subject':'assembly','interval':[0,96]});[b['requirements'].append(r['id']) for b in self.design['beats']]
        write(target/'specification.json',sp);F.initialize(self.root,self.design)
    def gen(self):return K.status(self.root)['generation']
    def compile_replacement_fixture(self):
        # Exercise the actual compilation/amendment boundary, independently of rendering.
        request='assembly/construction_request.json';F.C.prepare(self.root,request,self.gen());F.C.enroll(self.root,{'assembly':request},self.gen(),'Compile fixture construction obligations')
    def replacement_design(self):
        target=self.root/'alternate';shutil.copytree(self.root/'assembly',target)
        req=K.read(target/'construction_request.json');req['specification']='alternate/specification.json';write(target/'construction_request.json',req)
        draft=copy.deepcopy(self.design);next(x for x in draft['subjects'] if x['id']=='assembly')['request']='alternate/construction_request.json'
        return draft,target
    def test_compiled_foundation_replacement_preserves_authority(self):
        self.compile_replacement_fixture();before,_=K.load(self.root);draft,target=self.replacement_design()
        with self.assertRaisesRegex(ValueError,'Explicit replacement authorization'):
            F.revise(self.root,self.gen(),draft,'Investigate a better foundation')
        with self.assertRaisesRegex(ValueError,'Explicit replacement authorization'):
            F.revise(self.root,self.gen(),draft,'Investigate a better foundation',replace_foundations=['actor'])
        F.revise(self.root,self.gen(),draft,'Replace the geometric foundation while preserving measured obligations',replace_foundations=['assembly'])
        after,_=K.load(self.root);event=after['history'][-1]
        self.assertEqual(event['replaced_foundations'],['assembly']);self.assertIn('pf_engineer',event['invalidated']);self.assertIn('pf_accept',event['invalidated'])
        self.assertEqual(event['previous_contract'],before['contract']);self.assertEqual(after['contract']['authority'],before['contract']['authority']);self.assertEqual(after['contract']['requirements'],before['contract']['requirements']);self.assertEqual(after['contract']['craftsmanship']['plans']['assembly']['request'],'alternate/construction_request.json')
        self.assertFalse(K.status(self.root)['release_authorized'])
    def test_compiled_foundation_replacement_cannot_erase_assertion(self):
        self.compile_replacement_fixture();draft,target=self.replacement_design();sp=K.read(target/'specification.json');sp['requirements'][0]['assertions']=[];write(target/'specification.json',sp)
        with self.assertRaisesRegex(ValueError,'protected construction assertion'):
            F.revise(self.root,self.gen(),draft,'Attempt to remove the measured floor obligation',replace_foundations=['assembly'])
    def test_compiled_foundation_replacement_cannot_hide_as_reuse(self):
        self.compile_replacement_fixture();draft=copy.deepcopy(self.design);sub=next(x for x in draft['subjects'] if x['id']=='assembly');sub.pop('request');sub.update(route='reuse',asset='rocking_chair',revision=revision('prop','rocking_chair')['revision'])
        with self.assertRaisesRegex(ValueError,'retire protected native assertions'):
            F.revise(self.root,self.gen(),draft,'Attempt to replace measured assembly with stock prop',replace_foundations=['assembly'])
    def test_enrollment_cannot_be_bypassed(self):
        from visual_asset_engine.construction import service
        with self.assertRaisesRegex(ValueError,'Complete progressive engineering'):service.build(self.root,'assembly/construction_request.json','final','premature')
        F.understanding(self.root,self.gen(),understanding(self.design));F.verify_task(self.root,'pf_understand',self.gen());v=F.previsualize(self.root,'animatic',self.gen());F.review_previs(self.root,self.gen(),previs_review(self.design,Path(v['path'])/'report.json'));r=F.advance(self.root,self.gen());self.assertFalse(r['kernel']['gates']['engineer']);self.assertIn('Compile all mandatory',r['missing_evidence']['pf_engineer']);F.enroll_craft(self.root,self.gen());C=F.C;C.record(self.root,'assembly',0,self.gen());register_capability_fixture(self.root);r=F.advance(self.root,self.gen());self.assertTrue(r['kernel']['gates']['engineer']);self.assertEqual(r['kernel']['subject_maturity']['assembly'],0);self.assertFalse(r['kernel']['gates']['manufacture']);s,g=K.load(self.root);self.assertEqual(set(s['contract']['craftsmanship']['plans']),{'assembly'});self.assertEqual(sum(c['kind']=='craftsmanship' for o in g['obligations'].values() for c in o['checks']),6);self.assertRaisesRegex(ValueError,'Intrinsic craftsmanship',N.publish,self.root,'assembly','fixture_v1',{'license':'fixture','source':'fixture','author':'fixture'},self.gen());self.assertFalse(r['kernel']['release_authorized'])


class SourceModesTests(unittest.TestCase):
    def setUp(self):mock_exploration(self)
    @classmethod
    def setUpClass(cls):
        import uuid
        from reference_engine.common import project
        cls.t=tempfile.TemporaryDirectory();cls.root=Path(cls.t.name);cls.name='progressive_test_'+uuid.uuid4().hex[:10];cls.ref=project(cls.name);cls.addClassCleanup(cls.t.cleanup);cls.addClassCleanup(shutil.rmtree,cls.ref,True)
        # Actual source video, audio, explicit source cut list and native reference analysis.
        video=cls.root/'source.mp4';subprocess.run(['ffmpeg','-v','error','-y','-f','lavfi','-i','color=blue:s=160x240:r=30:d=2','-f','lavfi','-i','color=red:s=160x240:r=30:d=2','-f','lavfi','-i','sine=frequency=440:sample_rate=48000:duration=4','-filter_complex','[0:v][1:v]concat=n=2:v=1:a=0[v]','-map','[v]','-map','2:a','-c:v','libx264','-threads','1','-pix_fmt','yuv420p','-c:a','aac',str(video)],check=True,capture_output=True);cuts=cls.root/'cuts.json';write(cuts,{'cuts':[60]});workflow.initialize(cls.name,'reference',video,cuts=cuts)
    def test_reference_animatic_audio_and_clock(self):
        from reference_engine.render import audio_hash
        src=D.source(self.ref);d=design(src);F.initialize(self.ref,d);F.understanding(self.ref,K.status(self.ref)["generation"],understanding(d));F.verify_task(self.ref,'pf_understand',K.status(self.ref)['generation']);v=F.previsualize(self.ref,'animatic',K.status(self.ref)['generation']);self.assertEqual(v['report']['video']['frames'],120);self.assertEqual(audio_hash(Path(v['path'])/'animatic.mp4'),audio_hash(self.ref/src['audio']['path']));F.review_previs(self.ref,K.status(self.ref)['generation'],previs_review(d,Path(v['path'])/'report.json'));register_capability_fixture(self.ref);self.assertTrue(F.advance(self.ref,K.status(self.ref)['generation'])['kernel']['gates']['engineer'])
        _,ctx,score=fixture('reference');ids=[b['shot_id'] for b in src['beats']];score['reference_characters']['mira']['evidence']=ids
        for row,i in zip(score['canon'],range(2)):row['evidence']=ids[i]
        score['source_token']=atelier.source_context(self.ref,src['clock'],catalog=ctx['catalog'])['source_token']
        with patch.object(atelier.inventory,'catalog',return_value=ctx['catalog']):N.apply(self.ref,score)
        # Original production evidence ledger stays in force. This is a synthetic review fixture.
        from production_engine import review
        r=K.read(review.template(self.ref));r['reviewer']='synthetic fixture';r['plan_sha256']='pending'
        for c in r['candidate_cuts']:c.update(decision='not_a_cut',notes='Synthetic source cut fixture')
        for s in r['shots']:
            for k,v in s['observations'].items():v.update(description='Synthetic fixture observation',confidence='not_applicable')
        F.review_direction(self.ref,K.status(self.ref)['generation'],{'reviewer':'fixture','remaining':[],'direction_sha256':digest(self.ref/'creative_direction.json'),'beats':[{'index':i,'observation':'Synthetic source staging fixture'} for i in range(2)],'timeline_observation':'Explicit synthetic source cut list','source_review':r});v=F.rehearse(self.ref,'native',K.status(self.ref)['generation']);self.assertEqual([b['frames'] for b in v['report']['beats']],[60,60]);F.authorize_preview(self.ref)
    def test_hybrid_locks_both_sources(self):
        with tempfile.TemporaryDirectory() as tmp:
            d=Path(tmp);script_fixture(d);r=K.read(self.ref/'reference.json');meta=K.read(d/'production.json');meta.update(mode='hybrid',visual_project=self.name,visual_sha256=r['sha256']);write(d/'production.json',meta);(d/'progressive_sources').mkdir();shutil.copyfile(self.ref/r['reference'],d/'progressive_sources/visual_reference.mp4');src=D.source(d);self.assertEqual(len(src['sources']),2);q=design(src);F.initialize(d,q);F.understanding(d,K.status(d)["generation"],understanding(q));F.verify_task(d,'pf_understand',K.status(d)['generation']);v=F.previsualize(d,'animatic',K.status(d)['generation']);self.assertEqual(v['report']['video']['frames'],96);F.review_previs(d,K.status(d)['generation'],previs_review(q,Path(v['path'])/'report.json'));register_capability_fixture(d);self.assertTrue(F.advance(d,K.status(d)['generation'])['kernel']['gates']['engineer']);(d/'progressive_sources/visual_reference.mp4').write_bytes(b'changed');self.assertTrue(K.status(d)['authority_error'])



if __name__=='__main__':unittest.main()
