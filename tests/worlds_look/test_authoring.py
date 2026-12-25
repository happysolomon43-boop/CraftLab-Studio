import copy, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
import numpy as np
from PIL import Image
from reference_engine.common import write,read,digest
from roblox_adapter.adapter import story_module as town
from rigging_engine import automatic,association,weights,fitting,facial
from visual_asset_engine import semantic
from director_engine import semantic as direction
from audio_tools import diarization,neural,acoustics,performance
from physics_engine import cloth,runtime as physics
from world_engine import generate,height_route,crowd


class AutomaticMotion(unittest.TestCase):
    def doc(self):
        return {'frames':[{'time':i*.1,'joints':{'left_ankle':[i*.005,0,.02],'left_hip':[i*.005,0,2.02],'right_ankle':[i*.1,0,.5]}} for i in range(8)]}
    def test_contact_candidates_and_refinement(self):
        d=self.doc();r=automatic.auto_refine(d);self.assertEqual(len(r['contact_refinement']['contacts']),1);self.assertEqual(r['contact_refinement']['corrected_frames'],8);p=np.array([f['joints']['left_ankle'] for f in r['frames']]);np.testing.assert_allclose(p,np.repeat(p[:1],8,axis=0));np.testing.assert_allclose(np.array([f['joints']['left_hip'] for f in r['frames']])-p,np.repeat([[0,0,2]],8,axis=0));self.assertNotEqual(d,r)
    def test_missing_contact_remains_unobserved(self):
        d=self.doc();del d['frames'][3]['joints']['left_ankle'];r=automatic.contacts(d);self.assertFalse(any(x['start']<.3<x['end'] for x in r))
    def test_short_gap_preserves_provenance(self):
        d=self.doc();del d['frames'][2]['joints']['left_hip'];del d['frames'][0]['joints']['right_ankle'];r=automatic.repair_gaps(d,.21);self.assertEqual(r['gap_repair']['inferred_samples'],1);self.assertNotIn('right_ankle',r['frames'][0]['joints']);self.assertIsNone(r['frames'][2]['inferred_joints']['left_hip']['confidence']);np.testing.assert_allclose(r['frames'][2]['joints']['left_hip'],[.01,0,2.02])
    def test_long_gap_not_filled(self):
        d=self.doc();del d['frames'][2]['joints']['left_hip'];del d['frames'][3]['joints']['left_hip'];self.assertEqual(automatic.repair_gaps(d,.2)['gap_repair']['inferred_samples'],0)
    def test_box_model_contract(self):
        self.assertEqual(association.boxes([[.1,.2,.3,.6,.9,0],[.4,.2,.6,.6,.9,2]]),[[.1,.2,.19999999999999998,.39999999999999997]])
        with self.assertRaises(ValueError):association.boxes([[0,0,2,1,.8,0]])
    def test_independent_tracks_and_loss(self):
        r=association.associate([{'source_frame':0,'boxes':[[.1,.1,.1,.2],[.7,.1,.1,.2]]},{'source_frame':1,'boxes':[[.68,.1,.1,.2],[.12,.1,.1,.2]]},{'source_frame':2,'boxes':[[.15,.1,.1,.2]]}]);self.assertEqual(r['actor_01'][1]['box'][0],.12);self.assertEqual(r['actor_02'][-1]['status'],'lost')
    def test_ambiguous_detection_not_reassigned(self):
        r=association.associate([{'source_frame':0,'boxes':[[.2,.2,.1,.2],[.4,.2,.1,.2]]},{'source_frame':1,'boxes':[[.3,.2,.1,.2]]}]);self.assertEqual(len(r),2);self.assertTrue(all(x[-1]['status']=='lost' for x in r.values()))
    def test_semantic_model_decoding(self):
        a=np.zeros((1,3,4,4));a[0,1,:,:2]=8;a[0,2,:,2:]=8;labels,conf=semantic.decode(a,['background','shirt','pants']);self.assertTrue((labels[:,:2]==1).all());self.assertTrue((labels[:,2:]==2).all());self.assertGreater(conf.min(),.99)


