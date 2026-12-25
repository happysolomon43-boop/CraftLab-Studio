import copy,tempfile,unittest,shutil
from pathlib import Path
from unittest.mock import patch
from PIL import Image
from reference_engine.common import B,run,read,write
from reference_engine import render as renderer
from production_engine import workflow,cache
from production_engine.verify import audit
from cinematic_engine import config
from director_engine.creative import atelier,policy
from tests.editorial_audio.test_creative import fixture

class RecutWorkflow(unittest.TestCase):
    def test_authorized_reference_recutter(self):
        name='test_editorial_reference_workflow';d=B/'clips'/name;self.assertFalse(d.exists());self.addCleanup(shutil.rmtree,d,True)
        with tempfile.TemporaryDirectory() as t:
            source=Path(t)/'source.mp4';run(['ffmpeg','-v','error','-y','-f','lavfi','-i','color=red:s=90x160:r=30:d=1','-f','lavfi','-i','color=blue:s=90x160:r=30:d=1','-f','lavfi','-i','sine=frequency=440:sample_rate=48000:duration=2','-filter_complex','[0:v][1:v]concat=n=2:v=1:a=0[v]','-map','[v]','-map','2:a','-c:v','libx264','-threads','1','-pix_fmt','yuv420p','-c:a','aac',source]);workflow.initialize(name,'reference',source);policy.authorize(d,'Synthetic test recut authorization');meta=read(d/'reference.json');self.assertEqual(len(meta['shots']),2)
            _,ctx,score=fixture('reference');ids=[s['id'] for s in meta['shots']];score['reference_characters']['mira']['evidence']=ids
            for i,fact in enumerate(score['canon']):fact['evidence']=ids[i]
            score['approach']='visual_retelling';sh=copy.deepcopy(score['beats'][1]['shots'][0]);sh['frame']=12;sh['camera']['az']=30;sh['transition']={'kind':'dissolve','reason':'Synthetic overlap','out_frames':3,'in_frames':3,'resample':'stretch'};score['beats'][1]['shots'].append(sh)
            write(d/'cinematic.json',{'version':1,'defaults':{'profile':'cinematic','preview_resolution':'90x160','final_resolution':'90x160'},'shots':{}})
            score['source_token']=atelier.source_context(d,catalog=ctx['catalog'])['source_token']
            with patch.object(atelier.inventory,'catalog',return_value=ctx['catalog']):atelier.apply(d,score=score)
            p=read(d/'reference_plan.json');p['timeline_review']={'approved':True,'notes':'Synthetic source cut'}
            for b in p['beats']:b['review']={'visual':True,'notes':'Synthetic fixture only'}
            write(d/'reference_plan.json',p);r=read(audit.review_template(d));r['reviewer']='synthetic fixture'
            for row in r['candidate_cuts']:row.update(decision='not_a_cut',notes='Synthetic fixture')
            for row,m in zip(r['shots'],meta['shots']):
                for o in row['observations'].values():o.update(description='Synthetic evidence',confidence='approximate',evidence=[m['evidence'][0]['path']],approximation='Test frames only')
            write(d/'production_review.json',r)
            def standin(cmd,**kw):
                if str(cmd[0])!='TEST_BLENDER':return run(cmd,**kw)
                i=cmd.index('--');b=read(cmd[i+1]);fd=Path(cmd[i+2]);q=cmd[cmd.index('--quality')+1];res=list(map(int,cmd[cmd.index('--res')+1].split('x')));samples=int(cmd[cmd.index('--samples')+1]);cfg=config.resolve(b['cinematic']);job=config.plan(cfg,q,samples,.5)
                for j,f in enumerate(b['frames']):Image.new('RGB',res,(60,90,120) if f['cut']==0 else (120,90,60)).save(fd/f'{j+1:04d}.png')
                write(fd.parent/'cinematic_render_report.json',dict(profile=cfg['profile'],backend=job['backend'],samples=job['samples'],resolution=res,fps=b['fps'],quality=q,vignette=job['grade']['vignette'],standin=True))
            with patch('settings.blender_exe',return_value='TEST_BLENDER'),patch.object(cache,'renderer_identity',return_value=['test-only']),patch.object(renderer,'run',side_effect=standin):
                with self.assertRaises(ValueError):workflow.render(d,'preview')
                self.assertFalse((d/'release.json').exists())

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
