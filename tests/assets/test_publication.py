"""Offline contracts and integration fixtures. Dummy blend bytes are deliberately not native proof."""
import copy, hashlib, json, math, tempfile, unittest, zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from reference_engine.common import digest, write
from production_engine import kernel as K
from visual_asset_engine.construction import publication as P
from visual_asset_engine.interoperability.coordinates import CANONICAL
from physics_engine import assets,native_relations as R
from rigging_engine import native_armature
from director_engine.creative import requirements as Q
from fabrication_engine import content
from roblox_adapter.stages import setinfo
from roblox_adapter.worlds import set_builder


def cube(x=0,y=0,z=0,s=1):
    v=[[x+s*a,y+s*b,z+s*c] for a,b,c in [(0,0,0),(1,0,0),(1,1,0),(0,1,0),(0,0,1),(1,0,1),(1,1,1),(0,1,1)]]
    return {'vertices':v,'triangles':[[0,2,1],[0,3,2],[4,5,6],[4,6,7],[0,1,5],[0,5,4],[1,2,6],[1,6,5],[2,3,7],[2,7,6],[3,0,4],[3,4,7]]}


def fixture(work,kind='prop',animated=False,text=False):
    work.mkdir(parents=True,exist_ok=True);coord=copy.deepcopy(CANONICAL);source='1'*64;clock={'mode':'diagnostic','local':{'start':1,'end':4,'fps':24},'production_interval':None}
    if animated:clock.update(mode='production',production_interval=[10,13],frame_offset=9)
    t=P.clock_info(clock,animated);rows=[];surfaces=[];shift=[-.5,-.5,0] if kind=='prop' else [0,0,0];mesh=cube(*shift);box=P.bounds(mesh['vertices']);components={'body':'MESH'};caps={'native_collection','native_materials','native_evaluated_geometry'};h=None;rigs={};ct={};srcct={}
    if kind=='articulated_rig':
        components['skeleton']='ARMATURE';caps.update(('bone_articulation','native_bone_deformation'));h={'component':'skeleton','bone':'Head','point':'head'};rigs={'skeleton':{'errors':[]}}
    if kind=='set':caps.add('native_set')
    if animated:caps.add('native_authored_motion')
    if text:components['label']='FONT';ct={'label':{'text':'OPEN'}};srcct={'label':{'text':'OPEN','pass':True}};caps.add('native_content')
    for f in P.local_frames(t):
        surface={'frame':f,'components':{'body':mesh,**({'label':mesh} if text else {})}};surfaces.append(surface);rows.append({'frame':f,'surface_sha256':K.canonical(surface),'state_sha256':'2'*64,'bounds':box,'head':[.5,.5,.5] if h else None,'content':ct})
    (work/'model.blend').write_bytes(b'BLENDER_TEST_FIXTURE_NOT_NATIVE');r={'schema':P.SCHEMA,'runtime':[5,2,5],'collection':P.COLLECTION,'kind':kind,'source_sha256':source,'model_sha256':digest(work/'model.blend'),'coordinates':coord,'origin_shift':shift,'timing':t,'components':components,'frames':rows,'bounds':box,'size':[1,1,1],'capabilities':sorted(caps),'head':h,'source_content':srcct,'source_rigs':rigs,'animation_sha256':'4'*64}
    write(work/'native_receipt.json',r);write(work/'surfaces.json',{'schema':'studio-native-surfaces/v1','frames':surfaces});raw=b'{"fixture":true}';sha=hashlib.sha256(raw).hexdigest();reopen=json.dumps({'content':srcct,'rigs':rigs,'errors':[]}).encode();reopen_sha=hashlib.sha256(reopen).hexdigest();manifest={'subject':'subject','status':'construction_candidate','stage':'final','coordinates_to_studs':coord,'clock':clock,'snapshot_files':{'specification.json':sha},'files':{'model.blend':source,**{n:sha for n in ('request.json','original_specification.json','native_receipt.json')},'reopened.json':reopen_sha}};mb=json.dumps(manifest).encode()
    with zipfile.ZipFile(work/'source_inputs.zip','w') as z:
        z.writestr('construction/manifest.json',mb);z.writestr('inputs/specification.json',raw)
        for n in ('request.json','original_specification.json','native_receipt.json'):z.writestr('construction/'+n,raw)
        z.writestr('construction/reopened.json',reopen)
    write(work/'lineage.json',{'schema':P.SCHEMA,'subject':'subject','construction_manifest_sha256':hashlib.sha256(mb).hexdigest(),'source_sha256':source,'runtime':{'version':[5,2,5],'sha256':'3'*64},'coordinates':coord,'clock':clock,'inputs_sha256':digest(work/'source_inputs.zip')});return r


