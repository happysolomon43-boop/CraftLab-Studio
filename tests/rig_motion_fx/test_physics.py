import copy,math,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from reference_engine.runtime import load_clip
from roblox_adapter.adapter import story_module as town
from reference_engine.common import ROOT,write,read,digest
from physics_engine import runtime as r, effects,secondary,rigid,assets
from physics_engine.blender_backend import particle_vertices
from physics_engine.smoke import fixture
from motion_engine import runtime as motion,kinematics as kin

class Physics(unittest.TestCase):
    def setUp(self):self.p=town();self.S=self.p.anim.Scene('p4',duration=1,set_name='baseplate');self.a=self.S.actor('hero','cinema_hero_v1')
    def prop(self):self.S.props.append(dict(kind='lib',prop='mug',name='cup',pos=[0,0,.5],size=[.9,.7,.9],scale=1.,yaw=0))
    def hair(self,**kw):return {'actor':'hero','component':'p2_hair_00_00','wind':[1,0,0],**kw}
    def effect(self,k,**kw):return r.validate({'effects':[{'kind':k,**kw}]},1)['effects'][0]
    def test_weather_deterministic_seek(self):
        for k in effects.WEATHER:
            e=self.effect(k,count=20);a=effects.sample(e,.33);self.assertEqual(a,effects.sample(e,.33));self.assertNotEqual(a,effects.sample(e,.5));self.assertEqual(len(a),20);self.assertTrue(all(all(abs(x-e['pos'][j])<=e['size'][j]/2+1e-8 for j,x in enumerate(p)) for p,_,_ in a))
    def test_seed_variation(self):self.assertNotEqual(effects.sample(self.effect('rain',seed=1),.1),effects.sample(self.effect('rain',seed=2),.1))
    def test_burst_floor_and_fire_lifetime(self):
        for k in effects.BURSTS:
            e=self.effect(k,pos=[0,0,.1],count=100);a=effects.sample(e,.4);self.assertTrue(a);self.assertTrue(all(p[2]>=e['floor'] for p,_,_ in a));self.assertFalse(effects.sample(e,1))
        e=r.validate({'effects':[{'kind':'fire','until':20,'speed':2}]},20)['effects'][0];self.assertTrue(all(p[2]<10 for p,_,_ in effects.sample(e,19)))
    def test_particle_topology_and_hidden_slots(self):
        q=effects.sample(self.effect('rain',count=4),.1);v=particle_vertices(q[:2],4);self.assertEqual(len(v),96);self.assertTrue(all(x==0 for x in v[48:]));self.assertTrue(all(math.isfinite(x) for x in v))
    def test_effect_fades_and_flash(self):
        e=self.effect('snow',at=.1,until=.9,fade_in=.2,fade_out=.2,intensity=.8);self.assertAlmostEqual(effects.envelope(e,.2),.4);self.assertAlmostEqual(effects.envelope(e,.8),.4);self.assertEqual(effects.envelope(e,.9),0);f=self.effect('lightning');self.assertGreater(effects.flash(f,.02),effects.flash(f,.12));self.assertEqual(effects.flash(f,.5),0)
    def test_invalid_schema_and_budgets(self):
        for v in ({'effects':[{'kind':'bad'}]},{'effects':[{'kind':'rain','count':513}]},{'effects':[{'kind':'rain','count':512}]*5},{'effects':[{'kind':'rain','size':[0,1,1]}]},{'effects':[{'kind':'rain','at':1}]},{'effects':[{'kind':'wind','wind':[1,0,0]}]},{'secondary':[self.hair(stiffness=float('nan'))]},{'rigid':[{'prop':'cup','at':.1,'bounds':[1,1,0,0]}]},{'effects':[{'kind':'rain','fade_in':.7,'fade_out':.7}]}):
            with self.subTest(v=v),self.assertRaises(ValueError):r.validate(v,1)
    def test_spring_bounds_determinism_and_no_root_change(self):
        self.a.key(0,{'root.x':0});self.a.key(1,{'root.x':4},'linear');base=self.S.bake();r.bind(self.S,{'secondary':[self.hair(amplitude=.3)]});data=self.S.bake();self.assertEqual(base['frames'],data['frames']);s=data['physics']['secondary'][0];self.assertTrue(any(abs(x[0])>.01 for x in s['samples']));self.assertTrue(all(abs(v)<=.3 for q in s['samples'] for v in q));self.assertEqual(data,self.S.bake())
    def test_guarded_weights_pin_and_no_new_parent_penetration(self):
        v=[(0,0,2),(1.1,0,0),(0,0,-2),(0,0,0)];box=((-1,-1,-1),(1,1,1));w=secondary.guarded_weights(v,box,.1,.5);self.assertEqual(w[0],0);self.assertEqual(w[3],0);self.assertGreater(w[2],0);m=secondary.deform(v,0,-.5,.1,w);self.assertEqual(secondary.new_penetrations(v,m,box,margin=0),0);self.assertEqual(m[0],v[0])
    def test_wind_and_managed_wardrobe(self):
        r.bind(self.S,{'effects':[{'kind':'wind','wind':[2,0,0]}],'secondary':[self.hair(wind=[0,0,0])]});d=self.S.bake();self.assertGreater(d['physics_report']['secondary'][0]['max_displacement'],.01);self.assertEqual(d['physics_report']['secondary'][0]['reduced_frames'],0)
    def test_unknown_secondary_component(self):
        r.bind(self.S,{'secondary':[self.hair(component='missing')]});self.assertRaises(ValueError,self.S.bake)
    def test_rigid_floor_bounce(self):
        p,h=rigid.simulate([0,0,3],[2,0,0],120,30,9.81,.5,.5,0);self.assertGreater(h,0);self.assertTrue(all(x[2]>=0 for x in p));self.assertEqual(p[0],(0.,0.,3.));self.assertAlmostEqual(p[-1][2],0);self.assertGreater(p[-1][0],0);self.assertEqual((p,h),rigid.simulate([0,0,3],[2,0,0],120,30,9.81,.5,.5,0))
    def test_rigid_walls(self):
        p,h=rigid.simulate([0,0,1],[20,0,0],60,30,9.81,.7,.2,0,[-1,-1,1,1]);self.assertGreater(h,0);self.assertTrue(all(-1<=x[0]<=1 for x in p))
        with self.assertRaises(ValueError):rigid.simulate([0,0,-1],[0,0,0],3,30,9.81,.2,.2,0)
    def test_native_prop_trajectory(self):
        self.prop();r.bind(self.S,{'rigid':[{'prop':'cup','at':.2,'velocity':[1,0,0]}]});d=self.S.bake();p=d['props'][0]['path'];self.assertEqual(len(p),30);self.assertEqual(p[6][4],.5);self.assertGreater(p[-1][1],0);self.assertGreaterEqual(p[-1][4],0);self.assertNotIn('path',self.S.props[0]);self.assertEqual(d,self.S.bake())
    def test_release_after_pickup(self):
        pos=list(map(float,kin.endpoint(self.a,self.a.sample(0),'right_hand')));self.S.props.append(dict(kind='lib',prop='mug',name='cup',pos=pos,size=[1,1,1]));motion.bind(self.S,{'attachments':[{'actor':'hero','limb':'right_hand','prop':'cup','at':0,'until':.4}]});base=self.S.bake();r.bind(self.S,{'rigid':[{'prop':'cup','at':.4,'velocity':[1,0,0]}]});d=self.S.bake();self.assertEqual(d['props'][0]['path'][12][1:6],base['props'][0]['path'][12][1:6]);self.assertGreater(d['props'][0]['path'][-1][1],base['props'][0]['path'][-1][1]);self.assertTrue(d['motion_report']['passed'])
    def test_release_conflict(self):
        self.prop();self.S.props[0]['path']=[[0,0,0,0,.5],[.9,0,1,0,.5]];r.bind(self.S,{'rigid':[{'prop':'cup','at':.3}]});self.assertRaises(ValueError,self.S.bake)
    def test_asset_registry_and_tamper(self):
        with tempfile.TemporaryDirectory() as td,patch.object(assets,'LIB',Path(td)):
            m=assets.register(ROOT/'examples/physics/planter.obj','test_v1','CC0','local example','test','furniture',2);self.assertEqual(m['size'],[3.6,3.6,2.4]);d,_=assets.get('test_v1');self.assertEqual(min(p[1] for p in read(d/'mesh.json')['verts']),0);self.assertRaises(ValueError,assets.register,ROOT/'examples/physics/planter.obj','test_v1','CC0','x','x');(d/'mesh.json').write_text('{}');self.assertRaises(ValueError,assets.get,'test_v1')
    def test_registered_asset_in_native_scene(self):
        r.bind(self.S,{'assets':[{'asset':'planter_v1','name':'pot','pos':[2,3,0],'scale':2}]});d=self.S.bake();p=d['props'][0];self.assertEqual(p['kind'],'premium');self.assertEqual(p['size'],[3.6,3.6,2.4]);self.assertEqual(d['physics_report']['assets'][0]['asset'],'planter_v1')
    def test_native_script_integration(self):
        with tempfile.TemporaryDirectory() as td:
            d=Path(td);write(d/'plan.json',{'cast':{'hero':'cinema_hero_v1'},'beats':[{'text':'The rain is falling today.','set':'baseplate','place':{'hero':[0,0,0]},'life':[0,0],'do':[],'shots':[{'at':0,'on':'hero','size':'medium','move':'hold'}],'physics':{'effects':[{'kind':'rain','count':8}],'secondary':[self.hair()]}}]});b=self.p.build_beat(self.p.Plan(str(d),fps=30),0).bake(30);self.assertEqual(b['physics']['effects'][0]['count'],8);self.assertEqual(len(b['physics']['secondary'][0]['samples']),len(b['frames']))
    def test_reference_integration_clock(self):
        with tempfile.TemporaryDirectory() as td:
            d=Path(td);doc={'total_frames':30,'cast':{'hero':'cinema_hero_v1'},'characters':{'hero':{'wardrobe':{}}},'beats':[{'start_frame':0,'end_frame':30,'set':'baseplate','place':{'hero':[0,0,0]},'do':[],'shots':[{'at':0,'on':'hero','size':'medium','move':'hold','amount':0}]}]};write(d/'reference_plan.json',doc);fps,_,_,build=load_clip(d);base=build(0).bake(fps);doc['beats'][0]['physics']={'effects':[{'kind':'snow','count':8}],'secondary':[self.hair()]};write(d/'reference_plan.json',doc);fps,_,_,build=load_clip(d);a=build(0).bake(fps);self.assertEqual(a['frames'],base['frames']);self.assertEqual(len(a['frames']),30);self.assertTrue(a['physics_report']['passed'])
    def test_integrated_acceptance_fixture_bakes(self):
        d=fixture().bake();self.assertEqual(len(d['frames']),36);self.assertEqual(d['physics_report']['effects'],5);self.assertTrue(d['motion_report']['passed']);self.assertEqual(len(d['physics']['secondary'][0]['samples']),36)
    def test_inactive_and_legacy(self):
        b=self.S.bake();self.assertNotIn('physics',b);r.bind(self.S,{'effects':[{'kind':'rain','at':.011,'until':.012}]});self.assertRaises(ValueError,self.S.bake)

    def test_reference_asset_signature_invalidation(self):
        from reference_engine.render import signature
        with tempfile.TemporaryDirectory() as td,patch.object(assets,'LIB',Path(td)/'assets'):
            d=Path(td)/'project';d.mkdir();assets.register(ROOT/'examples/physics/planter.obj','signature_asset','CC0','local example','test');write(d/'reference.json',{'shots':[]});write(d/'reference_plan.json',{'cast':{},'characters':{},'beats':[{'shot_id':'shot_001','physics':{'assets':[{'asset':'signature_asset','name':'pot','pos':[0,0,0]}]}}]});a=signature(d);ad,m=assets.get('signature_asset');m['license']='CC0-1.0';write(ad/'manifest.json',m);self.assertNotEqual(a,signature(d));(ad/'mesh.json').write_text('{}');self.assertRaises(ValueError,signature,d)
    def test_reusable_shelter_set_registered(self):
        self.assertIn('shelter_corridor_v1',self.p.setinfo.SETS);m=read(ROOT/'roblox_adapter/stages/setlib/shelter_corridor_v1.json');r=read(ROOT/'examples/physics/shelter_set_recipe.json');self.assertEqual(m['reference_geometry'],r['objects']);self.assertGreater(len(m['reference_geometry']),60);self.assertEqual(m['stage'],[-8,-6,8,7]);self.S.set='shelter_corridor_v1';self.assertEqual(self.S.bake()['set'],'shelter_corridor_v1')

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
