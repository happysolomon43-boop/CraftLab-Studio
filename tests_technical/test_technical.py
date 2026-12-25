"""Independent technical refinement regressions; no real Blender/model claims."""
import copy, io, json, sys, tempfile, unittest, zipfile, subprocess
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch
import numpy as np
import soundfile as sf
from PIL import Image
from audio_tools import word_alignment as a
from cinematic_engine import preflight as p, config
from character_engine import external_pack as ep
from production_engine import coordination as c, still_preflight as sp
from reference_engine.common import ROOT,write,digest
from reference_engine.runtime import town

class Alignment(unittest.TestCase):
    def setUp(self):
        self.t=tempfile.TemporaryDirectory();self.addCleanup(self.t.cleanup);self.d=Path(self.t.name);self.audio=self.d/'voice.wav';sf.write(self.audio,.1*np.sin(np.arange(48101)*.06),48000);self.text='Hello, world!';self.obs=[dict(word='hello',start=.05,end=.3,probability=.9),dict(word='world',start=.4,end=.95,probability=.88)];self.contract=a.audio_contract(self.audio)
    def report(self):return a.reconcile(self.text,self.obs,self.contract)
    def test_native(self):
        r=self.report();self.assertTrue(r['ready']);self.assertEqual(r['words'][1]['start_sample'],19200);self.assertEqual(a.native_timings(r,self.audio,self.text)['samples'],48101)
    def test_low_probability(self):
        self.obs[0]['probability']=.1;r=self.report();self.assertFalse(r['ready']);self.assertRaises(ValueError,a.native_timings,r,self.audio,self.text)
    def test_missing(self):
        self.obs.pop();self.assertFalse(self.report()['ready'])
    def test_extra(self):
        self.obs.insert(1,dict(word='extra',start=.31,end=.39,probability=.9));self.assertFalse(self.report()['ready'])
    def test_overlap(self):
        self.obs[1]['start']=.2;self.assertRaises(ValueError,self.report)
    def test_stale(self):
        r=self.report();self.assertRaises(ValueError,a.native_timings,r,self.audio,'Different words');sf.write(self.audio,np.zeros(48101),48000);self.assertRaises(ValueError,a.native_timings,r,self.audio,self.text)
    def test_tampered(self):
        r=self.report();r['words'][0]['end_sample']=999999;self.assertRaises(ValueError,a.native_timings,r,self.audio,self.text)
    def test_local_adapter_contract(self):
        model=self.d/'model';model.mkdir();[ (model/n).write_text('fixture') for n in ('model.bin','config.json','tokenizer.json') ];seen={}
        def factory(path,**kw):
            seen.update(kw)
            def transcribe(signal,**args):
                seen.update(args);self.assertGreater(len(signal),16000);return [NS(words=[NS(**w) for w in self.obs])],NS(language='en')
            return NS(transcribe=transcribe)
        with patch.dict(sys.modules,{'faster_whisper':NS(WhisperModel=factory)}):r=a.align(self.audio,self.text,model)
        self.assertTrue(r['ready']);self.assertTrue(seen['local_files_only']);self.assertTrue(seen['word_timestamps']);self.assertEqual(len(r['model_files_sha256']),3)
    def test_clock_and_real_mix(self):
        tm=a.native_timings(self.report(),self.audio,self.text);write(self.d/'timings.json',tm);write(self.d/'plan.json',{'beats':[{'text':self.text}]});native=town();plan=native.Plan(str(self.d),fps=24);self.assertEqual(native.frames_of(0,plan.duration),(0,25));(self.d/'audio').mkdir();(self.d/'audio/vo.wav').write_bytes(self.audio.read_bytes());subprocess.run([sys.executable,str(ROOT/'audio_tools/mix.py'),'--samples','50000'],cwd=self.d,check=True,capture_output=True);info=sf.info(self.d/'audio/final_audio.wav');self.assertEqual((info.frames,info.samplerate,info.channels),(50000,48000,2));self.assertEqual(digest(self.audio),tm['audio_sha256'])
    def test_aligned_native_preview_with_renderer_double(self):
        import os,shutil
        from production_engine import workflow
        from reference_engine.common import B,read
        if os.name!='posix':self.skipTest('Executable test double requires POSIX')
        name='test_technical_aligned_preview';d=B/'clips'/name;shutil.rmtree(d,ignore_errors=True)
        script=self.d/'script.txt';script.write_text(self.text,encoding='utf8')
        fake=self.d/'blender-test-double';fake.write_text('#!'+sys.executable+'\n'+"""import sys,json
from pathlib import Path
from PIL import Image,ImageDraw
args=sys.argv;i=args.index('--');b=json.loads(Path(args[i+1]).read_text());f=Path(args[i+2]);f.mkdir(parents=True,exist_ok=True);res=list(map(int,args[args.index('--res')+1].split('x')))
for j in range(len(b['frames'])):
    im=Image.new('RGB',res,(40,70,120));ImageDraw.Draw(im).rectangle((20,20,55,100),fill=(200,150,90));im.save(f/f'{j+1:04d}.png')
(f.parent/'cinematic_render_report.json').write_text(json.dumps({'vignette':0,'standin':True}))
print('RENDERED')
""");fake.chmod(0o755)
        try:
            workflow.initialize(name,'script',script);plan=read(d/'plan.json');plan['cast']={'hero':'ben'};plan['beats'][0].update(set='baseplate',place={'hero':[0,0,0]},do=[],life=[0,0],shots=[{'at':0,'on':'hero','size':'medium','height':'chest','az':0,'move':'hold','amount':0,'drift':0}],review={'visual':True,'notes':'Synthetic integration test only'});write(d/'plan.json',plan)
            (d/'audio/vo.wav').write_bytes(self.audio.read_bytes());r=self.report();write(d/'word_alignment.json',r);write(d/'timings.json',a.native_timings(r,d/'audio/vo.wav',self.text));write(d/'cinematic.json',{'version':1,'defaults':{'profile':'standard','preview_resolution':'90x160'},'shots':{}})
            with patch.dict(os.environ,{'BLENDER':str(fake)}):
                with self.assertRaises(ValueError):workflow.render(d,'preview')
                self.assertEqual(digest(d/'audio/vo.wav'),r['audio_sha256'])
        finally:shutil.rmtree(d,ignore_errors=True)
    def test_graph(self):
        for n in ('script.txt','plan.json','alignment.json'): (self.d/n).write_text('{}')
        recipe={'schema':c.SCHEMA,'project':'episode','mode':'script','source':'script.txt','direction':{'kind':'manual','plan':'plan.json'},'voice':{'kind':'aligned','audio':'voice.wav','alignment':'alignment.json'},'quality':{'preflight':True}}
        ids=[x['id'] for x in c.compile_recipe(recipe,self.d)['tasks']];self.assertLess(ids.index('voice'),ids.index('clock'));self.assertLess(ids.index('direction_review'),ids.index('preflight_stills'));self.assertLess(ids.index('preflight_stills'),ids.index('preview'))

