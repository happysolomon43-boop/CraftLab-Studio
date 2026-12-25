import copy,json,math,tempfile,unittest,concurrent.futures
from pathlib import Path
from unittest.mock import patch
import numpy as np
from PIL import Image,ImageDraw
import soundfile as sf
from reference_engine.common import write,read,digest,ROOT
from production_engine.workspace import create,reservation
from roblox_adapter.adapter import story_module as town
from director_engine import planner
from rigging_engine import solve,detection
from physics_engine import collisions,runtime as physics
from visual_asset_engine import reconstruct
from world_engine import generate
from audio_tools import performance
import settings

class Infrastructure(unittest.TestCase):
    def test_atomic_concurrent_json(self):
        with tempfile.TemporaryDirectory() as td:
            p=Path(td)/'value.json'
            with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:list(pool.map(lambda n:write(p,{'n':n,'data':[n]*100}),range(32)))
            doc=read(p);self.assertEqual(doc['data'],[doc['n']]*100);self.assertEqual(list(Path(td).iterdir()),[p])
    def test_workspace_independent_files_and_secrets(self):
        with tempfile.TemporaryDirectory() as td:
            base=Path(td);src=base/'source';src.mkdir();(src/'production_studio.py').write_text('pass');(src/'keys.env').write_text('secret');(src/'settings.json').write_text('{}');(src/'assets').mkdir();(src/'assets/a').write_text('original')
            for n in ('first','second'):(src/'bounce/clips'/n).mkdir(parents=True);(src/'bounce/clips'/n/'data').write_text(n)
            result=create(base/'isolated',['first'],src);dst=Path(result['directory']);self.assertFalse((dst/'keys.env').exists());self.assertFalse((dst/'bounce/clips/second').exists());self.assertEqual((dst/'bounce/clips/first/data').read_text(),'first')
            (dst/'assets/a').write_text('modified');self.assertEqual((src/'assets/a').read_text(),'original');self.assertFalse((src/'assets/a').stat().st_ino==(dst/'assets/a').stat().st_ino)
            with self.assertRaises(ValueError):create(dst,[],src)
            with self.assertRaises(ValueError):create(src/'child',[],src)
    def test_workspace_hybrid_dependency(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)/'src';root.mkdir();(root/'production_studio.py').write_text('pass');write(root/'bounce/clips/story/production.json',{'mode':'hybrid','visual_project':'story_visual'})
            with self.assertRaisesRegex(ValueError,'hybrid'):create(Path(td)/'dest',['story'],root)
    def test_reservation_cleanup(self):
        with tempfile.TemporaryDirectory() as td:
            p=Path(td)/'lock'
            with reservation(p):
                with self.assertRaises(ValueError):
                    with reservation(p):pass
            self.assertFalse(p.exists())
    def test_settings_validation(self):
        with tempfile.TemporaryDirectory() as td,patch.object(settings,'SETTINGS',str(Path(td)/'settings.json')):
            self.assertEqual(settings.load()['render_jobs'],3)
            for v in ({'render_jobs':True},{'voice':[]},{'voice':{'speed':0}},{'blender':3}):
                write(settings.SETTINGS,v)
                with self.assertRaises(ValueError):settings.load()
            write(settings.SETTINGS,{'render_jobs':2,'voice':{'speed':1.2}});self.assertEqual(settings.load()['render_jobs'],2);self.assertEqual(settings.load()['voice']['edge_voice'],'en-US-AndrewNeural')

class Director(unittest.TestCase):
    def setUp(self):self.available={'set':{'park','baseplate'},'character':{'red','mia'},'prop':set()};self.plan={'cast':{},'beats':[{'text':'Leo walks in the park.'},{'text':'Mia waved.'}]}
    def test_local_draft_native_bake(self):
        p=planner.local_plan(self.plan,{'leo':'red','mia':'mia'},self.available);p=planner.validate_draft(self.plan,p,'script',self.available);self.assertEqual(p['beats'][0]['set'],'park');self.assertEqual(p['beats'][0]['do'][0]['do'],'walk');self.assertFalse(p['beats'][1]['review']['visual']);self.assertEqual(p['beats'][1]['do'][0]['who'],'mia')
        with tempfile.TemporaryDirectory() as td:
            write(Path(td)/'plan.json',p);native=town();plan=native.Plan(td,fps=30);data=native.build_beat(plan,0).bake(30);self.assertTrue(data['frames']);self.assertIn('leo',data['actors'])
    def test_reject_timeline_or_unsafe_fields(self):
        p=planner.local_plan(self.plan,{'leo':'red'},self.available);p['beats'][0]['text']='changed'
        with self.assertRaises(ValueError):planner.validate_draft(self.plan,p,'script',self.available)
        p=planner.local_plan(self.plan,{'leo':'red'},self.available);p['beats'][0]['do'][0]['execute']='bad'
        with self.assertRaises(ValueError):planner.validate_draft(self.plan,p,'script',self.available)
    def test_external_requires_consent(self):
        with tempfile.TemporaryDirectory() as td:
            d=Path(td);write(d/'plan.json',self.plan);(d/'script.txt').write_text('Leo walks.');
            with patch.object(planner,'catalog_ids',return_value=self.available),self.assertRaisesRegex(ValueError,'allow-external'):planner.draft(d,endpoint='https://example.com',model='test')

