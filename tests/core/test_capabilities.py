import copy, math, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
import numpy as np
from PIL import Image
from scipy.spatial.transform import Rotation
import soundfile as sf
from reference_engine.common import write,read,digest
from roblox_adapter.adapter import story_module as town
from rigging_engine import monocular,refine,native_armature
from world_engine import generate,layout
from physics_engine import cloth,rotating,runtime as physics
from visual_asset_engine import surface,neural
from audio_tools import spatial,performance
from director_engine import planner,continuity


class CameraMotion(unittest.TestCase):
    def mono(self):
        return {'intrinsics':[[100,0,50],[0,100,50],[0,0,1]],'camera_rotation':np.eye(3).tolist(),'camera_center':[0,0,0],'root':'a','bones':[{'a':'a','b':'b','length':1}], 'frames':[{'time':t,'root_depth':5,'joints':{'a':[50,50,1],'b':[70,50,1]}} for t in (0,1)]}
    def test_monocular_constrained_reprojection(self):
        result=monocular.reconstruct(self.mono());self.assertEqual(result['source'],'constrained_monocular_estimate');self.assertTrue(result['requires_review']);j=result['frames'][0]['joints'];np.testing.assert_allclose(j['a'],[0,0,5],atol=1e-5);self.assertAlmostEqual(np.linalg.norm(np.array(j['a'])-j['b']),1,places=5)
    def test_low_confidence_refused(self):
        d=self.mono();d['frames'][0]['joints']['a'][2]=.1
        with self.assertRaises(ValueError):monocular.reconstruct(d)
    def test_inconsistent_depth_constraints(self):
        d=self.mono();d['bones'][0]['length']=.1
        with self.assertRaises(ValueError):monocular.reconstruct(d)
    def test_foot_contact_preserves_lengths(self):
        d={'frames':[{'time':t,'joints':{'left_ankle':[.1*t,0,0],'left_hip':[.1*t,0,2]}} for t in (0,.5,1)]};r=refine.refine(d,[{'joint':'left_ankle','start':0,'end':1,'anchor':[0,0,0]}]);self.assertEqual(r['contact_refinement']['corrected_frames'],3);self.assertEqual(r['frames'][-1]['joints']['left_ankle'],[0,0,0]);self.assertEqual(r['frames'][-1]['joints']['left_hip'],[0,0,2]);self.assertEqual(d['frames'][-1]['joints']['left_ankle'],[.1,0,0])
    def test_conflicting_contact_rejected(self):
        d={'frames':[{'time':t,'joints':{'left_ankle':[0,0,0],'right_ankle':[1,0,0]}} for t in (0,1)]}
        with self.assertRaises(ValueError):refine.refine(d,[{'joint':'left_ankle','start':0,'end':1,'anchor':[0,0,0]},{'joint':'right_ankle','start':0,'end':1,'anchor':[1.4,0,0]}])
    def test_action_evidence(self):
        j={'left_hip':[-.5,0,3],'right_hip':[.5,0,3],'left_wrist':[-1,0,6],'right_wrist':[1,0,3],'left_shoulder':[-1,0,5],'right_shoulder':[1,0,5],'left_ankle':[-.5,0,0],'right_ankle':[.5,0,0]};d={'frames':[{'time':t,'joints':{k:[x+t,y,z] for k,(x,y,z) in j.items()}} for t in (0,1)]};r=refine.evidence(d);self.assertEqual(r['frames'][1]['raised_hands'],['left']);self.assertAlmostEqual(r['frames'][1]['planar_speed'],1)


class Articulated(unittest.TestCase):
    def action(self):
        return {'schema':'skeletal-action/v1','rig':{'bones':[{'name':'arm','from':'a','to':'b','rest_rotation':np.eye(3).tolist()}]},'frames':[{'time':t,'rotation_quaternions':{'arm':[1,0,0,0]},'missing_bones':[]} for t in (0,1)]}
    def test_action_contract(self):
        native_armature.validate_action(self.action());a=self.action();a['frames'][1]['rotation_quaternions']['arm']=[2,0,0,0]
        with self.assertRaises(ValueError):native_armature.validate_action(a)
    def test_registry_integrity_and_native_bake(self):
        # Container bytes are a registry fixture, NOT a Blender file acceptance test.
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);b=root/'model.blend';b.write_bytes(b'BLENDER-fixture');a=root/'action.json';write(a,self.action())
            with patch.object(native_armature,'LIB',root/'library'):
                m=native_armature.register('rig_fixture',b,a,'Collection','Armature','Test fixture','Author','Synthetic contract');self.assertEqual(m['files']['model.blend'],digest(b));s=town().anim.Scene('rig',duration=1,set_name='baseplate');s.actor('hero','red');native_armature.bind(s,{'hero':{'asset':'rig_fixture'}});data=s.bake(30);self.assertEqual(data['articulated']['hero']['files'],m['files']);self.assertEqual(len(data['frames']),30)
                (root/'library/rig_fixture/action.json').write_text('{}')
                with self.assertRaises(ValueError):native_armature.get('rig_fixture')
    def test_short_action_rejected(self):
        with patch.object(native_armature,'get',return_value=(None,{'files':{}},self.action())):
            s=town().anim.Scene('rig',duration=2,set_name='baseplate');s.actor('hero','red')
            with self.assertRaises(ValueError):native_armature.bind(s,{'hero':{'asset':'rig_fixture'}})


