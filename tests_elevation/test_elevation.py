"""Contract tests with real encoded comparison media; native rendering is explicitly mocked.
These fixtures are not production reviews or Blender certification."""
import copy, shutil, subprocess, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
from production_engine import elevation as E, kernel as K, progressive as F, progressive_native as N, progressive_design as D
from reference_engine.common import write,digest
from tests_progressive.test_progressive import script_fixture,design


def critique_doc(d,cid='first',heat=1):
    return {'art_direction':{k:{'status':'satisfies','observation':'Synthetic fixture direction review for '+k} for k in d['art_direction']},'candidate':cid,'reviewer':'independent fixture reviewer','source_audit':{'method':'Fixture coverage rescan','sources':{'primary':'Synthetic source only'},'beats':[{'index':b['index'],'observation':'Fixture coverage','requirements':list(b['requirements']),'gaps':[]} for b in d['beats']]},'beats':[{'index':b['index'],'heat':heat,'heat_reason':'Test heat','axes':{axis:{'critic':critic,'score':4,'frames':F._frames(b['shots'][0]['interval'][0],b['shots'][-1]['interval'][1]),'observation':'Synthetic observation','opportunity_scan':'Synthetic opportunity assessment','findings':[]} for critic,axes in E.CRITICS.items() for axis in axes}} for b in d['beats']],'findings':[],'restraint':'Fixture restraint','playback':'Fixture playback','audio_review':'verified_by_listening'}


def finding(r,kind='opportunity',severity='optional',fid='f1'):
    f={'id':fid,'kind':kind,'severity':severity,'axis':'story','cause':'source' if kind=='coverage' else 'camera','interval':[0,48],'requirements':['beat_0'] if kind!='coverage' else [],'frames':[0,24,47],'observation':'Synthetic visible gap','proposed_action':'Fixture corrective action'};r['findings'].append(f);r['beats'][0]['axes']['story']['findings'].append(fid)
    if kind=='coverage':r['source_audit']['beats'][0]['gaps'].append(fid)
    return f


class CritiqueTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.t=tempfile.TemporaryDirectory();cls.root=Path(cls.t.name);script_fixture(cls.root);cls.d=design(D.source(cls.root));cls.c={'id':'first','design':cls.d,'audio':'hash'}
    @classmethod
    def tearDownClass(cls):cls.t.cleanup()
    def setUp(self):self.r=critique_doc(self.d)
    def check(self):return E.validate_critique(self.r,self.c,'primary reviewer')
    def reject(self,pattern):
        with self.assertRaisesRegex(ValueError,pattern):self.check()
    def test_all_axes(self):self.assertEqual(set(self.check()['0']),set(E.AXES));self.assertEqual(len(E.CRITICS),7)
    def test_distinct_reviewer(self):self.r['reviewer']='primary reviewer';self.reject('distinct reviewer')
    def test_audio(self):self.r['audio_review']='machine_verified_only';self.reject('sound')
    def test_source_missing(self):self.r['source_audit']['sources']={};self.reject('Source coverage')
    def test_beat_missing(self):self.r['beats'].pop();self.reject('every beat')
    def test_coverage_missing(self):self.r['source_audit']['beats'][0]['requirements'].pop();self.reject('exact beat coverage')
    def test_axis_missing(self):self.r['beats'][0]['axes'].pop('sound');self.reject('twelve')
    def test_wrong_critic(self):self.r['beats'][0]['axes']['sound']['critic']='acting_coach';self.reject('critic')
    def test_blank_positive_assessment(self):self.r['beats'][0]['axes']['sound']['opportunity_scan']='';self.reject('refinement')
    def test_invalid_frame(self):self.r['beats'][0]['axes']['sound']['frames']=[100];self.reject('interval')
    def test_low_floor_needs_defect(self):self.r['beats'][0]['axes']['story']['score']=2;self.reject('Below-floor')
    def test_heat_raises_floor(self):self.r['beats'][0]['heat']=3;self.assertEqual(self.check()['0']['camera']['floor'],4)
    def test_defect_cannot_optional(self):finding(self.r,'defect');self.reject('cannot be optional')
    def test_finding_unreferenced(self):finding(self.r);self.r['beats'][0]['axes']['story']['findings']=[];self.reject('Unreferenced')
    def test_coverage_routes_source(self):finding(self.r,'coverage','major')['cause']='camera';self.reject('source interpretation')
    def test_unknown_requirement(self):finding(self.r)['requirements']=['absent'];self.reject('Unknown finding')
    def test_coverage_finding(self):finding(self.r,'coverage','major');self.check()
    def test_valid_defect(self):finding(self.r,'defect','major');self.r['beats'][0]['axes']['story']['score']=2;self.assertEqual(self.check()['0']['story']['score'],2)