class Animation(unittest.TestCase):
    def test_protection_and_fade(self):
        actor=town().anim.Actor('hero','ben');actor.protect_secondary(.5,1,['rarm']);self.assertEqual(actor.secondary_offsets({'rarm.swing':3,'head.nod':2},.75),{'rarm.swing':0.,'head.nod':2.});self.assertAlmostEqual(actor.secondary_weight('rarm.swing',.44),.5);self.assertEqual(actor.secondary_weight('rarm.swing',.2),1.)
    def test_fast_keys_preserved(self):
        actor=town().anim.Actor('hero','ben');actor.key(0,{'rarm.swing':0});actor.key(1,{'rarm.swing':90},'linear');before=actor._raw('rarm.swing',.5);self.assertEqual(actor.secondary_weight('rarm.swing',.5),0.);self.assertEqual(actor._raw('rarm.swing',.5),before)

class Quality(unittest.TestCase):
    def bake(self):return {'fps':24,'frames':[{'cut':int(i>=12),'actors':{}} for i in range(24)],'effects':[{'kind':'sfx','t':.3}]}
    def test_cut_sampling(self):
        r=p.sample_frames(self.bake(),9);idx={x['frame'] for x in r['frames']};self.assertTrue({0,5,11,12,17,23}<=idx);self.assertTrue({6,7,8}&idx);self.assertEqual(len(idx),9)
    def test_budget(self):self.assertRaises(ValueError,p.sample_frames,self.bake(),3)
    def test_texture_dependency(self):
        with tempfile.TemporaryDirectory() as t:
            f=Path(t)/'face.png';f.touch();im=lambda name,source,filepath,packed=None:NS(name=name,source=source,filepath=filepath,library=None,users=1,packed_file=packed,packed_files=[]);r=p.image_dependencies([im('good','FILE',str(f)),im('bad','FILE',str(f)+'missing'),im('generated','GENERATED',''),im('packed','FILE','no',True),im('video','MOVIE',str(f))],lambda x,**k:x);self.assertEqual(r['missing'],['bad']);self.assertEqual(r['unverified'],['video'])
    def _native_still_contract(self,wrong_resolution=False):
        with tempfile.TemporaryDirectory() as t:
            d=Path(t)/'project';d.mkdir();out=Path(t)/'out';b=self.bake();story=NS(FPS=24,SEGMENTS=[('a',0,1,'baseplate',None)],frames_of=lambda a,z:(round(a*24),round(z*24)),build=lambda i:NS(bake=lambda fps:copy.deepcopy(b)))
            write(d/'cinematic.json',{'version':1,'defaults':{'preview_resolution':'90x160'}})
            def run(cmd,**kw):
                idx=[int(x) for x in cmd[cmd.index('--still-frames')+1].split(',')];frames=Path(cmd[cmd.index('--')+2]);job=config.plan(config.load(d/'cinematic.json',0),'preview',8,0.);size=list(map(int,cmd[cmd.index('--res')+1].split('x')))
                for i in idx:Image.new('RGB',size,(100,150,200)).save(frames/f'{i+1:04d}.png')
                write(frames.parent/'cinematic_render_report.json',{'still_frames':idx,'resolution':[90,160] if wrong_resolution else size,'fps':24,'quality':'preview','backend':job['backend'],'samples':job['samples'],'profile':config.load(d/'cinematic.json',0)['profile'],'image_dependencies':{'missing':[]}})
            with patch('settings.blender_exe',return_value='/test/blender'),patch.object(sp.workflow,'validate'),patch.object(sp.workflow,'mode',return_value='script'),patch.object(sp.workflow,'script_signature',return_value='fixture'),patch.object(sp.cache,'renderer_identity',return_value='test-double'),patch('make_video._story',return_value=story),patch.object(sp,'run',side_effect=run):
                if wrong_resolution:
                    with self.assertRaisesRegex(ValueError,'Incomplete or inconsistent still renderer evidence'):sp.render(d,out,budget=9)
                    self.assertFalse(out.exists());return
                r=sp.render(d,out,budget=9)
            self.assertEqual(len(r['segments'][0]['frames']),9);self.assertEqual(r['resolution'],'720x1280');self.assertTrue((out/'report.json').is_file());self.assertTrue(r['requires_review'])

    def test_native_still_contract(self):self._native_still_contract()
    def test_native_still_rejects_sub_hd_report(self):self._native_still_contract(wrong_resolution=True)

