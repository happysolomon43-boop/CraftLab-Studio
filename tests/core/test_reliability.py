import itertools
import math
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import numpy as np
from reference_engine.common import read, write, digest, run
from roblox_adapter.adapter import story_module as town
from physics_engine import softbody, convex, mesh_cache, runtime as physics
from rigging_engine import weights,bounds,native_armature; from roblox_adapter.rigging import infer
from production_engine.verify import audit


def soft_spec():
    return {'vertices':[[0,0,.7],[1,0,.7],[0,1,.7],[0,0,1.7]],'tetrahedra':[[0,1,2,3]],'frames':25,'fps':30,'damping':.005}


class SoftBody(unittest.TestCase):
    def test_free_fall_volume(self):
        d=soft_spec();d['frames']=12
        records=list(softbody.simulate(d));initial=np.asarray(records[0][0]['vertices']);end=np.asarray(records[-1][0]['vertices']);self.assertLess(end[:,2].mean(),initial[:,2].mean());self.assertLess(records[-1][1]['max_relative_volume_error'],1e-8)
    def test_floor_impact_and_pins(self):
        d=soft_spec();r=list(softbody.simulate(d));self.assertGreater(r[-1][1]['contact_projections'],0);self.assertGreater(r[-1][1]['min_volume_ratio'],.8);self.assertGreaterEqual(np.min([min(v[2] for v in f['vertices']) for f,_ in r]),-1e-8)
        d['pins']=[3];r=list(softbody.simulate(d));np.testing.assert_allclose([f['vertices'][3] for f,_ in r],np.repeat([d['vertices'][3]],len(r),axis=0))
    def test_internal_face_not_rendered(self):
        d=soft_spec();d['vertices'].append([0,0,.2]);d['tetrahedra'].append([0,1,2,4]);p=softbody.prepare(d);self.assertEqual(len(p['faces']),6);self.assertNotIn({0,1,2},[set(f) for f in p['faces']]);self.assertTrue(np.all(p['vol']>0))
    def test_degenerate_and_overlap(self):
        d=soft_spec();d['vertices'][3]=[.1,.1,.7]
        with self.assertRaises(ValueError):softbody.prepare(d)
        d=soft_spec();d['vertices'].append([0,0,2]);d['tetrahedra'].append([0,1,2,4])
        with self.assertRaises(ValueError):softbody.prepare(d)
    def test_native_sequence(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);d=soft_spec();d['frames']=6;p=root/'sequence';doc=softbody.publish(d,p);self.assertEqual(len(doc['frames']),6)
            with patch.object(mesh_cache,'LIB',root/'library'):
                m=mesh_cache.register('soft',p,'Test','Author','Generated tetrahedral fixture');s=town().anim.Scene('soft',duration=.2,set_name='baseplate');s.actor('hero','red');physics.bind(s,{'mesh_caches':[{'name':'soft','asset':'soft'}]});b=s.bake(30);self.assertEqual(b['physics']['mesh_caches'][0]['frame_count'],6);self.assertEqual(m['source_evidence']['solver'],'tetrahedral-position-based')
            with self.assertRaises(ValueError):softbody.publish(d,p)
    def test_deterministic(self):
        d=soft_spec();self.assertEqual(list(softbody.simulate(d)),list(softbody.simulate(d)))