class Publication(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name);self.lib=self.root/'props';self.rigs=self.root/'rigs';self.sets=self.root/'sets';self.sets.mkdir();self.addCleanup(setinfo.SETS.pop,'native_set_v1',None)
        for mod,val in ((assets,self.lib),(native_armature,self.rigs),(set_builder,self.sets)):
            p=patch.object(mod,'LIB',val);p.start();self.addCleanup(p.stop)
        self.rights={'license':'test','source':'test','author':'test'}
    def register(self,kind='prop',animated=False,text=False,asset='native_prop_v1'):
        work=self.root/('work_'+asset);r=fixture(work,kind,animated,text);d,m=P.register(work,asset,kind,self.rights);return d,m,r
    def test_prop_registry_and_revision(self):
        d,m,r=self.register();self.assertEqual(assets.get('native_prop_v1'),(d,m));self.assertEqual(Q.revision('prop','native_prop_v1')['capabilities'],r['capabilities']);self.assertEqual(assets.placement('native_prop_v1','p',[1,2,3])['size'],[1,1,1]);self.assertFalse(assets.supports({'kind':'premium','asset':'native_prop_v1'},'attachment'))
    def test_duplicate_revision(self):
        self.register();self.assertRaisesRegex(ValueError,'already exists',P.register,self.root/'work_native_prop_v1','native_prop_v1','prop',self.rights)
    def test_tamper(self):
        d,m,r=self.register();(d/'model.blend').write_bytes(b'changed');self.assertRaisesRegex(ValueError,'member changed',assets.get,'native_prop_v1')
    def test_source_archive_cannot_be_rehashed_away(self):
        d,m,r=self.register();p=d/'source_inputs.zip'
        with zipfile.ZipFile(p,'a') as z:z.writestr('unexpected.txt','x')
        m['files']['source_inputs.zip']=digest(p);l=K.read(d/'lineage.json');l['inputs_sha256']=digest(p);write(d/'lineage.json',l);m['files']['lineage.json']=digest(d/'lineage.json');write(d/'manifest.json',m)
        self.assertRaisesRegex(ValueError,'source members differ',assets.get,'native_prop_v1')
    def test_extra_file(self):
        d,m,r=self.register();(d/'extra').write_text('x');self.assertRaisesRegex(ValueError,'Unexpected',assets.get,'native_prop_v1')
    def test_no_false_rigid_capability(self):
        d,m,r=self.register();m['behavior']['capabilities']=['attachment'];write(d/'manifest.json',m);self.assertRaisesRegex(ValueError,'unsupported legacy',assets.get,'native_prop_v1')
    def test_surface_receipt_tamper(self):
        d,m,r=self.register();s=K.read(d/'surfaces.json');s['frames'][0]['components']['body']['vertices'][0][0]+=.25;self.assertRaisesRegex(ValueError,'surface sample differs',P.verify_receipt,r,s,m['files']['model.blend'])
    def test_set_registry(self):
        d,m,r=self.register('set',asset='native_set_v1');meta={'use':'room','look':'room','surface':'wood','stage':[-2,-2,2,2]}
        # The generated wrapper is verified as a deterministic source file; no Blender run is implied.
        recipe=P.register_set(self.root,'native_set_v1',meta,digest(d/'manifest.json'));self.assertEqual(K.read(recipe)['native_collection'],digest(d/'manifest.json'));self.assertIn('native_collection',(recipe.with_suffix('.py')).read_text());self.assertRaises(ValueError,P.validate_set_metadata,meta,'native_set_v1')
    def test_actor_registry_and_bind(self):
        d,m,r=self.register('articulated_rig',True,asset='native_actor_v1');self.assertEqual(native_armature.get('native_actor_v1'),(d,m,r));self.assertIn('bone_articulation',Q.revision('articulated_rig','native_actor_v1')['capabilities']);a=SimpleNamespace(name='hero');s=SimpleNamespace(actors=[a],duration=2/24,production_fps=24,production_frame_start=11)
        with patch('roblox_adapter.rigging.contact_craft.configure'):
            native_armature.bind(s,{'hero':{'asset':'native_actor_v1','scale':2,'ground_mesh':True}})
        self.assertEqual(a.articulated_bounds[0]['head'],[.5,.5,.5]);self.assertEqual(a.articulated_scale,2);self.assertTrue(a.articulated_ground_mesh);self.assertEqual(s.articulated['hero']['files'],m['files'])
    def test_actor_legacy_overlay_rejected(self):
        self.register('articulated_rig',asset='native_actor_v1');a=SimpleNamespace(name='hero',held=['item']);s=SimpleNamespace(actors=[a],duration=2/24,production_fps=24,production_frame_start=0);self.assertRaisesRegex(ValueError,'legacy face/hand',native_armature.bind,s,{'hero':{'asset':'native_actor_v1'}})
    def test_exact_content(self):
        d,m,r=self.register(animated=True,text=True);v=content.bind('prop','native_prop_v1','p',{},[{'surface':'label','native_text':'OPEN'}],10,13);self.assertEqual(v[0]['native_value'],{'text':'OPEN'});self.assertRaisesRegex(ValueError,'differs',content.bind,'prop','native_prop_v1','p',{},[{'surface':'label','native_text':'CLOSED'}],10,13);self.assertRaisesRegex(ValueError,'outside',content.bind,'prop','native_prop_v1','p',{},[{'surface':'label','native_text':'OPEN'}],9,13)
    def test_animated_binding_cannot_restart_at_cut(self):
        d,m,r=self.register(animated=True);rev=Q.revision('prop','native_prop_v1');req={'id':'req','description':'actor','status':'resolved','asset_kind':'prop','asset_id':'native_prop_v1','instance':'p','start_frame':10,'end_frame':13,'revision':rev['revision'],'capabilities':['native_authored_motion']};plan={'beats':[{'props':[{'name':'p','prop':'native_prop_v1'}]}]};clock={'fps':24,'total_frames':13,'segments':[{'start_frame':0,'end_frame':13}]};self.assertRaisesRegex(ValueError,'whole consuming beat',Q.bind,[req],plan,clock)
    def test_actual_load_receipt_required(self):
        d,m,r=self.register();dep=Q.revision('prop','native_prop_v1');binding={'id':'req','kind':'prop','instance':'p','asset_id':'native_prop_v1','dependency':dep,'spans':[]};bake={'frames':[{}],'requirement_bindings':[binding]};report={'required_features_loaded':[{'id':'req','kind':'prop','instance':'p','asset_id':'native_prop_v1','revision':dep['revision']}]};self.assertRaisesRegex(ValueError,'Missing evaluated',Q.verify_render,bake,report);report['native_collections_loaded']=[{'asset_id':'native_prop_v1','instance':'p','revision':dep['revision'],'receipt_sha256':m['files']['native_receipt.json'],'evaluated_frames':1}];Q.verify_render(bake,report)
    def test_rehearsal_uses_measured_surfaces(self):
        d,m,r=self.register();part={'kind':'prop','asset_id':'native_prop_v1','instance':'p','component':'body','files':m['files'],'native_revision':digest(d/'manifest.json')};other={**part,'instance':'q'};data={'production_frame_start':0,'fps':24,'frames':[{},{}],'props':[assets.placement('native_prop_v1','p',[0,0,0]),assets.placement('native_prop_v1','q',[3,0,0])],'mesh_interfaces':[{'id':'gap','kind':'mesh_clearance','a':part,'b':other,'interval':[0,2],'minimum':1.9,'maximum':2.1}]};result=R.rehearsed(data);self.assertEqual(result[0]['minimum'],2);self.assertEqual(result[0]['samples'],2);R.verify_render(data,{'native_mesh_interfaces':result});self.assertRaisesRegex(ValueError,'Incomplete',R.verify_render,data,{})


