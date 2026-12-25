import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from reference_engine.common import ROOT, B, write, read, digest, run
from reference_engine.analyze import analyze
from reference_engine.runtime import load_clip
from reference_engine.render import mux, audio_hash, probe, video_stream
from reference_engine.validate import validate
from reference_engine.wardrobe import build_character,ASSETS

class Integration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp=tempfile.TemporaryDirectory(); cls.work=Path(cls.tmp.name); cls.name='test_bridge_synthetic'; cls.d=B/'clips'/cls.name
        if cls.d.exists(): shutil.rmtree(cls.d)
        cls.src=cls.work/'source.mp4'
        run(['ffmpeg','-v','error','-y','-f','lavfi','-i','color=red:s=180x320:r=30:d=1','-f','lavfi','-i','color=blue:s=180x320:r=30:d=1','-f','lavfi','-i','sine=frequency=440:sample_rate=48000:duration=2','-filter_complex','[0:v][1:v]concat=n=2:v=1:a=0[v]','-map','[v]','-map','2:a','-c:v','libx264','-pix_fmt','yuv420p','-c:a','aac',cls.src])
        analyze(cls.src,cls.name)
        cls.original=read(cls.d/'reference_plan.json')
    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.d,ignore_errors=True); shutil.rmtree(ASSETS/'test_bridge_wardrobe',ignore_errors=True); cls.tmp.cleanup()
    def plan(self):
        import copy
        p=copy.deepcopy(self.original)
        p['timeline_review']={'approved':True,'notes':'Synthetic cut confirmed at frame 30.'}; p['cast']={'hero':'ben'}; p['characters']={'hero':{'appearance':'Orange shirt and brown hair', 'evidence':['shot_001']}}
        for b in p['beats']:
            b.update(description='Synthetic integration fixture: one actor.',set='baseplate',place={'hero':[0,0,0]},do=[],shots=[{'at':0,'on':'hero','size':'medium','height':'chest','az':0,'move':'hold','amount':0,'drift':0}],review={'visual':True,'notes':'Synthetic solid-colour source; stage a test actor.'})
        return p
    def test_detector_and_frame_clock(self):
        m=read(self.d/'reference.json'); self.assertEqual(m['total_frames'],60); self.assertEqual(len(m['shots']),2); self.assertEqual(m['shots'][0]['end_frame'],30)
        self.assertEqual(m['shots'][1]['start_frame'],30); self.assertTrue((self.d/'original_audio.mka').is_file())
        for s in m['shots']:
            self.assertTrue(all((self.d/e['path']).exists() for e in s['evidence']))
    def test_unreviewed_rejected(self):
        write(self.d/'reference_plan.json',self.original)
        with self.assertRaises(ValueError): validate(self.d)
    def test_tampered_timeline_rejected(self):
        p=self.plan();p['beats'][0]['end_frame']-=1;write(self.d/'reference_plan.json',p)
        with self.assertRaisesRegex(ValueError,'timing'):validate(self.d)
    def test_native_bake(self):
        p=self.plan();write(self.d/'reference_plan.json',p)
        report=validate(self.d); self.assertEqual(report['frames'],60);self.assertTrue(report['passed'])
        fps,segs,frames_of,build=load_clip(self.d); self.assertEqual(fps,30)
        for i,s in enumerate(segs): self.assertEqual(len(build(i).bake(fps)['frames']),30)
    def test_explicit_camera_keys(self):
        p=self.plan(); p['beats'][0]['shots']=[{'at':0,'on':'hero','keys':[{'at':0,'values':dict(tx=0,ty=0,tz=3,dist=15,az=0,el=0,roll=0,fov=50,sx=0,sy=0)},{'at':.8,'values':{'dist':12}}]}];write(self.d/'reference_plan.json',p)
        fps,_,_,build=load_clip(self.d); data=build(0).bake(fps); self.assertAlmostEqual(data['frames'][0]['cam']['pos'][1],15);self.assertAlmostEqual(data['frames'][24]['cam']['pos'][1],12)
    def test_offline_wardrobe(self):
        from PIL import Image
        r={'name':'test_bridge_wardrobe','base':'ben','skin':'#e0ac86','height':1.1,'outfit':{'top':{'style':'tee','color':'#ffffff','badge':{'color':'#118844'}},'bottom':{'style':'slacks','color':'#116633','side_stripe':'#ffcf22','shoes':'#ffffff'}},'accessories':[{'from':'ben','id':119537025570923,'tint':'#ed8233'}]}
        path=self.work/'wardrobe.json';write(path,r); target=build_character(path)
        self.assertEqual(read(target/'avatar.json')['height'],1.1); self.assertEqual(Image.open(target/'body.png').size,(2048,1024)); self.assertNotEqual(digest(target/'body.png'),digest(ASSETS/'ben'/'body.png'));self.assertTrue((target/'custom_accessory_00.png').is_file())
        with self.assertRaises(ValueError):build_character(path)
    def test_original_audio_samples(self):
        silent=self.work/'silent.mp4'; final=self.work/'output.mp4'
        run(['ffmpeg','-v','error','-y','-i',self.src,'-map','0:v:0','-c:v','copy',silent]); report=mux(silent,self.src,final)
        self.assertEqual(report['audio_hash'],audio_hash(self.src)); self.assertEqual(audio_hash(final),audio_hash(self.src));self.assertEqual(int(video_stream(probe(final))['nb_frames']),60)

    def test_cinematic_reference_config_and_signature(self):
        from reference_engine.render import signature
        from cinematic_engine.config import load
        from cinematic_engine.camera import prepare,focus
        p=self.plan();write(self.d/'reference_plan.json',p)
        path=self.d/'cinematic.json';path.unlink(missing_ok=True)
        before=signature(self.d)
        try:
            write(path,{'version':1,'defaults':{'profile':'cinematic'},'shots':{'shot_001':{'camera':{'focus_mode':'actor','focus_actor':'hero','focus_smooth_frames':2}}}})
            self.assertNotEqual(before,signature(self.d)); self.assertTrue(validate(self.d)['passed']);fps,segs,frames_of,build=load_clip(self.d); data=build(0).bake(fps)
            cfg=load(path,'shot_001'); after=prepare(data['frames'],cfg['camera']);self.assertEqual(after,data['frames']);self.assertEqual(len(focus(after,cfg['camera'])),30)
            old=signature(self.d);write(path,{'version':1,'defaults':{'profile':'ultra'},'shots':{}});self.assertNotEqual(old,signature(self.d))
        finally: path.unlink(missing_ok=True)
    def test_cinematic_bad_focus_rejected_before_render(self):
        p=self.plan();write(self.d/'reference_plan.json',p);path=self.d/'cinematic.json'
        try:
            write(path,{'version':1,'defaults':{'profile':'cinematic','camera':{'focus_mode':'actor','focus_actor':'missing'}},'shots':{}})
            with self.assertRaisesRegex(ValueError,'Focus actor'):validate(self.d)
        finally:path.unlink(missing_ok=True)

    def test_cinematic_orchestration_with_standin_frames(self):
        """Real bake, encoding, mux and approvals; explicitly NOT a Blender or visual test."""
        from unittest.mock import patch
        from PIL import Image
        import reference_engine.render as renderer
        from cinematic_engine import config
        p=self.plan();write(self.d/'reference_plan.json',p);path=self.d/'cinematic.json'
        write(path,{'version':1,'defaults':{'profile':'cinematic','preview_resolution':'90x160','final_resolution':'90x160'},'shots':{'shot_002':{'grade':'horror'}}})
        def standin(cmd,**kw):
            if str(cmd[0])!='TEST_BLENDER_STANDIN': return run(cmd,**kw)
            i=cmd.index('--');bake=read(cmd[i+1]);fd=Path(cmd[i+2]);quality=cmd[cmd.index('--quality')+1];res=list(map(int,cmd[cmd.index('--res')+1].split('x')));samples=int(cmd[cmd.index('--samples')+1]);cfg=config.resolve(bake['cinematic']);job=config.plan(cfg,quality,samples,.5)
            for j in range(len(bake['frames'])): Image.new('RGB',res,(150,100,50)).save(fd/f'{j+1:04d}.png')
            write(fd.parent/'cinematic_render_report.json',dict(profile=cfg['profile'],backend=job['backend'],samples=job['samples'],resolution=res,fps=bake['fps'],quality=quality,vignette=job['grade']['vignette'],standin=True))
        try:
            with patch('settings.blender_exe',return_value='TEST_BLENDER_STANDIN'),patch.object(renderer,'run',side_effect=standin):
                for quality in ('preview','final'):
                    with self.assertRaises(ValueError):renderer.render(self.d,quality)
                rp=self.d/'test_only_review.json';write(rp,{'approved':True})
                with self.assertRaises(ValueError):renderer.approve(self.d,rp)
        finally:path.unlink(missing_ok=True)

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