@unittest.skipUnless(shutil.which('ffmpeg'),'FFmpeg unavailable')
class CandidateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp=tempfile.TemporaryDirectory();cls.media=Path(cls.tmp.name)
        for color in ('red','blue'):
            subprocess.run(['ffmpeg','-v','error','-y','-f','lavfi','-i',f'color={color}:s=90x160:r=24:d=4','-f','lavfi','-i','sine=frequency=440:sample_rate=48000:duration=4','-c:v','libx264','-threads','1','-pix_fmt','yuv420p','-c:a','aac',str(cls.media/(color+'.mp4'))],check=True,capture_output=True)
    @classmethod
    def tearDownClass(cls):cls.tmp.cleanup()
    def setUp(self):
        self.tmp2=tempfile.TemporaryDirectory();self.addCleanup(self.tmp2.cleanup);self.root=Path(self.tmp2.name);script_fixture(self.root);self.d=design(D.source(self.root));F.initialize(self.root,self.d)
        # Mock only the downstream native proof boundary. All snapshot, registered event,
        # decoded picture/audio comparison and review logic is real.
        def start(obj,name,fn):p=patch.object(obj,name,side_effect=fn);p.start();self.addCleanup(p.stop)
        start(K,'_view',lambda *a,**kw:{'gates':{'realize':True}})
        start(F,'_native_review',self.native_review)
        start(N,'verify_preview',self.verify_preview)
        start(N,'preview_fingerprint',self.fingerprint)
        start(F,'_direction',lambda root,s: F._artifact(root,s,'progressive_direction_review'))
        start(N,'verify_rehearsal',lambda root,s,**kw: ({},N.last_event(s,'progressive_rehearsal')))
        self.prepare('red','a');E.capture(self.root,'first',self.gen())
    def gen(self):return K.load(self.root)[0]['generation']
    def fingerprint(self,root,s):return {'signature':digest(root/'plan.json'),'video_sha256':digest(root/'preview.mp4')}
    def verify_preview(self,root,s):
        e=N.last_event(s,'progressive_preview');p=K.safe_file(root,e['report']);self.assertEqual(digest(p),e['report_sha256']);d=K.read(p);K.need(d['fingerprint']==self.fingerprint(root,s),'Fixture preview stale');return d,e
    def native_review(self,root,s):
        r,e=F._artifact(root,s,'progressive_preview_review');d,p=self.verify_preview(root,s);K.need(r['report_sha256']==p['report_sha256'],'Fixture review stale');return r,e,p
    def prepare(self,color,tag):
        root=self.root;shutil.copyfile(self.media/(color+'.mp4'),root/'preview.mp4');p=K.read(root/'plan.json');p['fixture_variation']=tag;p['beats'][0]['shots']=[{'az':0 if tag=='a' else 30}];write(root/'plan.json',p);write(root/'creative_direction.json',{'fixture':tag});write(root/'script_preview_manifest.json',{'fixture':tag});write(root/'creative_review/preview/report.json',{'fixture':tag});write(root/'progressive/synthetic_sample.png',{'fixture':tag})
        s,g=K.load(root);F._register(root,s,'progressive_direction_review',root/'progressive/reviews/direction.json',{'fixture':tag});K._event(s,'progressive_rehearsal',report='fixture',report_sha256='a'*64);K._save(root,s)
        report=root/'progressive/synthetic_preview.json';write(report,{'fingerprint':self.fingerprint(root,s),'audit':{'audio_present':True},'samples':{'0':{'file':'progressive/synthetic_sample.png','sha256':digest(root/'progressive/synthetic_sample.png')}}});K._event(s,'progressive_preview',report=report.relative_to(root).as_posix(),report_sha256=digest(report));K._save(root,s);F._register(root,s,'progressive_preview_review',root/'progressive/reviews/preview.json',{'reviewer':'primary reviewer','report_sha256':digest(report)})
    def crit(self,cid='first',kind=None,severity='optional'):
        r=critique_doc(self.d,cid)
        if kind:finding(r,kind,severity)
        return E.critique(self.root,self.gen(),r)
    def resolution(self,cid='first',disp='improved',**kw):return {'finding':'f1','candidate':cid,'disposition':disp,'observation':'Synthetic comparison','regression_review':'Synthetic regression check','requirements':['beat_0'],**kw}
    def test_current_archive_proof(self):self.crit();self.assertEqual(E.proof(self.root,K.load(self.root)[0])['candidate'],'first')
    def test_missing_critique(self):
        with self.assertRaisesRegex(ValueError,'Independent source audit'):E.proof(self.root,K.load(self.root)[0])
    def test_duplicate_candidate(self):
        with self.assertRaisesRegex(ValueError,'already exists'):E.capture(self.root,'first',self.gen())
    def test_archive_tamper(self):
        (self.root/'progressive/elevation/candidates/first/film.mp4').write_bytes(b'altered')
        with self.assertRaisesRegex(ValueError,'artifact changed'):E.candidate(self.root,K.load(self.root)[0],'first')
    def test_unregistered_candidate(self):
        with self.assertRaisesRegex(ValueError,'Unregistered'):E.candidate(self.root,K.load(self.root)[0],'ghost')
    def test_actual_picture_difference(self):
        self.prepare('blue','b');E.capture(self.root,'second',self.gen());s=K.load(self.root)[0];a=E.candidate(self.root,s,'first')[0];b=E.candidate(self.root,s,'second')[0];self.assertNotEqual(a['pixels'],b['pixels']);self.assertNotEqual(a['fingerprint']['signature'],b['fingerprint']['signature'])
    def test_frontier_blocks(self):
        self.crit(kind='opportunity')
        with self.assertRaisesRegex(ValueError,'Unresolved refinement'):E.proof(self.root,K.load(self.root)[0])
    def test_no_same_candidate_improvement(self):
        self.crit(kind='opportunity')
        with self.assertRaisesRegex(ValueError,'different decoded'):E.resolve(self.root,self.gen(),self.resolution())
    def test_unchanged_pixels_rejected(self):
        self.crit(kind='opportunity');self.prepare('red','b');E.capture(self.root,'second',self.gen())
        with self.assertRaisesRegex(ValueError,'different decoded'):E.resolve(self.root,self.gen(),self.resolution('second'))
    def test_unchanged_inputs_rejected(self):
        self.crit(kind='opportunity');self.prepare('blue','a');E.capture(self.root,'second',self.gen())
        with self.assertRaisesRegex(ValueError,'changed production inputs'):E.resolve(self.root,self.gen(),self.resolution('second'))
    def test_corrected_defect(self):
        self.crit(kind='defect',severity='major');self.prepare('blue','b');E.capture(self.root,'second',self.gen());self.crit('second');E.resolve(self.root,self.gen(),self.resolution('second','corrected'));self.assertEqual(E.proof(self.root,K.load(self.root)[0])['candidate'],'second')
    def test_defect_cannot_defer(self):
        self.crit(kind='defect',severity='major')
        with self.assertRaisesRegex(ValueError,'must be corrected'):E.resolve(self.root,self.gen(),self.resolution(disp='resource_limited'))
    def test_resource_limited_explicit(self):
        self.crit(kind='opportunity');E.resolve(self.root,self.gen(),self.resolution(disp='resource_limited',constraint={'kind':'scope','reference':self.d['scope'],'observation':'Fixture resource boundary'}));self.assertEqual(E.proof(self.root,K.load(self.root)[0])['resource_limited'],['f1'])
    def test_stale_critique(self):
        self.crit();self.prepare('blue','b')
        with self.assertRaisesRegex(ValueError,'not the current'):E.proof(self.root,K.load(self.root)[0])
    def test_restore_and_rejected_experiment(self):
        self.crit(kind='opportunity');self.prepare('blue','b');E.capture(self.root,'second',self.gen());E.restore(self.root,'first',self.gen());E.resolve(self.root,self.gen(),self.resolution(disp='disproven',experiment='second'));self.assertEqual(E.proof(self.root,K.load(self.root)[0])['candidate'],'first');self.assertEqual(digest(self.root/'preview.mp4'),digest(self.media/'red.mp4'))
    def test_rejected_experiment_cannot_replace_baseline(self):
        self.crit(kind='opportunity');self.prepare('blue','b');E.capture(self.root,'second',self.gen())
        with self.assertRaisesRegex(ValueError,'preserve the previous'):E.resolve(self.root,self.gen(),self.resolution('second','disproven',experiment='second'))
    def test_coverage_requires_new_requirement(self):
        self.crit(kind='coverage',severity='major');self.prepare('blue','b');E.capture(self.root,'second',self.gen())
        with self.assertRaisesRegex(ValueError,'previously missing'):E.resolve(self.root,self.gen(),self.resolution('second','corrected'))
    def attempt(self,cid,outcome='unchanged'):
        return E.review_attempt(self.root,self.gen(),{'finding':'f1','experiment':cid,'outcome':outcome,'observation':'The fixture demonstrates no useful improvement','next_action':'Investigate a different relevant artistic control'})
    def test_attempt_requires_decoded_gain_for_improved(self):
        self.crit(kind='defect',severity='major');self.prepare('red','b');E.capture(self.root,'second',self.gen())
        with self.assertRaisesRegex(ValueError,'Identical decoded'):self.attempt('second','improved')
        a=self.attempt('second');self.assertTrue(a['methodology_escalation_required']);self.assertEqual(E.status(self.root)['pending_attempt_reviews'],[])
    def test_pending_attempt_blocks_repeated_capture(self):
        self.crit(kind='defect',severity='major');self.prepare('blue','b');E.capture(self.root,'second',self.gen());self.assertEqual(E.status(self.root)['pending_attempt_reviews'],[{'finding':'f1','experiment':'second'}]);self.prepare('red','a')
        with self.assertRaisesRegex(ValueError,'previous relevant'):E.capture(self.root,'third',self.gen())
    def test_repeating_same_control_does_not_escalate(self):
        self.crit(kind='defect',severity='major');self.prepare('red','b');E.capture(self.root,'second',self.gen());self.attempt('second');self.prepare('blue','b');E.capture(self.root,'third',self.gen())
        with self.assertRaisesRegex(ValueError,'Stagnant methodology'):self.attempt('third','improved')
        with self.assertRaisesRegex(ValueError,'reviewed improvement'):E.resolve(self.root,self.gen(),self.resolution('third','corrected'))
        self.assertTrue(self.attempt('third','unchanged')['repeat_without_escalation']);self.assertEqual(E.status(self.root)['pending_attempt_reviews'],[])
    def test_distinct_control_can_resolve_stagnation(self):
        self.crit(kind='defect',severity='major');self.prepare('red','b');E.capture(self.root,'second',self.gen());self.attempt('second');self.prepare('blue','b');plan=K.read(self.root/'plan.json');plan['beats'][0]['shots'][0]['fov']=40;write(self.root/'plan.json',plan)
        # Refresh the synthetic native-review fixture after the second control change.
        report=self.root/'progressive/synthetic_preview.json';r=K.read(report);r['fingerprint']=self.fingerprint(self.root,K.load(self.root)[0]);write(report,r);s,g=K.load(self.root);K._event(s,'progressive_preview',report=report.relative_to(self.root).as_posix(),report_sha256=digest(report));K._save(self.root,s);F._register(self.root,s,'progressive_preview_review',self.root/'progressive/reviews/preview.json',{'reviewer':'primary reviewer','report_sha256':digest(report)})
        E.capture(self.root,'third',self.gen());self.attempt('third','improved');self.crit('third');E.resolve(self.root,self.gen(),self.resolution('third','corrected'));self.assertEqual(E.proof(self.root,K.load(self.root)[0])['candidate'],'third')
    def test_source_audit_ids(self):
        r=critique_doc(self.d);r['source_audit']['sources']={'made_up':'Fixture'}
        with self.assertRaisesRegex(ValueError,'every protected source'):E.critique(self.root,self.gen(),r)
    def test_duplicate_finding(self):
        self.crit(kind='opportunity')
        with self.assertRaisesRegex(ValueError,'fresh finding'):self.crit(kind='opportunity')
    def test_finding_revalidation_required(self):
        self.crit(kind='opportunity');E.resolve(self.root,self.gen(),self.resolution(disp='resource_limited',constraint={'kind':'scope','reference':self.d['scope'],'observation':'Fixture'}));self.prepare('blue','b');E.capture(self.root,'second',self.gen());self.crit('second')
        with self.assertRaisesRegex(ValueError,'revalidation'):E.proof(self.root,K.load(self.root)[0])

if __name__=='__main__':unittest.main()
