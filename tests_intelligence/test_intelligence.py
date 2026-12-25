"""Raw-footage authoring, native preflight and rollback-safe visual improvement."""
import copy,json,tempfile,unittest,shutil
from pathlib import Path
from unittest.mock import patch
import numpy as np
from PIL import Image
from reference_engine.common import read,write,digest,run
from director_engine import automatic,planner,staging
from production_engine import coordination as c,visual_quality as q


class Intake(unittest.TestCase):
    def test_retired_intake_rejected_even_with_authorization(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t);v=p/'clip.mp4';v.write_bytes(b'fixture');before=c.tree(p)
            with patch.object(c,'start') as start:
                with self.assertRaisesRegex(ValueError,'prepare and initialize a production design'):
                    c.ingest(v,p/'job','episode','https://example.test','vision','TOKEN',True)
                start.assert_not_called()
            self.assertEqual(c.tree(p),before)
    def test_retired_unauthorized_intake_rejected_before_io(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t);before=c.tree(p)
            with patch.object(c,'start') as start:
                with self.assertRaisesRegex(ValueError,'prepare and initialize a production design'):
                    c.ingest(p/'missing.mp4',p/'job','episode','https://example.test','vision')
                start.assert_not_called()
            self.assertEqual(c.tree(p),before)
    def test_quality_policy_validation(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t);(p/'x.mp4').touch();(p/'p.json').touch();base={'schema':c.SCHEMA,'project':'episode','mode':'reference','source':'x.mp4','direction':{'kind':'manual','plan':'p.json'}}
            for value in ({'attempts':4},{'attempts':True},{'semantic':True},{'camera':1},{'unknown':True}):
                with self.assertRaises(ValueError):c.compile_recipe({**base,'quality':value},p)
    def test_auto_requires_semantics(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t);(p/'x.mp4').touch();doc={'schema':c.SCHEMA,'project':'episode','mode':'reference','source':'x.mp4','direction':{'kind':'automatic','endpoint':'https://example.test','model':'vision','allow_external':True,'images':True}}
            with self.assertRaisesRegex(ValueError,'semantic'):c.compile_recipe(doc,p)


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
        with self.assertRaisesRegex(ValueError,'fields'):self.build(provider)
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
        from reference_engine.runtime import town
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


def encode(path,level):
    frames=np.zeros((24,64,64,3),np.uint8)+level
    for i in range(24):frames[i,10:22,4+i:16+i]=min(250,level+65)
    run(['ffmpeg','-v','error','-y','-f','rawvideo','-pixel_format','rgb24','-video_size','64x64','-framerate','30','-i','-','-c:v','libx264','-crf','0','-pix_fmt','yuv420p',path],input=frames.tobytes())


def report(error=.4,flags=None,sha='old',camera=None):
    row={'appearance_error':error,'pairs':[],'camera':camera or {'available':False},'planned_motion':{'available':False,'possible_motion_mismatch':[]}}
    return {'quality':'preview','mode':'reference','video_sha256':sha,'plan_sha256':'plan','audio_sha256':'audio','frames':24,'fps':'30','size':[64,64],'shots':{'a':copy.deepcopy(row),'b':copy.deepcopy(row)},'flags':flags or []}


