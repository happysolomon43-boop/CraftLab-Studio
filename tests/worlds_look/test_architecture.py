"""Architectural geometry, placement, publication and adapter contracts; no Blender execution."""
import copy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from reference_engine.common import ROOT,read,write,digest
from roblox_adapter.worlds import recipes as generate
from roblox_adapter.worlds import studs_layout as layout
from roblox_adapter.worlds import studs as architecture
from physics_engine import assets
from fabrication_engine import publication
from roblox_adapter.worlds import set_builder
from director_engine.creative import requirements

EXAMPLE=ROOT/'examples/world/event_venue.json'


def simple():
    return {'name':'architecture_test','kind':'architecture','use':'Two connected rooms','bounds':[-10,-8,10,8],'materials':{'wall':{'color':'#e9e0cc'},'floor':{'color':'#ad9272'},'frame':{'color':'#69513c'}},'floor':{'material':'floor'},'walls':[{'id':'partition','start':[0,-8],'end':[0,8],'height':9,'thickness':.4,'material':'wall','openings':[{'id':'doorway','kind':'door','center':8,'width':4,'bottom':0,'height':7,'frame':{'material':'frame','width':.15,'depth':.5}}]}],'routes':[{'id':'passage','start':[-5,0],'goal':[5,0],'clearance':.7,'step':.5}]}


class ArchitectureTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup);self.root=Path(tmp.name)
        for obj,key,value in [(assets,'LIB',self.root/'assets'),(set_builder,'LIB',self.root/'setlib')]:
            p=patch.object(obj,key,value);p.start();self.addCleanup(p.stop)
    def poster(self):
        m=publication.publish(ROOT/'examples/fabrication/event_poster.json');d,_=assets.get(m['asset']);return m['asset'],digest(d/'manifest.json')
    def mount(self, spec=None):
        spec=spec or read(EXAMPLE);name,rev=self.poster();spec['assets']=[{'id':'event_identity','prop':name,'revision':rev,'wall_mount':{'wall':'back','side':'right','center':20,'bottom':4,'surface':'print'},'required_capabilities':['mapped_graphic_surface','authored_typography']}];return spec
    def test_deterministic_event_venue(self):
        s=read(EXAMPLE);a=generate.recipe(s);self.assertEqual(a,generate.recipe(s));e=a['metadata']['architecture']['evidence'];self.assertEqual(e['object_count'],188);self.assertEqual(len(e['routes']),2);self.assertEqual(len(e['zones']),2);self.assertFalse(e['rendered_review']);self.assertTrue(any(o['id']=='stage_platform' for o in a['objects']));self.assertTrue(any('_glass_' in o['id'] for o in a['objects']))
    def test_opening_is_real_geometry_and_route(self):
        a=generate.recipe(simple());r=a['metadata']['architecture']['evidence']['routes'][0];self.assertEqual(r['distance'],10);self.assertEqual(a['metadata']['architecture']['evidence']['openings'][0]['clear_span'],[6.15,9.85,0,6.85]);self.assertTrue(any(x==0 and y==0 for x,y in r['points']));self.assertFalse(any(o['kind']=='box' and abs(o['pos'][1])<=o['size'][0]/2 and o['pos'][2]+o['size'][2]/2<5.5 and o['id'].endswith('header_0') for o in a['objects']))
    def test_closed_leaf_blocks_route(self):
        s=simple();s['walls'][0]['openings'][0]['leaf']={'material':'frame','thickness':.08,'hinge':'start','angle':0,'gap':.05}
        with self.assertRaisesRegex(ValueError,'No clear route'):generate.recipe(s)
        s['walls'][0]['openings'][0]['leaf']['angle']=90;a=generate.recipe(s);self.assertTrue(any(o['id']=='partition_leaf_0' for o in a['objects']))
    def test_overlapping_apertures_and_wall_junction(self):
        s=simple();p=copy.deepcopy(s['walls'][0]['openings'][0]);p['id']='second';s['walls'][0]['openings'].append(p)
        with self.assertRaisesRegex(ValueError,'Overlapping'):generate.recipe(s)
        s=simple();s['walls'].append({'id':'blocked','start':[-3,0],'end':[0,0],'height':8,'thickness':.3,'material':'wall'})
        with self.assertRaisesRegex(ValueError,'junction'):generate.recipe(s)
    def test_trim_does_not_cover_passage(self):
        s=simple();s['walls'][0]['baseboard']={'material':'frame','height':.3,'depth':.1,'side':'both'};r=generate.recipe(s);self.assertEqual(len([o for o in r['objects'] if 'baseboard' in o['id']]),4);self.assertEqual(r['metadata']['architecture']['evidence']['routes'][0]['distance'],10)
    def test_unknown_fields_material_and_budget(self):
        for update in [{'unexpected':True},{'bounds':[0,0,0,8]},{'materials':{'wall':{'color':'#ffaa00','metallic':1,'transmission':1}}},{'floor':{'material':'floor','pattern':'grid','tile_size':[.25,.25],'joint':{'width':.01,'material':'wall'}}}]:
            s=simple();s.update(update)
            with self.assertRaises(ValueError):generate.recipe(s)
    def test_zone_overlap(self):
        s=simple();s['zones']=[{'id':n,'bounds':[-4,-4,4,4],'use':n,'floor':{'material':'floor'}} for n in ('first','second')]
        with self.assertRaisesRegex(ValueError,'overlapping functional zone'):generate.recipe(s)
    def test_fabricated_wall_mount_orientation(self):
        s=self.mount();r=generate.recipe(s);a=next(o for o in r['objects'] if o['id']=='event_identity');self.assertEqual(a['yaw'],0);self.assertAlmostEqual(a['pos'][0],0);self.assertAlmostEqual(a['pos'][1],17.72);self.assertEqual(a['pos'][2],4);self.assertEqual(r['metadata']['architecture']['evidence']['mounts'][0]['surface'],'print');self.assertEqual(r['metadata']['architecture']['evidence']['dependencies'][a['prop']],a['revision'])
        s['assets'][0]['wall_mount']['side']='left';self.assertEqual(next(o for o in generate.recipe(s)['objects'] if o['id']=='event_identity')['yaw'],-180)
    def test_wrong_surface_or_opening_fails(self):
        s=self.mount();s['assets'][0]['wall_mount']['surface']='frame'
        with self.assertRaisesRegex(ValueError,'not published artwork'):generate.recipe(s)
        s['assets'][0]['wall_mount'].update(surface='print',center=6)
        with self.assertRaisesRegex(ValueError,'crosses a wall opening'):generate.recipe(s)
    def test_wrong_asset_revision_rejected(self):
        s=self.mount();s['assets'][0]['revision']='0'*64
        with self.assertRaisesRegex(ValueError,'revision mismatch'):generate.recipe(s)
    def test_support_fit_and_rotation(self):
        s=self.mount();a=s['assets'][0];a.pop('wall_mount');a['support_mount']={'fixture':'ticket','component':'counter','offset':[0,0]};r=generate.recipe(s);p=next(o for o in r['objects'] if o['id']=='event_identity');self.assertEqual(p['pos'],[13.,-13.,2.85]);a['support_mount']['offset']=[2.5,0]
        with self.assertRaisesRegex(ValueError,'overhangs'):generate.recipe(s)
    def test_immutable_publication_and_tamper(self):
        s=self.mount();p=generate.publish(s);meta=read(p);self.assertEqual(architecture.inspect(s['name'],p.parent)['evidence']['object_count'],189);compile(p.with_suffix('.py').read_text(),str(p),'exec')
        with self.assertRaises(ValueError):generate.publish(s)
        meta['reference_geometry'][0]['color']='#000000';write(p,meta)
        with self.assertRaisesRegex(ValueError,'differs'):architecture.inspect(s['name'],p.parent)
    def test_direct_declarative_publish_rejects_modified_geometry(self):
        r=generate.recipe(simple());r['objects'][0]['z']=.1;p=self.root/'tampered.json';write(p,r)
        with self.assertRaisesRegex(ValueError,'differs'):set_builder.create_set(p)
        self.assertFalse((set_builder.LIB/'architecture_test.json').exists())
    def test_native_script_bake_and_typed_binding(self):
        # Exercise the real set loader and native scene bake in an isolated registry.
        from roblox_adapter.adapter import story_module as town
        from roblox_adapter.stages import setinfo
        s=self.mount();p=generate.publish(s);meta=read(p);name=s['name'];base=self.root/'studio';d=base/'roblox_adapter/stages/setlib';d.mkdir(parents=True);(d/p.name).write_bytes(p.read_bytes());(d/p.with_suffix('.py').name).write_bytes(p.with_suffix('.py').read_bytes())
        with patch.dict(setinfo.SETS,{name:meta}),patch.object(requirements,'ROOT',base):
            rev=requirements.revision('set',name);self.assertIn('architectural_graphic_mounts',rev['capabilities']);self.assertIn('structural_openings',rev['capabilities']);row={'id':'venue','description':'Branded event setting','status':'resolved','asset_kind':'set','asset_id':name,'instance':name,'start_frame':0,'end_frame':24,'revision':rev['revision'],'capabilities':['authored_architecture','architectural_graphic_mounts']};clock={'fps':24,'total_frames':24,'segments':[{'start_frame':0,'end_frame':24}]};plan={'beats':[{'set':name}]};binding=requirements.bind([row],plan,clock);self.assertEqual(binding[0]['dependency'],rev)
            scene=town().anim.Scene('event',duration=1,set_name=name);scene.actor('hero','ben',x=0,y=0);b=scene.bake(24);self.assertEqual(len(b['frames']),24)
    def test_loaded_receipt_requires_all_objects(self):
        r=generate.recipe(simple());meta={**r['metadata'],'reference_geometry':r['objects']};e=architecture.expected_receipt(meta);obs=[{'studio_architecture_set':e['set'],'studio_architecture_component':n,'studio_architecture_geometry':e['geometry_sha256']} for n in e['components']];self.assertEqual(architecture.loaded_receipt(meta,obs),e)
        with self.assertRaisesRegex(ValueError,'Missing or duplicate'):architecture.loaded_receipt(meta,obs[:-1])
    def test_backend_instantiation_and_finish_properties(self):
        from types import SimpleNamespace as NS
        from roblox_adapter.worlds import studs_backend
        spec=self.mount();r=generate.recipe(spec);meta={**r['metadata'],'reference_geometry':r['objects']};loaded=[];materials={}
        class Mat(dict):pass
        class Nodes(dict):
            def new(self,kind):
                if kind=='ShaderNodeTexCoord':return NS(outputs={'Object':object()})
                if kind=='ShaderNodeTexNoise':return NS(inputs={k:NS(default_value=None) for k in ('Scale','Detail','Vector')},outputs={'Fac':object()})
                if kind=='ShaderNodeBump':return NS(inputs={k:NS(default_value=None) for k in ('Strength','Distance','Height')},outputs={'Normal':object()})
                raise AssertionError(kind)
        def make_mat(name,color,rough,emit=0):
            m=Mat();m.name=name;m.node_tree=NS(nodes=Nodes({'Principled BSDF':NS(inputs={k:NS(default_value=None) for k in ('Metallic','Transmission Weight','IOR','Normal')})}),links=NS(new=lambda *args:None));materials[name]=m;return m
        def obj(*args,**kwargs):o={};loaded.append(o);return o
        def prop(p):o=obj();o['studio_asset_revision']=digest(assets.get(p['asset'])[0]/'manifest.json');return o
        S=NS(mat=make_mat,box=obj,plane=obj,point=obj,prop=prop)
        studs_backend.build(S,meta);self.assertEqual(architecture.loaded_receipt(meta,loaded),architecture.expected_receipt(meta));glass=materials[spec['name']+'_glazing'];self.assertEqual(glass.node_tree.nodes['Principled BSDF'].inputs['Transmission Weight'].default_value,1);self.assertTrue(glass['studio_architectural_finish']);self.assertEqual(materials[spec['name']+'_metal'].node_tree.nodes['Principled BSDF'].inputs['Metallic'].default_value,.72)
    def test_reference_scene_bake(self):
        from reference_engine.runtime import load_clip
        from roblox_adapter.stages import setinfo
        s=simple();r=generate.recipe(s);meta={**r['metadata'],'reference_geometry':r['objects']}
        b=dict(text='A doorway.',set=s['name'],place={'hero':[0,-3,0]},do=[],life=[0,0],shots=[{'at':0,'on':'hero','size':'medium','move':'hold','amount':0}],start_frame=0,end_frame=30)
        write(self.root/'reference_plan.json',dict(total_frames=30,cast={'hero':'ben'},characters={},beats=[b]))
        with patch.dict(setinfo.SETS,{s['name']:meta}):
            fps,_,_,build=load_clip(self.root);data=build(0).bake(fps);self.assertEqual(fps,30);self.assertEqual(len(data['frames']),30)
    def test_mount_intersects_trim_rejected(self):
        s=self.mount();s['walls'][0]['panel']={'material':'trim','height':7,'bottom':2,'depth':.2,'side':'right'}
        with self.assertRaisesRegex(ValueError,'intersects construction'):generate.recipe(s)
        s['assets'][0]['wall_mount']['gap']=.25;self.assertEqual(len(generate.recipe(s)['metadata']['architecture']['evidence']['mounts']),1)
    def test_unknown_or_dynamic_mount_rejected(self):
        s=read(EXAMPLE);m=publication.publish(ROOT/'examples/fabrication/message_phone.json');d,_=assets.get(m['asset']);s['assets']=[{'id':'screen','prop':m['asset'],'revision':digest(d/'manifest.json'),'pos':[0,0,0]}]
        with self.assertRaisesRegex(ValueError,'Changing displays'):generate.recipe(s)
    def test_automatic_world_schema_and_tool_selection(self):
        from studio_registry.catalog import match
        s=simple();s['name']='auto_venue';s.pop('evidence',None);self.assertEqual(generate.recipe(s)['metadata']['architecture']['recipe']['kind'],'architecture');self.assertEqual(match('set',['layout_recipe'],capability='authored_architecture')['selected'],'world')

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