class Reconstruction(unittest.TestCase):
    def test_triangulation_geometry_and_reprojection(self):
        P1=np.array([[100,0,0,0],[0,100,0,0],[0,0,1,0]],float);P2=P1.copy();P2[0,3]=-100;X=np.array([.2,.3,4,1]);obs={}
        for name,P in [('a',P1),('b',P2)]:q=P@X;obs[name]=[*list(q[:2]/q[2]),.99]
        x,e=solve.triangulate({'a':P1,'b':P2},obs);np.testing.assert_allclose(x,X[:3],atol=1e-7);self.assertLess(e,1e-7)
        with self.assertRaises(ValueError):solve.triangulate({'a':P1},{'a':obs['a']})
    def test_two_bone_ik(self):
        r=solve.two_bone_ik([0,0,0],[1,0,0],[0,1,0],[1,1]);self.assertTrue(r['reachable']);self.assertAlmostEqual(np.linalg.norm(r['joint']),1);self.assertAlmostEqual(np.linalg.norm(np.array(r['joint'])-r['end']),1)
        self.assertFalse(solve.two_bone_ik([0,0,0],[3,0,0],[0,1,0],[1,1])['reachable'])
    def test_hierarchical_retarget(self):
        from scipy.spatial.transform import Rotation
        rig={'bones':[{'name':'upper','from':'a','to':'b','rest_rotation':np.eye(3).tolist()},{'name':'lower','parent':'upper','from':'b','to':'c','rest_rotation':np.eye(3).tolist()}]};doc={'frames':[{'time':t,'joints':{'a':[0,0,0],'b':[1,0,0],'c':[1,0,1]}} for t in (0,1)]};result=solve.retarget(doc,rig);q=result['frames'][0]['rotation_quaternions'];R=lambda n:Rotation.from_quat(q[n][1:]+q[n][:1]).as_matrix();np.testing.assert_allclose(R('upper')[:,1],[1,0,0],atol=1e-6);np.testing.assert_allclose((R('upper')@R('lower'))[:,1],[0,0,1],atol=1e-6)
    def test_native_motion_bake(self):
        native=town();s=native.anim.Scene('reconstruction',duration=1,set_name='baseplate');actor=s.actor('hero','red');j={'left_shoulder':[-1,0,5],'right_shoulder':[1,0,5],'left_wrist':[-1,2,5],'right_wrist':[1,0,3],'left_hip':[-.5,0,3],'right_hip':[.5,0,3],'left_ankle':[-.5,0,0],'right_ankle':[.5,0,0]};doc={'frames':[{'time':0,'joints':j},{'time':1,'joints':{k:[v[0]+2,v[1],v[2]] for k,v in j.items()}}]};track=solve.native_track(doc,'hero',1,'red');from motion_engine.runtime import bind
        bind(s,{'tracks':[track]});data=s.bake(30);self.assertEqual(len(data['frames']),30);self.assertGreater(data['frames'][-1]['actors']['hero']['loc'][0],1.8)
        from motion_engine.kinematics import endpoint,basis
        pose=actor.sample(0);o,_,_,_=basis(actor,pose,'left_hand');direction=endpoint(actor,pose,'left_hand')-o;direction/=np.linalg.norm(direction);np.testing.assert_allclose(direction,[0,1,0],atol=1e-5)
    def test_missing_joint_rejected(self):
        with self.assertRaises(ValueError):solve.native_track({'frames':[{'time':0,'joints':{}}]},'hero',1)
    def test_model_output_decoding(self):
        a=np.tile([.5,.5,.9],(17,1));p=detection.decode(a,100,50,1.92,(192,0,48));np.testing.assert_allclose(p['nose'],[50,25,.9]);
        with self.assertRaises(ValueError):detection.decode(np.zeros((16,3)),100,50,1,(192,0,0))

