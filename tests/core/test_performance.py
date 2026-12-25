"""Practical mesh contact, articulated interaction, speech and reference direction."""
import copy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import numpy as np
import cv2
import soundfile as sf
from scipy.spatial import ConvexHull
from scipy.spatial.transform import Rotation
from physics_engine import mesh_contact,mesh_cache,cloth
from rigging_engine import contact
from audio_tools import expression,performance
from director_engine import brief,planner
from reference_engine.common import write,digest,read


def cube(center=(0,0,0),half=1):
    v=np.array([[x,y,z] for x in (-half,half) for y in (-half,half) for z in (-half,half)],float)+center
    h=ConvexHull(v);f=h.simplices.copy()
    for i,t in enumerate(f):
        if np.dot(np.cross(v[t[1]]-v[t[0]],v[t[2]]-v[t[0]]),h.equations[i,:3])<0:f[i]=t[[0,2,1]]
    return {'vertices':v.tolist(),'triangles':f.tolist()}


def concave():
    # Union of three unit cells, with internal faces removed and shared vertex IDs.
    cells={(0,0,0),(1,0,0),(0,1,0)};verts=[];faces=[];ids={}
    for x,y,z in sorted(cells):
        for dim in range(3):
            for sign in (-1,1):
                c=[x,y,z];n=c.copy();n[dim]+=sign
                if tuple(n) in cells:continue
                a=(dim+1)%3;b=(dim+2)%3;quad=[]
                for u,w in ((0,0),(1,0),(1,1),(0,1)):
                    q=c.copy();q[dim]+=int(sign>0);q[a]+=u;q[b]+=w;q=tuple(q)
                    if q not in ids:ids[q]=len(verts);verts.append(list(q))
                    quad.append(ids[q])
                if sign<0:quad=quad[::-1]
                faces.extend([quad[:3],[quad[0],quad[2],quad[3]]])
    return {'vertices':verts,'triangles':faces}


def garment(x):return {'vertices':[[x,-.2,-.2],[x,.2,-.2],[x,0,.2]],'triangles':[[0,1,2]]}


