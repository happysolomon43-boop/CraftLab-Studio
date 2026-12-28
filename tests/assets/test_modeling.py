"""Managed jointed-GLB prop registry contracts."""
import json
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from reference_engine.common import ROOT, read, write
from reference_engine.runtime import load_clip
from roblox_adapter.adapter import story_module as town
from physics_engine import assets, runtime as physics
from visual_asset_engine.modeling.geometry import inspect_glb,tag_components
from motion_engine import runtime as motion,kinematics as kin


def fixture_glb():
    """A real self-contained glTF triangle, Z-up in studio, converted to glTF Y-up."""
    data=struct.pack('<9f',0,0,0,1,0,0,0,1,-1)
    doc={'asset':{'version':'2.0'},'scene':0,'scenes':[{'nodes':[0]}],
         'nodes':[{'mesh':0,'name':'door'}],'meshes':[{'primitives':[{'attributes':{'POSITION':0},'material':0}]}],
         'materials':[{'name':'paint','pbrMetallicRoughness':{'baseColorFactor':[.3,.4,.5,1]}}],
         'buffers':[{'byteLength':len(data)}],'bufferViews':[{'buffer':0,'byteOffset':0,'byteLength':len(data)}],
         'accessors':[{'bufferView':0,'componentType':5126,'count':3,'type':'VEC3','min':[0,0,-1],'max':[1,1,0]}]}
    raw=json.dumps(doc).encode();raw+=b' '*(-len(raw)%4)
    return struct.pack('<4sII',b'glTF',2,28+len(raw)+len(data))+struct.pack('<I4s',len(raw),b'JSON')+raw+struct.pack('<I4s',len(data),b'BIN\0')+data