class SimulationAndWorld(unittest.TestCase):
    def test_collision_transfer(self):
        bodies=[{'pos':[-2,0,.5],'velocity':[4,0,0],'radius':.5,'mass':1},{'pos':[0,0,.5],'velocity':[0,0,0],'radius':.5,'mass':1}];p,stats=collisions.simulate(bodies,30,30,gravity=0,restitution=1,friction=0);self.assertGreater(stats['pair_impulses'],0);self.assertGreater(p[-1][1][0],2);self.assertAlmostEqual(p[-1][0][0],-1,delta=.05);self.assertEqual((p,stats),collisions.simulate(bodies,30,30,gravity=0,restitution=1,friction=0))
    def test_collision_native_scene(self):
        s=town().anim.Scene('collisions',duration=1,set_name='baseplate');s.actor('hero','red',x=10)
        for name,x in [('a',-2),('b',0)]:s.props.append(dict(kind='lib',prop='mug',name=name,pos=[x,0,0],size=[1,1,1],yaw=0,scale=1))
        physics.bind(s,{'collisions':[{'gravity':0,'restitution':1,'friction':0,'bodies':[{'prop':'a','radius':.5,'mass':1,'velocity':[4,0,0]},{'prop':'b','radius':.5,'mass':1,'velocity':[0,0,0]}]}]});d=s.bake(30);self.assertGreater(d['props'][1]['path'][-1][1],2);self.assertGreater(d['physics_report']['collisions'][0]['pair_impulses'],0)
    def test_world_recipes_and_publish(self):
        from reference_engine import set_builder
        for kind in ('room','corridor','street','forest','courtyard'):
            spec={'name':'test_world','kind':kind,'seed':2,'density':1};a=generate.recipe(spec);self.assertEqual(a,generate.recipe(spec));self.assertGreater(len(a['objects']),3)
            with tempfile.TemporaryDirectory() as td,patch.object(set_builder,'LIB',Path(td)):
                p=generate.publish(spec);self.assertEqual(read(p)['reference_geometry'],a['objects']);self.assertTrue(p.with_suffix('.py').exists())

class VisualAndAudio(unittest.TestCase):
    def test_foreground(self):
        with tempfile.TemporaryDirectory() as td:
            d=Path(td);im=Image.new('RGB',(100,100),'white');ImageDraw.Draw(im).rectangle((25,25,74,74),fill='red');im.save(d/'in.png');r=reconstruct.foreground(d/'in.png',d/'out.png');self.assertAlmostEqual(r['foreground_fraction'],.25,delta=.03)
            with Image.open(d/'out.png') as out:self.assertEqual(out.getpixel((0,0))[3],0);self.assertEqual(out.getpixel((50,50))[3],255)
    def test_visual_hull_obj_import(self):
        from character_engine.import_obj import convert
        with tempfile.TemporaryDirectory() as td:
            d=Path(td);im=Image.new('L',(64,64));ImageDraw.Draw(im).rectangle((16,16,48,48),fill=255);im.save(d/'mask.png');P1=[[16,0,0,32],[0,16,0,32],[0,0,0,1]];P2=[[0,0,16,32],[0,16,0,32],[0,0,0,1]];r=reconstruct.hull({'min':[-2,-2,-2],'max':[2,2,2],'resolution':16,'views':[{'mask':'mask.png','projection':P1},{'mask':'mask.png','projection':P2}]},d,d/'hull.obj');self.assertGreater(r['occupied_voxels'],0);self.assertLess(r['occupied_voxels'],16**3);mesh=convert(d/'hull.obj');self.assertEqual(len(mesh['faces']),r['triangles'])
    def test_dialogue_stereo_clock_and_visemes(self):
        with tempfile.TemporaryDirectory() as td:
            d=Path(td);t=np.arange(8000)/16000;sf.write(d/'a.wav',.3*np.sin(2*np.pi*440*t),16000);recipe={'duration':1.,'segments':[{'actor':'hero','file':'a.wav','at':.1,'pan':-1,'phonemes':[{'start':.05,'end':.2,'phoneme':'M'}]},{'actor':'friend','file':'a.wav','at':.4,'pan':1}]};r=performance.render(recipe,d,d/'mix.wav');x,sr=sf.read(d/'mix.wav');self.assertEqual((len(x),sr),(48000,48000));self.assertLess(np.max(abs(x[5000:15000,1])),1e-6);self.assertGreater(np.max(abs(x[25000:35000,1])),.1);tr=performance.beat_dialogue(r,0,.2);self.assertAlmostEqual(tr[0]['phonemes'][0]['start'],.15);self.assertAlmostEqual(tr[0]['phonemes'][0]['end'],.2)
    def test_dialogue_overflow_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            d=Path(td);sf.write(d/'a.wav',np.ones(8000)*.1,16000)
            with self.assertRaises(ValueError):performance.render({'duration':.2,'segments':[{'actor':'hero','file':'a.wav','at':0}]},d,d/'x.wav')