class Dynamics(unittest.TestCase):
    def cloth_spec(self):return {'name':'banner','origin':[0,0,5],'size':[2,3],'rows':5,'cols':5,'wind':[0,4,0]}
    def test_cloth_pins_and_motion(self):
        r=cloth.simulate(self.cloth_spec(),20,30);v=np.asarray(r['vertices']);np.testing.assert_allclose(v[0,:5],v[-1,:5],atol=1e-10);self.assertGreater(np.max(abs(v[-1,:,1])),.01);self.assertLess(r['max_relative_constraint_error'],.15);self.assertEqual(len(r['faces']),32)
    def test_cloth_native_bake(self):
        s=town().anim.Scene('fabric',duration=.5,set_name='baseplate');s.actor('hero','red');physics.bind(s,{'cloth':[self.cloth_spec()]});d=s.bake(30);self.assertEqual(len(d['physics']['cloth'][0]['vertices']),15);self.assertEqual(d['physics_report']['cloth'][0]['name'],'banner')
    def test_cloth_invalid_initial_collider(self):
        spec=self.cloth_spec();spec['spheres']=[{'center':[0,0,3],'radius':1}]
        with self.assertRaises(ValueError):cloth.simulate(spec,5,30)
    def test_rotational_floor_friction(self):
        p=[{'pos':[0,0,.5],'radius':.5,'mass':1,'velocity':[3,0,0]}];a,r=rotating.simulate(p,30,30,friction=.6);self.assertGreater(r['contact_impulses'],0);self.assertGreater(abs(r['final_angular_velocity'][0][1]),.1);self.assertNotEqual(a[-1]['quaternions'][0],[1,0,0,0]);self.assertAlmostEqual(sum(x*x for x in a[-1]['quaternions'][0]),1)
    def test_rotating_momentum_transfer(self):
        p=[{'pos':[-2,0,1],'radius':.5,'mass':1,'velocity':[4,0,0]},{'pos':[0,0,1],'radius':.5,'mass':1,'velocity':[0,0,0]}];r,stats=rotating.simulate(p,30,30,gravity=0,restitution=1,friction=0);self.assertGreater(r[-1]['centers'][1][0],2);self.assertAlmostEqual(r[-1]['centers'][0][0],-1,delta=.05)
    def test_rotation_native_paths(self):
        s=town().anim.Scene('spin',duration=.5,set_name='baseplate');s.actor('hero','red',x=10);s.props.append(dict(kind='lib',prop='mug',name='cup',pos=[0,0,0],size=[1,1,1],yaw=0,scale=1));physics.bind(s,{'rotating':[{'bodies':[{'prop':'cup','radius':.5,'mass':1,'velocity':[3,0,0]}]}]});r=s.bake(30);p=r['props'][0];self.assertEqual(len(p['path']),15);self.assertEqual(len(p['orientation_path']),15);self.assertNotEqual(p['orientation_path'][-1][1:],[1,0,0,0])