class AssetAuthoring(unittest.TestCase):
    def rig(self):
        return {'vertices':[[0,0,0],[.1,0,0],[0,.1,0],[1,0,0]],'faces':[[0,1,2],[1,3,2]],'joints':{'a':[0,0,0],'b':[0,0,1],'c':[1,0,1]},'bones':[{'name':'torso','from':'a','to':'b'},{'name':'arm','parent':'torso','from':'b','to':'c'}]}
    def test_skin_weights_and_graph(self):
        r=weights.recipe(self.rig());self.assertEqual(len(r['weights']),4);self.assertEqual(r['bones'][1]['parent'],'torso');self.assertGreater(r['weights'][0]['torso'],.99);self.assertTrue(all(abs(sum(w.values())-1)<1e-12 for w in r['weights']))
    def test_static_garment_fit_and_skinning(self):
        doc={'vertices':[[.15,-.01,.4],[.15,.01,.4],[.15,0,.6]],'faces':[[0,1,2]],'joints':{'a':[0,0,0],'b':[0,0,1]},'bones':[{'name':'body','from':'a','to':'b','radius':.2}]};out,r=fitting.fit(doc);self.assertEqual(r['moved_vertices'],3);self.assertLess(r['max_displacement'],.1);self.assertLess(r['sampled_penetration'],.005);self.assertEqual(weights.recipe(out)['weights'][0],{'body':1.0});self.assertEqual(doc['vertices'][0],[.15,-.01,.4])
        with self.assertRaises(ValueError):fitting.fit(doc,maximum=.01)
    def test_texture_outputs_protect_source(self):
        with tempfile.TemporaryDirectory() as td:
            p=Path(td);Image.new('RGBA',(16,16)).save(p/'src.png')
            with self.assertRaises(ValueError):semantic.repair(p/'src.png',p/'src.png',p/'mask.png')
    def test_degenerate_mesh_rejected(self):
        d=self.rig();d['faces']=[[0,0,1]]
        with self.assertRaises(ValueError):weights.recipe(d)
    def test_texture_repair_excludes_exterior(self):
        with tempfile.TemporaryDirectory() as td:
            p=Path(td);a=np.zeros((32,32,4),np.uint8);a[3:29,3:29]=[100,160,200,255];a[14:16,14:16,3]=0;Image.fromarray(a).save(p/'src.png');r=semantic.repair(p/'src.png',p/'out.png',p/'mask.png');self.assertEqual(r['pixels_repaired'],4);out=np.array(Image.open(p/'out.png'));self.assertEqual(out[14,14,3],255);self.assertEqual(out[0,0,3],0);self.assertEqual(np.count_nonzero(np.array(Image.open(p/'mask.png'))),4)
    def test_observed_material_not_fabricated(self):
        with tempfile.TemporaryDirectory() as td:
            p=Path(td)/'color.png';Image.new('RGBA',(16,16),(128,64,32,255)).save(p);r=semantic.color_evidence(p);self.assertIsNone(r['roughness']);self.assertIsNone(r['metallic']);self.assertAlmostEqual(r['median_srgb'][0],128/255);self.assertAlmostEqual(r['median_linear_rgb'][0],.21586,places=4)
    def test_model_mask_io_with_contract_fixture(self):
        class Net:
            def setInput(self,x):self.shape=x.shape
            def forward(self):
                a=np.zeros((1,2,8,8));a[0,1,:,:4]=10;a[0,0,:,4:]=10;return a
        with tempfile.TemporaryDirectory() as td:
            p=Path(td);Image.new('RGB',(16,16),(50,80,90)).save(p/'src.png');(p/'model.onnx').write_bytes(b'contract-fixture');net=Net()
            with patch.object(semantic.cv2.dnn,'readNetFromONNX',return_value=net):r=semantic.segment(p/'src.png',p/'model.onnx',p/'mask.png',['background','shirt'],['shirt'],64)
            self.assertEqual(net.shape,(1,3,64,64));self.assertEqual(r['coverage'],.5)