class ConvexBodies(unittest.TestCase):
    def cube(self, half=(.5,.5,.5)):
        return [[x*h for x,h in zip(q,half)] for q in itertools.product((-1,1),repeat=3)]
    def test_exact_mass_properties(self):
        g=convex.geometry(self.cube(),3);np.testing.assert_allclose(g['inertia'],np.eye(3)*.5,atol=1e-12);self.assertAlmostEqual(g['volume'],1);np.testing.assert_allclose(g['centroid'],[0,0,0],atol=1e-12)
    def test_no_false_sphere_collision(self):
        g=convex.geometry(self.cube((2,.1,.1)),1);a=g['vertices'];b=a+[0,.5,0];self.assertLess(.5,2*g['radius']);self.assertIsNone(convex.sat(a,b,g,g,np.eye(3),np.eye(3)))
    def test_equal_mass_elastic_transfer(self):
        d={'bodies':[{'vertices':self.cube(),'position':[-1.5,0,1],'velocity':[2,0,0]},{'vertices':self.cube(),'position':[0,0,1]}],'frames':24,'gravity':0,'restitution':1,'friction':0};_,r=list(convex.simulate(d))[-1];self.assertGreater(r['contact_impulses'],0);np.testing.assert_allclose(r['linear_velocities'],[[0,0,0],[2,0,0]],atol=1e-6);self.assertLess(r['max_residual_penetration'],.001)
    def test_initial_overlap_and_degenerate_hull(self):
        with self.assertRaises(ValueError):convex.geometry([[0,0,0],[1,0,0],[0,1,0],[1,1,0]],1)
        with self.assertRaises(ValueError):convex.prepare({'bodies':[{'vertices':self.cube(),'position':[0,0,1]},{'vertices':self.cube(),'position':[.5,0,1]}]})
    def test_fixed_body_and_floor(self):
        d={'bodies':[{'vertices':self.cube(),'position':[0,0,2]},{'vertices':self.cube(),'position':[3,0,.5],'fixed':True}],'frames':35,'restitution':.05};seq=list(convex.simulate(d));_,r=seq[-1];self.assertGreater(r['contact_impulses'],0);np.testing.assert_allclose(r['centers'][1],[3,0,.5]);self.assertGreaterEqual(min(v[2] for frame,_ in seq for v in frame['vertices']),-.001)
    def test_angular_momentum_free_body(self):
        # Test a principal-axis spin: no external torque, no translation, no floor contact.
        d={'bodies':[{'vertices':self.cube((.5,1,.5)),'position':[0,0,3],'angular_velocity':[0,2,0]}],'gravity':0,'frames':20};seq=list(convex.simulate(d));np.testing.assert_allclose(seq[-1][1]['angular_velocities'],[[0,2,0]],atol=1e-10);self.assertFalse(np.allclose(seq[-1][0]['vertices'],seq[0][0]['vertices']))
    def test_breakup_geometry_and_mass(self):
        d={'size':[2,2,2],'center':[0,0,4],'frames':5,'speed':2,'spin':0,'mass':8};r=convex.block_fragments(d);self.assertEqual(len(r['bodies']),8);self.assertAlmostEqual(sum(b['mass'] for b in r['bodies']),8);np.testing.assert_allclose(np.mean([b['velocity'] for b in r['bodies']],axis=0),0,atol=1e-12);self.assertEqual(r,convex.block_fragments(d));seq=list(convex.simulate(r));self.assertEqual(len(seq),5);self.assertGreater(np.linalg.norm(np.array(seq[-1][1]['centers'][0])-seq[-1][1]['centers'][-1]),math.sqrt(3))
    def test_sequence_native_registration(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);p=root/'sequence';doc={'bodies':[{'vertices':self.cube(),'position':[0,0,1]}],'frames':6};r=convex.publish(doc,p);self.assertEqual(len(r['frames']),6)
            with patch.object(mesh_cache,'LIB',root/'library'):
                m=mesh_cache.register('convex',p,'Test','Author','Generated convex fixture');s=town().anim.Scene('convex',duration=.2,set_name='baseplate');s.actor('hero','red');physics.bind(s,{'mesh_caches':[{'name':'convex','asset':'convex'}]});self.assertEqual(s.bake(30)['physics']['mesh_caches'][0]['frame_count'],6);self.assertEqual(m['source_evidence']['solver'],'convex-polyhedral-impulse')


def segmented():
    v=[];f=[]
    def box(c,size):
        n=len(v);p=np.array(c);h=np.array(size)/2;v.extend([(p+h*np.array([x,y,z])).tolist() for x in (-1,1) for y in (-1,1) for z in (-1,1)])
        f.extend([[n+i for i in t] for t in [(0,1,3),(0,3,2),(4,6,7),(4,7,5),(0,4,5),(0,5,1),(2,3,7),(2,7,6),(0,2,6),(0,6,4),(1,5,7),(1,7,3)]])
    box([0,0,3.15],[1.4,.8,.7]);box([0,0,4],[1.6,.8,.9]);box([0,0,5.0],[1,1,1])
    for s in (-1,1):
        box([s*1.35,0,4.1],[1,.5,.5]);box([s*2.35,0,4.1],[.9,.5,.5]);box([s*3,0,4.1],[.4,.5,.5]);box([s*.48,0,2.35],[.7,.7,.9]);box([s*.48,0,1.25],[.65,.65,1]);box([s*.48,.17,.35],[.7,1,.6])
    return {'vertices':v,'faces':f}


