"""Host-side numerical and integration checks. Synthetic rig calibration only."""
import copy, math, shutil, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
import numpy as np
from reference_engine.common import read,write,digest
from reference_engine.runtime import load_clip
from roblox_adapter.adapter import story_module as town
from rigging_engine import native_armature as N; from roblox_adapter.rigging import contact_craft as C,anatomy,starter_profile as P
from roblox_adapter.characters import atelier,library,starter_library as L
from motion_engine import runtime as motion
import tests.editorial_audio.test_atelier as earlier
from roblox_adapter.rigging import component_dynamics as D
from physics_engine import runtime as phys


class Solver(unittest.TestCase):
    @staticmethod
    def planar(q):
        a=float(q[0,2]);b=a+float(q[1,2]);return [math.cos(a)+math.cos(b),math.sin(a)+math.sin(b),0.]
    def test_reach(self):
        target=[.8,1.1,0];result=C.solve_fk(self.planar,target,2,160,.005)
        self.assertLess(result['error'],.005);self.assertLess(result['error'],result['initial_error'])
    def test_straight_radial_fold(self):
        result=C.solve_fk(self.planar,[1.2,0,0],2,160,.005);self.assertLess(result['error'],.005)
    def test_unreachable_is_not_success(self):
        result=C.solve_fk(self.planar,[3,0,0],2,160,.005);self.assertGreaterEqual(result['error'],1.-1e-8)
    def test_angle_budget(self):
        result=C.solve_fk(self.planar,[0,2,0],2,10,.005);self.assertGreater(result['error'],.005);self.assertTrue(all(np.linalg.norm(x)<=math.radians(10)+1e-10 for x in result['offsets']))
    def test_zero_limit(self):self.assertEqual(C.solve_fk(self.planar,[1,0,0],2,0,.005)['offsets'],[[0.,0.,0.],[0.,0.,0.]])
    def test_nonfinite_rejected(self):
        with self.assertRaises(ValueError):C.solve_fk(lambda q:[math.nan,0,0],[1,0,0],1,90,.01)
    def test_three_dimensional(self):
        def eval_(q):
            from scipy.spatial.transform import Rotation as R
            a=R.from_rotvec(q[0]);b=R.from_rotvec(q[1]);return a.apply([1,0,0])+ (a*b).apply([1,0,0])
        for target in ([.7,1.,.6],[1.2,0,.4],[1.,-.8,.7]):
            r=C.solve_fk(eval_,target,2,150,.005);self.assertLess(r['error'],.005)
    def test_warm_seed_branch(self):
        r=C.solve_fk(self.planar,[1.2,0,0],2,160,.005,[[0,0,.9],[0,0,-1.8]]);self.assertLess(r['error'],.005);self.assertGreater(r['offsets'][0][2],0)
    def test_root_shift_is_bounded_and_blended(self):
        rows=[({'limb':'left_foot','root_shift':.4},{'target':[3,4,0],'weight':.5},[0,0,0])];self.assertTrue(np.allclose(C.root_shift_delta(rows),[.12,.16]));self.assertTrue(np.allclose(C.root_shift_delta(rows+rows),[.12,.16]))
    def test_ground_correction_recovers_local_low(self):
        correction,expected=C.ground_correction(low=.3,current=.2,native_root_z=.5,desired=0,weight=1,height=4);self.assertAlmostEqual(correction,-.1);self.assertAlmostEqual(expected,0)
        correction,expected=C.ground_correction(low=.3,current=.2,native_root_z=.5,desired=0,weight=.5,height=4);self.assertAlmostEqual(correction,-.3);self.assertAlmostEqual(expected,-.2)
    def test_orientation_offset(self):
        spec={'grip_offset':[1,0,0],'offset':[0,0,.5],'orientation':'hand','rotation':[0,0,90],'yaw':0};q=C.euler_xyz([0,0,90]);p,r=C.attachment_transform(spec,[1,2,3],q,0)
        self.assertTrue(np.allclose(p,[1,3,3.5]));self.assertTrue(np.allclose(C.rotated(r,[1,0,0]),[-1,0,0]))
    def test_upright_offset(self):
        spec={'grip_offset':[1,0,0],'offset':[0,0,0],'orientation':'upright','rotation':[0,0,0],'yaw':90};p,q=C.attachment_transform(spec,[0,0,0],C.euler_xyz([90,0,0]),math.pi/2);self.assertTrue(np.allclose(p,[1,0,0]));self.assertTrue(np.allclose(C.rotated(q,[1,0,0]),[-1,0,0]))


