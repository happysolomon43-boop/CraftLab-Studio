"""Construction and exact content regression checks; no Blender execution."""
import copy
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch
from reference_engine.common import ROOT,read,write,digest
from physics_engine import assets
from fabrication_engine import publication,content
from director_engine.creative import requirements,atelier,render_evidence,review
from world_engine import forms
from roblox_adapter.worlds import recipes as generate
from roblox_adapter.worlds import studs_layout as layout
from roblox_adapter.worlds import studs as architecture
from roblox_adapter.worlds import set_builder
from roblox_adapter.stages import setinfo
from tests.worlds_look.test_architecture import simple

_ADAPTER_SNAP = None


def setUpModule():
    global _ADAPTER_SNAP
    from production_engine.inventory import ADAPTER_REGISTRY
    from roblox_adapter import register_adapter
    _ADAPTER_SNAP = ADAPTER_REGISTRY.snapshot()
    register_adapter(ADAPTER_REGISTRY)


def tearDownModule():
    from production_engine.inventory import ADAPTER_REGISTRY
    ADAPTER_REGISTRY.restore(_ADAPTER_SNAP)


class ExactContent(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup);self.root=Path(t.name)
        for module,key,path in [(assets,'LIB',self.root/'props'),(set_builder,'LIB',self.root/'sets')]:
            p=patch.object(module,key,path);p.start();self.addCleanup(p.stop)
        self.clock={'fps':24,'total_frames':48,'segments':[{'start_frame':0,'end_frame':24},{'start_frame':24,'end_frame':48}]}
    def publish(self,recipe):
        p=self.root/'recipe.json';write(p,recipe);m=publication.publish(p);d,_=assets.get(m['asset']);return m['asset'],digest(d/'manifest.json')
    def phone(self):
        asset,rev=self.publish(read(ROOT/'examples/fabrication/message_phone.json'));p={'name':'hero_phone','prop':asset,'pos':[0,0,0],'display_tracks':{'screen':[[0,'typing'],[30,'received']]}}
        req={'id':'warning','description':'The message arrives at frame 30','status':'resolved','asset_kind':'prop','asset_id':asset,'instance':'hero_phone','start_frame':30,'end_frame':48,'revision':rev,'capabilities':['dynamic_display'],'content':[{'surface':'screen','state':'received','text':{'message':"Don't come home\ntonight."}}]}
        return req,{'beats':[{'props':[copy.deepcopy(p)]},{'props':[copy.deepcopy(p)]}]}
    def test_exact_message_and_clock(self):
        req,plan=self.phone();b=requirements.bind([req],plan,self.clock);self.assertEqual(b[0]['spans'][0]['segment_start_frame'],24);self.assertEqual(b[0]['spans'][0]['content'][0]['artwork'],'incoming');req['content'][0]['text']['message']='Come home tonight.'
        with self.assertRaisesRegex(ValueError,'Exact required text'):requirements.bind([req],plan,self.clock)
    def test_exact_registered_photographic_identities(self):
        from fabrication_engine import photography
        from tests.assets.test_functional_assets import FunctionalAssets
        with patch.object(photography,'LIB',self.root/'photos'):
            d,raw=FunctionalAssets._fixture_photo(self);photo=photography.inspect(raw['asset']);spec=read(ROOT/'examples/fabrication/event_poster.json');spec['resources']['portrait']={'kind':'image','photograph':photo['asset'],'revision':photo['revision'],**{k:photo[k] for k in ('license','author','source')}};spec['artworks']['poster']['layers'].insert(3,{'id':'portrait','kind':'image','bounds':[250,345,268,268],'resource':'portrait','fit':'contain'});name,_=self.publish(spec)
            a={'surface':'print','images':{'portrait':{'photograph':photo['asset'],'revision':photo['revision'],'cast':{'child':'lily','parent':'ben'},'sha256':digest(d/'image.png')}}};content.check([a]);content.inspect_surface(name,a,None,0,1)
            a['images']['portrait']['cast']['parent']='lily'
            with self.assertRaisesRegex(ValueError,'identities differ'):content.inspect_surface(name,a,None,0,1)
            a['images']['portrait']['cast']['parent']='ben';a['images']['portrait']['sha256']='0'*64
            with self.assertRaisesRegex(ValueError,'image differs'):content.inspect_surface(name,a,None,0,1)
    def test_wrong_state_or_early_message(self):
        req,plan=self.phone();req['start_frame']=29
        with self.assertRaisesRegex(ValueError,'state differs'):requirements.bind([req],plan,self.clock)
        req['start_frame']=30;req['content'][0].pop('state')
        with self.assertRaisesRegex(ValueError,'named state'):requirements.bind([req],plan,self.clock)
    def test_content_declarations_and_editorial(self):
        req,plan=self.phone();b=requirements.bind([req],plan,self.clock)
        with self.assertRaisesRegex(ValueError,'each scene'):atelier.check_content_declarations([req],b,plan,self.clock)
        before=copy.deepcopy(req);before.update(id='earlier',start_frame=0,end_frame=30,content=[{'surface':'screen','state':'typing','text':{'typing':'Typing...'}}]);b=requirements.bind([before,req],plan,self.clock);atelier.check_content_declarations([before,req],b,plan,self.clock)
        with self.assertRaisesRegex(ValueError,'overlaps'):atelier.check_content_edits(b,[{'kind':'retime','start_frame':29,'end_frame':31}])
        gap=copy.deepcopy(before);gap['end_frame']=29;short=requirements.bind([gap,req],plan,self.clock)
        with self.assertRaisesRegex(ValueError,'throughout each scene'):atelier.check_content_declarations([gap,req],short,plan,self.clock)
        before.pop('content')
        with self.assertRaisesRegex(ValueError,'exact surface'):atelier.check_content_declarations([before,req],b,plan,self.clock)
    def test_static_artwork_cannot_be_omitted_from_creative_review(self):
        asset,rev=self.publish(read(ROOT/'examples/fabrication/event_poster.json'))
        plan={'beats':[{'props':[{'name':'poster','prop':asset}]}]};clock={'fps':24,'total_frames':24,'segments':[{'start_frame':0,'end_frame':24}]}
        with self.assertRaisesRegex(ValueError,'Authored graphic instance'):atelier.check_content_declarations([],[],plan,clock)
        req={'id':'poster_content','description':'Event name','status':'resolved','asset_kind':'prop','asset_id':asset,'instance':'poster','start_frame':0,'end_frame':24,'revision':rev,'capabilities':['authored_typography'],'content':[{'surface':'print','text':{'name':'LYRA'}}]}
        atelier.check_content_declarations([req],requirements.bind([req],plan,clock),plan,clock)

    def test_named_architectural_artwork_cannot_be_omitted(self):
        s=read(ROOT/'examples/world/event_venue.json');asset,rev=self.publish(read(ROOT/'examples/fabrication/event_poster.json'));s['assets']=[{'id':'event_identity','prop':asset,'revision':rev,'wall_mount':{'wall':'back','side':'right','center':20,'bottom':4,'surface':'print'}}];generate.publish(s)
        plan={'beats':[{'set':s['name'],'props':[]}]};clock={'fps':24,'total_frames':24,'segments':[{'start_frame':0,'end_frame':24}]}
        with self.assertRaisesRegex(ValueError,'Authored architectural graphic'):atelier.check_content_declarations([],[],plan,clock)

    def test_all_frames_receipts(self):
        req,plan=self.phone();b=requirements.bind([req],plan,self.clock);span=b[0]['spans'][0];span.update(local_start_frame=6,local_end_frame=24)
        rows=content.expected_samples(b,0,24);self.assertEqual(rows[0]['frames'],list(range(6,24)));report={'rendered_frame_range':[0,24],'required_content_loaded':rows};content.verify_receipts(b,report,24)
        report['required_content_loaded'][0]['frames'].remove(11)
        with self.assertRaisesRegex(ValueError,'receipts'):content.verify_receipts(b,report,24)
    def test_simulated_actual_material_image(self):
        req,plan=self.phone();b=requirements.bind([req],plan,self.clock);span=b[0]['spans'][0];span.update(local_start_frame=6,local_end_frame=24);p=span['content'][0];d,_=assets.get(p['asset'])
        class Material(dict):pass
        class Object(dict):pass
        node=NS(type='TEX_IMAGE',image=NS(filepath=str(d/p['atlas'])));m=Material(studio_surface_id='screen');m.node_tree=NS(nodes={'Principled BSDF':NS(inputs={'Base Color':NS(links=[NS(from_node=node)])})});ob=Object(studio_asset_instance='hero_phone',studio_asset_id=p['asset'],studio_asset_revision=p['revision'],studio_fabrication_content_sha256=p['content_sha256']);ob.type='MESH';ob.hide_render=False;ob.data=NS(materials=[m],polygons=[NS(material_index=0)])
        observe,receipts=content.renderer(NS(path=NS(abspath=lambda x:x)),NS(objects=[ob]),b,24)
        for i in range(6,24):observe(i)
        content.verify_receipts(b,{'required_content_loaded':receipts()},24);node.image.filepath=str(d/'texture.png')
        with self.assertRaisesRegex(ValueError,'Wrong authored image'):observe(7)
    def test_mount_exact_content_and_inventory(self):
        s=read(ROOT/'examples/world/event_venue.json');asset,rev=self.publish(read(ROOT/'examples/fabrication/event_poster.json'));s['assets']=[{'id':'event_identity','prop':asset,'revision':rev,'wall_mount':{'wall':'back','side':'right','center':20,'bottom':4,'surface':'print'}}];path=generate.publish(s);meta=read(path)
        with patch.object(content,'ROOT',self.root):
            target=self.root/'roblox_adapter/stages/setlib';target.mkdir(parents=True);write(target/(s['name']+'.json'),meta)
            rows=content.bind('set',s['name'],s['name'],{},[{'mount':'event_identity','surface':'print','text':{'name':'LYRA'}}],0,24);self.assertEqual(rows[0]['instance'],s['name']+'_event_identity')
            with self.assertRaises(ValueError):content.bind('set',s['name'],s['name'],{},[{'mount':'event_identity','surface':'print','text':{'name':'LUNA'}}],0,24)
    def test_angled_wall_and_thin_wall(self):
        s=simple();s.pop('routes');s['walls'][0]['start']=[-4,-7];s['walls'][0]['end']=[4,7];s['walls'][0]['openings'][0]['center']=8;res=generate.recipe(s);self.assertTrue(any(abs(o.get('yaw',0)) not in (0,90,180) for o in res['objects']))
        r={'metadata':{'stage':[-4,-4,4,4]},'objects':[{'kind':'box','pos':[1,0,3],'size':[.05,8,6]}]}
        with self.assertRaisesRegex(ValueError,'No clear route'):layout.route(r,[-2,0],[2,0],.1,2)
    def test_closed_profile_and_bad_contour(self):
        f={'id':'arch_trim','kind':'profile','material':'frame','profile':[[0,0],[3,0],[3,2],[2,3],[1,3],[0,2]],'origin':[-8,4,0],'depth':.4,'yaw':20,'evidence':[{'source':'source frame 12','confidence':'estimated','description':'Visible profile sampled in studs'}]};s=simple();s['forms']=[f];r=generate.recipe(s);proof=r['metadata']['architecture']['evidence']['forms'][0];self.assertGreater(proof['volume'],0);self.assertEqual(proof['triangles'],20);self.assertTrue(any(o['kind']=='mesh' for o in r['objects']))
        f['profile']=[[0,0],[3,3],[0,3],[3,0]]
        with self.assertRaises(ValueError):generate.recipe(s)
    def test_calibrated_multiview_and_uncertain_closure(self):
        # Two pinhole cameras with known baseline and focal length in studio units.
        cams={'left':{'projection':[[100,0,100,0],[0,100,100,0],[0,0,1,0]],'source':'frame 10'},'right':{'projection':[[100,0,100,-200],[0,100,100,0],[0,0,1,0]],'source':'frame 20'}}
        pts=[[1,1,4],[2,1,4],[1,2,4],[1,1,5]]
        vertices=[]
        for i,(x,y,z) in enumerate(pts):
            vertices.append({'id':'p'+str(i),'observations':{'left':[100+100*x/z,100+100*y/z,1],'right':[100+100*(x-2)/z,100+100*y/z,1]}})
        raw={'id':'measured_form','kind':'multiview','material':'frame','vertices':vertices,'triangles':[[0,2,1],[0,1,3],[1,2,3],[2,0,3]],'cameras':cams,'evidence':[{'source':'frames 10 and 20','confidence':'observed','description':'Reviewed corners in calibrated views'}]}
        ob,proof=forms.compile_form(raw);self.assertEqual(ob['vertices'],pts);self.assertEqual(proof['reconstruction']['observed_vertices'],4)
        raw['vertices'][3]={'id':'p3','point':pts[3],'confidence':'inferred','reason':'Occluded rear corner'};self.assertEqual(forms.compile_form(raw)[1]['reconstruction']['estimated_or_authored_vertices'],1)
        raw['cameras']['right']['projection']=cams['left']['projection']
        with self.assertRaises(ValueError):forms.compile_form(raw)
    def test_dressing_skips_wrong_content_and_selects_mount(self):
        s=read(ROOT/'examples/world/event_venue.json');a=read(ROOT/'examples/fabrication/event_poster.json');name,rev=self.publish(a);b=copy.deepcopy(a);b.update(asset='other_poster_v1',logical_id='other_poster');next(l for l in b['artworks']['poster']['layers'] if l['id']=='name')['text']='LUNA';wrong,wrong_rev=self.publish(b)
        s['dressing']=[{'id':'identity_sign','purpose':'Event identity','evidence':'LYRA named in script','required':True,'candidates':[{'prop':wrong,'revision':wrong_rev,'reason':'Similar palette'},{'prop':name,'revision':rev,'reason':'Correct lettering'}],'placement':{'mounts':[{'wall_mount':{'wall':'back','side':'right','center':6,'bottom':4,'surface':'print'}},{'wall_mount':{'wall':'back','side':'right','center':20,'bottom':4,'surface':'print'}}]},'content':[{'surface':'print','text':{'name':'LYRA'}}],'required_capabilities':['authored_typography']}];r=generate.recipe(s);e=r['metadata']['architecture']['evidence'];self.assertEqual(e['dressing']['decisions'][0]['placement']['prop'],name);self.assertEqual(e['dressing']['decisions'][0]['candidate_rank'],1);self.assertEqual(e['dressing']['decisions'][0]['placement']['wall_mount']['center'],20);self.assertEqual(r,generate.recipe(s));s['dressing'][0]['content'][0]['text']['name']='OTHER'
        with self.assertRaisesRegex(ValueError,'No feasible'):generate.recipe(s)
    def test_dressing_automatic_grid(self):
        s=simple();name,rev=self.publish(read(ROOT/'examples/fabrication/event_poster.json'));s['dressing']=[{'id':'display_board','purpose':'Display','evidence':'Required board','required':True,'candidates':[{'prop':name,'revision':rev,'reason':'Measured board','scale':.4}],'placement':{'region':[-8,2,-3,7],'preferred':[-5,4],'step':1},'content':[{'surface':'print','text':{'name':'LYRA'}}]}];r=generate.recipe(s);d=r['metadata']['architecture']['evidence']['dressing']['decisions'][0];self.assertEqual(d['placement']['pos'],[-5,4,0]);self.assertEqual(len(r['metadata']['architecture']['evidence']['routes']),1)
    def test_picture_review_requires_content_observation(self):
        req,plan=self.phone();b=requirements.bind([req],plan,self.clock);doc={'requirement_bindings':b,'ledger':{'events':[]},'transitions':[]};sh={'id':'shot','start_frame':24,'end_frame':48,'purpose':'Read','observable':'Message'};record=review.shot_record(doc,sh);report={'shots':[record]};r=review.template(report);r['shot'].update(decision='accepted',frames=[30],observation='visible',performance='holds',continuity='same phone',sound='silent');r['shot']['content_reviews']['warning'].update(decision='accepted',frames=[30],observation='text')
        with patch.object(review,'verified_report',return_value=report):
            with self.assertRaisesRegex(ValueError,'all sampled'):review.accept('x','preview','x',r)
            r['shot']['content_reviews']['warning']['frames']=record['content_windows'][0]['samples'];self.assertTrue(review.accept('x','preview','x',r))

if __name__=='__main__':unittest.main()