class ModelingTests(unittest.TestCase):
    """Registry contract for jointed GLB props: joints, contact, navigation and replay."""

    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
        self.lib=self.root/'library'
        context=patch.object(assets,'LIB',self.lib);context.start();self.addCleanup(context.stop)
        self.p=town()

    def publish(self,behavior=None,glb=None):
        source=self.root/'source';source.mkdir(exist_ok=True)
        obj=source/'model.obj';obj.write_text('v 0 0 0\nv 1 0 0\nv 0 1 1\nf 1 2 3\n')
        model=source/'model.glb';model.write_bytes(fixture_glb() if glb is None else glb)
        if glb is None:tag_components(model)
        return assets.register(obj,'test_model','CC0','test','test','prop',2,extras=[model],behavior=behavior or {},model={'meters_per_unit':1})

    def test_publication(self):
        m=self.publish();self.assertEqual(m['size'],[2,2,2]);self.assertEqual(m['schema'],2);self.assertIn('model.glb',m['files']);self.assertEqual(assets.get('test_model')[1],m)
        self.assertEqual(inspect_glb(self.lib/'test_model'/'model.glb')['leaf_mesh_names'],['door'])
        with self.assertRaises(ValueError):self.publish()
        (self.lib/'test_model'/'model.glb').write_bytes(b'modified')
        with self.assertRaises(ValueError):assets.get('test_model')

    def test_bad_geometry_not_published(self):
        with self.assertRaises(ValueError):self.publish(glb=b'\x01\x02')
        self.assertFalse((self.lib/'test_model').exists())
        with self.assertRaises(ValueError):self.publish({'anchors':{'seat':[0,0,50]}})
        self.assertFalse((self.lib/'test_model').exists())

    def test_standard_prop_reference_bakes(self):
        self.publish({'joints':{'hinge':{'node':'door','pivot':[0,0,1],'axis':[0,0,1],'limits':[0,100]}}})
        beat=dict(text='Object',set='baseplate',place={},do=[],life=[0,0],shots=[{'at':0,'on':'prop:object','size':'wide','move':'hold','amount':0}],props=[{'prop':'test_model','name':'object','pos':[1,0,0],'path':[[0,1,0,0],[.9,2,0,45]],'components':{'hinge':[[0,0],[.9,90]]}}],start_frame=0,end_frame=30)
        write(self.root/'reference_plan.json',dict(total_frames=30,cast={},characters={},beats=[beat]));fps,_,_,build=load_clip(self.root);bake=build(0).bake(fps)
        p=bake['props'][0];self.assertEqual(p['kind'],'premium');self.assertEqual(p['components']['hinge'][-1],[.9,90]);self.assertEqual(p['path'][-1][1:4],(2.,0.,45.))
        with self.assertRaises(ValueError):assets.joint_tracks(p,{'hinge':[[0,101]]},lambda t:t,1)

    def test_script_standard_prop_bakes(self):
        self.publish();write(self.root/'plan.json',dict(cast={'hero':'ben'},beats=[dict(text='This is a custom model.',set='baseplate',place={'hero':[0,0,0]},do=[],life=[0,0],props=[dict(prop='test_model',name='model',pos=[3,0,0])],shots=[dict(at=0,on='hero',size='medium',move='hold')])]))
        bake=self.p.build_beat(self.p.Plan(str(self.root)),0).bake();self.assertEqual(bake['props'][0]['asset'],'test_model')

    def test_contact_and_rigid_release(self):
        self.publish({'capabilities':['attachment','rigid_translation'],'anchors':{'grip':[0,0,1]}})
        s=self.p.anim.Scene('geometry',duration=1,set_name='baseplate');a=s.actor('hero','ben');pos=list(map(float,kin.endpoint(a,a.sample(0),'right_hand')))
        s.props.append(assets.placement('test_model','obj',pos));target=motion.target_ok({'prop':'obj','anchor':'grip'},{'hero':a},{'obj':s.props[0]});self.assertEqual(target['local_offset'],[0,0,1])
        motion.bind(s,{'attachments':[{'actor':'hero','limb':'right_hand','prop':'obj','at':0,'until':.4}]});physics.bind(s,{'rigid':[{'prop':'obj','at':.4,'velocity':[1,0,0]}]});bake=s.bake(30);self.assertTrue(bake['motion_report']['passed']);self.assertEqual(len(bake['props'][0]['path']),30);self.assertGreater(bake['props'][0]['path'][-1][1],bake['props'][0]['path'][12][1])

    def test_no_unapproved_interaction(self):
        self.publish();p=assets.placement('test_model','obj',[0,0,0]);self.assertFalse(assets.supports(p,'attachment'));self.assertFalse(assets.supports(p,'rigid_translation'))
        s=self.p.anim.Scene('geometry',duration=1,set_name='baseplate');s.actor('hero','ben');s.props.append(p)
        with self.assertRaises(ValueError):motion.bind(s,{'attachments':[{'actor':'hero','limb':'right_hand','prop':'obj','at':0,'until':.4}]})

    def test_world_navigation(self):
        self.publish();from roblox_adapter.worlds.recipes import recipe
        from roblox_adapter.worlds.studs_layout import route
        spec={'name':'model_room','kind':'room','density':0,'assets':[{'prop':'test_model','pos':[0,0,0],'yaw':45}]};r=recipe(spec)
        self.assertEqual(r['objects'][-1]['kind'],'library');self.assertEqual(r['objects'][-1]['prop'],'test_model')
        path=route(r,[-4,0],[4,0]);self.assertGreater(path['distance'],8)
        with self.assertRaises(ValueError):route(r,[0,0],[4,0])

    def test_inventory_and_character_geometry(self):
        self.publish();from roblox_adapter.characters import library as lib
        from character_engine import geometry as G
        r=lib.components([{'geometry_asset':'test_model','part':'Head','name':'hat','color':'#334455'}],'hair',{},self.root,self.root,G.shape({}))
        self.assertEqual(r[0]['geometry_source']['asset'],'test_model');self.assertEqual(r[0]['part'],'Head')
        from production_engine.inventory import catalog
        rows=[r for r in catalog('test_model') if r['id']=='test_model'];self.assertEqual(len(rows),1);self.assertEqual(rows[0]['kind'],'prop')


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
