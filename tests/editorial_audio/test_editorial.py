import copy,tempfile,unittest,wave
from pathlib import Path
import numpy as np
import cv2
from tests.editorial_audio.test_creative import fixture
from director_engine.creative import atelier,edl as c,edl as editorial,edl as media,edl as policy,edl as audio_edit
from reference_engine.common import run,digest,write
from reference_engine.render import audio_hash
from production_engine.verify.audit import video_report

class ScoreTests(unittest.TestCase):
    def setUp(self):self.o,self.x,self.s=fixture()
    def trans(self,kind):
        t={'kind':kind,'reason':'Purposeful temporal transition','out_frames':4,'in_frames':4,'resample':'stretch'}
        if kind=='morph':t['landmarks']=[{'from':[.3,.5],'to':[.7,.5]}]
        self.s['beats'][1]['shots'][0]['transition']=t;return t
    def test_all_overlap_kinds(self):
        for k in c.OVERLAPS:
            with self.subTest(k=k):self.trans(k);self.assertEqual(atelier.compile_score(self.s,self.x,self.o)[1]['transitions'][0]['kind'],k)
    def test_baked_caption_guard(self):
        self.trans('dissolve');self.s['sound_design']={'captions':'native_word'}
        with self.assertRaisesRegex(ValueError,'baked captions'):atelier.compile_score(self.s,self.x,self.o)
    def test_retime(self):
        self.s['retimes']=[{'start_frame':0,'end_frame':12,'keys':[[0,11],[11,0]],'reason':'Reverse visual','allow_retiming':True}];self.assertEqual(atelier.compile_score(self.s,self.x,self.o)[1]['transitions'][0]['kind'],'retime')
    def test_conflict(self):
        self.trans('dissolve');self.s['retimes']=[{'start_frame':36,'end_frame':48,'keys':[[0,11],[11,0]],'reason':'Reverse visual','allow_retiming':True}]
        with self.assertRaisesRegex(ValueError,'overlapping'):atelier.compile_score(self.s,self.x,self.o)
    def test_handle_contract(self):
        t=self.trans('dissolve');t.update(resample='handles',outgoing={'asset':'a','start_frame':0},incoming={'asset':'b','start_frame':2});self.x['editorial_media']=[{'id':k,'kind':'video','fps':24,'frames':20,'size':[90,160],'sha256':'x'} for k in 'ab'];self.assertEqual(atelier.compile_score(self.s,self.x,self.o)[1]['transitions'][0]['incoming']['id'],'b');t['incoming']['start_frame']=15
        with self.assertRaises(ValueError):atelier.compile_score(self.s,self.x,self.o)
    def test_reference_policy(self):
        o,x,s=fixture('reference');sh=copy.deepcopy(s['beats'][1]['shots'][0]);sh['frame']=12;sh['transition']={'kind':'dissolve','reason':'Time','out_frames':3,'in_frames':3,'resample':'stretch'};s['beats'][1]['shots'].append(sh)
        with self.assertRaises(ValueError):atelier.compile_score(s,x,o)
        x['editorial_policy']={'reference':'visual_recut'};p,r=atelier.compile_score(s,x,o);self.assertEqual(len(r['shots']),3)
    def test_morph_correspondence(self):
        a=np.zeros((60,80,3),np.uint8);b=a.copy();cv2.circle(a,(20,30),4,(255,255,255),-1);cv2.circle(b,(60,30),4,(255,255,255),-1);r=c.composite(a,b,.5,'morph',c.mesh([{'from':[20/79,30/59],'to':[60/79,30/59]}]));self.assertGreater(r[30,40].mean(),200);self.assertLess(r[30,20].mean(),10)
    def test_morph_duplicate(self):
        with self.assertRaises(ValueError):c.mesh([{'from':[0,0],'to':[.4,.4]}])
    def test_spatial_wipes(self):
        a=np.zeros((20,20,3),np.uint8);b=np.full_like(a,255)
        for k in c.OVERLAPS-{'morph','dissolve'}:
            with self.subTest(k=k):r=c.composite(a,b,.5,k);self.assertGreater(r.mean(),0);self.assertLess(r.mean(),255)
    def test_retime_samples(self):
        buf=np.arange(8)[:,None,None,None];out=[];c.render_window(buf,{'kind':'retime','keys':[[0,7],[7,0]]},lambda a:out.append(int(a.item())));self.assertEqual(out,list(reversed(range(8))))

