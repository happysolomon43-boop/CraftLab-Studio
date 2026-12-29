"""Native fixture tests: actual Blender construction, publication, and consumers.
These use temporary registries and never create film acceptance evidence.
"""
import json, os, shutil, subprocess, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
from production_engine import kernel as K
from reference_engine.common import ROOT, digest, write
from visual_asset_engine.construction import surface_cache
from visual_asset_engine.construction import service, publication as P
from physics_engine import assets
from rigging_engine import native_armature
from roblox_adapter.worlds import set_builder
from roblox_adapter.stages import setinfo


class NativePublicationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import settings
        cls.exe=settings.blender_exe(required=False)
        if not cls.exe:raise unittest.SkipTest('Supported configured Blender unavailable; native collection publication remains unverified')

    def setUp(self):
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup);self.root=Path(t.name)
        self.props=self.root/'props';self.actors=self.root/'actors';self.sets=self.root/'sets'
        # Stud sets are a legacy format: they only publish with the adapter switched on.
        p=patch.dict(os.environ,{'STUDIO_ADAPTERS':'roblox_adapter'});p.start();self.addCleanup(p.stop)
        for owner,key,value in ((assets,'LIB',self.props),(native_armature,'LIB',self.actors),(set_builder,'LIB',self.sets),(setinfo,'SETLIB',str(self.sets)),(setinfo,'SETS',dict(setinfo.SETS))):
            p=patch.object(owner,key,value);p.start();self.addCleanup(p.stop)

    def fixture(self,name,actor=False):
        p=self.root/name;shutil.copytree(ROOT/'examples/construction'/name,p)
        d=K.read(p/'specification.json');d['render'].update(samples=4,diagnostic_resolution=128)
        contract=K.read(p/'kernel_contract.json')
        if actor:
            # Isolate the actual skinned subject from the architectural example.
            scene=K.read(p/'scene.json');parts={'mascot','eye_a','eye_b','smile'}
            scene['components']=[x for x in scene['components'] if x['id'] in parts];scene['relations']=[]
            d['sections']=[{**x,'depends_on':[]} for x in d['sections'] if x['id']=='actor'];d['requirements']=[x for x in d['requirements'] if x['component'] in parts];d['geometry']['independent_islands']={}
            for r in d['requirements']:r['assertions']=[a for a in r.get('assertions',[]) if a['kind']!='relation']
            ids={r['id'] for r in d['requirements']};contract['requirements']=[r for r in contract['requirements'] if r['id'] in ids or r['id'].startswith('fixture_')];contract['obligations']=[{**o,'requirement':'check_mascot'} if 'maturity' in o else o for o in contract['obligations'] if 'maturity' in o or o['requirement'] in ids or o['requirement'].startswith('fixture_')];req=K.read(p/'construction_request.json');req['requirement_map']={k:v for k,v in req['requirement_map'].items() if k in ids};write(p/'construction_request.json',req);write(p/'scene.json',scene)
        write(p/'specification.json',d);K.initialize(p,contract)
        result=service.build(p,'construction_request.json','final','native',timeout=1800)
        self.assertEqual(result['status'],'construction_candidate',result);self.assertTrue(service.verify(p,name,'native')['current'])
        return service.candidate_path(p,name,'native')

    def publish(self,candidate,kind,asset,head=None):
        work=self.root/'publication';work.mkdir();m=K.read(candidate/'manifest.json');clock=m['clock'];coords=m['coordinates_to_studs']
        job={'operation':'publication','source':str(candidate/'model.blend'),'snapshot':str(candidate/'inputs'),'expected':str(candidate/'native_receipt.json'),'reopened':str(candidate/'reopened.json'),'output':str(work),'kind':kind,'coordinates':coords,'clock':clock,'head':head}
        runtime=service.native_worker(work,job,1800);r=K.read(work/'native_receipt.json');P.verify_receipt(r,surface_cache.load(work),digest(work/'model.blend'))
        lineage={'schema':P.SCHEMA,'subject':m['subject'],'construction_manifest_sha256':digest(candidate/'manifest.json'),'source_sha256':digest(candidate/'model.blend'),'runtime':runtime,'coordinates':coords,'clock':clock,'inputs_sha256':P.archive_inputs(candidate,work/'source_inputs.zip')};write(work/'lineage.json',lineage)
        self.assertEqual(lineage['source_sha256'],r['source_sha256']);dest,manifest=P.register(work,asset,kind,{'license':'Original fixture','source':'Studio test fixture','author':'Studio'})
        self.assertEqual(P.verify_directory(dest,asset,kind),(manifest,r));return dest,manifest,r

    def worker(self,body):
        script=self.root/'adopt.py';script.write_text('import sys\nfrom pathlib import Path\nsys.path[:0]='+repr([str(ROOT),str(ROOT/'roblox_adapter'/'blender'),str(ROOT/'blender'),str(ROOT/'bounce/render')])+'\nimport bpy\nfrom physics_engine import assets,native_relations as R\nfrom rigging_engine import native_armature as A\nfrom visual_asset_engine.construction import native_publication as N,publication as P\nfrom reference_engine.common import digest,write\nassets.LIB=Path('+repr(str(self.props))+')\nA.LIB=Path('+repr(str(self.actors))+')\nbpy.ops.wm.read_factory_settings(use_empty=True)\nscene=bpy.context.scene\nscene.render.fps=24\n'+body,encoding='utf8')
        log=self.root/'adopt.log'
        with log.open('wb') as f:
            r=subprocess.run([self.exe,'--background','--factory-startup','--disable-autoexec','--python-exit-code','1','--python',str(script)],stdout=f,stderr=subprocess.STDOUT,timeout=1800)
        self.assertEqual(r.returncode,0,log.read_text(errors='replace')[-12000:]);return K.read(self.root/'adopt.json')

    def test_static_prop_native_roundtrip_and_two_instances(self):
        d,m,r=self.publish(self.fixture('assembly'),'prop','fixture_prop_v1');self.assertFalse(r['timing']['animated'])
        out=self.worker('''from production_engine.runtime.prop_loader_blender import premium_prop
p=premium_prop(assets.placement('fixture_prop_v1','first',[0,0,0]));q=premium_prop(assets.placement('fixture_prop_v1','second',[20,0,0]));bpy.context.view_layer.update()
assert p['studio_native_receipt_sha256']==q['studio_native_receipt_sha256']
a={'asset_id':'fixture_prop_v1','component':'floor','instance':'first','native_revision':p['studio_asset_revision']};b={**a,'instance':'second'}
x,y=R.actual_mesh(bpy,scene,a),R.actual_mesh(bpy,scene,b)
assert len(x['vertices'])==len(y['vertices'])
assert all(abs(v[0]+20-w[0])<1e-4 and abs(v[1]-w[1])<1e-4 and abs(v[2]-w[2])<1e-4 for v,w in zip(x['vertices'],y['vertices']))
assert R.measure('mesh_surface_distance',x,y)>0
write(Path(__file__).with_name('adopt.json'),{'frames':p['studio_native_evaluated_frames'],'objects':len(scene.objects)})
''');self.assertEqual(out['frames'],1)

    def test_animated_set_native_content_at_cut(self):
        d,m,r=self.publish(self.fixture('gallery'),'set','fixture_set_v1');self.assertTrue(r['timing']['animated']);P.register_set(self.root/'publication','fixture_set_v1',{'use':'Gallery fixture','look':'room','surface':'wood','stage':[-6,-6,6,6]},digest(d/'manifest.json'))
        # Execute the same generated set wrapper as production, with its real prop consumer.
        out=self.worker('''import importlib.util,sys
from types import SimpleNamespace
from production_engine.runtime.prop_loader_blender import premium_prop
scene['studio_production_frame_start']=8;scene['studio_production_frame_count']=16
sys.modules['sets']=SimpleNamespace(prop=premium_prop);sys.modules['proplib']=SimpleNamespace()
spec=importlib.util.spec_from_file_location('fixture_set',Path(__file__).parent/'sets/fixture_set_v1.py');module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module);module.build(None,None)
d,m,r=P.native_metadata('set','fixture_set_v1');root=next(o for o in scene.objects if o.get('studio_native_collection'))
assert root['studio_native_evaluated_frames']==16
by={o['studio_native_component_id']:o for o in scene.objects if o.get('studio_native_instance')=='fixture_set_v1'}
for source,local in P.beat_mapping(r['timing'],8,16,24):
    scene.frame_set(local);bpy.context.view_layer.update();expected=r['frames'][source-1]['content'];assert {n:N.content_value(by[n]) for n in expected}==expected
write(Path(__file__).with_name('adopt.json'),{'frames':16,'content':sorted(r['source_content'])})
''');self.assertEqual(out['content'],['display','nameplate'])

    def test_authored_skinned_actor_native_consumer(self):
        d,m,r=self.publish(self.fixture('gallery',actor=True),'articulated_rig','fixture_actor_v1',{'component':'mascot_rig','bone':'head','point':'head'});self.assertIn('native_bone_deformation',r['capabilities']);self.assertTrue(r['timing']['animated'])
        out=self.worker('''scene['studio_production_frame_start']=8;scene['studio_production_frame_count']=16
proxy=bpy.data.objects.new('proxy',None);scene.collection.objects.link(proxy);coll=bpy.data.collections.new('proxy_parts');scene.collection.children.link(coll)
d,m,r=P.native_metadata('articulated_rig','fixture_actor_v1');report={};update=A.install(bpy,scene,{'hero':{'root':proxy,'collection':coll}},{'articulated':{'hero':{'asset':'fixture_actor_v1','files':m['files'],'scale':1}},'fps':24},report)
update({'actors':{'hero':{'vis':True}}});objects=[o for o in scene.objects if o.get('studio_native_instance')=='hero'];assert any(o.type=='ARMATURE' for o in objects)
mesh=next(o for o in objects if o.get('studio_native_component_id')=='mascot');assert mesh.data.shape_keys and mesh.data.shape_keys.key_blocks.get('expression') is not None
scene.frame_set(4);bpy.context.view_layer.update();assert mesh.data.shape_keys.key_blocks['expression'].value>0
assert report['articulated_loaded']['hero']['measured']['evaluated_frames']==16
write(Path(__file__).with_name('adopt.json'),{'frames':16,'rigged':True})
''');self.assertTrue(out['rigged'])
