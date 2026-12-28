"""Offline tests exercise actual artwork, geometry, registry and native planning.
No test double or image composition establishes Blender-rendered acceptance.
"""
import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from PIL import Image
from reference_engine.common import ROOT,read,write,digest
from fabrication_engine import publication,composition,surfaces
from physics_engine import assets
from director_engine.creative import requirements
from production_engine import cache
from studio_registry import catalog as tool_selection

EXAMPLES=ROOT/'examples'/'fabrication'

class FabricationTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
        self.lib=self.root/'library';p=patch.object(assets,'LIB',self.lib);p.start();self.addCleanup(p.stop)
        self.spec=read(EXAMPLES/'event_poster.json');self.recipe=self.root/'recipe.json'
    def publish(self,spec=None):
        write(self.recipe,spec or self.spec);return publication.publish(self.recipe)
    def test_real_publication_and_replay(self):
        m=self.publish();d,_=assets.get(m['asset']);e=publication.inspect(m['asset'],True);self.assertTrue(e['replayed']);self.assertFalse(e['rendered_readability_verified']);self.assertIn('authored_typography',e['capabilities']);self.assertEqual(m['size'],[3,.1,4]);self.assertEqual(len(e['evidence']['face_surfaces']),12)
        self.assertEqual([x['text'] for x in e['evidence']['artworks']['poster']['layers'] if x['kind']=='text'],['LYRA','FAN MEET','LIVE • TOGETHER'])
        with self.assertRaises(ValueError):self.publish()
        self.assertEqual(len(list(self.lib.iterdir())),1)
    def test_deterministic_composition(self):
        spec=read(EXAMPLES/'event_artwork.json');p=self.root/'art.json';write(p,spec)
        a=publication.compose_files(p,self.root/'a');b=publication.compose_files(p,self.root/'b');self.assertEqual(a['artworks'],b['artworks']);self.assertEqual(digest(self.root/'a/poster.png'),digest(self.root/'b/poster.png'))
        self.assertEqual(digest(self.root/'a/fabrication_inputs.zip'),digest(self.root/'b/fabrication_inputs.zip'))
        with self.assertRaises(ValueError):publication.compose_files(p,self.root/'a')
    def test_letter_exact_newlines(self):
        m=self.publish(read(EXAMPLES/'letter.json'));e=publication.inspect(m['asset'],True)['evidence'];self.assertEqual(e['artworks']['letter']['layers'][2]['text'],"Don't come home\ntonight.\n\nMeet me at the gate.")
        self.assertEqual(e['mappings']['sheet:top']['surface'],'paper')
    def test_overflow_and_unknown_field_fail(self):
        self.spec['artworks']['poster']['layers'][4]['font_size']=1024
        with self.assertRaises(ValueError):self.publish()
        self.assertFalse(self.lib.exists())
        self.spec=read(EXAMPLES/'event_poster.json');self.spec['artworks']['poster']['layers'][0]['unexpected']=1
        with self.assertRaises(ValueError):self.publish()
    def test_covered_text_rejected(self):
        self.spec['artworks']['poster']['layers'].append({'id':'cover','kind':'rectangle','bounds':[0,0,768,1024],'fill':'#ffffff'})
        with self.assertRaisesRegex(ValueError,'obscure'):self.publish()
    def test_missing_glyph_rejected(self):
        self.spec['artworks']['poster']['layers'][4]['text']='\U0010ffff'
        with self.assertRaises(ValueError):self.publish()
    def test_resource_escape(self):
        r=self.spec['resources']['display'];r.pop('studio_font');r['path']='../outside.ttf'
        with self.assertRaises(ValueError):self.publish()
    def test_bad_mesh_uv_and_unused_surface(self):
        self.spec['components']=[{'id':'panel','kind':'mesh','vertices':[[0,0,0],[1,0,0],[0,0,1]],'uvs':[[0,0],[0,0],[0,0]],'triangles':[[0,1,2]],'surfaces':['print']}];self.spec['surfaces'].pop('frame')
        with self.assertRaisesRegex(ValueError,'UV'):self.publish()
        self.spec=read(EXAMPLES/'event_poster.json');self.spec['surfaces']['extra']={'color':'#fffafa'}
        with self.assertRaisesRegex(ValueError,'surface'):self.publish()
    def test_non_box_mesh_and_local_image(self):
        im=Image.new('RGB',(48,32),'#eab308');im.putpixel((0,0),(10,20,30));im.save(self.root/'local.png')
        self.spec['resources']['picture']={'kind':'image','path':'local.png','license':'CC0','source':'Test-authored raster','author':'Test'}
        self.spec['artworks']['poster']['layers'].insert(3,{'id':'photo','kind':'image','bounds':[250,345,268,268],'resource':'picture','fit':'contain','radius':8})
        self.spec['components']=[{'id':'triangular_panel','kind':'mesh','vertices':[[-1,0,0],[1,0,0],[0,0,2]],'uvs':[[0,1],[1,1],[.5,0]],'triangles':[[0,1,2]],'surfaces':['print']}];self.spec['surfaces'].pop('frame')
        m=self.publish();(self.root/'local.png').unlink();e=publication.inspect(m['asset'],True);self.assertIn('authored_surface_imagery',e['capabilities']);self.assertEqual(m['size'],[2,0,2]);self.assertTrue(e['replayed'])
    def test_asset_tampering_rejected(self):
        m=self.publish();d,_=assets.get(m['asset']);(d/'texture.png').write_bytes(b'wrong')
        with self.assertRaises(ValueError):assets.get(m['asset'])
    def test_manifest_rehash_cannot_change_named_mapping(self):
        m=self.publish();d,_=assets.get(m['asset']);e=read(d/'fabrication_evidence.json');e['face_surfaces'][0]='frame';write(d/'fabrication_evidence.json',e);m['files']['fabrication_evidence.json']=digest(d/'fabrication_evidence.json');write(d/'manifest.json',m)
        with self.assertRaises(ValueError):assets.get(m['asset'])
    def test_capability_and_named_instance_binding(self):
        m=self.publish();name=m['asset'];dep=requirements.revision('prop',name);self.assertIn('mapped_graphic_surface',dep['capabilities']);req={'id':'poster','description':'LYRA poster','status':'resolved','asset_kind':'prop','asset_id':name,'instance':'event_sign','start_frame':0,'end_frame':24,'revision':dep['revision'],'capabilities':['mapped_graphic_surface','authored_typography']};plan={'beats':[{'props':[{'prop':name,'name':'event_sign'}]}]};clock={'fps':24,'total_frames':24,'segments':[{'start_frame':0,'end_frame':24}]};self.assertEqual(requirements.bind([req],plan,clock)[0]['dependency'],dep)
        req['asset_id']='shelf_photo';req['revision']=requirements.revision('prop','shelf_photo')['revision'];plan['beats'][0]['props'][0]['prop']='shelf_photo'
        with self.assertRaises(ValueError):requirements.bind([req],plan,clock)
    def test_native_script_bake(self):
        m=self.publish();from roblox_adapter.adapter import story_module as town
        p=town();write(self.root/'plan.json',dict(cast={'hero':'ben'},beats=[dict(text='See the poster.',set='baseplate',place={'hero':[0,0,0]},do=[],life=[0,0],props=[dict(prop=m['asset'],name='event_sign',pos=[3,0,0])],shots=[dict(at=0,on='hero',size='medium',move='hold')])]))
        b=p.build_beat(p.Plan(str(self.root)),0).bake();self.assertEqual(b['props'][0]['asset'],m['asset']);self.assertEqual(b['props'][0]['kind'],'premium')
    def test_native_set_publication_and_revision(self):
        from roblox_adapter.worlds import set_builder
        m=self.publish();p=self.root/'set.json';write(p,{'name':'event_demo','metadata':{'use':'Event graphic wall','look':'day','surface':'concrete','stage':[-5,-5,5,5]},'objects':[{'kind':'library','prop':m['asset'],'pos':[0,0,0]}]})
        with patch.object(set_builder,'LIB',self.root/'setlib'):
            path=set_builder.create_set(p);self.assertEqual(read(path)['reference_geometry'][0]['prop'],m['asset']);self.assertIn('S.prop(resolve',path.with_suffix('.py').read_text())
    def test_tool_selection(self):
        r=tool_selection.match('fabrication',['rights','fabrication_recipe','surface_geometry'],capability='mapped_graphic_surface');self.assertEqual(r['selected'],'visual fabricate-prop')
        self.assertIn(ROOT/'fabrication_engine'/'blender_backend.py',cache.shared_inputs())
    def test_uv_pixel_orientation(self):
        m=self.publish();d,_=assets.get(m['asset']);e=read(d/'fabrication_evidence.json');mesh=read(d/'mesh.json');x,y,w,h=e['tiles']['print'];aw,ah=e['atlas_size'];tri=mesh['faces'][0];self.assertAlmostEqual(mesh['uvs'][tri[0]][0],(x+.5)/aw);self.assertAlmostEqual(mesh['uvs'][tri[0]][1],(y+h-.5)/ah);self.assertAlmostEqual(mesh['uvs'][tri[2]][1],(y+.5)/ah)

    def test_reference_native_bake(self):
        from reference_engine.runtime import load_clip
        m=self.publish();beat=dict(text='See the sign',set='baseplate',place={},do=[],life=[0,0],shots=[{'at':0,'on':'prop:event_sign','size':'wide','move':'hold','amount':0}],props=[{'prop':m['asset'],'name':'event_sign','pos':[1,0,0]}],start_frame=0,end_frame=30)
        write(self.root/'reference_plan.json',dict(total_frames=30,cast={},characters={},beats=[beat]));fps,_,_,build=load_clip(self.root);b=build(0).bake(fps);self.assertEqual(fps,30);self.assertEqual(b['props'][0]['asset'],m['asset'])
    def test_world_asset_placement(self):
        from roblox_adapter.worlds.recipes import add_assets
        m=self.publish();recipe={'objects':[]};out=add_assets(recipe,[{'prop':m['asset'],'pos':[2,0,0],'yaw':90,'scale':1}]);self.assertEqual(out['objects'][0]['kind'],'library');self.assertEqual(out['objects'][0]['prop'],m['asset'])
    def test_publication_enforces_the_declared_prop_tier(self):
        self.spec['prop_tier']={'tier':'HERO_INTERACTIVE'}
        with self.assertRaisesRegex(ValueError,'tier budget'):self.publish()
    def test_publication_refuses_undeclared_surface_maps(self):
        name=sorted(self.spec['surfaces'])[0];self.spec['surfaces'][name]['normal_map']='normal.png'
        with self.assertRaisesRegex(ValueError,'unknown artwork or image resource'):self.publish()
    def test_publication_packages_and_replays_surface_maps(self):
        from fabrication_engine.blender_backend import surface_maps
        Image.new('RGB',(16,16),(128,128,255)).save(self.root/'norm.png')
        Image.new('RGB',(16,16),(200,200,200)).save(self.root/'rough.png')
        self.spec['resources']['norm']={'kind':'image','path':'norm.png','license':'CC0','source':'Test-authored normal','author':'Test'}
        self.spec['resources']['rough']={'kind':'image','path':'rough.png','license':'CC0','source':'Test-authored roughness','author':'Test'}
        name=sorted(self.spec['surfaces'])[0]
        self.spec['surfaces'][name]['normal_map']='norm'
        self.spec['surfaces'][name]['roughness_map']='rough'
        m=self.publish()
        (self.root/'norm.png').unlink();(self.root/'rough.png').unlink()
        d,_=assets.get(m['asset'])
        e=publication.inspect(m['asset'],True)
        self.assertTrue(e['replayed'])
        smaps=e['evidence']['surface_maps'][name]
        self.assertEqual(smaps['normal_map']['file'],f'fabrication_map_{name}_normal_map.png')
        self.assertEqual(smaps['roughness_map']['file'],f'fabrication_map_{name}_roughness_map.png')
        self.assertIn(smaps['normal_map']['file'],m['files'])
        self.assertIn(smaps['roughness_map']['file'],m['files'])
        resolved=surface_maps(d,e['evidence']['surfaces'],e['evidence']['surface_maps'])
        self.assertEqual(resolved[(name,'normal_map')],d/smaps['normal_map']['file'])
        self.assertEqual(resolved[(name,'roughness_map')],d/smaps['roughness_map']['file'])
        (d/smaps['normal_map']['file']).write_bytes(b'corrupted')
        with self.assertRaises(ValueError):assets.get(m['asset'])
    def test_clipped_text_rejected(self):
        self.spec['artworks']['poster']['layers'][4]['clip']=[0,0,32,32]
        with self.assertRaisesRegex(ValueError,'Clip'):self.publish()
    def test_resource_snapshot_not_live_file(self):
        src=ROOT/'assets'/'fonts'/'Montserrat-900.ttf';local=self.root/'font.ttf';local.write_bytes(src.read_bytes());r=self.spec['resources']['display'];r.pop('studio_font');r['path']='font.ttf';m=self.publish();local.write_bytes(b'invalid');self.assertTrue(publication.inspect(m['asset'],True)['replayed'])
    def test_shape_content_changes_fingerprint(self):
        m=self.publish();before=publication.inspect(m['asset'])['evidence']['content_sha256'];self.spec['asset']='lyra_poster_v2';self.spec['revision']=2;self.spec['artworks']['poster']['layers'][2]['fill']='#b8cc8f';m2=self.publish();self.assertNotEqual(before,publication.inspect(m2['asset'])['evidence']['content_sha256'])
    def test_renderer_surface_assignment(self):
        # Explicitly simulated Blender interface: validates the adapter's data
        # flow without implying Blender execution or rendered readability.
        from types import SimpleNamespace as NS
        from fabrication_engine.blender_backend import install_surfaces
        m=self.publish();d,_=assets.get(m['asset']);e=read(d/'fabrication_evidence.json');mesh=read(d/'mesh.json')
        class Material(dict):pass
        class Links:
            def __init__(self):self.created=[]
            def new(self,a,b):self.created.append((a,b))
        def material(name,path,tint):
            out=Material();out.name=name;out.node_tree=NS(nodes={'Principled BSDF':NS(inputs={k:NS(default_value=None,links=[NS(from_socket='texture')]) for k in ('Roughness','Metallic','Emission Strength','Base Color','Emission Color')})},links=Links());return out
        ob=Material();ob.name='sign';ob.data=NS(polygons=[NS(material_index=-1,use_smooth=True) for _ in mesh['faces']],loops=[NS(index=i,vertex_index=j) for i,j in enumerate(v for f in mesh['faces'] for v in f)],materials=[])
        ob.data.uv_layers=NS(active=NS(data=[NS(uv=(mesh['uvs'][l.vertex_index][0],1-mesh['uvs'][l.vertex_index][1])) for l in ob.data.loops]));install_surfaces(None,NS(accessory_material=material),ob,d,e,mesh)
        self.assertEqual(ob['studio_fabrication_content_sha256'],e['content_sha256']);self.assertEqual([ob.data.materials[p.material_index]['studio_surface_id'] for p in ob.data.polygons],e['face_surfaces']);self.assertTrue(all(not p.use_smooth for p in ob.data.polygons))
        ob.data.uv_layers.active.data[0].uv=(0,0)
        with self.assertRaisesRegex(ValueError,'UV'):install_surfaces(None,NS(accessory_material=material),ob,d,e,mesh)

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