class Dynamics(unittest.TestCase):
    def setUp(self):
        self.frames=[{'actors':{'hero':{'vis':True}},'cut':0} for _ in range(24)]
        self.spec=phys.validate({'secondary':[{'actor':'hero','component':'hair','fade_in':0,'fade_out':0}]},1)['secondary'][0]
        self.matrices=[np.eye(4).tolist() for _ in self.frames]
        self.verts=np.array([[0.,0.,0.],[0.,0.,1.],[0.,0.,2.]])
    def test_static_rest(self):
        self.assertEqual(D.spring_samples(self.matrices,self.frames,'hero',24,self.spec),[[0.,0.]]*24)
    def test_wind_and_amplitude(self):
        out=D.spring_samples(self.matrices,self.frames,'hero',24,{**self.spec,'wind':[1.,0.,0.]});self.assertGreater(max(x[0] for x in out),0.01);self.assertTrue(all(max(map(abs,x))<=self.spec['amplitude'] for x in out))
    def test_evaluated_acceleration_drives_spring(self):
        for i,m in enumerate(self.matrices):m[0][3]=.01*i*i
        out=D.spring_samples(self.matrices,self.frames,'hero',24,self.spec);self.assertLess(min(x[0] for x in out),-.01)
    def test_cut_and_hidden_reset(self):
        for i,m in enumerate(self.matrices):m[0][3]=float(i*i)
        for f in self.frames[10:]:f['cut']=1
        self.frames[15]['actors']['hero']['vis']=False
        out=D.spring_samples(self.matrices,self.frames,'hero',24,self.spec);self.assertEqual(out[10],[0.,0.]);self.assertEqual(out[15],[0.,0.]);self.assertEqual(out[16],[0.,0.])
    def test_rotation_drives_spring(self):
        for i,m in enumerate(self.matrices):
            a=i*.04;m[1][1]=m[2][2]=math.cos(a);m[1][2]=-math.sin(a);m[2][1]=math.sin(a)
        out=D.spring_samples(self.matrices,self.frames,'hero',24,self.spec);self.assertLess(min(x[1] for x in out),-.001)
    def test_pin_and_scale(self):
        m=np.diag([2.,3.,2.,1.]).tolist();pin=D.weights(self.verts,.2);r=D.guard(self.verts,pin,m,[.2,.3],[]);self.assertEqual(pin[-1],0.);self.assertEqual(pin[0],1.);self.assertTrue(np.allclose(r['local'],[.1,.1]));self.assertAlmostEqual(r['max_displacement'],math.hypot(.2,.3))
    def test_tunnelling_guard(self):
        box={'min':[.4,-1,-1],'max':[.6,1,1]};r=D.guard(self.verts,[1.,0.,0.],np.eye(4).tolist(),[1.,0.],[box]);self.assertLess(r['world'][0],.4);self.assertGreater(r['reductions'],0)
    def test_deeper_existing_overlap_guard(self):
        box={'min':[-.1,-1,-1],'max':[1,1,1]};r=D.guard(self.verts,[1.,0.,0.],np.eye(4).tolist(),[.5,0.],[box]);self.assertEqual(r['world'],[0.,0.])
    def test_floor_guard(self):
        m=[[0,0,1,0],[0,1,0,0],[-1,0,0,0],[0,0,0,1]];r=D.guard(self.verts,[1.,0.,0.],m,[.5,0.],[],floor=0.);self.assertEqual(r['world'],[0.,0.])
    def test_invalid_transform(self):
        m=np.eye(4);m[0,1]=.5;self.assertRaises(ValueError,D.basis,m.tolist())