class Math(unittest.TestCase):
    def test_clock_mapping(self):
        c=P.clock_info({'mode':'production','local':{'start':7,'end':12,'fps':24},'production_interval':[20,25],'frame_offset':13},True);self.assertEqual(P.beat_mapping(c,22,3,24),[(9,1),(10,2),(11,3)]);self.assertEqual(P.frame_offset(c,22),-8);self.assertRaises(ValueError,P.beat_mapping,c,22,4,24);self.assertRaises(ValueError,P.beat_mapping,c,22,3,30)
    def test_diagnostic_motion_blocked(self):self.assertRaisesRegex(ValueError,'production clock',P.clock_info,{'mode':'diagnostic','local':{'start':1,'end':3,'fps':24}},True)
    def test_actor_kind(self):self.assertEqual(P.kind_for({'kind':'character'}),'articulated_rig');self.assertRaises(ValueError,P.kind_for,{'kind':'effect'})
    def test_triangle_gap(self):self.assertAlmostEqual(R.measure('mesh_surface_distance',cube(),cube(2)),1)
    def test_crossing(self):
        a={'vertices':[[0,0,0],[2,0,0],[0,2,0]],'triangles':[[0,1,2]]};b={'vertices':[[.5,.5,-1],[.5,.5,1],[1,.5,1]],'triangles':[[0,1,2]]};self.assertEqual(R.measure('mesh_surface_distance',a,b),0)
    def test_coplanar_overlap(self):
        a={'vertices':[[0,0,0],[2,0,0],[0,2,0]],'triangles':[[0,1,2]]};b={'vertices':[[.3,.3,0],[.5,.3,0],[.3,.5,0]],'triangles':[[0,1,2]]};self.assertEqual(R.measure('mesh_surface_distance',a,b),0)
    def test_containment_rejected(self):self.assertRaisesRegex(ValueError,'containment',R.measure,'mesh_clearance',cube(),cube(.25,.25,.25,.25))
    def test_intersection_rejected(self):self.assertRaisesRegex(ValueError,'non-touching',R.measure,'mesh_clearance',cube(),cube(.5,.5,.5))
    def test_closed_gap(self):self.assertAlmostEqual(R.measure('mesh_clearance',cube(),cube(2)),1)
    def test_touching(self):self.assertEqual(R.measure('mesh_surface_distance',cube(),cube(1)),0)
    def test_open_solid_rejected(self):
        a=cube();a['triangles'].pop();self.assertRaisesRegex(ValueError,'closed',R.measure,'mesh_clearance',a,cube(2))
    def test_rotated_mesh(self):
        a=R.world(cube(),[0,0,0],math.pi/2,1);self.assertAlmostEqual(R.measure('mesh_surface_distance',a,cube(1)),1)
    def test_degenerate_rejected(self):
        a=cube();a['triangles'][0]=[0,0,0];self.assertRaisesRegex(ValueError,'Degenerate',R.measure,'mesh_surface_distance',a,cube(2))
    def test_tree_matches_exact_brute_force(self):
        import numpy as np
        rng=np.random.default_rng(7)
        for _ in range(8):
            a=rng.normal(size=(19,3,3));b=rng.normal(size=(23,3,3))+[4,0,0]
            def mesh(t):return {'vertices':t.reshape(-1,3).tolist(),'triangles':np.arange(t.size//3).reshape(-1,3).tolist()}
            exact=R.pair_distance(np.repeat(a,len(b),axis=0),np.tile(b,(len(a),1,1)))
            self.assertAlmostEqual(R.surface_distance(mesh(a),mesh(b)),math.sqrt(exact),places=10)
    def test_tree_prunes_large_separated_surfaces(self):
        def strips(offset):
            return {'vertices':[[i*3+offset+x,y,z] for i in range(1000) for x,y,z in ((0,0,0),(1,0,0),(0,1,0))],'triangles':[[3*i,3*i+1,3*i+2] for i in range(1000)]}
        budget=[0];self.assertAlmostEqual(R.surface_distance(strips(0),strips(4000),budget),1002);self.assertLess(budget[0],R.MAX_PAIRS)
    def test_tree_budget_fails_closed(self):
        self.assertRaisesRegex(ValueError,'budget',R.surface_distance,cube(),cube(2),[R.MAX_WORK])
    def test_action_remap_tolerance_only_time(self):
        from visual_asset_engine.construction.native_publication import compare_animation
        a={'co':[1.2,3.],'left':[.7,3.],'right':[1.7,3.],'types':['AUTO'],'easing':[0.,0.,0.]};b=copy.deepcopy(a);b['co'][0]+=1e-6
        self.assertTrue(compare_animation(a,b,100));b['co'][1]+=1e-6;self.assertRaisesRegex(ValueError,'property changed',compare_animation,a,b,100)
        b=copy.deepcopy(a);b['left'][0]+=.01;self.assertRaisesRegex(ValueError,'timing changed',compare_animation,a,b,100)
    def test_evaluated_remap_preserves_discrete_state(self):
        from visual_asset_engine.construction.native_publication import compare_evaluated
        a={'vertices':[[1.,0.,-2.]],'triangles':[[0,1,2]],'content':{'text':'OPEN'},'visible':True}
        b=copy.deepcopy(a);b['vertices'][0][0]+=1e-6;compare_evaluated(a,b)
        for key,value in [('vertices',[[1.0001,0.,-2.]]),('triangles',[[1,0,2]]),('content',{'text':'CLOSED'}),('visible',1)]:
            b=copy.deepcopy(a);b[key]=value
            with self.subTest(key=key):self.assertRaises(ValueError,compare_evaluated,a,b)
        b=copy.deepcopy(a);b['vertices'][0][1]=float('nan');self.assertRaises(ValueError,compare_evaluated,a,b)
    def test_invalid_native_assertion(self):self.assertRaises(ValueError,content.check,[{'surface':'label','native_text':'OPEN','text':{'value':'OPEN'}}])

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


class ProductionClockIsolation(unittest.TestCase):
    def test_interleaved_script_reference_and_explicit_diagnostic_clock(self):
        from reference_engine.runtime import load_clip
        from roblox_adapter.adapter import story_module as town
        p=town()
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)
            beat={'text':'One two three four','set':'baseplate','place':{'hero':[0,0,0]},'do':[],'life':[0,0],'shots':[{'at':0,'on':'hero','size':'medium','move':'hold'}]}
            write(root/'plan.json',{'cast':{'hero':'ben'},'beats':[beat]})
            script=p.Plan(str(root)); explicit=p.Plan(str(root),fps=30)
            ref={'total_frames':30,'cast':{'hero':'ben'},'characters':{},'beats':[dict(beat,start_frame=0,end_frame=30)]}
            fps,_,frames,build=load_clip(root,ref)
            self.assertEqual(fps,30); self.assertEqual(frames(0,1),(0,30)); self.assertEqual(p.frames_of(0,1),(0,24))
            self.assertEqual(p.Plan(str(root)).fps,24)
            self.assertEqual(build(0).bake()['fps'],30)
            self.assertEqual(p.build_beat(explicit,0).bake()['fps'],30)
            scene=p.build_beat(script,0)
            with self.assertRaisesRegex(ValueError,'production clock'):scene.bake(30)
            self.assertEqual(scene.bake()['fps'],24)
            self.assertEqual(build(0).bake()['fps'],30)
