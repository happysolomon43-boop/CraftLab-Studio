import copy,math,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from reference_engine.runtime import load_clip
from roblox_adapter.adapter import story_module as town
from reference_engine.common import ROOT,write,read,digest
from physics_engine import runtime as r, secondary,rigid,assets
from physics_engine.smoke import fixture
from motion_engine import runtime as motion,kinematics as kin

def burst(name='stroke_burst'):
    return {'schema':'vfx-brief/v1','id':name,'driver':'strokes thrown from a measured point','style_profile':'stylized_npr','scale_m':1.0,'seed':5,
            'time_span':{'start_frame':0,'end_frame':30,'fps_num':30,'fps_den':1},
            'layers':{'3':{'builder':'npr','scale_m':1.0,'params':{'mode':'burst','origin_m':[0,0,1]}}}}

class Physics(unittest.TestCase):
    def setUp(self):self.p=town();self.S=self.p.anim.Scene('p4',duration=1,set_name='baseplate');self.a=self.S.actor('hero','cinema_hero_v1')
    def prop(self):self.S.props.append(dict(kind='lib',prop='mug',name='cup',pos=[0,0,.5],size=[.9,.7,.9],scale=1.,yaw=0))
    def hair(self,**kw):return {'actor':'hero','component':'p2_hair_00_00','wind':[1,0,0],**kw}
    def test_removed_effect_lists_are_refused(self):
        for raw in ({'effects':[{'kind':'rain'}]},{'effects':[{'kind':'raincloud'}]},{'effects':[]}):
            with self.subTest(raw=raw),self.assertRaisesRegex(ValueError,'physics.effects was removed'):r.validate(raw,1)
    def test_invalid_schema_and_budgets(self):
        for v in ({'vfx':[{}]},{'vfx':[{'brief':burst(),'caches':{'x':'../y'}}]},{'vfx':[{'brief':burst()}]*2},{'vfx':[{'brief':burst('fx_%d'%i)} for i in range(17)]},{'wind':[{'wind':[1,0,0]}]},{'wind':[{'wind':[99,0,0]}],'secondary':[self.hair()]},{'wind':[{'wind':[1,0,0],'fade_in':.7,'fade_out':.7}],'secondary':[self.hair()]},{'secondary':[self.hair(stiffness=float('nan'))]},{'rigid':[{'prop':'cup','at':.1,'bounds':[1,1,0,0]}]}):
            with self.subTest(v=v),self.assertRaises(ValueError):r.validate(v,1)
    def test_wind_envelope_fades_secondary_wind(self):
        w=r.validate({'wind':[{'wind':[2,0,0],'at':.1,'until':.9,'fade_in':.2,'fade_out':.2,'intensity':.8}],'secondary':[self.hair()]},1)['wind'][0]
        from vfx_engine.recipe import envelope
        self.assertAlmostEqual(envelope(w,.2),.4);self.assertAlmostEqual(envelope(w,.8),.4);self.assertEqual(envelope(w,.9),0)
    def test_placed_effect_is_recorded_with_its_revision(self):
        r.bind(self.S,{'vfx':[{'brief':burst()}]});d=self.S.bake();row=d['physics_report']['vfx'][0]
        self.assertEqual((row['id'],row['start_frame'],row['end_frame'],row['segment_start_frame']),('stroke_burst',0,30,0))
        self.assertEqual(row['caches'],{});self.assertEqual(len(row['revision']),64);self.assertIn('core_emitter',row['capabilities'])
        self.assertEqual(d['physics']['vfx'][0]['brief'],burst());self.assertEqual(d,self.S.bake())
    def test_effect_outside_the_segment_or_unbaked_is_refused(self):
        r.bind(self.S,{'vfx':[{'brief':burst(),'segment_start_frame':90}]});self.assertRaisesRegex(ValueError,'no rendered frame',self.S.bake)
        heavy=burst('dust_field');heavy['layers']={'4':{'builder':'geonodes','scale_m':.5}}
        S=self.p.anim.Scene('p4b',duration=1,set_name='baseplate');S.actor('hero','cinema_hero_v1');r.bind(S,{'vfx':[{'brief':heavy}]})
        self.assertRaisesRegex(ValueError,'no pinned cache for layer_4_geonodes',S.bake)
    def test_render_report_must_reproduce_the_bake(self):
        from vfx_engine.recipe import effects_loaded
        baked=[{'id':'a','revision':'1'}];self.assertTrue(effects_loaded(baked,[{'id':'a','revision':'1','nodes':['n']}]))
        for loaded in ([],[{'id':'a','revision':'2','nodes':['n']}],[{'id':'a','revision':'1','nodes':[]}]):
            self.assertFalse(effects_loaded(baked,loaded))
    def test_spring_bounds_determinism_and_no_root_change(self):
        self.a.key(0,{'root.x':0});self.a.key(1,{'root.x':4},'linear');base=self.S.bake();r.bind(self.S,{'secondary':[self.hair(amplitude=.3)]});data=self.S.bake();self.assertEqual(base['frames'],data['frames']);s=data['physics']['secondary'][0];self.assertTrue(any(abs(x[0])>.01 for x in s['samples']));self.assertTrue(all(abs(v)<=.3 for q in s['samples'] for v in q));self.assertEqual(data,self.S.bake())
    def test_guarded_weights_pin_and_no_new_parent_penetration(self):
        v=[(0,0,2),(1.1,0,0),(0,0,-2),(0,0,0)];box=((-1,-1,-1),(1,1,1));w=secondary.guarded_weights(v,box,.1,.5);self.assertEqual(w[0],0);self.assertEqual(w[3],0);self.assertGreater(w[2],0);m=secondary.deform(v,0,-.5,.1,w);self.assertEqual(secondary.new_penetrations(v,m,box,margin=0),0);self.assertEqual(m[0],v[0])
    def test_wind_and_managed_wardrobe(self):
        r.bind(self.S,{'wind':[{'wind':[2,0,0]}],'secondary':[self.hair(wind=[0,0,0])]});d=self.S.bake();self.assertGreater(d['physics_report']['secondary'][0]['max_displacement'],.01);self.assertEqual(d['physics_report']['secondary'][0]['reduced_frames'],0)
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
            d=Path(td);write(d/'plan.json',{'cast':{'hero':'cinema_hero_v1'},'beats':[{'text':'The rain is falling today.','set':'baseplate','place':{'hero':[0,0,0]},'life':[0,0],'do':[],'shots':[{'at':0,'on':'hero','size':'medium','move':'hold'}],'physics':{'vfx':[{'brief':burst()}],'secondary':[self.hair()]}}]});b=self.p.build_beat(self.p.Plan(str(d),fps=30),0).bake(30);self.assertEqual(b['physics_report']['vfx'][0]['id'],'stroke_burst');self.assertEqual(len(b['physics']['secondary'][0]['samples']),len(b['frames']))
    def test_reference_integration_clock(self):
        with tempfile.TemporaryDirectory() as td:
            d=Path(td);doc={'total_frames':30,'cast':{'hero':'cinema_hero_v1'},'characters':{'hero':{'wardrobe':{}}},'beats':[{'start_frame':0,'end_frame':30,'set':'baseplate','place':{'hero':[0,0,0]},'do':[],'shots':[{'at':0,'on':'hero','size':'medium','move':'hold','amount':0}]}]};write(d/'reference_plan.json',doc);fps,_,_,build=load_clip(d);base=build(0).bake(fps);doc['beats'][0]['physics']={'vfx':[{'brief':burst()}],'secondary':[self.hair()]};write(d/'reference_plan.json',doc);fps,_,_,build=load_clip(d);a=build(0).bake(fps);self.assertEqual(a['frames'],base['frames']);self.assertEqual(len(a['frames']),30);self.assertTrue(a['physics_report']['passed'])
    def test_integrated_acceptance_fixture_bakes(self):
        d=fixture().bake();self.assertEqual(len(d['frames']),36);self.assertEqual([e['id'] for e in d['physics_report']['vfx']],['smoke_burst']);self.assertTrue(d['motion_report']['passed']);self.assertEqual(len(d['physics']['secondary'][0]['samples']),36)
    def test_inactive_and_legacy(self):
        b=self.S.bake();self.assertNotIn('physics',b);r.bind(self.S,{'wind':[{'wind':[1,0,0],'at':.011,'until':.012}],'secondary':[self.hair()]});self.assertRaises(ValueError,self.S.bake)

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