class MediaTests(unittest.TestCase):
    def setUp(self):self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.d=Path(self.tmp.name);write(self.d/'production.json',{'schema':1,'mode':'script'})
    def video(self,name,color,audio=False):
        p=self.d/name;args=['ffmpeg','-v','error','-y','-f','lavfi','-i',f'color={color}:s=90x160:r=24:d=1'];args+=['-f','lavfi','-i','sine=frequency=440:sample_rate=48000:duration=1','-c:a','aac'] if audio else [];run(args+['-c:v','libx264','-threads','1','-pix_fmt','yuv420p',p]);return p
    def test_actual_handles_and_audio(self):
        a=media.register(self.d,'a',self.video('a.mp4','red'),'video','test authorized');b=media.register(self.d,'b',self.video('b.mp4','blue'),'video','test authorized');p=self.video('main.mp4','green',True);h=audio_hash(p);t={'kind':'dissolve','frame':12,'out_frames':4,'in_frames':4,'reason':'Test','resample':'handles','outgoing':{**a,'start_frame':0},'incoming':{**b,'start_frame':0}};editorial.finish(p,{'fps':24,'total_frames':24},[t],project=self.d);self.assertEqual(audio_hash(p),h);self.assertEqual(video_report(p)['frames'],24);cap=cv2.VideoCapture(str(p));cap.set(cv2.CAP_PROP_POS_FRAMES,11);ok,f=cap.read();cap.release();self.assertTrue(ok);self.assertGreater(f[:,:,0].mean(),65);self.assertGreater(f[:,:,2].mean(),65);self.assertLess(f[:,:,1].mean(),10)
    def test_replacement_and_tamper(self):
        a=media.register(self.d,'a',self.video('a.mp4','red'),'video','test authorized');p=self.video('main.mp4','green',True);h=audio_hash(p);t={'kind':'replace','start_frame':3,'end_frame':7,'source':{**a,'start_frame':2},'reason':'Test'};editorial.finish(p,{'fps':24,'total_frames':24},[t],project=self.d);self.assertEqual(audio_hash(p),h);cap=cv2.VideoCapture(str(p));cap.set(cv2.CAP_PROP_POS_FRAMES,4);ok,f=cap.read();cap.release();self.assertTrue(ok);self.assertGreater(f[:,:,2].mean(),200);old=digest(p);(self.d/'editorial_media/a/video.mp4').write_bytes(b'changed');self.assertRaises(ValueError,editorial.finish,p,{'fps':24,'total_frames':24},[t],'preview',self.d);self.assertEqual(digest(p),old)
    def test_stereo_bridge(self):
        p=self.d/'stem.wav';data=np.tile(np.array([8000,16000],dtype='<i2'),(4800,1));
        with wave.open(str(p),'wb') as w:w.setnchannels(2);w.setsampwidth(2);w.setframerate(48000);w.writeframes(data.tobytes())
        m=media.register(self.d,'stem',p,'audio','test authorized');x={'mode':'script','clock':{'fps':24,'total_frames':24},'editorial_media':[m]};s={'audio_bridges':[{'asset':'stem','start_sample':100,'source_start_sample':10,'samples':1000,'gain':.5,'fade_in':10,'fade_out':10,'pan':0,'reason':'J-cut'}]};rows=audio_edit.compile_bridges(s,x);out=audio_edit.mix(rows,48000,None,self.d);self.assertEqual(out.shape,(48000,2));self.assertAlmostEqual(out[150,0],4000/32768);self.assertAlmostEqual(out[150,1],8000/32768);self.assertFalse(out[:101].any());self.assertFalse(out[1099:].any());x['mode']='reference';self.assertRaises(ValueError,audio_edit.compile_bridges,s,x)
    def test_policy_source_binding(self):
        p=self.video('ref.mp4','green');write(self.d/'production.json',{'schema':1,'mode':'reference'});write(self.d/'reference.json',{'reference':p.name,'sha256':digest(p)});self.assertEqual(policy.get(self.d)['reference'],'faithful');policy.authorize(self.d,'explicit permission');self.assertEqual(policy.get(self.d)['reference'],'visual_recut');p.write_bytes(b'changed');self.assertRaises(ValueError,policy.get,self.d)
if __name__=='__main__':unittest.main()
