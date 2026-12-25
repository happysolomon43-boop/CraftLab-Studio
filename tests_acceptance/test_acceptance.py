"""Acceptance and bypass tests. Native render evidence is mocked where explicitly noted."""
import copy,os,shutil,subprocess,sys,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from reference_engine.common import ROOT,write,digest
from production_engine import acceptance as A, elevation as E, kernel as K, progressive as F, progressive_native as N, progressive_design as D, workflow, coordination as C, coordination_worker as W
from tests_progressive.test_progressive import script_fixture,design
from director_engine.creative import review

class SealTests(unittest.TestCase):
    def setUp(self):
        self.t=tempfile.TemporaryDirectory();self.addCleanup(self.t.cleanup);self.root=Path(self.t.name);(self.root/'script.txt').write_text('Fixture.');write(self.root/'release.json',{'approved':True});write(self.root/'review.json',{'approved':True});write(self.root/'script_approval.json',{'approved':True});(self.root/'out.mp4').write_bytes(b'not a movie')
    def test_unenrolled_status(self):self.assertEqual(workflow.status(self.root)['stage'],'understand');self.assertFalse(workflow.status(self.root)['release_authorized'])
    def test_unenrolled_preview(self):
        with self.assertRaisesRegex(ValueError,'No enrolled'):workflow.render(self.root,'preview')
    def test_unenrolled_final(self):
        with self.assertRaisesRegex(ValueError,'No enrolled'):workflow.render(self.root,'final')
    def test_unenrolled_verify(self):
        with self.assertRaisesRegex(ValueError,'No enrolled'):workflow.verify(self.root)
    def test_unenrolled_approval(self):
        with self.assertRaisesRegex(ValueError,'No enrolled'):workflow.approve(self.root,self.root/'review.json')
    def test_unenrolled_release(self):
        with self.assertRaisesRegex(ValueError,'No enrolled'):workflow.release(self.root,self.root/'review.json')
    def test_reference_wrappers(self):
        from reference_engine import render
        for q in ('preview','final'):
            with self.assertRaises(ValueError):render.render(self.root,q)
        with self.assertRaises(ValueError):render.approve(self.root,self.root/'review.json')
    def test_reference_worker(self):
        from reference_engine import render
        with self.assertRaisesRegex(ValueError,'authorization'):render._render_native(self.root,'preview')
    def test_script_worker(self):
        r=subprocess.run([sys.executable,str(ROOT/'bounce/tools/story_render.py'),str(self.root),'--quality','preview','--output',str(self.root/'.script_preview_candidate.mp4')],capture_output=True,text=True,env={k:v for k,v in os.environ.items() if k!=A.ENV});self.assertNotEqual(r.returncode,0);self.assertIn('controller authorization',r.stderr);self.assertFalse((self.root/'.script_preview_candidate.mp4').exists())
    def test_retired_coordinator_entrypoints(self):
        for fn in (C.start,C.ingest,C.make_request,C.submit,C.amend,C.main):
            with self.assertRaises(ValueError):fn()
    def test_worker_approval_operations_refused(self):
        for op in ('direction_review','preflight_stills','preview_selection','preview','final','preview_quality','final_quality','preview_review','final_review'):
            with self.assertRaisesRegex(ValueError,'production controller'):W.run_task({},self.root,{'operation':op})
    def test_public_commands(self):
        p=subprocess.run([sys.executable,str(ROOT/'production_studio.py'),'--help'],capture_output=True,text=True,check=True);self.assertIn('previsualize',p.stdout);self.assertIn('review-final',p.stdout)
        for cmd in ('coordinate','kernel','progressive','approve'):
            p=subprocess.run([sys.executable,str(ROOT/'production_studio.py'),cmd,'--help'],capture_output=True,text=True);self.assertNotEqual(p.returncode,0)
    def test_direct_launchers(self):
        for name in ('make_video.py','recreate_video.py'):
            p=subprocess.run([sys.executable,str(ROOT/name),'final','missing_fixture'],capture_output=True,text=True);self.assertNotEqual(p.returncode,0);self.assertIn('invalid choice',p.stderr)

class RegisteredContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base=tempfile.TemporaryDirectory();cls.basepath=Path(cls.base.name);script_fixture(cls.basepath);cls.d=design(D.source(cls.basepath));F.initialize(cls.basepath,cls.d)
    @classmethod
    def tearDownClass(cls):cls.base.cleanup()
    def setUp(self):
        self.t=tempfile.TemporaryDirectory();self.addCleanup(self.t.cleanup);self.root=Path(self.t.name);shutil.copytree(self.basepath,self.root,dirs_exist_ok=True);self.s=K.load(self.root)[0]
    def test_early_final_rejected(self):
        with self.assertRaisesRegex(ValueError,'elevation'):A.authorize_final(self.root)
    def test_early_preview_rejected(self):
        with self.assertRaisesRegex(ValueError,'previsualization'):F.authorize_preview(self.root)
    def test_early_release_rejected(self):
        with self.assertRaises(ValueError):A.release(self.root,self.s['generation'])
    def test_no_worker_permit(self):
        with self.assertRaises(ValueError):A.require_worker(self.root,'preview','a'*64)
    def test_permit_only_with_lock(self):
        with patch.object(F,'authorize_preview',return_value=self.s):
            with self.assertRaises(ValueError):
                with A.worker_permit(self.root,'preview',self.s):pass
    def test_permit_wrong_generation(self):
        with patch.object(F,'authorize_preview',return_value={**self.s,'generation':self.s['generation']+1}),K.locked(self.root):
            with self.assertRaisesRegex(ValueError,'Stale'):
                with A.worker_permit(self.root,'preview',self.s):pass
    def test_permit_lifetime_and_quality(self):
        with patch.object(F,'authorize_preview',return_value=self.s),K.locked(self.root):
            with A.worker_permit(self.root,'preview',self.s) as token:
                self.assertTrue(A.require_worker(self.root,'preview',token))
                for q,t in [('final',token),('preview','b'*64)]:
                    with self.assertRaises(ValueError):A.require_worker(self.root,q,t)
            self.assertFalse((self.root/'.production_lock'/A.PERMIT).exists())
            with self.assertRaises(ValueError):A.require_worker(self.root,'preview',token)
    def test_permit_actual_child(self):
        with patch.object(F,'authorize_preview',return_value=self.s),K.locked(self.root):
            with A.worker_permit(self.root,'preview',self.s) as token:
                cmd=[sys.executable,'-c','from production_engine.acceptance import require_worker; import sys; assert require_worker(sys.argv[1],"preview",sys.argv[2],child=True)',str(self.root),token];p=subprocess.run(cmd,cwd=ROOT,capture_output=True,text=True);self.assertEqual(p.returncode,0,p.stderr)
    def test_permit_revoked_after_exception(self):
        with patch.object(F,'authorize_preview',return_value=self.s),K.locked(self.root):
            with self.assertRaises(RuntimeError):
                with A.worker_permit(self.root,'preview',self.s):raise RuntimeError('fixture interrupted')
            self.assertFalse((self.root/'.production_lock'/A.PERMIT).exists())
    def test_runtime_changed(self):
        with patch.object(K,'_view',return_value={'gates':{'elevate':True}}),patch.object(F,'authorize_preview',return_value=self.s),patch.object(N,'verify_preview',return_value=({'runtime':'A'},{})),patch.object(A,'runtime_identity',return_value='B'):
            with self.assertRaisesRegex(ValueError,'runtime changed'):A.authorize_final(self.root)

class FinalReviewTests(RegisteredContractTests):
    # Inherited seal/permit tests use the same fixture; these tests exercise actual
    # final observation rules with a mocked native verified-report boundary.
    def setUp(self):
        super().setUp();self.data={'audit':{'audio_present':True,'size':[1080,1920]},'flags':[{'frame':3}]};self.event={'report_sha256':'a'*64};self.shots=[{'id':sh['id'],'start_frame':sh['interval'][0],'end_frame':sh['interval'][1],'samples':F._frames(*sh['interval'])} for b in self.d['beats'] for sh in b['shots']];self.report={'shots':self.shots};self.score={str(b['index']):{axis:{'score':3,'floor':3} for axis in E.AXES} for b in self.d['beats']}
        p=patch.object(review,'verified_report',return_value=self.report);p.start();self.addCleanup(p.stop)
        p=patch.object(E,'_read',return_value={'scores':self.score});p.start();self.addCleanup(p.stop)
        rows=lambda items:{x['id']:{'observation':'Fixture observation','frames':F._frames(*x['interval'])} for x in items};self.r={'art_direction':{k:{'status':'satisfies','observation':'Synthetic fixture direction review for '+k} for k in self.d['art_direction']},'reviewer':'Fixture','remaining':[],'report_sha256':'a'*64,'audio_review':'verified_by_listening','continuous_playback_review':'Fixture playback','shots':{x['id']:{'decision':'accepted','frames':x['samples'],'observation':'Fixture','performance':'Fixture','continuity':'Fixture','sound':'Fixture','revision':''} for x in self.shots},'requirements':rows(self.d['requirements']),'instances':rows(self.d['instances']),'flag_reviews':{'3':'Fixture observation'},'quality_axes':{str(b['index']):{axis:{'score':3,'frames':F._frames(b['shots'][0]['interval'][0],b['shots'][-1]['interval'][1]),'observation':'Fixture'} for axis in E.AXES} for b in self.d['beats']}}
    def check(self):return A._review(self.root,self.s,self.r,self.data,self.event)
    def reject(self,pattern):
        with self.assertRaisesRegex(ValueError,pattern):self.check()
    def test_complete_final_review(self):self.assertTrue(self.check())
    def test_final_output_mismatch(self):self.r['report_sha256']='b'*64;self.reject('another output')
    def test_final_missing_shot(self):self.r['shots'].pop('shot_0');self.reject('every final shot')
    def test_final_missing_sample(self):self.r['shots']['shot_0']['frames']=[0];self.reject('every sampled frame')
    def test_final_audio(self):self.r['audio_review']='machine_verified_only';self.reject('listening')
    def test_final_flags(self):self.r['flag_reviews']={};self.reject('every final flagged')
    def test_final_regression(self):self.r['quality_axes']['0']['camera']['score']=2;self.reject('regresses')
    def test_final_missing_axis(self):self.r['quality_axes']['0'].pop('camera');self.reject('twelve')
    def test_final_missing_requirement(self):self.r['requirements'].pop('beat_0');self.reject('requirements')
    def test_final_wrong_frame(self):self.r['quality_axes']['0']['camera']['frames']=[96];self.reject('interval')

if __name__=='__main__':unittest.main()