class Quality(unittest.TestCase):
    def test_measured_paired_comparison(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t);encode(p/'preview.mp4',60);Image.new('RGB',(64,64),(130,130,130)).save(p/'ref.png');write(p/'production_evidence/evidence.json',{'image_hashes':{'ref.png':digest(p/'ref.png')}});meta={'fps':30,'shots':[{'id':'a','start_frame':0,'end_frame':24,'evidence':[{'path':'ref.png','seconds':.2}]}]};sample=q.paired_samples(p,p/'preview.mp4',meta)['a'][0];self.assertEqual(sample[0],6);self.assertGreater(q.appearance_distance(q.match.stats(sample[1]),q.match.stats(sample[2])),.1)
            p.joinpath('ref.png').write_bytes(b'changed')
            with self.assertRaisesRegex(ValueError,'changed'):q.paired_samples(p,p/'preview.mp4',meta)
    def test_accept_strict_improvement(self):
        a=report();b=copy.deepcopy(a);b['shots']['a']['appearance_error']=.3;b['video_sha256']='better';self.assertTrue(q.better(a,b,'grade','a')[0]);self.assertFalse(q.better(a,a,'grade','a')[0])
    def test_reject_new_flag_and_other_shot_regression(self):
        a=report();b=copy.deepcopy(a);b['shots']['a']['appearance_error']=.3;b['shots']['b']['appearance_error']=.5;self.assertFalse(q.better(a,b,'grade','a')[0]);b['shots']['b']['appearance_error']=.4;b['flags']=[{'shot_id':'a','frame':4,'reasons':['nearly black'],'black_end_frame':5}];self.assertFalse(q.better(a,b,'grade','a')[0])
    def test_reject_audio_or_timeline_change(self):
        for key,value in [('audio_sha256','wrong'),('frames',25),('plan_sha256','wrong'),('size',[128,128])]:
            a=report();b=copy.deepcopy(a);b['shots']['a']['appearance_error']=.1;b[key]=value;self.assertFalse(q.better(a,b,'grade','a')[0])
    def test_rerender_flag_improvement(self):
        f={'shot_id':'a','frame':1,'reasons':['nearly black'],'black_end_frame':3};a=report(flags=[f]);b=report(flags=[{**f,'black_end_frame':2}]);self.assertTrue(q.better(a,b,'rerender','a')[0]);self.assertFalse(q.better(a,a,'rerender','a')[0])
    def test_camera_candidate_bounded(self):
        with tempfile.TemporaryDirectory() as t:
            d=Path(t);write(d/'cinematic.json',{'version':1,'defaults':{'profile':'cinematic','camera':{'collision':'warn','frame_subjects':['hero']}},'shots':{}});a=report(camera={'available':True,'unresolved_framing':2,'unresolved_collision':1});kind,sid,doc=q.candidate(d,a,{'camera':True},set());self.assertEqual(kind,'camera');self.assertEqual(sid,'a');self.assertEqual(doc['shots']['a']['camera']['collision'],'dolly');self.assertEqual(doc['shots']['a']['camera']['max_reframe_degrees'],5);self.assertNotIn('b',doc['shots'])
    def test_motion_mismatch_uses_native_bake(self):
        with tempfile.TemporaryDirectory() as t:
            d=Path(t);path=d/'preview/shot_001/bake.json';frames=[{'cam':{'pos':[0,0,5],'target':[0,0,0]},'actors':{'hero':{'loc':[0,i/24,0],'yaw':0,'joints':{},'vis':True}}} for i in range(24)];write(path,{'frames':frames});segs=[{'id':'a','start_frame':0,'end_frame':24}];flags=[{'shot_id':'a','frame':0,'static_end_frame':23}];rows,hashes=q.planned_motion(d,'preview','reference',segs,flags);self.assertEqual(rows['a']['possible_motion_mismatch'][0]['actors'],['hero']);self.assertEqual(hashes[str(path)],digest(path))
    def test_quality_diagnostics_preserve_every_byte(self):
        with tempfile.TemporaryDirectory() as t:
            d=Path(t)/'project';d.mkdir();v=d/'preview.mp4';v.write_bytes(b'baseline');write(d/'cinematic.json',{'version':1});(d/'checkpoint').write_bytes(b'old checkpoint');baseline=report(sha=digest(v));before=c.tree(d)
            with patch.object(q,'inspect',return_value=baseline),patch.object(q,'candidate') as candidate,patch.object(q.workflow,'render') as renderer:
                r=q.process(d,'preview',{'attempts':1})
                candidate.assert_not_called();renderer.assert_not_called()
            self.assertEqual(c.tree(d),before);self.assertEqual(r['optimization']['attempts'],[]);self.assertTrue(r['requires_review']);self.assertEqual(r['optimization']['promotion'],'production controller only')
    def test_quality_diagnostics_cannot_promote_improved_candidate(self):
        with tempfile.TemporaryDirectory() as t:
            d=Path(t);v=d/'preview.mp4';v.write_bytes(b'baseline');baseline=report(sha=digest(v));before=c.tree(d)
            with patch.object(q,'inspect',return_value=baseline),patch.object(q,'candidate',return_value=('grade','a',{'version':1})) as candidate,patch.object(q.workflow,'render') as renderer:
                r=q.process(d,'preview',{'attempts':3})
                candidate.assert_not_called();renderer.assert_not_called()
            self.assertEqual(c.tree(d),before);self.assertEqual(v.read_bytes(),b'baseline');self.assertEqual(r['video_sha256'],digest(v));self.assertEqual(r['optimization']['attempts'],[]);self.assertTrue(r['requires_review'])
    def test_final_never_rerenders(self):
        with tempfile.TemporaryDirectory() as t:
            d=Path(t);v=d/'out.mp4';v.write_bytes(b'final');a=report(sha=digest(v));a['quality']='final';before=c.tree(d)
            with patch.object(q,'inspect',return_value=a),patch.object(q,'candidate') as candidate,patch.object(q.workflow,'render') as renderer:
                r=q.process(d,'final',{'attempts':3})
                candidate.assert_not_called();renderer.assert_not_called()
            self.assertEqual(c.tree(d),before);self.assertEqual(r['optimization']['attempts'],[]);self.assertEqual(r['optimization']['promotion'],'production controller only');self.assertTrue(r['requires_review'])
    def test_quality_diagnostics_reject_changed_output(self):
        with tempfile.TemporaryDirectory() as t:
            d=Path(t);v=d/'preview.mp4';v.write_bytes(b'baseline');baseline=report(sha=digest(v))
            v.write_bytes(b'changed output')
            with patch.object(q,'inspect',return_value=baseline),patch.object(q,'candidate') as candidate,patch.object(q.workflow,'render') as renderer:
                with self.assertRaisesRegex(ValueError,'Inspected output changed'):q.process(d,'preview',{'attempts':1})
                candidate.assert_not_called();renderer.assert_not_called()

if __name__=='__main__':unittest.main()