class Rig(unittest.TestCase):
    def test_inference_skinning(self):
        doc,report=infer.infer(segmented());r=weights.recipe(doc);self.assertEqual(len(r['bones']),15);self.assertEqual(len(report['components']),15);self.assertTrue(all(len(x)==1 and sum(x.values())==1 for x in r['weights']));self.assertEqual(doc['rigid_parts'][:8],['lower_torso']*8)
    def test_inference_ambiguous(self):
        doc=segmented();doc['vertices'][24][0]+=2
        with self.assertRaises(ValueError):infer.infer(doc)
    def test_rigid_part_face_validation(self):
        doc,_=infer.infer(segmented());doc['rigid_parts'][0]='head'
        with self.assertRaises(ValueError):weights.recipe(doc)
    def report(self):
        return {'schema':'articulated-bounds/v1','asset':'hero_rig','files':{'model.blend':'a','action.json':'b'},'fps':2,'samples':[{'time':t,'min':[-1,-.5,-1],'max':[1,.5,z],'head':[0,0,z-.2]} for t,z in [(0,2),(.5,3),(1,2)]]}
    def test_pose_bounds_scaled_rotated(self):
        r=self.report();s=bounds.validate(r,'hero_rig',r['files'],1);b=bounds.world(s,.25,[10,20,30],math.pi/2,2);np.testing.assert_allclose(b['min'],[9,18,28]);np.testing.assert_allclose(b['max'],[11,22,36]);np.testing.assert_allclose(b['head'],[10,20,34.6])
    def test_stale_bounds_and_gaps(self):
        r=self.report()
        with self.assertRaises(ValueError):bounds.validate(r,'hero_rig',{},1)
        r['samples'].pop(1)
        with self.assertRaises(ValueError):bounds.validate(r,'hero_rig',r['files'],1)
    def test_native_actor_bounds_baked(self):
        r=self.report();action={'frames':[{'time':0},{'time':1}]};s=town().anim.Scene('rig',duration=1,set_name='baseplate');a=s.actor('hero','red',x=3);loc=a.world(0)['loc']
        with patch.object(native_armature,'get',return_value=(None,{'files':r['files']},action)):
            native_armature.bind(s,{'hero':{'asset':'hero_rig','scale':2,'bounds':r}});b=a.bounds(0);self.assertAlmostEqual(b['max'][2],loc[2]+4);data=s.bake(30);self.assertEqual(data['articulated']['hero']['bounds_source'],'sampled_articulated_mesh');self.assertIn('head_world',data['frames'][0]['actors']['hero'])


class VisualAudit(unittest.TestCase):
    def test_static_interval_no_cross_cut(self):
        with tempfile.TemporaryDirectory() as td:
            p=Path(td)/'f.mp4';out=Path(td)/'report.json';run(['ffmpeg','-v','error','-f','lavfi','-i','color=c=red:s=64x64:r=20:d=2','-c:v','libx264','-pix_fmt','yuv420p',p]);r=audit.visual_flags_for_video(p,[{'id':'a','start_frame':0,'end_frame':20},{'id':'b','start_frame':20,'end_frame':40}],20,out);static=[x for x in r if 'static_seconds' in x];self.assertEqual([(x['frame'],x['static_end_frame']) for x in static],[(0,19),(20,39)]);self.assertEqual(read(out)['decoded_frames'],40)
    def test_moving_images_not_frozen(self):
        with tempfile.TemporaryDirectory() as td:
            p=Path(td)/'f.mp4';run(['ffmpeg','-v','error','-f','lavfi','-i','testsrc2=s=96x96:r=20:d=2','-c:v','libx264','-pix_fmt','yuv420p',p]);r=audit.visual_flags_for_video(p,[{'id':'a','start_frame':0,'end_frame':40}],20,Path(td)/'r.json');self.assertFalse(any('static_seconds' in x for x in r))
    def test_bad_clock(self):
        with self.assertRaises(ValueError):audit.visual_flags_for_video('unused',[{'id':'a','start_frame':1,'end_frame':20}],20,'unused')
    def test_existing_output_refused(self):
        from studio_tools import main
        with tempfile.TemporaryDirectory() as td:
            p=Path(td)/'mesh.json';write(p,segmented());h=digest(p)
            with self.assertRaises(ValueError):main(['infer-rig',str(p),str(p),str(Path(td)/'r.json')]);
            self.assertEqual(digest(p),h)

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