class Packs(unittest.TestCase):
    def setUp(self):self.t=tempfile.TemporaryDirectory();self.addCleanup(self.t.cleanup);self.d=Path(self.t.name);self.z=self.d/'pack.zip'
    def archive(self,names):
        with zipfile.ZipFile(self.z,'w') as z:
            for n,v in names:z.writestr(n,v)
    def test_intake(self):
        b=io.BytesIO();Image.new('RGBA',(4,4)).save(b,format='PNG');self.archive([('face.png',b.getvalue()),('rig.blend',b'BLENDERfixture'),('addon.py',b'raise Exception()')]);r=ep.inspect(self.z);self.assertEqual(len(r['assets']),2);self.assertFalse(r['redistribution_authorized']);self.assertEqual(r['ignored_members'],['addon.py']);o=self.d/'face.png';ep.extract(self.z,r,'face.png',o);self.assertEqual(digest(o),r['assets'][0]['sha256']);self.assertRaises(ValueError,ep.extract,self.z,r,'face.png',o)
    def test_traversal(self):self.archive([('../outside.png',b'x')]);self.assertRaises(ValueError,ep.inspect,self.z)
    def test_case_collision(self):self.archive([('A.png',b'x'),('a.png',b'x')]);self.assertRaises(ValueError,ep.inspect,self.z)
    def test_stale(self):
        self.archive([('r.blend',b'BLENDERfirst')]);r=ep.inspect(self.z);self.archive([('r.blend',b'BLENDERsecond')]);self.assertRaises(ValueError,ep.extract,self.z,r,'r.blend',self.d/'r.blend')
if __name__=='__main__':unittest.main()