class World(unittest.TestCase):
    def floorplan(self):return {'name':'rooms','kind':'floorplan','width':32,'depth':24,'rooms':[{'name':'a','bounds':[-12,-8,0,8],'doors':[{'side':'east','center':0,'width':4}]},{'name':'b','bounds':[0,-8,12,8],'doors':[{'side':'west','center':0,'width':4}]}]}
    def test_shared_door_route(self):
        r=generate.recipe(self.floorplan());p=layout.route(r,[-5,-3],[5,3]);self.assertGreater(p['distance'],10);self.assertTrue(any(abs(x)<.01 and abs(y)<1.5 for x,y in p['points']));self.assertEqual(p['points'][0],[-5.,-3.]);self.assertEqual(p['points'][-1],[5.,3.])
    def test_door_mismatch_refused(self):
        spec=self.floorplan();spec['rooms'][1]['doors']=[]
        with self.assertRaises(ValueError):generate.recipe(spec)
    def test_blocked_route(self):
        r=generate.recipe(self.floorplan());r['objects'].append({'kind':'box','pos':[0,0,2],'size':[1,4,4]})
        with self.assertRaises(ValueError):layout.route(r,[-5,0],[5,0])
    def test_district_and_terrain_determinism(self):
        for kind in ('district','terrain'):
            r={'name':'world','kind':kind,'width':64,'depth':64,'seed':4};a=generate.recipe(r);self.assertEqual(a,generate.recipe(r));self.assertGreater(len(a['objects']),10)
    def test_floorplan_native_publication(self):
        from reference_engine import set_builder
        with tempfile.TemporaryDirectory() as td,patch.object(set_builder,'LIB',Path(td)):
            p=generate.publish(self.floorplan());self.assertEqual(read(p)['reference_geometry'],generate.recipe(self.floorplan())['objects']);compile(p.with_suffix('.py').read_text(),str(p),'exec')


class Visual(unittest.TestCase):
    def test_uv_projection_and_native_mesh_import(self):
        from character_engine.import_obj import convert
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);mesh=root/'triangle.obj';mesh.write_text('v -1 -1 5\nv 0 1 5\nv 1 -1 5\nf 1 2 3\n');Image.new('RGBA',(80,80),(26,170,84,255)).save(root/'view.png');P=[[100,0,40,0],[0,100,40,0],[0,0,1,0]];out=root/'atlas';r=surface.atlas(mesh,[{'image':'view.png','projection':P,'center':[0,0,0]}],root,out,128);self.assertGreater(r['coverage'],.7);self.assertTrue((out/'texture.png').is_file());m=convert(out/'mesh.obj');self.assertEqual(len(m['faces']),1);self.assertNotEqual(m['uvs'][0],m['uvs'][1])
    def test_unseen_surface_not_fabricated(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);mesh=root/'triangle.obj';mesh.write_text('v -1 -1 5\nv 1 -1 5\nv 0 1 5\nf 1 2 3\n');Image.new('RGBA',(80,80),(26,170,84,255)).save(root/'view.png');P=[[100,0,40,0],[0,100,40,0],[0,0,1,0]]
            with self.assertRaises(ValueError):surface.atlas(mesh,[{'image':'view.png','projection':P,'center':[0,0,0]}],root,root/'atlas',128)
    def test_neural_occupancy_decoding_mesh(self):
        from visual_asset_engine.reconstruct import write_occupancy
        from character_engine.import_obj import convert
        a=np.full((1,1,8,8,8),-5.);a[:,:,2:6,2:6,2:6]=5;occ=neural.decode(a,logits=True);self.assertEqual(int(occ.sum()),64)
        with tempfile.TemporaryDirectory() as td:
            p=Path(td)/'mesh.obj';_,v,f=write_occupancy(occ,[0,0,0],[1,1,1],p);self.assertEqual(len(f),192);self.assertEqual(len(convert(p)['faces']),192)
    def test_neural_invalid_volume(self):
        with self.assertRaises(ValueError):neural.decode(np.zeros((8,9,8)))