class WorldPhysics(unittest.TestCase):
    def test_moving_collider_reaches_native_bake(self):
        spec={'name':'banner','origin':[0,0,5],'size':[2,2],'rows':5,'cols':5,'self_collision_distance':.15,'spheres':[{'center':[0,-1,3.5],'radius':.4,'keys':[[0,0,-1,3.5],[1,0,.2,3.5]]}]};s=town().anim.Scene('fabric',duration=1,set_name='baseplate');s.actor('hero','red');physics.bind(s,{'cloth':[spec]});r=s.bake(30);v=np.asarray(r['physics']['cloth'][0]['vertices']);self.assertEqual(v.shape,(30,25,3));self.assertGreater(np.max(abs(v[-1,:,1])),.02);np.testing.assert_allclose(v[0,:5],v[-1,:5]);self.assertTrue(np.isfinite(v).all())
    def test_invalid_collider_clock(self):
        spec={'name':'banner','origin':[0,0,5],'size':[2,2],'spheres':[{'center':[0,-1,3.5],'radius':.4,'keys':[[0,0,-1,3.5],[.01,0,.2,3.5]]}]}
        with self.assertRaises(ValueError):cloth.simulate(spec,30,30)
    def test_terrain_route_native_bake(self):
        r=generate.recipe({'name':'terraces','kind':'terrain','width':32,'depth':32,'cells':8,'amplitude':2,'seed':2});doc=height_route.route(r,[-5,-5],[5,5],1,.5);p=np.array(doc['points']);self.assertGreater(np.ptp(p[:,2]),0);self.assertLessEqual(np.max(abs(np.diff(p[:,2]))),.500001);s=town().anim.Scene('terrain_walk',duration=6,set_name='baseplate');s.actor('hero','red',x=-5,y=-5)
        from motion_engine import runtime
        tracks=height_route.tracks(doc,'hero',6);runtime.bind(s,{'tracks':tracks},lambda t:t);d=s.bake(30);self.assertEqual(len(d['frames']),180);self.assertAlmostEqual(d['frames'][0]['actors']['hero']['loc'][2],p[0,2],delta=.2);self.assertAlmostEqual(d['frames'][-1]['actors']['hero']['loc'][2],p[-1,2],delta=.2);self.assertGreater(np.ptp([f['actors']['hero']['loc'][2] for f in d['frames']]),1)
    def test_crowd_swept_clearance_and_native_bake(self):
        r=generate.recipe({'kind':'courtyard','name':'open','width':40,'depth':40,'density':0});spec={'actors':[{'actor':'a','start':[-5,0],'goal':[5,0]},{'actor':'b','start':[0,-5],'goal':[0,5]}],'separation':2,'step':.5};d=crowd.schedule(r,spec,8);self.assertGreater(d['actors'][1]['delay'],0);self.assertGreaterEqual(d['min_center_separation'],2);s=town().anim.Scene('crowd',duration=8,set_name='baseplate');s.actor('a','red',x=-5);s.actor('b','red',y=-5)
        from motion_engine import runtime
        runtime.bind(s,{'tracks':crowd.tracks(d)},lambda t:t);frames=s.bake(30)['frames'];dist=[np.linalg.norm(np.array(f['actors']['a']['loc'][:2])-f['actors']['b']['loc'][:2]) for f in frames];self.assertGreaterEqual(min(dist),2-1e-6)
    def test_crowd_unsatisfiable(self):
        r=generate.recipe({'kind':'courtyard','name':'open','width':40,'depth':40,'density':0});spec={'actors':[{'actor':'a','start':[-5,0],'goal':[5,0]},{'actor':'b','start':[-5,.5],'goal':[0,5]}],'separation':2}
        with self.assertRaises(ValueError):crowd.schedule(r,spec,8)
    def test_terrain_route_step_limit(self):
        r={'metadata':{'use':'Modular terrain environment','stage':[-5,-5,5,5]},'objects':[{'kind':'box','pos':[0,0,1],'size':[2,10,2]}]}
        with self.assertRaises(ValueError):height_route.route(r,[-4,0],[4,0],1,.5)