class MeshContact(unittest.TestCase):
    def test_signed_distance_concave_not_convexified(self):
        m=concave();s=mesh_contact.Solid(m['vertices'],m['triangles']);d,_,_=s.query([[.5,.5,.5],[1.5,1.5,.5],[1.5,.5,.5],[2.5,.5,.5]])
        np.testing.assert_allclose(d,[-.5,.5,-.5,.5],atol=1e-8)
    def test_open_or_inverted_mesh_rejected(self):
        m=cube()
        for f in (m['triangles'][:-1],[t[::-1] for t in m['triangles']]):
            with self.assertRaises(ValueError):mesh_contact.Solid(m['vertices'],f)
    def test_closest_edge_and_surface(self):
        m=cube();d,q,n=mesh_contact.Solid(m['vertices'],m['triangles']).query([[2,2,0],[1,0,0]])
        self.assertAlmostEqual(d[0],2**.5);np.testing.assert_allclose(q[0],[1,1,0]);np.testing.assert_allclose(n[0],[2**-.5,2**-.5,0]);self.assertAlmostEqual(d[1],0)
    def test_fitting_and_limits(self):
        g=garment(.95);m=cube();result,stats=mesh_contact.fit_frame(g,m,.05,.2,.01)
        np.testing.assert_allclose(np.array(result['vertices'])[:,0],1.05);self.assertAlmostEqual(stats['max_displacement'],.1);self.assertGreaterEqual(stats['min_sample_clearance'],.05-1e-8)
        with self.assertRaises(ValueError):mesh_contact.fit_frame(g,m,.05,.02,.01)
    def test_sequence_register_and_exact_clock(self):
        doc={'frames':2,'fps':30,'poses':[{'garment':garment(.95),'body':cube()},{'garment':garment(1.05),'body':cube((.1,0,0))}],'clearance':.05}
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp);result=mesh_contact.publish(doc,p/'out');self.assertEqual(len(result['frames']),2)
            with patch.object(mesh_cache,'LIB',p/'lib'):
                mesh_cache.register('garment',p/'out','CC0','test','fixture');self.assertEqual(mesh_cache.compile_entry({'asset':'garment'},2,30)['frame_count'],2)
                self.assertAlmostEqual(read(p/'out/000002.json')['vertices'][0][0],1.15)
    def test_native_sphere_static_mesh_bounce(self):
        from physics_engine.sequence_writer import publish
        from physics_engine.rotating import simulate
        m=cube((1.5,0,1),.5)
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp);publish({'frames':1,'fps':30},p/'body',lambda d:iter([(m,{})]),'fixture','test')
            with patch.object(mesh_cache,'LIB',p/'lib'):
                mesh_cache.register('body',p/'body','CC0','test','fixture')
                b={'pos':[0,0,1],'velocity':[2,0,0],'radius':.2,'mass':1}
                f,r=simulate([b],30,30,gravity=0,restitution=1,friction=0,static_meshes=[{'asset':'body'}]);self.assertGreater(r['mesh_contact_impulses'],0);self.assertLess(f[-1]['centers'][0][0],.5);self.assertLessEqual(max(x['centers'][0][0] for x in f),.8+1e-6)
    def test_moving_mesh_pushes_native_cloth(self):
        from physics_engine.sequence_writer import publish
        from physics_engine.runtime import bind
        from roblox_adapter.adapter import story_module as town
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp);meshes=[cube((0,y,1.5),.25) for y in (-.4,-.25,-.1,0,.1)]
            publish({'frames':5,'fps':30},p/'body',lambda d:iter((m,{}) for m in meshes),'fixture','test')
            with patch.object(mesh_cache,'LIB',p/'lib'):
                mesh_cache.register('body',p/'body','CC0','test','fixture')
                scene=town().anim.Scene('cloth',duration=5/30,set_name='baseplate');scene.actor('hero','red',x=8)
                bind(scene,{'cloth':[{'name':'fabric','origin':[0,0,2.0],'size':[.5,.8],'rows':4,'cols':3,'pin':'none','gravity':0,'mesh_colliders':[{'asset':'body'}]}]})
                result=scene.bake(30);v=np.asarray(result['physics']['cloth'][0]['vertices']);self.assertGreater(v[-1,:,1].max(),.35)
                for points,m in zip(v,meshes):self.assertGreaterEqual(mesh_contact.Solid(m['vertices'],m['triangles']).query(points)[0].min(),.025-1e-5)
    def test_cloth_registered_mesh_collider(self):
        from physics_engine.sequence_writer import publish
        m=cube((0,0,1),.25);n=cube((0,0,1.2),.25)
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp);publish({'frames':2,'fps':30},p/'body',lambda d:iter([(m,{}),(n,{})]),'fixture','test')
            with patch.object(mesh_cache,'LIB',p/'lib'):
                mesh_cache.register('body',p/'body','CC0','test','fixture')
                spec={'origin':[0,-.8,2.5],'size':[.5,.5],'rows':3,'cols':3,'mesh_colliders':[{'asset':'body'}]}
                r=cloth.simulate(spec,2,30);self.assertEqual(len(r['vertices']),2)
                with self.assertRaises(ValueError):cloth.simulate(spec,3,30)
                with self.assertRaises(ValueError):cloth.simulate({**spec,'origin':[0,0,1.2]},2,30)