class AudioDirector(unittest.TestCase):
    def test_spatial_motion_pan_and_gain(self):
        x=np.ones(4800);y=spatial.pan_curve(x,48000,[[0,-1,0,0],[.1,1,0,0]]);self.assertGreater(y[0,0],.99);self.assertLess(y[0,1],1e-8);self.assertGreater(y[-1,1],.99)
        y=spatial.pan_curve(x,48000,[[0,0,4,0],[.1,0,4,0]]);self.assertAlmostEqual(np.linalg.norm(y[0]),.25)
    def test_spatial_dialogue_native_layer(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);sf.write(root/'stem.wav',np.sin(np.arange(4800)*.04)*.2,48000);r=performance.render({'duration':.2,'segments':[{'actor':'hero','file':'stem.wav','at':0,'spatial':[[0,-1,0,0],[.1,1,0,0]]}]},root,root/'mix.wav');a,rate=sf.read(root/'mix.wav');self.assertEqual(a.shape,(9600,2));self.assertGreater(np.sum(a[:2000,0]**2),np.sum(a[:2000,1]**2));self.assertGreater(np.sum(a[2800:4800,1]**2),np.sum(a[2800:4800,0]**2));self.assertEqual(r['samples'],9600)
    def test_ica_known_mixture(self):
        rng=np.random.default_rng(2);s=np.stack([rng.laplace(size=12000),rng.uniform(-1,1,size=12000)],axis=1);x=s@np.array([[1,.3],[.5,1]]);y,r=spatial.separate(x);corr=abs(np.corrcoef(s.T,y.T)[:2,2:]);self.assertTrue(np.all(corr.max(axis=1)>.97));self.assertNotEqual(corr.argmax(axis=1)[0],corr.argmax(axis=1)[1])
    def test_ica_refuses_mono_duplicate(self):
        x=np.sin(np.arange(2000));
        with self.assertRaises(ValueError):spatial.separate(np.stack([x,x],axis=1))
    def test_enrolled_speaker_candidates(self):
        with tempfile.TemporaryDirectory() as td:
            p=Path(td);t=np.arange(16000)/16000
            for n,f in [('a',220),('b',1400),('sample',220)]:sf.write(p/(n+'.wav'),.5*np.sin(2*np.pi*f*t),16000)
            r=spatial.match({'enrolled':{'a':['a.wav'],'b':['b.wav']},'segments':['sample.wav'],'margin':.001},p);self.assertEqual(r['segments'][0]['candidate'],'a')
    def test_director_negation(self):
        p={'cast':{},'beats':[{'text':'Leo did not walk in the park.'}]};a={'character':{'red'},'set':{'park','baseplate'},'prop':set()};r=planner.local_plan(p,{'leo':'red'},a);self.assertEqual(r['beats'][0]['do'],[])
    def test_continuity_flags(self):
        p={'cast':{'hero':'red','friend':'mia'},'beats':[{'set':'park','place':{'hero':[0,0,0]},'do':[{'who':'hero','do':'walk','to':[0,5]}]},{'set':'park','place':{'hero':[0,0,0],'friend':[.5,0,0]},'shots':[{'on':['hero','friend'],'size':'close'}]}]};r=continuity.review(p);codes={f['code'] for f in r['flags']};self.assertEqual(codes,{'same_set_position_jump','actor_overlap_risk','tight_group_framing'});self.assertTrue(r['requires_review'])

class ExtendedContracts(unittest.TestCase):
    def test_shape_tracks(self):
        a=Articulated().action();a['shape_tracks']=[{'object':'Face','shape':'Smile','keys':[[0,0],[.5,1],[1,0]]}];native_armature.validate_action(a)
        a['shape_tracks'][0]['keys'][1][1]=1.5
        with self.assertRaises(ValueError):native_armature.validate_action(a)
    def test_mesh_sequence_registry_and_native_bake(self):
        from physics_engine import mesh_cache
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);src=root/'source';src.mkdir();frames=[]
            for i in range(3):
                name=f'{i+1:06d}.json';frame={'vertices':[[0,0,0],[1,0,0],[0,1,i]],'triangles':[[0,1,2]]} if i!=1 else {'vertices':[],'triangles':[]};write(src/name,frame);frames.append({'file':name,'sha256':digest(src/name)})
            write(src/'sequence.json',{'schema':'evaluated-mesh-sequence/v1','fps':30,'frames':frames})
            with patch.object(mesh_cache,'LIB',root/'lib'):
                m=mesh_cache.register('water',src,'Test','Author','Synthetic mesh fixture');d,_=mesh_cache.get('water');self.assertEqual(mesh_cache.frame_at(d,m,1)['vertices'],[])
                s=town().anim.Scene('water',duration=.1,set_name='baseplate');s.actor('hero','red');physics.bind(s,{'mesh_caches':[{'name':'water','asset':'water'}]});b=s.bake(30);self.assertEqual(b['physics']['mesh_caches'][0]['frame_count'],3)
                with self.assertRaises(ValueError):mesh_cache.compile_entry({'asset':'water'},4,30)
                (d/'000001.json').write_text('{}')
                with self.assertRaises(ValueError):mesh_cache.frame_at(d,m,0)
    def test_mesh_invalid_triangle(self):
        from physics_engine import mesh_cache
        with self.assertRaises(ValueError):mesh_cache.validate_frame({'vertices':[[0,0,0],[1,0,0],[0,1,0]],'triangles':[[0,1,3]]})
    def test_route_native_bake(self):
        from motion_engine import runtime
        s=town().anim.Scene('route',duration=2,set_name='baseplate');s.actor('hero','red');route={'schema':'ground-route/v1','points':[[0,0],[0,3],[3,3]]};tracks=layout.motion_tracks(route,'hero',2);runtime.bind(s,{'tracks':tracks});data=s.bake(30);self.assertEqual(len(data['frames']),60)
        self.assertGreater(data['frames'][-1]['actors']['hero']['loc'][0],2.5)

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
