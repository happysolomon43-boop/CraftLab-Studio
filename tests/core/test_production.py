import copy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import shutil
import numpy as np
from PIL import Image
from reference_engine.common import ROOT,B,write,read,run,digest
from production_engine import cache, evidence, workflow, inventory
from production_engine.verify import audit
from reference_engine import tracking

class LocalTests(unittest.TestCase):
    def test_cut_candidates_rank_and_exclude(self):
        from types import SimpleNamespace
        n=100;h=np.zeros(n);p=np.zeros(n);c=np.zeros(n)
        h[[20,40,60]]=1;p[[20,40,60]]=.5;c[[20,40,60]]=1
        tr=SimpleNamespace(hist_dist=h,pix_diff=p,changed=c,n=n,fps=30,times=np.arange(n)/30)
        self.assertEqual([r['source_frame'] for r in evidence.cut_candidates(tr,[40])],[20,60])
    def test_pixel_metrics(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'x.png';Image.new('RGB',(40,40),'white').save(p);m=evidence.metrics(p);self.assertEqual(m['bright_fraction'],1);self.assertEqual(m['luma_std'],0)
    def test_tracking_moving_texture_and_loss(self):
        rng=np.random.default_rng(42);patch_img=rng.integers(0,255,(55,55,3),dtype=np.uint8);frames=[]
        for i in range(8):
            f=np.zeros((180,240,3),np.uint8);f[40:95,30+i*3:85+i*3]=patch_img;frames.append((i,f))
        frames.extend((i,np.zeros((180,240,3),np.uint8)) for i in (8,9))
        t=list(tracking.track_frames(frames,[30/240,40/180,55/240,55/180]));self.assertEqual(t[7]['status'],'tracked');self.assertAlmostEqual(t[7]['box'][0],51/240,delta=.02);self.assertEqual(t[-1]['status'],'lost')
    def test_invalid_tracking_box(self):
        for box in ([-.1,0,.4,.4],[0,0,.01,.01],[0,0,1,2],[0,float('nan'),.5,.5]):
            with self.assertRaises(ValueError):tracking.box_pixels(box,240,180)
    def test_checkpoint_corruption_and_key(self):
        with tempfile.TemporaryDirectory() as d:
            d=Path(d);(d/'frames').mkdir();p=d/'frames/0001.png';Image.new('RGB',(32,32)).save(p);write(d/'cinematic_render_report.json',{'profile':'standard'})
            cache.seal(d,'abc',1);self.assertTrue(cache.reusable(d,'abc',1));self.assertFalse(cache.reusable(d,'other',1))
            p.write_bytes(b'corrupt');self.assertFalse(cache.reusable(d,'abc',1));p.unlink();self.assertFalse(cache.reusable(d,'abc',1))
    def test_checkpoint_report_changed(self):
        with tempfile.TemporaryDirectory() as d:
            d=Path(d);(d/'frames').mkdir();Image.new('RGB',(32,32)).save(d/'frames/1.png');write(d/'cinematic_render_report.json',{'ok':True});cache.seal(d,'k',1);write(d/'cinematic_render_report.json',{'ok':False});self.assertFalse(cache.reusable(d,'k',1))
    def test_cache_key_varies_by_quality_bake_renderer(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'b.json';write(p,{'a':1});k=cache.shot_key('s',p,'preview','90x160',16,'b');self.assertNotEqual(k,cache.shot_key('s',p,'final','90x160',16,'b'));self.assertNotEqual(k,cache.shot_key('s',p,'preview','90x160',16,'c'));write(p,{'a':2});self.assertNotEqual(k,cache.shot_key('s',p,'preview','90x160',16,'b'))
    def test_lock_prevents_concurrent_work_and_cleans(self):
        with tempfile.TemporaryDirectory() as d:
            with workflow.lock(d):
                with self.assertRaises(ValueError):
                    with workflow.lock(d):pass
            self.assertFalse((Path(d)/'.production_lock'/'owner.json').exists())
    def test_batch_duplicate_rejected(self):
        with self.assertRaises(ValueError):workflow.batch(["a","a"],"preview")
    def test_inventory_and_disk_budget(self):
        self.assertTrue(any(x['id']=='shelter_corridor_v1' for x in inventory.catalog('shelter')));self.assertEqual(workflow.disk_budget(ROOT,10,100,100)['uncompressed_estimate_bytes'],600000)

class ProjectTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp=tempfile.TemporaryDirectory();cls.work=Path(cls.tmp.name);cls.source=cls.work/'source.mp4';cls.name='test_production_ref';cls.d=B/'clips'/cls.name
        for name in (cls.name,'test_production_script','test_production_hybrid','test_production_hybrid_visual'):
            shutil.rmtree(B/'clips'/name,ignore_errors=True)
        run(['ffmpeg','-v','error','-y','-f','lavfi','-i','color=red:s=90x160:r=30:d=1','-f','lavfi','-i','color=blue:s=90x160:r=30:d=1','-f','lavfi','-i','sine=frequency=440:sample_rate=48000:duration=2','-filter_complex','[0:v][1:v]concat=n=2:v=1:a=0[v]','-map','[v]','-map','2:a','-c:v','libx264','-pix_fmt','yuv420p','-c:a','aac',cls.source])
        workflow.initialize(cls.name,'reference',cls.source);cls.meta=read(cls.d/'reference.json');cls.orig=read(cls.d/'reference_plan.json')
    @classmethod
    def tearDownClass(cls):
        for name in (cls.name,'test_production_script','test_production_hybrid','test_production_hybrid_visual'):shutil.rmtree(B/'clips'/name,ignore_errors=True)
        cls.tmp.cleanup()
    def setup_plan(self):
        d=self.d;p=copy.deepcopy(self.orig);p['timeline_review']={'approved':True,'notes':'Known synthetic cut at frame 30.'};p['cast']={'hero':'ben'};p['characters']={'hero':{'appearance':'test actor','evidence':['shot_001']}}
        for b in p['beats']:b.update(description='Synthetic solid colour test, place actor for integration.',set='baseplate',place={'hero':[0,0,0]},do=[],shots=[{'at':0,'on':'hero','size':'medium','height':'chest','az':0,'move':'hold','amount':0,'drift':0}],review={'visual':True,'notes':'Synthetic test fixture only.'})
        write(d/'reference_plan.json',p);r=read(audit.review_template(d));r['reviewer']='synthetic fixture';ev=read(d/'production_evidence/evidence.json')
        for c in r['candidate_cuts']:c.update(decision='not_a_cut',notes='Known synthetic fixture')
        for s,m in zip(r['shots'],self.meta['shots']):
            for k,o in s['observations'].items():o.update(description='Synthetic test evidence',confidence='approximate',evidence=[m['evidence'][0]['path']],approximation='Not a real visual match')
        write(d/'production_review.json',r);return p
    def test_evidence_audio_and_hashes(self):
        e=read(self.d/'production_evidence/evidence.json');self.assertEqual(len(e['shots']),2);self.assertGreaterEqual(len(e['audio_levels']),20);self.assertTrue(all(digest(self.d/f)==h for f,h in e['image_hashes'].items()))
    def test_incomplete_review_rejected(self):
        self.setup_plan();r=read(audit.review_template(self.d));write(self.d/'production_review.json',r)
        with self.assertRaises(ValueError):audit.review_validate(self.d)
    def test_review_invalid_after_plan_edit(self):
        p=self.setup_plan();audit.review_validate(self.d);p['beats'][0]['description']='changed';write(self.d/'reference_plan.json',p)
        with self.assertRaisesRegex(ValueError,'stale'):audit.review_validate(self.d)
    def test_review_invalid_after_evidence_edit(self):
        self.setup_plan();f=self.d/self.meta['shots'][0]['evidence'][0]['path'];data=f.read_bytes()
        try:
            f.write_bytes(data+b'x')
            with self.assertRaisesRegex(ValueError,'Evidence image changed'):audit.review_validate(self.d)
        finally:f.write_bytes(data)
    def test_review_invalid_unknown_without_treatment(self):
        self.setup_plan();r=read(self.d/'production_review.json');r['shots'][0]['observations']['camera']['approximation']='';write(self.d/'production_review.json',r)
        with self.assertRaisesRegex(ValueError,'state treatment'):audit.review_validate(self.d)
    def test_script_exact_text_and_hybrid(self):
        s=self.work/'script.txt';s.write_text('Hello, world!\nGoodbye.\n',encoding='utf8')
        d=workflow.initialize('test_production_script','script',s);self.assertEqual(digest(s),digest(d/'original_script.txt'));self.assertEqual(workflow.mode(d),'script')
        p=read(d/'plan.json');p['beats'][0]['text']='Changed.';write(d/'plan.json',p)
        with self.assertRaisesRegex(ValueError,'Plan narration differs'):workflow.script_check(d,False)
        h=workflow.initialize('test_production_hybrid','hybrid',s,self.source);self.assertEqual(workflow.mode(h),'hybrid');cfg=read(h/'production.json');self.assertEqual(cfg['visual_sha256'],digest(self.source));self.assertFalse((h/'original_audio.mka').exists())
    def test_script_native_workflow_with_standin_blender(self):
        """Runs actual native staging/render orchestration, post-production and audio mix. Blender is a test double."""
        import os,sys
        if os.name!='posix':self.skipTest('Executable test double uses a POSIX shebang')
        name='test_production_native';d=B/'clips'/name;shutil.rmtree(d,ignore_errors=True)
        script=self.work/'native_script.txt';script.write_text('Hello.',encoding='utf8')
        fake=self.work/'blender-test-double';fake.write_text('#!'+sys.executable+'\n'+"""import sys,json
from pathlib import Path
from PIL import Image,ImageDraw
args=sys.argv;idx=args.index('--');b=json.loads(Path(args[idx+1]).read_text());f=Path(args[idx+2]);f.mkdir(parents=True,exist_ok=True);res=list(map(int,args[args.index('--res')+1].split('x')))
for i in range(len(b['frames'])):
    im=Image.new('RGB',tuple(res),(40,70,120));ImageDraw.Draw(im).rectangle((res[0]//4,res[1]//4,3*res[0]//4,3*res[1]//4),fill=(220,150,80));im.save(f/f'{i+1:04d}.png')
(f.parent/'cinematic_render_report.json').write_text(json.dumps({'vignette':0,'standin':True}))
print('RENDERED')
""");fake.chmod(0o755)
        try:
            workflow.initialize(name,'script',script);p=read(d/'plan.json');p['cast']={'hero':'ben'};p['beats'][0].update(set='baseplate',place={'hero':[0,0,0]},do=[],life=[0,0],shots=[{'at':0,'on':'hero','size':'medium','height':'chest','az':0,'move':'hold','amount':0,'drift':0}],review={'visual':True,'notes':'Synthetic test fixture only.'});write(d/'plan.json',p)
            run(['ffmpeg','-v','error','-y','-f','lavfi','-i','sine=frequency=440:sample_rate=48000:duration=1',d/'audio/vo.wav']);write(d/'timings.json',{'words':['Hello.'],'times':[[0,0.8]],'duration':1.0})
            write(d/'cinematic.json',{'version':1,'defaults':{'profile':'standard','preview_resolution':'90x160','final_resolution':'90x160'},'shots':{}})
            with patch.dict(os.environ,{'BLENDER':str(fake)}):
                self.assertFalse(workflow.validate(d)['release_authorized'])
                for q in ('preview','final'):
                    with self.assertRaises(ValueError):workflow.render(d,q)
                self.assertFalse((d/'out.mp4').exists())
        finally:shutil.rmtree(d,ignore_errors=True)
    def test_real_decode_audit(self):
        r=audit.video_report(self.source);self.assertEqual(r['frames'],60);self.assertEqual(r['fps'],'30');self.assertTrue(r['audio_present'])
    def test_reference_workflow_resume_approval_release(self):
        """Native bake, actual encoding and mux; stand-in frames only. Not a visual Blender test."""
        import reference_engine.render as renderer
        from cinematic_engine import config
        self.setup_plan();d=self.d;write(d/'cinematic.json',{'version':1,'defaults':{'profile':'cinematic','preview_resolution':'90x160','final_resolution':'90x160'},'shots':{}})
        invocations=[]
        def standin(cmd,**kw):
            if str(cmd[0])!='TEST_BLENDER':return run(cmd,**kw)
            i=cmd.index('--');b=read(cmd[i+1]);fd=Path(cmd[i+2]);q=cmd[cmd.index('--quality')+1];res=list(map(int,cmd[cmd.index('--res')+1].split('x')));samples=int(cmd[cmd.index('--samples')+1]);cfg=config.resolve(b['cinematic']);job=config.plan(cfg,q,samples,.5);invocations.append((fd.parent.name,q))
            for j in range(len(b['frames'])):Image.new('RGB',res,(60,90,120)).save(fd/f'{j+1:04d}.png')
            write(fd.parent/'cinematic_render_report.json',dict(profile=cfg['profile'],backend=job['backend'],samples=job['samples'],resolution=res,fps=b['fps'],quality=q,vignette=job['grade']['vignette'],standin=True))
        try:
            with patch('settings.blender_exe',return_value='TEST_BLENDER'),patch.object(cache,'renderer_identity',return_value=['test-only']),patch.object(renderer,'run',side_effect=standin):
                for q in ('preview','final'):
                    with self.assertRaises(ValueError):workflow.render(d,q,resume=True)
                self.assertEqual(invocations,[])
                rp=d/'test_review.json';write(rp,{'approved':True,'reviewer':'fixture'})
                for fn in (workflow.approve,workflow.release):
                    with self.assertRaises(ValueError):fn(d,rp)
                self.assertNotEqual(workflow.status(d)['stage'],'released')
        finally:(d/'cinematic.json').unlink(missing_ok=True)

_ADAPTER_SNAP = None


def setUpModule():
    global _ADAPTER_SNAP
    from production_engine.inventory import ADAPTER_REGISTRY
    from roblox_adapter import register_adapter
    _ADAPTER_SNAP = ADAPTER_REGISTRY.snapshot()
    register_adapter(ADAPTER_REGISTRY)


def tearDownModule():
    if _ADAPTER_SNAP is not None:
        from production_engine.inventory import ADAPTER_REGISTRY
        ADAPTER_REGISTRY.restore(_ADAPTER_SNAP)

if __name__=='__main__':unittest.main()
