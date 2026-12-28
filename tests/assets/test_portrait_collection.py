"""Actual private artwork acceptance plus native production and host-side UV integration."""
import copy, shutil, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
from PIL import Image
from character_engine import portrait_collection as hd,portrait,faces; from roblox_adapter.characters import library,atelier,starter_library as L
from reference_engine.common import read, write
from reference_engine.runtime import load_clip
from roblox_adapter.adapter import story_module as town
from motion_engine import dialogue
from production_engine import inventory

@unittest.skipUnless((L.LIB/'portrait_catalog.json').is_file(),'Authorized private HD collection not installed')
class HDPortrait(unittest.TestCase):
    name='portrait_collection_fixture_v1';variant=name+'_winter'
    base='face_classic_roblox_face_6e3b17792cba'
    static='face_woman_face_e2e3942a082a'
    eye='face_zip_it_1287a128de53'
    mouth='face_egg_crazed_cb0bacdee7f4'
    happy='face_cheerful_grin_9bf95545c6cc'
    @classmethod
    def setUpClass(cls):
        cls.tmp=tempfile.TemporaryDirectory();cls.addClassCleanup(cls.tmp.cleanup);cls.root=Path(cls.tmp.name)
        cls.loaded=hd.collection();cls.rows=cls.loaded[1]['faces'];cls.spec={'collection':'hd_faces','face':cls.base,'resolution':384,'expressions':{'happy':{'2':cls.base,'4':cls.happy}},'additional_faces':[cls.static,cls.eye,cls.mouth]}
        for name in (cls.name,cls.variant):
            p=library.ASSETS/name
            if p.exists():raise RuntimeError('Fixture already exists')
            cls.addClassCleanup(shutil.rmtree,p,True)
        write(cls.root/'identity.json',{'kind':'identity','identity':'portrait_collection_fixture','base':'ben','atelier':{'body_style':'custom','portrait':cls.spec}});library.build(cls.root/'identity.json')
        write(cls.root/'outfit.json',{'kind':'outfit','identity':'portrait_collection_fixture','outfit_name':'winter'});library.build(cls.root/'outfit.json')
        cls.folder=library.asset(cls.name);cls.data=read(cls.folder/'avatar.json');cls.info=cls.data['atelier'];cls.meta=cls.info['portrait'];cls.manifest=read(cls.folder/'character_manifest.json')
    def state(self,**kw):return dict({'emotion':'neutral','strength':4,'gaze':0,'blink':0,'viseme':'rest'},**kw)
    def test_all_assets_registered(self):
        _,m=L.manifest();self.assertEqual(len(self.rows),382);self.assertEqual(set(self.rows),set(m['faces']));self.assertEqual(sum(len(r['components']) for r in self.rows.values()),814)
        self.assertEqual(len(hd.catalog(capability='blink')),143);self.assertEqual(len(hd.catalog(capability='gaze')),127);self.assertEqual(len(hd.catalog(capability='lip_sync')),193);self.assertEqual(len(hd.catalog(capability='whole_face')),382)
        self.assertEqual(len(hd.catalog(query=self.base)),1)
    def test_all_source_crops(self):
        r=hd.audit();self.assertEqual(r['faces'],382);self.assertTrue(r['original_pixels_verified']);self.assertEqual(r['modes'],{'layered':65,'eyes_only':78,'mouth_only':128,'whole_face':111})
    def test_palette(self):
        s=portrait.palette('classic_ink');m,_=hd.resolve_spec(s);self.assertEqual(set(m['expressions']),set(faces.MOODS)-{'blank'});self.assertEqual(len(m['artwork']),46);self.assertEqual(sum(len(x) for x in m['expressions'].values()),52)
    def test_identity_and_outfit(self):
        self.assertEqual(library.validate_asset(self.name)['identity_hash'],library.validate_asset(self.variant)['identity_hash']);self.assertEqual(self.meta,read(library.asset(self.variant)/'avatar.json')['atelier']['portrait']);self.assertEqual(set(self.meta['artwork']),{self.base,self.static,self.eye,self.mouth,self.happy})
    def test_rest_artwork(self):
        for fid in self.meta['artwork']:
            _,src,_=hd.artwork(fid,loaded=self.loaded);im=portrait.compose_frame(self.folder,self.state(face_asset=fid));self.assertTrue(hd._visible_equal(im,src.resize((384,384),Image.Resampling.LANCZOS)))
    def test_palette_strength_selection(self):
        self.assertEqual(hd.select(self.state(emotion='happy',strength=2),self.meta),self.base);self.assertEqual(hd.select(self.state(emotion='happy',strength=4),self.meta),self.happy);self.assertEqual(hd.select(self.state(emotion='fear'),self.meta),self.base);self.assertEqual(hd.select(self.state(emotion='happy',strength=0),self.meta),self.base);self.assertIsNone(hd.select(self.state(emotion='blank'),self.meta))
    def test_whole_face_unchanged(self):
        a=self.state(face_asset=self.static);b=self.state(face_asset=self.static,gaze=1,blink=2,viseme='a');self.assertEqual(faces.paths(a,self.meta),faces.paths(b,self.meta));self.assertTrue(hd._visible_equal(portrait.compose_frame(self.folder,a),portrait.compose_frame(self.folder,b)))
    def test_partial_compatibility(self):
        a,b=faces.paths(self.state(face_asset=self.eye),self.meta);x,y=faces.paths(self.state(face_asset=self.eye,blink=2,viseme='a'),self.meta);self.assertNotEqual(a,x);self.assertEqual(b,y)
        a,b=faces.paths(self.state(face_asset=self.mouth),self.meta);x,y=faces.paths(self.state(face_asset=self.mouth,blink=2,viseme='a'),self.meta);self.assertEqual(a,x);self.assertNotEqual(b,y)
    def test_layered_controls(self):
        r,src,parts=hd.artwork(self.base,loaded=self.loaded);native,bounds=hd.native_viseme_library(self.folder/'faces');layers=hd.prepare_layers(r,src,parts,1024,native,bounds);self.assertEqual(hd.check_layers(r,src,layers,1024),17)
    def test_unprepared_rejected(self):
        with self.assertRaises(ValueError):faces.validate_keys([{'at':0,'face_asset':'unprepared'}],1,self.meta)
        with self.assertRaises(ValueError):faces.validate_keys([{'at':0,'face_asset':self.base}],1)
        with self.assertRaises(ValueError):hd.select(self.state(face_asset='unprepared'),self.meta)
    def test_explicit_face_and_auto(self):
        keys=[{'at':0,'face_asset':self.static},{'at':.5,'emotion':'happy','strength':1},{'at':.75,'face_asset':'auto'}];faces.validate_keys(keys,1,self.meta)
        self.assertEqual(hd.select(faces.state_at(keys,.6,blink=False),self.meta),self.static);self.assertEqual(hd.select(faces.state_at(keys,.8,blink=False),self.meta),self.happy)
    def test_phoneme_merge(self):
        keys=dialogue.merge([{'at':0,'face_asset':self.base},{'at':.5,'face_asset':self.static}],dialogue.schedule([{'start':0,'end':.25,'phoneme':'AA'},{'start':.5,'end':.75,'phoneme':'M'}],1));faces.validate_keys(keys,1,self.meta)
        s=faces.state_at(keys,.1,blink=False);self.assertEqual(s['viseme'],'a');self.assertEqual(s['face_asset'],self.base);self.assertIn('mouth_a',faces.paths(s,self.meta)[1]);s=faces.state_at(keys,.6,blink=False);self.assertEqual(s['viseme'],'m');self.assertIn('mouth_rest',faces.paths(s,self.meta)[1])
    def beat(self):return {'set':'baseplate','place':{'hero':[0,0,0]},'do':[],'facial':{'hero':[{'at':0,'face_asset':self.static},{'at':.2,'face_asset':self.base,'viseme':'a'},{'at':.4,'face_asset':'auto','emotion':'happy','strength':1,'viseme':'rest'}]},'shots':[{'at':0,'on':'hero','size':'medium','move':'hold','amount':0}]}
    def reference(self,root):
        doc={'total_frames':30,'cast':{'hero':self.name},'beats':[dict(self.beat(),start_frame=0,end_frame=30)]};fps,_,_,build=load_clip(root,doc);return build(0).bake(fps)
    def test_reference_bake(self):
        with tempfile.TemporaryDirectory() as td:
            d=self.reference(Path(td));self.assertEqual(len(d['frames']),30);s=[x['actors']['hero']['facial'] for x in d['frames']];self.assertEqual(s[0]['face_asset'],self.static);self.assertEqual(s[6]['face_asset'],self.base);self.assertEqual(s[6]['viseme'],'a');self.assertNotIn('face_asset',s[12]);self.assertEqual(hd.select(s[12],self.meta),self.happy)
    def test_script_bake(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);write(root/'plan.json',{'cast':{'hero':self.name},'beats':[dict(self.beat(),text='Hello there friend',life=[0,0])]});p=town();data=p.build_beat(p.Plan(str(root)),0).bake(24);self.assertEqual(data['fps'],24);s=[x['actors']['hero']['facial'] for x in data['frames']];self.assertEqual(s[0]['face_asset'],self.static);self.assertTrue(any(x.get('face_asset')==self.base and x['viseme']=='a' for x in s));self.assertTrue(any('face_asset' not in x and x['emotion']=='happy' for x in s))
    def test_host_uv_timeline(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);d=self.reference(root);d['articulated']={'hero':{'atelier_avatar':self.name,'starter':'boy','files':{}}};out=root/'bake.json'
            with patch.object(atelier,'binding',return_value={'files':{}}),patch('roblox_adapter.rigging.anatomy.get',return_value=({'face_uv':[.1,.1,.9,.9]},{})):
                with self.assertRaisesRegex(ValueError,'independently controllable'):atelier.prepare_portraits(d,out)
                for f in d['frames']:
                    f['actors']['hero']['facial']['face_asset']=self.base
                atelier.prepare_portraits(d,out);ev,images=atelier.validate_portrait_timeline(d,'hero',d['articulated']['hero'],out);self.assertEqual(len(ev['frames']),30);self.assertNotEqual(ev['frames'][0],ev['frames'][6]);self.assertGreaterEqual(len(images),3);next(iter(images.values())).write_bytes(b'broken')
                with self.assertRaises(ValueError):atelier.validate_portrait_timeline(d,'hero',d['articulated']['hero'],out)
    def test_director_inventory(self):
        r=inventory.catalog();p={x['id']:x for x in r if x['kind']=='portrait_face'};self.assertEqual(set(p),set(self.rows));self.assertTrue(p[self.base]['capabilities']['lip_sync']);self.assertFalse(p[self.static]['capabilities']['lip_sync']);a=next(x for x in r if x['kind']=='character' and x['id']==self.name);self.assertEqual(set(a['atelier']['portrait_faces']),set(self.meta['artwork']))
    def test_budget_and_invalid_specs(self):
        for change in ({'resolution':999},{'face':'unknown'},{'expressions':{'blank':self.base}},{'additional_faces':[self.base,self.base]},{'resolution':2280,'additional_faces':list(self.rows)[:20]}):
            with self.assertRaises(ValueError):hd.resolve_spec(dict(self.spec,**change))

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