class WorkflowIntegration(unittest.TestCase):
    def test_prepare_failure_rolls_back_reserved_projects(self):
        from production_engine import workflow
        with tempfile.TemporaryDirectory() as td:
            d=Path(td)
            def partial(*args):
                (d/'episode').mkdir();(d/'episode_visual').mkdir();raise RuntimeError('simulated failure')
            with patch.object(workflow,'project',side_effect=lambda n:d/n),patch.object(workflow,'_initialize',side_effect=partial):
                with self.assertRaises(RuntimeError):workflow.initialize('episode','hybrid','story','ref')
            self.assertEqual(list(d.iterdir()),[])
    def test_missing_parent_propagates(self):
        rig={'bones':[{'name':'upper','from':'a','to':'b','rest_rotation':np.eye(3).tolist()},{'name':'lower','parent':'upper','from':'b','to':'c','rest_rotation':np.eye(3).tolist()}]}
        out=solve.retarget({'frames':[{'time':t,'joints':{'b':[0,0,0],'c':[1,0,0]}} for t in (0,1)]},rig)
        self.assertEqual(out['frames'][0]['missing_bones'],['upper','lower'])
    def test_external_provider_contract_loopback(self):
        from http.server import HTTPServer,BaseHTTPRequestHandler
        from threading import Thread
        got={}
        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                got.update(json.loads(self.rfile.read(int(self.headers['Content-Length']))));body=json.dumps({'choices':[{'message':{'content':json.dumps({'cast':{'leo':'red'},'beats':[]})}}]}).encode();self.send_response(200);self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
            def log_message(self,*args):pass
        with HTTPServer(('127.0.0.1',0),Handler) as server:
            thread=Thread(target=server.serve_forever,daemon=True);thread.start()
            try:result=planner.request_model(f'http://127.0.0.1:{server.server_port}/v1/chat/completions','test',None,[{'role':'user','content':'test'}]);self.assertEqual(result['cast'],{'leo':'red'});self.assertEqual(got['model'],'test')
            finally:server.shutdown();thread.join()
    def test_reference_motion_and_dialogue_apply_bake(self):
        from studio_tools import apply_motion,apply_dialogue
        from reference_engine.runtime import load_clip
        with tempfile.TemporaryDirectory() as td:
            d=Path(td);write(d/'reference.json',{});plan={'total_frames':30,'cast':{'hero':'cinema_hero_v1'},'characters':{'hero':{'wardrobe':{}}},'beats':[{'start_frame':0,'end_frame':30,'set':'baseplate','place':{'hero':[0,0,0]},'do':[],'shots':[{'at':0,'on':'hero','size':'medium','move':'hold','amount':0}]}]};write(d/'reference_plan.json',plan)
            j={'left_shoulder':[-1,0,5],'right_shoulder':[1,0,5],'left_wrist':[-1,2,5],'right_wrist':[1,0,3],'left_hip':[-.5,0,3],'right_hip':[.5,0,3],'left_ankle':[-.5,0,0],'right_ankle':[.5,0,0]};write(d/'landmarks.json',{'frames':[{'time':0,'joints':j},{'time':1,'joints':j}]});apply_motion(d,0,'hero',d/'landmarks.json')
            report={'schema':'dialogue-performance/v1','duration':1,'segments':[{'actor':'hero','phonemes':[{'start':.1,'end':.5,'phoneme':'M'}]}]};write(d/'dialogue.json',report);apply_dialogue(d,d/'dialogue.json')
            fps,_,_,build=load_clip(d);b=build(0).bake(fps);self.assertEqual(len(b['frames']),30);self.assertEqual(b['frames'][6]['actors']['hero']['facial']['viseme'],'m');self.assertFalse(read(d/'reference_plan.json')['beats'][0]['review']['visual'])
    def test_native_audio_mixer_accepts_stereo_dialogue(self):
        from reference_engine.common import run
        import sys
        with tempfile.TemporaryDirectory() as td:
            d=Path(td);(d/'audio').mkdir();t=np.arange(48000)/48000;sf.write(d/'audio/vo.wav',.05*np.sin(2*np.pi*440*t),48000);sf.write(d/'audio/dialogue.wav',np.c_[.15*np.sin(2*np.pi*700*t),np.zeros(len(t))],48000)
            run([sys.executable,ROOT/'audio_tools/mix.py','1'],cwd=d,capture_output=True,text=True);x,sr=sf.read(d/'audio/final_audio.wav');self.assertEqual((len(x),x.shape[1],sr),(48000,2,48000));self.assertGreater(np.max(abs(x[:,0]-x[:,1])),.005)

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
