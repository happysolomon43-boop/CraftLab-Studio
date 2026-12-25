import copy, math, tempfile, unittest
from pathlib import Path
import numpy as np
from reference_engine.runtime import load_clip
from roblox_adapter.adapter import story_module as town
from reference_engine.common import write,read,run,B,ROOT,digest
from motion_engine import clips,kinematics as kin,runtime as m,dog,dialogue,audio

class Motion(unittest.TestCase):
    def setUp(self):
        self.p=town();self.S=self.p.anim.Scene('motion',duration=1);self.a=self.S.actor('hero','ben')
    def track(self,**kw):return {'actor':'hero','clip':'talk','at':0,'until':1,'fade_in':.2,'fade_out':.2,**kw}
    def contact(self,**kw):return {'actor':'hero','limb':'right_hand','target':[1,math.sqrt(2.5),3.5],'at':0,'until':1,'fade_in':0,'fade_out':0,**kw}
    def test_named_clips_all_validate(self):
        for name in clips.LIBRARY:
            with self.subTest(name=name):
                tr=m.prepare_clip(self.track(clip=name),lambda x:x,1);v,w=clips.clip_sample(tr,.5);self.assertTrue(v);self.assertAlmostEqual(w,1)
    def test_envelope_and_preserve_unlisted_channels(self):
        self.a.key(0,{'root.x':3,'larm.swing':10});base=self.a.sample(0);m.bind(self.S,{'tracks':[self.track()]});self.assertEqual(self.a.sample(0),base);self.assertGreater(self.a.sample(.25)['rarm.swing'],20);self.assertEqual(self.a.sample(.5)['root.x'],3);self.assertEqual(self.a.sample(1)['larm.swing'],10)
    def test_priority_and_additive(self):
        k=lambda n:[{'u':0,'pose':{'head.nod':n}},{'u':1,'pose':{'head.nod':n}}]
        raw={'actor':'hero','at':0,'until':1,'fade_in':0,'fade_out':0}
        m.bind(self.S,{'tracks':[{**raw,'keys':k(20),'priority':0},{**raw,'keys':k(5),'priority':1,'mode':'additive'}]});self.assertAlmostEqual(self.a.sample(.5)['head.nod'],25)
    def test_loop_fraction_and_endpoints(self):
        tr=m.prepare_clip(self.track(clip='walk',loop=True,cycles=2.5,fade_in=0,fade_out=0),lambda x:x,1);self.assertAlmostEqual(clips.clip_sample(tr,1)[0]['lleg.swing'],-30);self.assertAlmostEqual(clips.clip_sample(tr,.4)[0]['lleg.swing'],30)
        with self.assertRaises(ValueError):m.prepare_clip(self.track(clip='reach',loop=True,cycles=2),lambda x:x,1)
    def test_bad_tracks_fail(self):
        for raw in [self.track(clip='nonexistent'),self.track(at=1),self.track(weight=True),self.track(fade_in=.9),self.track(cycles=2),self.track(priority=1000),self.track(actor='missing')]:
            with self.subTest(raw=raw),self.assertRaises(ValueError):m.bind(self.S,{'tracks':[raw]})
        with self.assertRaises(ValueError):m.bind(self.S,{'tracks':[{'actor':'hero','at':0,'until':1,'keys':[{'u':0,'pose':{'head.nod':0}},{'u':1,'pose':{'bad.channel':1}}]}]})
    def test_random_fk_ik_rigid_segments(self):
        rng=np.random.default_rng(19)
        for asset in ('ben','cinema_hero_v1_winter'):
            a=self.S.actor(asset,asset)
            for limb in kin.LIMBS:
                for _ in range(12):
                    p=a.sample(0);p.update({'root.ground':0,'root.yaw':float(rng.uniform(-180,180)),'torso.pitch':float(rng.uniform(-45,45)),'torso.roll':float(rng.uniform(-35,35))});o,B,M,v=kin.basis(a,p,limb);dir=rng.normal(size=3);target=o+dir/np.linalg.norm(dir)*np.linalg.norm(v);q=kin.aim(a,p,limb,target);self.assertLess(np.linalg.norm(kin.endpoint(a,q,limb)-target),1e-6)
    def test_exact_contact(self):
        m.bind(self.S,{'contacts':[self.contact()]});data=self.S.bake(30);rep=data['motion_report'];self.assertTrue(rep['passed']);self.assertLess(rep['metrics'][0]['max_error'],1e-7);self.assertEqual(len(data['frames']),30)
    def test_unreachable_contact_fails_qc(self):
        m.bind(self.S,{'contacts':[self.contact(target=[100,0,3]) ]});r=self.S.bake(30)['motion_report'];self.assertFalse(r['passed']);self.assertGreater(r['metrics'][0]['max_error'],90)
    def test_foot_lock_bounded(self):
        start=kin.endpoint(self.a,self.a.sample(0),'left_foot');self.a.key(0,{'root.x':0});self.a.key(1,{'root.x':.3},'linear');m.bind(self.S,{'contacts':[self.contact(limb='left_foot',target=list(map(float,start)),root_shift=.35,tolerance=.005)]});r=self.S.bake(30)['motion_report'];self.assertTrue(r['passed']);self.assertLess(r['metrics'][0]['max_error'],1e-6);self.assertAlmostEqual(self.a.sample(.8)['root.x'],0)
    def test_moving_target_trajectory(self):
        q={'keys':[{'at':0,'pos':[1,math.sqrt(2.5),3.5]},{'at':1,'pos':[1,-math.sqrt(2.5),3.5]}]};m.bind(self.S,{'contacts':[self.contact(target=q)]});self.assertFalse(self.S.bake(30)['motion_report']['passed']);self.assertTrue(np.isfinite(self.a.sample(.4)['rarm.swing']))
    def test_shared_handshake_contact(self):
        self.a.ch['root.x'].default=-1.5;b=self.S.actor('friend','ben',x=1.5);target=[0,1.5,3.5];m.bind(self.S,{'contacts':[self.contact(target=target),self.contact(actor='friend',limb='left_hand',target=target)]});r=self.S.bake(30)['motion_report'];self.assertTrue(r['passed']);self.assertLess(np.linalg.norm(kin.endpoint(self.a,self.a.sample(.5),'right_hand')-kin.endpoint(b,b.sample(.5),'left_hand')),1e-7)
    def test_gaze_and_motion_target(self):
        b=self.S.actor('friend','ben',x=-4,y=4);m.bind(self.S,{'gaze':[{'actor':'hero','target':{'actor':'friend','point':'head'},'at':0,'until':1,'fade_in':0,'fade_out':0}]});self.assertAlmostEqual(self.a.sample(.5)['head.turn'],45);self.assertAlmostEqual(self.a.sample(.5)['head.nod'],0)
    def test_prop_attachment_and_release(self):
        pos=list(map(float,kin.endpoint(self.a,self.a.sample(0),'right_hand')));self.S.props.append({'kind':'lib','prop':'mug','name':'cup','pos':pos,'size':[1,1,1]});self.a.key(0,{'root.x':0});self.a.key(1,{'root.x':1},'linear');m.bind(self.S,{'attachments':[{'actor':'hero','limb':'right_hand','prop':'cup','at':0,'until':.5}]});data=self.S.bake(30);p=data['props'][0];self.assertTrue(data['motion_report']['passed']);self.assertEqual(len(p['path']),30);self.assertAlmostEqual(p['path'][15][1],p['path'][29][1]);self.assertNotIn('path',self.S.props[0]);self.assertEqual(data,self.S.bake(30))
    def test_pickup_jump_flagged(self):
        self.S.props.append({'kind':'lib','prop':'mug','name':'cup','pos':[9,0,0],'size':[1,1,1]});m.bind(self.S,{'attachments':[{'actor':'hero','limb':'right_hand','prop':'cup','at':0,'until':.5}]});self.assertFalse(self.S.bake(30)['motion_report']['passed'])
    def test_overlap_rejected(self):
        with self.assertRaises(ValueError):m.bind(self.S,{'contacts':[self.contact(),self.contact(at=.4)]})
    def test_dog_actions_ground_and_fps(self):
        for action in dog.ACTIONS:
            tr={'at':0,'until':1,'fade_in':0,'fade_out':0,'weight':1,'cycles':2,'action':action}
            for t in np.linspace(0,1,21):
                q=dog.sample([tr],float(t));z=dog.lowest(q)+q['body_z'];self.assertGreaterEqual(z,-1e-8)
                if action!='jump':self.assertAlmostEqual(z,0)
        self.S.props.append({'kind':'turkey','style':'dog','name':'dog','pos':[0,3,0],'path':[[0,0,3,0,0,0],[1,0,4,0,0,0]]});m.bind(self.S,{'animals':[{'animal':'dog','action':'walk','at':0,'until':1,'cycles':2}]});b=self.S.bake(30);self.assertEqual(len(b['props'][0]['dog_pose']),30);self.assertEqual(b['props'][0]['path'],self.S.props[0]['path'])
    def test_phoneme_schedule_and_merging(self):
        seg=[{'start':.1,'end':.2,'phoneme':'M'},{'start':.2,'end':.3,'phoneme':'AY1'},{'start':.4,'end':.6,'phoneme':'OW1'}];k=dialogue.schedule(seg,1);self.assertEqual(k[1],{'at':.2,'viseme':'a'});self.assertIn({'at':.3,'viseme':'rest'},k);self.assertEqual(dialogue.merge([{'at':.2,'emotion':'happy'}],k)[1],{'at':.2,'emotion':'happy','viseme':'a'});
        with self.assertRaises(ValueError):dialogue.schedule(seg+[{'start':.5,'end':.7,'phoneme':'Z'}],1)
        with self.assertRaises(ValueError):dialogue.viseme('unknown')
    def test_real_audio_energy(self):
        with tempfile.TemporaryDirectory() as td:
            f=Path(td)/'speech.wav';run(['ffmpeg','-v','error','-y','-f','lavfi','-i','anullsrc=r=16000:cl=mono:d=0.3','-f','lavfi','-i','sine=f=440:r=16000:d=0.4','-f','lavfi','-i','anullsrc=r=16000:cl=mono:d=0.3','-filter_complex','[0:a][1:a][2:a]concat=n=3:v=0:a=1',f]);before=digest(f);r=audio.analyze(f,0,1);self.assertEqual(digest(f),before);self.assertEqual(len(r['frames']),30);self.assertEqual(r['rough_open_close_keys'][0]['viseme'],'rest');self.assertIn({'at':.3,'viseme':'a'},r['rough_open_close_keys']);self.assertEqual(r['rough_open_close_keys'][-1],{'at':.7,'viseme':'rest'})
    def test_native_script_word_anchor_dialogue_and_dog(self):
        with tempfile.TemporaryDirectory() as td:
            d=Path(td);write(d/'plan.json',{'cast':{'hero':'cinema_hero_v1'},'beats':[{'text':'Hello friend today','place':{'hero':[0,0,0]},'set':'baseplate','life':[0,0],'do':[],'turkeys':[{'id':'rusty','style':'dog','at':[0,4,0]}],'shots':[{'at':0,'on':'hero','size':'medium','move':'hold'}],'motion':{'tracks':[{'actor':'hero','clip':'talk','at':'w0','until':'w2'}],'dialogue':[{'actor':'hero','phonemes':[{'start':.2,'end':.4,'phoneme':'M'}]}],'animals':[{'animal':'rusty','action':'wag','at':0,'until':.7,'cycles':2}]}}]});s=self.p.build_beat(self.p.Plan(str(d),fps=30),0);b=s.bake(30);self.assertEqual(b['frames'][6]['actors']['hero']['facial']['viseme'],'m');self.assertTrue(next(p for p in b['props'] if p.get('name')=='rusty')['dog_pose']);self.assertTrue(b['motion_report']['passed'])
    def test_reference_clock_and_wardrobe(self):
        with tempfile.TemporaryDirectory() as td:
            d=Path(td);write(d/'reference_plan.json',{'total_frames':30,'cast':{'hero':'cinema_hero_v1'},'characters':{'hero':{'wardrobe':{'winter':'cinema_hero_v1_winter'}}},'beats':[{'start_frame':0,'end_frame':30,'set':'baseplate','place':{'hero':[0,0,0]},'do':[],'wardrobe':{'hero':'winter'},'shots':[{'at':0,'on':'hero','size':'medium','move':'hold','amount':0}],'motion':{'tracks':[self.track(clip='wave')],'dialogue':[{'actor':'hero','phonemes':[{'start':.2,'end':.4,'phoneme':'M'}]}]}}]});fps,_,_,build=load_clip(d);b=build(0).bake(fps);self.assertEqual(len(b['frames']),30);self.assertEqual(b['actors']['hero'],'cinema_hero_v1_winter');self.assertEqual(b['frames'][6]['actors']['hero']['facial']['viseme'],'m');self.assertTrue(b['motion_report']['passed'])
    def test_joint_limits_residual(self):
        m.bind(self.S,{'contacts':[self.contact(joint_limits={'swing':[-15,15]})]});r=self.S.bake(30)['motion_report'];self.assertFalse(r['passed']);self.assertLessEqual(abs(self.a.sample(.5)['rarm.swing']),15+1e-7)
    def test_prop_local_target_follows_hinge(self):
        p={'kind':'lib','prop':'door_leaf','name':'door','pos':[2,4,0],'scale':2,'path':[[0,2,4,0,0,0],[1,2,4,90,0,0]]};self.S.props.append(p);target={'prop':'door','local_offset':[1,0,1]};self.assertTrue(np.allclose(m.target_pos(target,0,{}, {'door':p}),[4,4,2]));self.assertTrue(np.allclose(m.target_pos(target,1,{}, {'door':p}),[2,6,2]))
    def test_continuous_euler_preserves_rotation(self):
        rng=np.random.default_rng(2)
        for order in ('XYZ','XZY'):
            for _ in range(50):
                q=rng.uniform(-math.pi,math.pi,3);prev=rng.uniform(-10,10,3);v=kin.continuous_euler(q,prev,order);self.assertTrue(np.allclose(self.p.anim.euler_matrix(q,order),self.p.anim.euler_matrix(v,order),atol=1e-8))
        self.assertLess(abs(kin.continuous_euler([-math.pi+.01,0,0],[math.pi-.01,0,0],'XYZ')[0]-(math.pi-.01)),.03)
    def test_hand_orientation_quaternions(self):
        pos=list(map(float,kin.endpoint(self.a,self.a.sample(0),'right_hand')));self.S.props.append({'kind':'lib','prop':'mug','name':'cup','pos':pos,'size':[1,1,1]});self.a.key(0,{'rarm.swing':0});self.a.key(1,{'rarm.swing':90},'linear');m.bind(self.S,{'attachments':[{'actor':'hero','limb':'right_hand','prop':'cup','at':0,'until':.8,'orientation':'hand','rotation':[0,0,20]}]});p=self.S.bake(30)['props'][0];q=np.array([r[1:] for r in p['orientation_path']]);self.assertEqual(q.shape,(30,4));self.assertTrue(np.allclose(np.linalg.norm(q,axis=1),1));self.assertTrue(np.all(np.sum(q[1:]*q[:-1],axis=1)>=0));self.assertTrue(np.allclose(q[-1],q[24]));self.assertFalse(np.allclose(q[0],q[15]))
    def test_dog_rig_rest_geometry_mock_hierarchy(self):
        # Mock Blender object construction only. Verifies the real rig builder's parenting and rest transforms.
        import importlib.util,sys,types
        from unittest.mock import patch
        class Obj(dict):
            def __init__(self,name,loc=(0,0,0)):super().__init__();self.name=name;self.location=loc;self.parent=None
        class Kit:
            def __init__(self):self.root=Obj('root');self.meshes=[]
            def box(self,size,loc,*a,**kw):return self.mesh(loc)
            def sphere(self,r,loc,*a,**kw):return self.mesh(loc)
            def mesh(self,loc):o=Obj('mesh',loc);o.parent=self.root;self.meshes.append(o);return o
        piv=[]
        def new(name,_):o=Obj(name);piv.append(o);return o
        bpy=types.SimpleNamespace(data=types.SimpleNamespace(objects=types.SimpleNamespace(new=new)),context=types.SimpleNamespace(scene=types.SimpleNamespace(collection=types.SimpleNamespace(objects=types.SimpleNamespace(link=lambda ob:None)))))
        with patch.dict(sys.modules,{'bpy':bpy,'proplib':types.ModuleType('proplib')}):
            spec=importlib.util.spec_from_file_location('dog_rig_test',ROOT/'bounce'/'render'/'creatures.py');mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod);a,b=Kit(),Kit();mod.dog(a,chest=True);mod.dog(b,chest=True,rig=True)
        def world(o):return np.array(o.location)+(world(o.parent) if o.parent is not None else np.zeros(3))
        self.assertEqual({p['dog_motion_joint'] for p in piv},set(dog.JOINTS)|{'body'});self.assertEqual(len(a.meshes),len(b.meshes));self.assertTrue(all(np.allclose(world(x),world(y)) for x,y in zip(a.meshes,b.meshes)))
    def test_smoke_fixture_bakes(self):
        from motion_engine.smoke import fixture
        b=fixture().bake(30);self.assertEqual(len(b['frames']),36);self.assertTrue(b['motion_report']['passed']);self.assertTrue(any(p.get('dog_pose') for p in b['props']))