class ArticulatedContact(unittest.TestCase):
    def docs(self):
        j={'shoulder':[0,0,0],'elbow':[0,1,0],'wrist':[0,2,0]};d={'frames':[{'time':t,'joints':copy.deepcopy(j)} for t in (0,.5,1)]}
        c={'contacts':[{'root':'shoulder','joint':'elbow','end':'wrist','start':0,'end_time':1,'lengths':[1,1],'pole':[0,0,1],'targets':[[0,1,0,0],[1,1,.5,0]]}]}
        rig={'bones':[{'name':n,'parent':p,'from':a,'to':b,'rest_rotation':np.eye(3).tolist()} for n,p,a,b in [('upper',None,'shoulder','elbow'),('lower','upper','elbow','wrist')]]}
        return d,c,rig
    def test_reachable_contact_and_bone_lengths(self):
        d,c,_=self.docs();r=contact.solve(d,c);self.assertEqual(r['articulated_contact']['solved_samples'],3)
        for f in r['frames']:
            j=f['joints'];np.testing.assert_allclose(j['wrist'],[1,f['time']*.5,0],atol=1e-7);self.assertAlmostEqual(np.linalg.norm(np.subtract(j['elbow'],j['shoulder'])),1);self.assertAlmostEqual(np.linalg.norm(np.subtract(j['wrist'],j['elbow'])),1)
        self.assertEqual(d['frames'][0]['joints']['wrist'],[0,2,0])
    def test_retarget_action_fk(self):
        d,c,rig=self.docs();action,report=contact.action(d,c,rig)
        for f in action['frames']:
            qs=f['rotation_quaternions'];R=lambda q:Rotation.from_quat([*q[1:],q[0]]).as_matrix();upper=R(qs['upper']);lower=upper@R(qs['lower']);np.testing.assert_allclose(upper[:,1]+lower[:,1],[1,f['time']*.5,0],atol=1e-7)
        self.assertLess(report['max_target_error'],1e-7)
    def test_measured_anchor_native_prop_path(self):
        from roblox_adapter.adapter import story_module as town
        from rigging_engine import native_armature
        files={'model.blend':'a','action.json':'b'};report={'schema':'articulated-bounds/v1','asset':'rig','files':files,'fps':2,'anchors':{'hand':{'bone':'lower','point':'tail'}},'samples':[{'time':t,'min':[-1,-1,-1],'max':[2,2,3],'head':[0,0,2],'anchors':{'hand':[1,t,1]}} for t in (0,.5,1)]}
        scene=town().anim.Scene('anchor',duration=1,set_name='baseplate');scene.actor('hero','red',x=3,y=4,yaw=90);scene.props.append(dict(kind='lib',prop='mug',name='cup',pos=[0,0,0],size=[1,1,1],yaw=0,scale=1))
        _,_,rig=self.docs();action={'frames':[{'time':0},{'time':1}],'rig':rig}
        with patch.object(native_armature,'get',return_value=(None,{'files':files},action)):
            native_armature.bind(scene,{'hero':{'asset':'rig','scale':2,'bounds':report,'attachments':[{'prop':'cup','anchor':'hand','offset':[.2,0,0]}]}})
            data=scene.bake(30);path=data['props'][0]['path'];self.assertEqual(len(path),30);self.assertEqual(data['articulated_attachment_report']['attachments'][0]['samples'],30)
            for i,row in enumerate(path):
                state=data['frames'][i]['actors']['hero'];x,y,z=state['loc'];np.testing.assert_allclose([row[1],row[2],row[4]],[x-2*i/30,y+2.2,z+2],atol=1e-8)
            scene.props[0]['path']=[[0,0,0,0,0]]
            with self.assertRaisesRegex(ValueError,'unanimated'):scene.bake(30)
    def test_unreachable_and_overlapping_rejected(self):
        d,c,_=self.docs();c['contacts'][0]['targets']=[[0,3,0,0],[1,3,0,0]]
        with self.assertRaisesRegex(ValueError,'Unreachable'):contact.solve(d,c)
        d,c,_=self.docs();c['contacts']*=2
        with self.assertRaisesRegex(ValueError,'Overlapping'):contact.solve(d,c)


class ExpressiveAudio(unittest.TestCase):
    def sample(self):return (.1*np.sin(2*np.pi*220*np.arange(48000)/48000)).astype('float32')
    def test_neutral_and_invalid(self):
        x=self.sample();y,_=expression.transform(x,48000,{'emotion':'neutral'});np.testing.assert_array_equal(x,y)
        with self.assertRaises(ValueError):expression.transform(x,48000,{'emotion':'unknown'})
    def test_actual_pitch_filter_and_clock(self):
        x=self.sample();y,report=expression.transform(x,48000,{'emotion':'joyful'});self.assertEqual(len(y),len(x));self.assertFalse(np.allclose(y,x));middle=y[12000:36000];freq=np.argmax(abs(np.fft.rfft(middle*np.hanning(len(middle)))))*48000/len(middle);self.assertLess(abs(freq-220*2**(2/12)),5);self.assertEqual(report['semitones'],2)
    def test_dialogue_mixer_retains_phoneme_clock(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t);sf.write(p/'voice.wav',self.sample(),48000);r=performance.render({'duration':1.5,'segments':[{'actor':'hero','file':'voice.wav','at':.2,'expression':{'emotion':'sad'},'phonemes':[{'start':.1,'end':.3,'phoneme':'AA'}]}]},p,p/'out.wav');self.assertEqual(r['samples'],72000);self.assertEqual(r['segments'][0]['end_sample'],57600);self.assertAlmostEqual(r['segments'][0]['phonemes'][0]['start'],.3);self.assertEqual(r['segments'][0]['expression']['emotion'],'sad')
    def test_external_authorization(self):
        with tempfile.TemporaryDirectory() as t:
            with self.assertRaisesRegex(ValueError,'authorization'):expression.synthesize({'text':'Hello','provider':'edge','emotion':'calm'},Path(t)/'a.wav')
    def test_actual_local_synthesis(self):
        import shutil
        if not (shutil.which('espeak') or shutil.which('espeak-ng')):self.skipTest('Optional eSpeak unavailable')
        with tempfile.TemporaryDirectory() as t:
            p=Path(t)/'a.wav';r=expression.synthesize({'text':'This is a small story.','provider':'espeak','emotion':'joyful','intensity':.5},p);a,rate=sf.read(p);self.assertEqual(rate,48000);self.assertGreater(len(a),10000);self.assertEqual(r['samples'],len(a));self.assertGreater(float(np.max(abs(a))),.01);self.assertEqual(r['audio_sha256'],digest(p))


