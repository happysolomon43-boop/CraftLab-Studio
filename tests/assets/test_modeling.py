"""Native production modeling contracts and available execution acceptance."""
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
from visual_asset_engine.modeling import publication,backend
from visual_asset_engine.modeling.geometry import inspect_glb
from visual_asset_engine.modeling.authoring import recipe as author_recipe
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


def fixture_result():
    from PIL import Image
    import io
    out=io.BytesIO();Image.new('RGB',(4,4)).save(out,format='PNG')
    return dict(obj='v 0 0 0\nv 1 0 0\nv 0 1 1\nf 1 2 3\n',glb=list(fixture_glb()),preview=list(out.getvalue()),meters_per_unit=1,observation={})


class ModelingTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
        self.lib=self.root/'library';self.kernel=self.root/'kernel';self.kernel.write_bytes(b'fixture')
        for context in (patch.object(assets,'LIB',self.lib),patch.object(publication,'LIBRARY',self.kernel),patch.object(publication,'construct',return_value=fixture_result())):
            context.start();self.addCleanup(context.stop)
        self.p=town()

    def publish(self,behavior=None,**changes):
        r=dict(asset='test_model',script='test',license='CC0',source='test',author='test',studs_per_unit=2)
        if behavior is not None:r['behavior']=behavior
        r.update(changes);path=self.root/'recipe.json';write(path,r);return publication.publish(path)

    def test_empty_recipe(self):
        with self.assertRaises(ValueError):backend.construct({'script':''})

    def test_publication(self):
        m=self.publish();self.assertEqual(m['size'],[2,2,2]);self.assertEqual(m['schema'],2);self.assertIn('model.glb',m['files']);self.assertEqual(assets.get('test_model')[1],m)
        self.assertEqual(inspect_glb(self.lib/'test_model'/'model.glb')['leaf_mesh_names'],['door'])
        with self.assertRaises(ValueError):self.publish()
        (self.lib/'test_model'/'recipe.json').write_text('modified')
        with self.assertRaises(ValueError):assets.get('test_model')

    def test_bad_geometry_not_published(self):
        with patch.object(publication,'construct',return_value={**fixture_result(),'glb':[1,2]}):
            with self.assertRaises(ValueError):self.publish()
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
        self.publish();from world_engine.generate import recipe
        from world_engine.layout import route
        spec={'name':'model_room','kind':'room','density':0,'assets':[{'prop':'test_model','pos':[0,0,0],'yaw':45}]};r=recipe(spec)
        self.assertEqual(r['objects'][-1]['kind'],'library');self.assertEqual(r['objects'][-1]['prop'],'test_model')
        path=route(r,[-4,0],[4,0]);self.assertGreater(path['distance'],8)
        with self.assertRaises(ValueError):route(r,[0,0],[4,0])

    def test_inventory_and_character_geometry(self):
        self.publish();from character_engine import library as lib
        from character_engine import geometry as G
        r=lib.components([{'geometry_asset':'test_model','part':'Head','name':'hat','color':'#334455'}],'hair',{},self.root,self.root,G.shape({}))
        self.assertEqual(r[0]['geometry_source']['asset'],'test_model');self.assertEqual(r[0]['part'],'Head')
        from production_engine.inventory import catalog
        rows=[r for r in catalog('test_model') if r['id']=='test_model'];self.assertEqual(len(rows),1);self.assertEqual(rows[0]['kind'],'prop')

    def test_bounded_director_recipe(self):
        spec={'name':'auto_model_test','approximation':'Visible cube','parts':[{'name':'body','shape':'box','size':[1,2,3],'position':[0,0,1],'color':[.2,.3,.4]}]}
        r=author_recipe(spec,'Evidence');self.assertEqual(r['script'],'part_body = box(1,2,3) | move(0,0,1) | mat("material_body",color=(0.2,0.3,0.4))')
        spec['parts'][0]['name']='a);load("file")';self.assertRaises(ValueError,author_recipe,spec,'Evidence')


class NativeExecution(unittest.TestCase):
    @unittest.skipUnless(backend.LIBRARY.is_file(),'Rust geometry library must be built before native acceptance')
    def test_native_box(self):
        result=backend.construct({'script':'body = box(2,3,4)','dialect':'pipe'});self.assertTrue(result['ok'])
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/'box.glb';p.write_bytes(bytes(result['glb']));self.assertGreater(inspect_glb(p)['meshes'],0)

    @unittest.skipUnless(backend.LIBRARY.is_file(), 'Rust geometry library must be built before native acceptance')
    def test_native_director_asset_through_registry_and_scene(self):
        spec = {'name': 'native_assembly', 'approximation': 'Synthetic cabinet', 'parts': [
            {'name': 'body', 'shape': 'box', 'size': [2, 2, 2], 'position': [0, 0, 0], 'color': [.2, .4, .7]},
            {'name': 'door', 'shape': 'box', 'size': [1.8, .15, 1.8], 'position': [0, 1.1, 0], 'color': [.8, .4, .1]},
        ]}
        recipe = author_recipe(spec, 'Synthetic test geometry')
        recipe['behavior'] = {'joints': {'hinge': {
            'node': 'part_door', 'pivot': [-.9, 1.0125, .1], 'axis': [0, 0, 1], 'limits': [-90, 90],
        }}}
        with tempfile.TemporaryDirectory() as tmp, patch.object(assets, 'LIB', Path(tmp) / 'library'):
            path = Path(tmp) / 'recipe.json'
            write(path, recipe)
            manifest = publication.publish(path)
            asset_dir, _ = assets.get(recipe['asset'])
            self.assertEqual(manifest['schema'], 2)
            info = inspect_glb(asset_dir / 'model.glb')
            self.assertEqual(info['leaf_mesh_names'], ['part_body', 'part_door'])
            self.assertGreaterEqual(info['materials'], 2)
            scene = town().anim.Scene('native_assembly', duration=1, set_name='baseplate')
            prop = assets.resolve(recipe['asset'], 'cabinet', [0, 0, 0])
            prop['components'] = assets.joint_tracks(prop, {'hinge': [[0, 0], [.9, 90]]}, float, 1)
            scene.props.append(prop)
            self.assertEqual(scene.bake(30)['props'][0]['components']['hinge'][-1], [.9, 90])

    @unittest.skipUnless(backend.LIBRARY.is_file(), 'Rust geometry library must be built before native acceptance')
    def test_invalid_native_recipe_fails_in_worker(self):
        with self.assertRaisesRegex(RuntimeError, 'nonexistent'):
            backend.construct({'script': 'body = nonexistent(1)'})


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