class ReferenceProduction(unittest.TestCase):
    def test_actual_reference_validation_audio_and_signature(self):
        from reference_engine.analyze import analyze
        from reference_engine.validate import validate
        from reference_engine.render import signature,mux,audio_hash
        import shutil,uuid
        name='test_motion_'+uuid.uuid4().hex[:8];clip=B/'clips'/name
        try:
            with tempfile.TemporaryDirectory() as td:
                d=Path(td);src=d/'source.mp4';run(['ffmpeg','-v','error','-y','-f','lavfi','-i','color=c=blue:s=90x160:r=30:d=1','-f','lavfi','-i','sine=f=440:r=48000:d=1','-c:v','libx264','-pix_fmt','yuv420p','-c:a','aac','-shortest',src]);analyze(src,name);p=read(clip/'reference_plan.json');p['timeline_review']={'approved':True,'notes':'Synthetic test one shot'};p['cast']={'hero':'ben'};p['characters']={'hero':{'appearance':'Bundled avatar','evidence':['shot_001']}};b=p['beats'][0];b.update(description='Synthetic motion fixture',set='baseplate',place={'hero':[0,0,0]},do=[],shots=[{'at':0,'on':'hero','size':'medium','height':'chest','az':0,'move':'hold','amount':0,'drift':0}],review={'visual':True,'notes':'Synthetic solid colour test; no actual reference actor'},motion={'tracks':[{'actor':'hero','clip':'talk','at':0,'until':1,'fade_in':.15,'fade_out':.15}]});write(clip/'reference_plan.json',p);r=validate(clip);self.assertTrue(r['passed']);sig=signature(clip)
                fps,_,_,build=load_clip(clip);data=build(0).bake(fps);self.assertEqual(len(data['frames']),30);self.assertIn('motion_report',data);self.assertTrue(data['motion_report']['passed'])
                # Encode stand-in frames from a generated test source, not an actual Blender render.
                silent=d/'silent.mp4';final=d/'final.mp4';run(['ffmpeg','-v','error','-y','-i',src,'-map','0:v:0','-c:v','copy',silent]);mux(silent,src,final);self.assertEqual(audio_hash(src),audio_hash(final))
                b['motion']['contacts']=[{'actor':'hero','limb':'right_hand','target':[100,0,0],'at':0,'until':1,'fade_in':0,'fade_out':0}];write(clip/'reference_plan.json',p);self.assertNotEqual(sig,signature(clip))
                with self.assertRaisesRegex(ValueError,'QC flagged'):validate(clip)
                self.assertTrue(any('residual' in q['message'] for q in read(clip/'validation.json')['issues']))
        finally:shutil.rmtree(clip,ignore_errors=True)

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