class ReferenceBrief(unittest.TestCase):
    def images(self):
        rng=np.random.default_rng(19);a=rng.integers(0,256,(240,320),dtype=np.uint8);b=cv2.warpAffine(a,np.array([[1,0,12],[0,1,-8]],float),(320,240));return a,b
    def test_apparent_motion_and_weak_evidence(self):
        a,b=self.images();r=brief.pair(a,b);self.assertEqual(r['status'],'apparent_similarity');np.testing.assert_allclose(r['translation_fraction'],[12/320,-8/240],atol=.008)
        self.assertEqual(brief.pair(a,a)['status'],'identical');self.assertEqual(brief.pair(np.zeros_like(a),np.ones_like(a))['status'],'insufficient_features')
    def fixture(self,p):
        a,b=self.images();cv2.imwrite(str(p/'a.png'),a);cv2.imwrite(str(p/'b.png'),b);write(p/'reference.json',{'shots':[{'id':'s1','start_frame':0,'end_frame':30,'evidence':[{'path':'a.png','seconds':0},{'path':'b.png','seconds':.8}]}]})
    def test_brief_hash_and_tamper(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t);self.fixture(p);r=brief.build(p);self.assertEqual(len(r['shots']),1);self.assertEqual(r['shots'][0]['apparent_image_motion'][0]['status'],'apparent_similarity');brief.verify(p,r)
            (p/'a.png').write_bytes(b'changed')
            with self.assertRaisesRegex(ValueError,'changed'):brief.verify(p,r)
    def test_model_payload_uses_actual_brief_and_rejects_change(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t);self.fixture(p)
            def request(endpoint,model,key,messages):
                self.assertTrue(any('Measured reference brief' in x.get('text','') for x in messages[1]['content']));return {'candidate':True}
            with patch.object(planner,'request_model',side_effect=request):self.assertEqual(planner.model_plan(p,{},'reference',{},'https://example.test','model',None,True),{'candidate':True})
            def changed(*args):
                (p/'a.png').write_bytes(b'changed');return {}
            with patch.object(planner,'request_model',side_effect=changed):
                with self.assertRaises(ValueError):planner.model_plan(p,{},'reference',{},'https://example.test','model',None,True)

    def test_local_expression_and_camera(self):
        p={'cast':{},'beats':[{'text':'Leo smiled in the park.'},{'text':'Leo did not smile.'}]};available={'character':{'red'},'set':{'park','baseplate'},'prop':set()};r=planner.validate_draft(p,planner.local_plan(p,{'leo':'red'},available),'script',available)
        self.assertEqual(r['beats'][0]['do'],[{'who':'leo','do':'face','face':'happy','at':0}]);self.assertEqual(r['beats'][0]['shots'][0]['size'],'close');self.assertEqual(r['beats'][1]['do'],[])
    def test_semantic_batch_continuity_and_complete_evidence(self):
        from director_engine import semantic
        from production_engine import workflow
        import json
        with tempfile.TemporaryDirectory() as t:
            p=Path(t);self.fixture(p);meta=read(p/'reference.json');s=meta['shots'][0];meta['shots']=[{**s,'id':f's{i}'} for i in range(9)];write(p/'reference.json',meta);seen=[]
            def provider(endpoint,model,key,messages,**kw):
                ctx=json.loads(messages[1]['content'][0]['text']);seen.append(ctx)
                return {'shots':[{'id':i,'setting':'room','subjects':[{'label':'hero','appearance':'red shirt','expression':'smile','confidence':.8}],'actions':[],'camera':'wide','uncertainties':[]} for i in ctx['shot_ids']]}
            with patch.object(workflow,'mode',return_value='reference'),patch.object(semantic,'request_model',side_effect=provider):r=semantic.analyze(p,'https://example.test','model',allow_external=True)
            self.assertEqual(len(seen),2);self.assertIn('hero',seen[1]['prior_provisional_roles']);self.assertEqual(len(r['shots']),9);self.assertEqual(set(r['evidence_sha256']),{'a.png','b.png'});self.assertEqual(len(semantic.for_plan(p,p)['shots']),9)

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
