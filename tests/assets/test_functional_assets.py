"""Offline integration checks; Blender calls are never executed by this suite.
Synthetic photograph fixtures test registry mechanics, not real rendered identity.
"""
import copy
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch
from PIL import Image
from reference_engine.common import ROOT,read,write,digest
from fabrication_engine import publication,displays,photography
from physics_engine import assets
from director_engine.creative import requirements,atelier
from reference_engine.runtime import load_clip
from roblox_adapter.adapter import story_module as town

EX=ROOT/'examples/fabrication'

class FunctionalAssets(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup);self.root=Path(tmp.name)
        for module,key in ((assets,'props'),(photography,'photos')):
            p=patch.object(module,'LIB',self.root/key);p.start();self.addCleanup(p.stop)
        self.spec=read(EX/'message_phone.json');self.track={'screen':[[0,'typing'],[30,'received'],[56,'typing']]}
    def publish(self,spec=None):
        path=self.root/'recipe.json';write(path,spec or self.spec);return publication.publish(path)['asset']
    def test_actual_phone_geometry_and_atlas_replay(self):
        name=self.publish();d,m=assets.get(name);r=publication.inspect(name,True);self.assertTrue(r['replayed']);self.assertIn('dynamic_display',r['capabilities']);self.assertIn('attachment',m['behavior']['capabilities']);self.assertIn('attachment',requirements.revision('prop',name)['capabilities']);self.assertEqual(m['size'][2],.98)
        e=r['evidence'];self.assertIn("Don't come home\ntonight.",[l.get('text') for l in e['artworks']['incoming']['layers']]);x,y,w,h=e['tiles']['screen'];states=e['displays']['screen']['states']
        with Image.open(d/states['typing']['file']) as a,Image.open(d/states['received']['file']) as b:
            self.assertNotEqual(a.crop((x,y,x+w,y+h)).tobytes(),b.crop((x,y,x+w,y+h)).tobytes());self.assertEqual(a.size,b.size)
            # All non-screen material pixels, including the casing, stay identical.
            for surface,(x,y,w,h) in e['tiles'].items():
                if surface!='screen':self.assertEqual(a.crop((x,y,x+w,y+h)).tobytes(),b.crop((x,y,x+w,y+h)).tobytes())
    def test_reject_missing_states_and_unknown_dimensions(self):
        r=copy.deepcopy(self.spec);r['artworks']['incoming']['size']=[361,680]
        with self.assertRaises(ValueError):self.publish(r)
        r=copy.deepcopy(self.spec);r['displays']['screen']['initial']='unknown'
        with self.assertRaises(ValueError):self.publish(r)
    def test_reject_identical_pixels(self):
        r=copy.deepcopy(self.spec);r['artworks']['incoming']=copy.deepcopy(r['artworks']['conversation'])
        with self.assertRaisesRegex(ValueError,'visibly differ'):self.publish(r)
    def test_bad_anchor_rejected_transactionally(self):
        r=copy.deepcopy(self.spec);r['attachment']['anchors']['grip']=[12,0,0]
        with self.assertRaises(ValueError):self.publish(r)
        self.assertFalse((assets.LIB/r['asset']).exists())
    def test_tampered_display_rejected(self):
        name=self.publish();d,_=assets.get(name);(d/'fabrication_display_000.png').write_bytes(b'not an image')
        with self.assertRaises(ValueError):assets.get(name)
    def test_slice_and_random_access(self):
        name=self.publish();p=assets.placement(name,'hero_phone',[0,0,0]);a=displays.slice_tracks(p,self.track,0,24);b=displays.slice_tracks(p,self.track,24,48);c=displays.slice_tracks(p,self.track,48,72)
        self.assertEqual(a['tracks']['screen'],[[0,'typing']]);self.assertEqual(b['tracks']['screen'],[[0,'typing'],[6,'received']]);self.assertEqual(c['tracks']['screen'],[[0,'received'],[8,'typing']])
        self.assertEqual([displays.state_at(c['tracks']['screen'],i) for i in (20,2,9,0)],['typing','received','typing','received'])
    def test_invalid_schedule_and_inconsistent_instances(self):
        name=self.publish();p={'name':'hero_phone','prop':name,'pos':[0,0,0],'display_tracks':self.track};clock={'total_frames':72}
        displays.validate_plan({'beats':[{'props':[p]},{'props':[copy.deepcopy(p)]}]},clock)
        q=copy.deepcopy(p);q['display_tracks']['screen'][1][1]='typing'
        with self.assertRaisesRegex(ValueError,'schedule'):displays.validate_plan({'beats':[{'props':[p]},{'props':[q]}]},clock)
        for track in ({'screen':[[1,'typing']]},{'screen':[[0,'missing']]},{'screen':[[0,'typing'],[0,'received']]},{'screen':[[0,'typing'],[72,'received']]}):
            with self.assertRaises(ValueError):displays.validate_tracks(name,track,72)
    def test_native_reference_independent_shots(self):
        name=self.publish();prop={'name':'hero_phone','prop':name,'pos':[0,0,0],'display_tracks':self.track};beats=[]
        for a,z in ((0,24),(24,48),(48,72)):
            beats.append(dict(text='Phone',set='baseplate',place={},do=[],life=[0,0],shots=[{'at':0,'on':'prop:hero_phone','size':'wide','move':'hold'}],props=[copy.deepcopy(prop)],start_frame=a,end_frame=z))
        write(self.root/'reference_plan.json',{'cast':{},'characters':{},'total_frames':72,'beats':beats});fps,_,_,build=load_clip(self.root)
        b=build(2).bake(fps);self.assertEqual(b['props'][0]['display_timeline']['tracks']['screen'],[[0,'received'],[8,'typing']]);self.assertEqual(len(b['frames']),24)
    def test_native_script_attachment_keeps_display(self):
        from motion_engine import runtime,kinematics
        name=self.publish();p=town();scene=p.anim.Scene('phone',duration=1);a=scene.actor('hero','ben');a.key(0,{'rarm.swing':80});scene.prepare();start=kinematics.endpoint(a,a.sample(0),'right_hand').tolist();prop=assets.placement(name,'hero_phone',start);prop['display_timeline']=displays.slice_tracks(prop,{'screen':[[0,'typing'],[12,'received']]},0,24);scene.props.append(prop);scene.cut(0,tx=0,ty=0,tz=3,dist=10,az=0,el=0,fov=45)
        runtime.bind(scene,{'attachments':[{'actor':'hero','limb':'right_hand','prop':'hero_phone','at':0,'until':1,'orientation':'hand','rotation':[0,0,0]}]});b=scene.bake(24);self.assertTrue(b['motion_report']['passed']);self.assertEqual(len(b['props'][0]['orientation_path']),24);self.assertEqual(b['props'][0]['display_timeline']['tracks']['screen'],[[0,'typing'],[12,'received']])
    def test_capability_requires_schedule(self):
        name=self.publish();dep=requirements.revision('prop',name);req={'id':'screen','description':'Message display','status':'resolved','asset_kind':'prop','asset_id':name,'instance':'hero_phone','start_frame':0,'end_frame':24,'revision':dep['revision'],'capabilities':['dynamic_display']};prop={'name':'hero_phone','prop':name,'pos':[0,0,0]};plan={'beats':[{'props':[prop]}]};clock={'fps':24,'total_frames':24,'segments':[{'start_frame':0,'end_frame':24}]}
        with self.assertRaisesRegex(ValueError,'schedule'):requirements.bind([req],plan,clock)
        prop['display_tracks']={'screen':[[0,'typing'],[12,'received']]};self.assertEqual(len(requirements.bind([req],plan,clock)),1)
    def test_new_creative_hold_requires_managed_phone(self):
        for action in ({'frame':0,'who':'hero','do':'hold'},{'frame':0,'who':'hero','do':'hold','item':'phone'}):
            with self.assertRaisesRegex(ValueError,'motion.attachments'):atelier.action(action,{'hero'},24,24,set(),'script')
    def test_new_creative_rejects_symbolic_content_carriers(self):
        for name in ('phone','shelf_photo','ticket','homework','homework_desk','map_paper','map_stack','map_pile'):
            with self.assertRaisesRegex(ValueError,'published fabricated'):
                atelier.props_compile([{'name':'object','pos':[0,0,0],'prop':name}],{name},24,24)
    def test_malformed_display_state_rejected(self):
        name=self.publish()
        with self.assertRaises(ValueError):displays.validate_tracks(name,{'screen':[[0,[]]]},24)
    def test_simulated_blender_display_random_access_and_receipts(self):
        from fabrication_engine.blender_backend import display_updater
        name=self.publish();d,m=assets.get(name);p=assets.placement(name,'hero_phone',[0,0,0]);p['display_timeline']=displays.slice_tracks(p,self.track,24,48)
        e=read(d/'fabrication_evidence.json');node=NS(type='TEX_IMAGE',image=None)
        class Material(dict):pass
        mat=Material(studio_surface_id='screen');mat.node_tree=NS(nodes={'Principled BSDF':NS(inputs={'Base Color':NS(links=[NS(from_node=node)])})});ob=NS(data=NS(materials=[mat]));bpy=NS(data=NS(images=NS(load=lambda path,check_existing:NS(size=e['atlas_size'],filepath=path))))
        update,receipts=display_updater(bpy,{'hero_phone':(name,ob)},[p],24)
        for i in reversed(range(24)):update(i)
        self.assertTrue(node.image.filepath.endswith(e['displays']['screen']['states']['typing']['file']));bake={'props':[p],'frames':[{}]*24};report={'fabricated_display_states':receipts};displays.verify_render(bake,report)
        receipts['hero_phone']['surfaces']['screen']['frames']['30']='typing'
        with self.assertRaisesRegex(ValueError,'Wrong display state'):displays.verify_render(bake,report)
    def test_photo_native_bake_and_dependencies(self):
        raw=read(EX/'family_portrait.json');data,deps=photography.build(raw);self.assertEqual(data['actors'],{'child':'lily','parent':'ben'});self.assertEqual(len(data['frames']),1);self.assertEqual(deps['cast']['parent']['avatar_revision'],requirements.revision('character','ben')['revision']);self.assertEqual(data['frames'][0]['actors']['parent']['facial']['emotion'],'happy')
    def test_photo_invalid_pose_and_wrong_wardrobe(self):
        raw=read(EX/'family_portrait.json');raw['cast']['parent']['pose']={'invalid.channel':1}
        with self.assertRaises(ValueError):photography.build(raw)
        raw=read(EX/'family_portrait.json');raw['cast']['parent']['wardrobe']='lily'
        with self.assertRaises((ValueError,OSError)):photography.build(raw)
    def test_photo_missing_blender_fails_without_publish(self):
        with patch('settings.blender_exe',side_effect=RuntimeError('No Blender')):
            with self.assertRaises(RuntimeError):photography.publish(EX/'family_portrait.json')
        self.assertFalse(photography.LIB.exists())
    def _fixture_photo(self):
        # Explicit synthetic fixture: no real character image or Blender acceptance.
        raw=read(EX/'family_portrait.json');data,deps=photography.build(raw);d=photography.LIB/raw['asset'];d.mkdir(parents=True);Image.new('RGB',tuple(raw['resolution']),'#cecece').save(d/'image.png');write(d/'recipe.json',raw);write(d/'bake.json',data);write(d/'render_report.json',{'photograph_dependencies':deps,'resolution':raw['resolution'],'still_frames':[0],'image_dependencies':{'missing':[]},'blender_runtime':{'version':[5,2,5]}});write(d/'manifest.json',{'schema':photography.SCHEMA,'asset':raw['asset'],'license':raw['license'],'author':raw['author'],'source':raw['source'],'dependencies':deps,'resolution':raw['resolution'],'files':{n:digest(d/n) for n in photography.FILES},'origin':'native_rendered_illustration','visual_review':'pending'});return d,raw
    def test_photo_resource_publication_and_stale_source(self):
        d,raw=self._fixture_photo();r=photography.inspect(raw['asset']);spec=read(EX/'event_poster.json');spec['resources']['portrait']={'kind':'image','photograph':r['asset'],'revision':r['revision'],**{k:r[k] for k in ('license','author','source')}};spec['artworks']['poster']['layers'].insert(3,{'id':'portrait','kind':'image','bounds':[250,345,268,268],'resource':'portrait','fit':'contain'});name=self.publish(spec);e=publication.inspect(name,True);self.assertIn('identity_bound_imagery',e['capabilities']);self.assertEqual(e['evidence']['photographs']['portrait']['dependencies'],r['dependencies'])
        stale=copy.deepcopy(r['dependencies']);stale['cast']['child']['avatar_revision']='0'*64
        with patch.object(photography,'source_dependencies',return_value=stale):
            with self.assertRaisesRegex(ValueError,'stale'):assets.get(name)
    def test_photo_bad_receipt_and_tamper(self):
        d,raw=self._fixture_photo();data=read(d/'bake.json');r=read(d/'render_report.json');r['photograph_dependencies']={}
        with self.assertRaises(ValueError):photography.validate_report(raw,data['photograph_dependencies'],data,r)
        (d/'image.png').write_bytes(b'invalid')
        with self.assertRaises(ValueError):photography.get(raw['asset'])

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