class Integration(unittest.TestCase):
    asset='contact_craft_subject_v1'
    @classmethod
    def setUpClass(cls):
        f=earlier.Atelier;f.setUpClass();cls.addClassCleanup(f.doClassCleanups);cls.lib=f.lib;cls.root=f.d
        # The previous synthetic fixtures omit extra-bone parent relationships. Add an explicit synthetic chain and reviewed anchors to each temporary profile.
        for rig in L.RIGS:
            pf=cls.lib/'profiles'/f'{rig}.json';profile=read(pf)
            for side in ('L','R'):
                profile['probe']['bones'][f'Lowerarm.{side}']['parent']=f'Upperarm.{side}';profile['probe']['bones'][f'Hand.{side}']['parent']=f'Lowerarm.{side}'
                profile['probe']['bones'][f'Lowerleg.{side}']['parent']=f'Upperleg.{side}';profile['probe']['bones'][f'Foot.{side}']['parent']=f'Lowerleg.{side}'
            write(pf,profile);ap=cls.lib/'anatomy'/f'{rig}.json';doc=read(ap);r=doc['review'];r['profile_sha256']=digest(pf)
            r['grips']={limb:{'bone':f'Hand.{side}','chain':[f'Upperarm.{side}',f'Lowerarm.{side}',f'Hand.{side}'],'matrix':copy.deepcopy(f.matrix)} for limb,side in C.HANDS.items()}
            r['feet']={limb:{'bone':f'Foot.{side}','chain':[f'Upperleg.{side}',f'Lowerleg.{side}',f'Foot.{side}'],'matrix':copy.deepcopy(f.matrix)} for limb,side in C.FEET.items()}
            r['secondary_parts']=list(r['attachments'])
            write(ap,doc);anatomy.get(rig,cls.lib)
        recipe=read(f.d/'recipe.json');recipe['identity']='contact_craft_subject';recipe['atelier'].update(needs=['hand_contacts','held_objects','foot_contacts','secondary_physics']);write(f.d/'contact_recipe.json',recipe)
        cls.addClassCleanup(shutil.rmtree,library.ASSETS/cls.asset,True)
        with patch.object(L,'LIB',cls.lib):library.build(f.d/'contact_recipe.json')
    def scene(self):
        p=town();s=p.anim.Scene('contact_craft',duration=1,set_name='baseplate');s.actor('hero',self.asset);s.actor('native','ben',x=4);s.cut(0,pos=(0,-10,4),target=(0,0,3));s.props.append({'kind':'lib','prop':'mug','name':'cup','pos':[0,0,3],'size':[1,1,1]});return s
    def contact(self,**kw):return {'actor':'hero','limb':'right_hand','target':[0,0,3],'at':0,'until':1,'fade_in':0,'fade_out':0,**kw}
    def attachment(self,**kw):return {'actor':'hero','limb':'right_hand','prop':'cup','at':.25,'until':.5,'orientation':'hand',**kw}
    def bind(self,s,raw):
        motion.bind(s,raw);N.bind(s,{'hero':{'starter':'boy','atelier_avatar':self.asset}})
    def test_all_seven_capability_resolution(self):
        folder=library.asset(self.asset);doc=read(folder/'avatar.json')
        for rig in L.RIGS:
            r=atelier.resolve(doc,{'body_style':rig,'needs':['held_objects','hand_contacts','foot_contacts','secondary_physics']},folder,self.lib);self.assertEqual(r['foundation'],rig)
    def test_needs_fallback_for_universal_contact(self):
        folder=library.asset(self.asset);doc=read(folder/'avatar.json');r=atelier.resolve(doc,{'body_style':'auto','needs':['precise_contacts']},folder,self.lib);self.assertEqual(r['foundation'],'native')
    def test_wrong_hand_hierarchy_rejected(self):
        p,_=P.get('boy',self.lib);r,_=anatomy.get('boy',self.lib);g=copy.deepcopy(r['grips']);g['left_hand']['chain']=['Upperarm.R'];self.assertRaises(ValueError,C.validate_grips,g,p)
    def test_scaled_grip_rejected(self):
        p,_=P.get('boy',self.lib);r,_=anatomy.get('boy',self.lib);g=copy.deepcopy(r['grips']);g['left_hand']['matrix'][0][0]=2;self.assertRaises(ValueError,C.validate_grips,g,p)
    def test_native_proxy_not_solved_and_canonical_schedule(self):
        with patch.object(L,'LIB',self.lib):
            s=self.scene();self.bind(s,{'contacts':[self.contact()],'attachments':[self.attachment()]});self.assertEqual(s.actors[0].performance.contacts,[])
            for fps in (24,30):
                d=s.bake(fps);r=d['contact_craft']['actors']['hero'];self.assertEqual(len(r['contacts'][0]['samples']),fps);self.assertEqual(r['attachments'][0]['first'],math.ceil(fps*.25));self.assertEqual(r['attachments'][0]['last'],math.floor(fps*.5));self.assertNotIn('path',d['props'][0]);self.assertEqual(d['motion_report']['pending_evaluated_contacts'],['hero']);self.assertEqual(d,s.bake(fps))
    def test_moving_target_and_blend(self):
        with patch.object(L,'LIB',self.lib):
            s=self.scene();self.bind(s,{'contacts':[self.contact(target={'keys':[{'at':0,'pos':[0,0,3]},{'at':1,'pos':[1,0,3]}]},fade_in=.2,fade_out=.2)]});d=s.bake(30);r=d['contact_craft']['actors']['hero']['contacts'][0]['samples'];self.assertEqual(r[0]['frame'],1);self.assertAlmostEqual(r[0]['target'][0],1/30);self.assertLess(r[0]['weight'],1);self.assertEqual(next(x for x in r if x['frame']==15)['target'],[.5,0,3])
    def test_foot_contact_and_root_shift_schedule(self):
        with patch.object(L,'LIB',self.lib):
            s=self.scene();self.bind(s,{'contacts':[self.contact(limb='left_foot',target=[1,0,0],root_shift=.3)]});d=s.bake(24);r=d['contact_craft']['actors']['hero'];self.assertEqual(r['contacts'][0]['root_shift'],.3);self.assertEqual(r['contacts'][0]['samples'][0]['target'],[1,0,0]);self.assertIn('left_foot',r['anchors']);self.assertEqual(len(r['contacts'][0]['samples']),24)
    def test_native_joint_limits_are_not_guessed(self):
        with patch.object(L,'LIB',self.lib):
            s=self.scene();self.assertRaisesRegex(ValueError,'Euler joint limits',self.bind,s,{'contacts':[self.contact(joint_limits={'swing':[-10,10]})]})
    def test_missing_reviewed_foot_capability(self):
        self.assertFalse(C.supported({'feet':{}},['foot_contacts']))
    def test_sole_height_rejected(self):
        p,_=P.get('boy',self.lib);r,_=anatomy.get('boy',self.lib);g=copy.deepcopy(r['feet']);g['left_foot']['matrix'][2][3]=3;self.assertRaisesRegex(ValueError,'neutral floor',C.validate_feet,g,p)
    def test_native_target_cannot_use_proxy_hand(self):
        with patch.object(L,'LIB',self.lib):
            s=self.scene();self.assertRaisesRegex(ValueError,'cross-character',self.bind,s,{'contacts':[self.contact(actor='native',target={'actor':'hero','point':'right_hand'})]})
    def test_physics_ownership_conflict(self):
        with patch.object(L,'LIB',self.lib):
            s=self.scene();s.physics_data={'rigid':[{'prop':'cup'}]};self.assertRaisesRegex(ValueError,'same prop',self.bind,s,{'attachments':[self.attachment()]})
    def test_missing_full_weight_frame(self):
        with patch.object(L,'LIB',self.lib):
            s=self.scene();self.bind(s,{'contacts':[self.contact(at=.001,until=.009)]});self.assertRaisesRegex(ValueError,'canonical samples',s.bake,24)
    def test_deferred_component_report(self):
        with patch.object(L,'LIB',self.lib):
            s=self.scene();_,doc,_=atelier.get_avatar(self.asset);hair=next(a for a in doc['accessories'] if a['category']=='hair');phys.bind(s,{'secondary':[{'actor':'hero','component':str(hair['id']),'wind':[.5,0.,0.]}]});self.bind(s,{});d=s.bake(24)
            self.assertEqual(d['physics']['secondary'],[]);spec=d['physics']['atelier_secondary'][0];self.assertEqual(spec['component'],str(hair['id']));self.assertEqual(d['physics_report']['pending_evaluated_secondary'][0]['actor'],'hero')
            m=np.eye(4);m[2,3]=5;matrices=[m.tolist() for _ in d['frames']];boxes=[[{'min':[100,100,100],'max':[101,101,101]}] for _ in d['frames']];verts=np.asarray(hair['verts'],float)[:,[0,2,1]]*[1,-1,1];pin,rows=D.plan(verts,matrices,boxes,d['frames'],'hero',24,spec)
            report={'component_dynamics':{'hero':[{'component':spec['component'],'method':'evaluated_attachment_spring_aabb_guard','frames':len(rows),'matrices':matrices,'body_boxes':boxes,'samples':[{**r,'evaluated_vertex_error':0.} for r in rows]}]}}
            D.validate_report(d,report);bad=copy.deepcopy(report);bad['component_dynamics']['hero'][0]['samples'][5]['local']=[5,5];self.assertRaises(ValueError,D.validate_report,d,bad);self.assertRaises(ValueError,D.validate_report,d,{})
    def test_foot_report_root_shift(self):
        with patch.object(L,'LIB',self.lib):
            s=self.scene();self.bind(s,{'contacts':[self.contact(limb='left_foot',target=[1,0,0],root_shift=.3)]});d=s.bake(24)
        c=d['contact_craft']['actors']['hero']['contacts'][0];samples=[{**v,'authored_position':[0,0,0],'goal':v['target'],'position':v['target'],'error':0.} for v in c['samples']];r={'contact_craft':{'hero':{'contacts':[{'id':c['id'],'limb':c['limb'],'samples':samples}],'attachments':[],'root_shifts':[{'frame':v['frame'],'world_delta':[.3,0.]} for v in samples]}}};C.validate_report(d,r);r['contact_craft']['hero']['root_shifts'][0]['world_delta']=[1.,0.];self.assertRaises(ValueError,C.validate_report,d,r)
    def fixture_report(self):
        with patch.object(L,'LIB',self.lib):
            s=self.scene();self.bind(s,{'contacts':[self.contact()],'attachments':[self.attachment()]});d=s.bake(24)
        spec=d['contact_craft']['actors']['hero'];c=spec['contacts'][0];a=spec['attachments'][0];samples=[{**v,'authored_position':v['target'],'goal':v['target'],'position':v['target'],'error':0.} for v in c['samples']];path=[]
        for i in range(len(d['frames'])):
            pos=[0,0,3];r={'frame':i,'position':pos,'rotation':[1,0,0,0]}
            if a['first']<=i<=a['last']:r.update(anchor=pos,anchor_rotation=[1,0,0,0])
            path.append(r)
        return d,{'contact_craft':{'hero':{'contacts':[{'id':c['id'],'limb':c['limb'],'samples':samples}],'attachments':[{'prop':'cup','first':a['first'],'last':a['last'],'samples':a['last']-a['first']+1,'pickup_error':0.,'maximum_render_error':0.,'maximum_rotation_residual':0.,'path':path}]}}}
    def test_report_and_reject_altered_target(self):
        d,r=self.fixture_report();C.validate_report(d,r);bad=copy.deepcopy(r);bad['contact_craft']['hero']['contacts'][0]['samples'][0]['target']=[10,0,0];self.assertRaises(ValueError,C.validate_report,d,bad)
    def test_report_reject_moving_after_release(self):
        d,r=self.fixture_report();bad=copy.deepcopy(r);bad['contact_craft']['hero']['attachments'][0]['path'][-1]['position']=[1,0,3];self.assertRaises(ValueError,C.validate_report,d,bad)
    def test_report_reject_orientation_error(self):
        d,r=self.fixture_report();bad=copy.deepcopy(r);bad['contact_craft']['hero']['attachments'][0]['path'][7]['rotation']=[0,1,0,0];self.assertRaises(ValueError,C.validate_report,d,bad)
    def test_report_missing(self):
        d,r=self.fixture_report();self.assertRaises(ValueError,C.validate_report,d,{})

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
