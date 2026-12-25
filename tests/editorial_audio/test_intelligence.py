"""Raw-footage authoring, native preflight and rollback-safe visual improvement."""
import copy,json,tempfile,unittest,shutil
from pathlib import Path
from unittest.mock import patch
import numpy as np
from PIL import Image
from reference_engine.common import read,write,digest,run
from director_engine import automatic,planner,staging


class AutoDirection(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.p=Path(self.temp.name);self.p.joinpath('source.mp4').write_bytes(b'synthetic fixture');Image.new('RGB',(64,64),(100,150,200)).save(self.p/'e.png')
        self.shots=[{'id':f's{i:02d}','start_frame':30*i,'end_frame':30*(i+1),'source':{'transition_in':'cut'},'evidence':[{'path':'e.png','seconds':float(i)}]} for i in range(9)]
        self.plan={'schema':'reference-plan/v1','source_sha256':digest(self.p/'source.mp4'),'fps':30,'total_frames':270,'cast':{},'characters':{},'timeline_review':{'approved':False,'notes':''},'beats':[{'shot_id':s['id'],'start_frame':s['start_frame'],'end_frame':s['end_frame'],'text':'','description':'','set':None,'place':{},'do':[],'shots':[],'life':[0,0],'review':{'visual':False,'notes':''}} for s in self.shots]}
        write(self.p/'reference.json',{'reference':'source.mp4','sha256':self.plan['source_sha256'],'fps':30,'shots':self.shots});write(self.p/'reference_plan.json',self.plan)
        write(self.p/'semantic_evidence.json',{'schema':'semantic-evidence/v1','reference_sha256':digest(self.p/'reference.json'),'evidence_sha256':{'e.png':digest(self.p/'e.png')},'shots':[{'id':s['id'],'setting':'room','subjects':[{'label':'hero','appearance':'blue shirt','expression':'unknown','confidence':.8}],'actions':[],'camera':'medium','uncertainties':[]} for s in self.shots]})
        self.assets={'character':{'ben','red'},'prop':{'mug'},'set':{'baseplate'}};self.messages=[]
    def response(self,endpoint,model,key,messages):
        context=json.loads(messages[1]['content'][0]['text']);self.messages.append(context);b=context['original']['beats'];sid=b[0]['shot_id'];first=not context['prior_cast'];world='auto_room';beats=[]
        for row in b:beats.append({k:row[k] for k in ('text','shot_id','start_frame','end_frame')}|{'description':'Provisional native staging','set':world,'place':{'hero':[0,0,0]},'do':[],'shots':[{'at':0,'on':'hero','size':'medium','move':'hold','amount':0}],'props':[{'name':'cup','prop':'mug','pos':[2,0,0]}]})
        return {'cast':{'hero':'ben'},'characters':{'hero':{'appearance':'blue shirt','evidence':[sid]}},'beats':beats,'worlds':[{'name':world,'kind':'room','evidence':[sid],'density':0}] if first else [],'unresolved':[{'shot_id':sid,'kind':'motion_capture','reason':'No calibrated 3D poses'}],'effects':[]}
    def build(self,provider=None):
        with patch.object(planner,'catalog_ids',return_value=self.assets),patch('production_engine.inventory.catalog',return_value=[]),patch('world_engine.generate.publish') as pub,patch.object(planner,'request_model',side_effect=provider or self.response):
            report=automatic.build(self.p,'https://example.test','model',allow_external=True);return report,pub
    def test_batch_continuity_and_generated_world(self):
        r,pub=self.build();self.assertEqual(len(self.messages),2);self.assertEqual(self.messages[1]['prior_cast'],{'hero':'ben'});self.assertEqual(self.messages[1]['prior_last_beat']['shot_id'],'s07');pub.assert_called_once();d=read(self.p/'reference_plan.json');self.assertEqual(len(d['beats']),9);self.assertEqual(d['characters']['hero']['evidence'],['s00','s08']);self.assertEqual(d['beats'][0]['props'][0]['prop'],'mug');self.assertFalse(d['timeline_review']['approved']);self.assertEqual(r['plan_sha256'],digest(self.p/'reference_plan.json'));self.assertEqual(len(automatic.review_items(self.p)),2)
    def test_directed_model_reuse_and_review(self):
        from visual_asset_engine.modeling import backend
        native=self.p/'geometry-library';native.touch()
        def provider(*args):
            r=self.response(*args)
            if len(self.messages)==1:
                r['models']=[{'name':'auto_model_demo','parts':[{'name':'body','shape':'box','size':[1,1,1],'position':[0,0,0],'color':[.3,.4,.5]}],'evidence':['s00'],'approximation':'Visible box; unseen surfaces provisional'}]
            for beat in r['beats']:beat['props'][0]['prop']='auto_model_demo'
            return r
        with patch.object(backend,'LIBRARY',native),patch('visual_asset_engine.modeling.publication.publish',return_value={'asset':'auto_model_demo'}) as model:
            report,_=self.build(provider)
        model.assert_called_once();self.assertEqual(len(report['models']),1)
        self.assertIn('auto_model_demo',self.messages[1]['assets']['prop'])
        self.assertTrue(all(b['props'][0]['prop']=='auto_model_demo' for b in read(self.p/'reference_plan.json')['beats']))
        self.assertIn('model:0',{r['id'] for r in automatic.review_items(self.p)})
    def test_cast_change_rejected_before_asset_publication(self):
        def provider(*a):
            r=self.response(*a)
            if len(self.messages)==2:r['cast']['hero']='red'
            return r
        h=digest(self.p/'reference_plan.json')
        with patch.object(planner,'catalog_ids',return_value=self.assets),patch('production_engine.inventory.catalog',return_value=[]),patch('world_engine.generate.publish') as pub,patch.object(planner,'request_model',side_effect=provider):
            with self.assertRaisesRegex(ValueError,'persistent cast'):automatic.build(self.p,'https://example.test','model',allow_external=True)
            pub.assert_not_called()
        self.assertEqual(h,digest(self.p/'reference_plan.json'))
    def test_reject_immutable_clock_change(self):
        def provider(*a):
            r=self.response(*a);r['beats'][0]['end_frame']+=1;return r
        with self.assertRaisesRegex(ValueError,'immutable'):self.build(provider)
    def test_no_model_arbitrary_paths(self):
        def provider(*a):
            r=self.response(*a);r['beats'][0]['props'][0]['path']='../../secret';return r
        with self.assertRaisesRegex(ValueError,'unknown|fields'):self.build(provider)
    def test_reject_source_change(self):
        def provider(*a):
            r=self.response(*a);self.p.joinpath('e.png').write_bytes(b'changed');return r
        with self.assertRaisesRegex(ValueError,'changed'):self.build(provider)
    def test_actorless_native_camera_target(self):
        b=self.plan['beats'][0];d={'cast':{},'characters':{},'beats':[{**b,'description':'Still scene','set':'baseplate','place':{},'do':[],'shots':[{'at':0,'on':{'pos':[0,0,0],'size':[3,3,3]},'size':'wide','move':'hold','amount':0}]}]};r=planner.validate_draft({'beats':[b]},d,'reference',self.assets,allow_props=True);self.assertEqual(r['cast'],{});self.assertFalse(r['beats'][0]['review']['visual'])
    def test_effect_budget_and_same_set(self):
        beats=[{**b,'set':'baseplate','props':[]} for b in self.plan['beats'][:3]];ids=[b['shot_id'] for b in beats];e={'name':'auto_fx_demo','preset':'impact_break','shot_ids':ids,'position':[0,0,0],'approximation':'Preset, not observed material constants'}
        self.assertEqual(automatic.effect_spec(e,ids,beats,set()),e)
        with self.assertRaisesRegex(ValueError,'adjacent'):automatic.effect_spec({**e,'shot_ids':[ids[0],ids[2]]},ids,beats,set())
        with self.assertRaisesRegex(ValueError,'preset'):automatic.effect_spec({**e,'preset':'shell'},ids,beats,set())
        beats[1]['set']='park'
        with self.assertRaisesRegex(ValueError,'common environment'):automatic.effect_spec(e,ids,beats,set())
    def test_automatic_navigation_bakes_real_route(self):
        from roblox_adapter.adapter import story_module as town
        from world_engine.generate import recipe
        doc=copy.deepcopy(self.plan);b=doc['beats'][0];doc['beats']=[b];doc['total_frames']=30;doc['cast']={'hero':'ben'};b.update(set='test_world',place={'hero':[0,0,0]},do=[{'who':'hero','do':'walk','at':0,'to':[0,2]}]);write(self.p/'reference_plan.json',doc);r=recipe({'name':'test_world','kind':'room','density':0});meta={**r['metadata'],'reference_geometry':r['objects']};clock={'fps':30,'segments':[{'shot_id':b['shot_id'],'start_frame':0,'end_frame':30}]}
        with patch.dict(town().setinfo.SETS,{'test_world':meta}):result=automatic.navigate(self.p,clock)
        self.assertEqual(result['decisions'][0]['status'],'compiled');native=read(self.p/'reference_plan.json')['beats'][0];self.assertEqual(native['do'],[]);self.assertEqual(len(native['motion']['tracks']),2);self.assertEqual(native['motion']['tracks'][0]['keys'][-1]['pose']['root.y'],2)


class Staging(unittest.TestCase):
    def test_repair_protects_non_camera_fields(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t);b={'shot_id':'a','text':'original','place':{'hero':[0,0,0]},'do':[{'who':'hero','do':'wave'}],'shots':[{'at':0,'on':'hero','size':'close','move':'hold','amount':0}]};doc={'beats':[b]};write(p/'reference_plan.json',doc)
            def check(d,plan,index):return ['shot 0.0-1.0s EDGE: hero head at edge'] if plan['beats'][index]['shots'][0]['size']=='close' else []
            with patch.object(staging,'inspect_beat',side_effect=check):r=staging.repair(p,True)
            after=read(p/'reference_plan.json')['beats'][0];self.assertEqual(after['shots'][0]['size'],'medium');self.assertEqual({k:v for k,v in after.items() if k!='shots'},{k:v for k,v in b.items() if k!='shots'});self.assertTrue(r['shots'][0]['camera_changed']);self.assertEqual(r['shots'][0]['remaining_issues'],[])
    def test_no_automatic_rear_view_change(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t);write(p/'reference_plan.json',{'beats':[{'shot_id':'a','shots':[{'on':'hero','size':'medium'}]}]});h=digest(p/'reference_plan.json')
            with patch.object(staging,'inspect_beat',return_value=['shot 0.0-1.0s BACK: hero faces 150 deg away']):r=staging.repair(p,True)
            self.assertFalse(r['shots'][0]['camera_changed']);self.assertEqual(h,digest(p/'reference_plan.json'))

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