class AudioDirection(unittest.TestCase):
    def test_mono_overlap_add_clock(self):
        rng=np.random.default_rng(4);x=rng.normal(0,.1,5000).astype(np.float32);r=neural.separate(x,lambda a:np.concatenate([a*.25,a*.75],axis=1),1024);self.assertEqual(r.shape,(2,5000));np.testing.assert_allclose(r.sum(axis=0),x,atol=1e-6)
    def test_invalid_model_shape(self):
        with self.assertRaises(ValueError):neural.separate(np.ones(2000),lambda a:a,1024)
    def test_diarization_single_cluster_and_silence(self):
        rate=16000;x=np.sin(2*np.pi*220*np.arange(rate*3)/rate);r=diarization.diarize(x,rate,1);self.assertEqual(len(r['windows']),5);self.assertEqual({w['candidate'] for w in r['windows']},{'speaker_1'});self.assertTrue(r['requires_review'])
        with self.assertRaises(ValueError):diarization.diarize(np.zeros(rate*3),rate,1)
    def test_diarization_two_spectral_clusters(self):
        rate=16000;t=np.arange(rate*4)/rate;x=np.r_[np.sin(2*np.pi*180*t),np.sin(2*np.pi*2100*t)];r=diarization.diarize(x,rate,2,window=1,hop=1);self.assertEqual(len({w['candidate'] for w in r['windows']}),2);self.assertNotEqual(r['windows'][0]['candidate'],r['windows'][-1]['candidate'])
    def test_articulated_phoneme_shape_tracks(self):
        a={'schema':'skeletal-action/v1','rig':{'bones':[{'name':'head','rest_rotation':np.eye(3).tolist()}]},'frames':[{'time':t,'rotation_quaternions':{'head':[1,0,0,0]},'missing_bones':[]} for t in (0,1)]};r=facial.apply(a,[{'start':.1,'end':.4,'phoneme':'AA'},{'start':.4,'end':.8,'phoneme':'M'}],'Face',{'a':{'Open':1},'m':{'Closed':1}});self.assertEqual(len(r['shape_tracks']),2);self.assertNotIn('shape_tracks',a);self.assertTrue(all(t['keys'][0][0]==0 and t['keys'][-1][0]==1 and max(x[1] for x in t['keys'])==1 for t in r['shape_tracks']))
        with self.assertRaises(ValueError):facial.apply(r,[{'start':.1,'end':.4,'phoneme':'AA'}],'Face',{'a':{'Open':1}})
    def test_room_impulse_and_native_mix_clock(self):
        import soundfile as sf
        x=np.zeros((16,2));x[0]=[.5,.2];h=np.array([[0,0],[1,.5]]);y=acoustics.reflections(x,h,.5);self.assertEqual(y.shape,(17,2));np.testing.assert_allclose(y[0],[.25,.1]);np.testing.assert_allclose(y[1],[.25,.05]);
        with tempfile.TemporaryDirectory() as td:
            p=Path(td);sf.write(p/'voice.wav',np.ones(4800)*.1,48000);sf.write(p/'room.wav',h,48000);r=performance.render({'duration':.2,'segments':[{'actor':'hero','at':.05,'file':'voice.wav','room':{'file':'room.wav','wet':.5}}]},p,p/'out.wav');self.assertEqual(r['samples'],9600);self.assertEqual(r['segments'][0]['end_sample'],7200);self.assertEqual(r['segments'][0]['room']['tail_samples'],1);self.assertEqual(sf.info(p/'out.wav').frames,9600)
    def test_semantic_report_contract(self):
        row={'id':'shot_001','setting':'school','subjects':[{'label':'actor_a','appearance':'blue shirt','expression':'smile','confidence':.8}],'actions':['walking'],'camera':'wide','uncertainties':['legs obscured']};r={'shots':[row]};self.assertEqual(direction.validate(r,['shot_001']),r)
        with self.assertRaises(ValueError):direction.validate(r,['shot_002'])
        invalid=copy.deepcopy(r);invalid['shots'][0]['subjects'][0]['confidence']=2
        with self.assertRaises(ValueError):direction.validate(invalid,['shot_001'])
    def test_semantic_authorization(self):
        with self.assertRaises(ValueError):direction.analyze(Path('.'),'https://example.invalid','model',allow_external=False)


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
