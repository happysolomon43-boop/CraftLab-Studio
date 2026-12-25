"""Native creative contracts, clock-safe compilation, and real encoded edit fixtures."""
import copy,json,shutil,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from reference_engine.common import ROOT,B,read,write,digest,run
from director_engine.creative import atelier,knowledge,sequence,narrative,editorial,review
from director_engine.creative.contracts import token,clock_check
from production_engine import coordination,workflow


def fixture(mode='script'):
    fps=30 if mode=='reference' else 24
    orig={'cast':{},'beats':[{'text':'Mira waits.'},{'text':'She sees the chair.'}]}
    clock={'fps':fps,'total_frames':fps*4,'segments':[{'shot_id':i,'start_frame':i*fps*2,'end_frame':(i+1)*fps*2} for i in range(2)]}
    if mode=='reference':
        orig.update(schema='reference-plan/v1',fps=30,total_frames=120,source_sha256='fixture',characters={})
        for b,s in zip(orig['beats'],clock['segments']):b.update(s);b['description']='Synthetic reference fixture'
    ctx={'mode':mode,'clock':clock,'source_token':'fixture-token','beats':orig['beats'],'catalog':[{'kind':'character','id':'ben'},{'kind':'set','id':'baseplate'},{'kind':'prop','id':'chair'}]}
    def sh(frame,subject='mira',transition=None):return {'frame':frame,'purpose':'Give attention to the character and her reaction.','observable':'Character looks deliberately toward the chair.','requires':[],'camera':{'on':subject,'size':'medium','move':'hold','amount':0,'az':0},'transition':transition or {'kind':'cut','reason':'New attention'}}
    score={'schema':atelier.SCHEMA,'source_token':ctx['source_token'],'approach':'literal' if mode=='reference' else 'interpretive','treatment':{'thesis':'Waiting and recognition.','audience':'General','visual_world':'Minimal room','sound':'Preserve narration','choice_reason':'Hold the reaction rather than adding arbitrary movement','alternatives':[{'idea':'Show the object first','tradeoff':'Reduces uncertainty'}]},'cast':{'mira':'ben'},'dossiers':{'mira':{'identity':'ben','motivation':'She is waiting','behavior':'Restrained gaze'}},'canon':[{'id':'wait','beat':0,'evidence':'0' if mode=='reference' else 'Mira waits.','meaning':'Mira waits'},{'id':'chair','beat':1,'evidence':'1' if mode=='reference' else 'She sees the chair.','meaning':'She notices the chair'}],'initial_knowledge':{'mira':[],'audience':[]},'initial_states':[{'entity':'chair','property':'attention','value':'unnoticed'}],'events':[{'beat':0,'frame':0,'kind':'learn','role':'audience','facts':['wait'],'basis':'Opening establishes waiting','operation':'shot:0'},{'beat':1,'frame':8,'kind':'state','entity':'chair','property':'attention','before':'unnoticed','after':'noticed','basis':'Mira looks','operation':'action:0'},{'beat':1,'frame':8,'kind':'learn','role':'audience','facts':['chair'],'basis':'The gaze reveals attention','operation':'action:0'}],'beats':[{'intent':'Waiting','performance':'Remain still, without forced gesture.','native':{'set':'baseplate','place':{'mira':[0,0,0]},'do':[]},'shots':[sh(0)]},{'intent':'Recognition','performance':'A measured head turn and hold.','native':{'set':'baseplate','place':{'mira':[0,0,0]},'do':[{'who':'mira','do':'look','frame':8,'turn':20,'nod':0}]},'shots':[sh(0)]}],'requirements':[]}
    if mode=='reference':
        score['reference_characters']={'mira':{'appearance':'Synthetic test identity','evidence':[0,1]}}
        for b in score['beats']:b['description']='Synthetic reference evidence; not actual reconstruction.'
    else:score['beats'][1]['shots'].append(sh(16,transition={'kind':'reaction_cut','reason':'Hold attention after the look'}));score['beats'][1]['shots'][1]['requires']=['chair']
    return orig,ctx,score


class ContractTests(unittest.TestCase):
    def setUp(self):self.orig,self.ctx,self.score=fixture()
    def compile(self):return atelier.compile_score(self.score,self.ctx,self.orig)
    def reject(self,phrase=None):
        with self.assertRaisesRegex(ValueError,phrase or 'Cinematic Atelier'):self.compile()
    def test_compile_timed_camera_and_action(self):
        p,r=self.compile();self.assertEqual([s['at'] for s in p['beats'][1]['shots']],[0,16/24]);self.assertEqual(p['beats'][1]['do'][0]['at'],8/24);self.assertEqual(r['shots'][2]['start_frame'],64);self.assertEqual(r['ledger']['events'][-2]['frame'],56);self.assertEqual(r['ledger']['final_states'][0]['value'],'noticed');self.assertEqual([b['text'] for b in p['beats']],[b['text'] for b in self.orig['beats']]);self.assertFalse(p['beats'][0]['review']['visual'])
    def test_source_token(self):self.score['source_token']='wrong';self.reject('stale')
    def test_rewrite_forbidden(self):self.score['approach']='adaptation';self.reject('rewriting')
    def test_fact_anchor(self):self.score['canon'][0]['evidence']='Unstated fact';self.reject('quotation')
    def test_fact_coverage(self):self.score['canon'].pop();self.reject('each source beat')
    def test_unresolved_asset(self):self.score['requirements']=[{'id':'new_set','description':'Missing train','status':'unresolved'}];self.reject('unresolved')
    def test_unknown_character(self):self.score['cast']['mira']='ghost';self.reject('unknown or uncalibrated')
    def test_dossier_identity(self):self.score['dossiers']['mira']['identity']='other';self.reject('identity')
    def test_missing_knowledge(self):self.score['initial_knowledge'].pop('mira');self.reject('knowledge')
    def test_premature_reveal(self):self.score['beats'][0]['shots'][0]['requires']=['chair'];self.reject('not yet established')
    def test_state_mismatch(self):self.score['events'][1]['before']='broken';self.reject('state discontinuity')
    def test_event_requires_operation(self):self.score['events'][1]['operation']='action:4';self.reject('operation does not exist')
    def test_event_cannot_precede_action(self):self.score['events'][1]['frame']=4;self.reject('precedes')
    def test_event_order(self):self.score['events'].reverse();self.reject('presentation order')
    def test_action_order(self):self.score['beats'][1]['native']['do'].append({'who':'mira','do':'nod','frame':2});self.reject('ordered')
    def test_action_end(self):self.score['beats'][1]['native']['do'][0]['frame']=48;self.reject('action frame')
    def test_unknown_verb(self):self.score['beats'][1]['native']['do'][0]['do']='magic';self.reject('unsupported action')
    def test_camera_unknown_target(self):self.score['beats'][1]['shots'][0]['camera']['on']='not_placed';self.reject('unknown subject')
    def test_invalid_camera_lens(self):self.score['beats'][1]['shots'][0]['camera']['fov']=200;self.reject('camera fov')
    def test_camera_frame_zero(self):self.score['beats'][0]['shots'][0]['frame']=1;self.reject('camera cuts')
    def test_no_subframe_cut(self):self.score['beats'][1]['shots'][1]['frame']=1;self.reject('camera cuts')
    def test_fade_handles(self):self.score['beats'][1]['shots'][0]['transition']={'kind':'fade_black','reason':'A measured time change','out_frames':4,'in_frames':4};p,r=self.compile();self.assertEqual(r['transitions'][0]['frame'],48)
    def test_fade_overlap(self):
        self.score['beats'][1]['shots'][0]['transition']={'kind':'fade_black','reason':'time','out_frames':4,'in_frames':12};self.score['beats'][1]['shots'][1]['transition']={'kind':'fade_white','reason':'time','out_frames':8,'in_frames':4};self.reject('overlapping')
    def test_cross_dissolve_not_faked(self):self.score['beats'][1]['shots'][0]['transition']['kind']='dissolve';self.reject('unsupported transition')
    def test_reference_protects_shot_count(self):
        a,c,s=fixture('reference');s['beats'][1]['shots'].append(copy.deepcopy(s['beats'][1]['shots'][0]));s['beats'][1]['shots'][1]['frame']=12
        with self.assertRaisesRegex(ValueError,'source cut clock'):atelier.compile_score(s,c,a)
    def test_reference_fade_rejected(self):
        a,c,s=fixture('reference');s['beats'][1]['shots'][0]['transition']={'kind':'fade_black','reason':'time','in_frames':3,'out_frames':3}
        with self.assertRaisesRegex(ValueError,'protected'):atelier.compile_score(s,c,a)
    def test_reference_contract(self):
        a,c,s=fixture('reference');p,r=atelier.compile_score(s,c,a);self.assertEqual(p['total_frames'],120);self.assertEqual(p['characters']['mira']['evidence'],[0,1]);self.assertEqual(len(r['shots']),2)
    def test_model_output_no_commands(self):self.score['beats'][0]['native']['physics']={'script':'evil'};self.reject('external execution')
    def test_native_prop_insert(self):
        b=self.score['beats'][1];b['native']['props']=[{'name':'chair','size':[2,2,2],'pos':[0,5,0]}];b['shots'][1]['camera']['on']='prop:chair';p,r=self.compile();self.assertEqual(p['beats'][1]['props'][0]['name'],'chair')
    def test_knowledge_covers_nine(self):
        cards=read(knowledge.LIB)['cards'];self.assertEqual(len({s.split('/')[0] for c in cards for s in c['sources']}),9);self.assertEqual(len(knowledge.retrieve('lighting camera',7)),7);self.assertIn('camera',[x['id'] for x in knowledge.retrieve('camera camera lens framing composition',7)])
    def test_no_compulsory_music_caption(self):
        _,r=self.compile();self.assertEqual(r['sound_design'],{'music':'none','foley':'physical','ambience':False,'captions':'none'})
    def test_sound_cue_compiles_exact_frame(self):
        self.score['beats'][1]['native']['sound_cues']=[{'frame':7,'name':'wood_knock','gain':.2,'reason':'Motivated offscreen sound'}];p,r=self.compile();self.assertEqual(p['beats'][1]['sfx'],[['wood_knock',7/24,.2]])
    def test_sound_rejects_unknown(self):
        self.score['beats'][1]['native']['sound_cues']=[{'frame':7,'name':'not_a_sound','gain':.2,'reason':'test'}];self.reject('unknown installed sound')
    def test_reference_sound_protected(self):
        a,c,s=fixture('reference');s['sound_design']={'music':'none'};self.assertRaisesRegex(ValueError,'soundtrack',atelier.compile_score,s,c,a)
    def test_resolved_requirement_must_exist(self):
        self.score['requirements']=[{'id':'missing','description':'Missing asset','status':'resolved'}];self.reject('installed asset')
    def test_clock_rejects_gaps(self):self.ctx['clock']['segments'][1]['start_frame']=49;self.assertRaises(ValueError,clock_check,self.ctx['clock'])


class NativeTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.d=Path(self.tmp.name);(self.d/'audio').mkdir()
        self.orig,self.ctx,self.score=fixture();(self.d/'story.py').write_text('import sys\nsys.path.insert(0,'+repr(str(B/'tools'))+')\nimport plan_story\nFPS, SEGMENTS, frames_of, build = plan_story.load('+repr(str(self.d))+')\n');write(self.d/'plan.json',self.orig);(self.d/'script.txt').write_text('Mira waits. She sees the chair.');(self.d/'original_script.txt').write_text('Mira waits. She sees the chair.');write(self.d/'production.json',{'schema':1,'mode':'script','source_sha256':digest(self.d/'original_script.txt')})
        write(self.d/'timings.json',{'words':['Mira','waits.','She','sees','the','chair.'],'times':[[0,.6],[.7,1.3],[2,2.3],[2.4,2.7],[2.8,3],[3.1,3.8]],'duration':4});(self.d/'audio/vo.wav').write_bytes(b'fixture-clock-only')
    def test_actual_native_bake(self):
        p,r=atelier.compile_score(self.score,self.ctx,self.orig);report=atelier.native_bake(self.d,p,self.ctx);self.assertEqual([x['frames'] for x in report],[48,48]);self.assertEqual(report[1]['cuts'],[0,16]);self.assertEqual(report[0]['cuts'],[0])
    def test_actual_native_bake_reference(self):
        a,c,s=fixture('reference');p,r=atelier.compile_score(s,c,a);report=atelier.native_bake(self.d,p,c);self.assertEqual([x['frames'] for x in report],[60,60])
    def test_apply_and_verify_protects_cuts(self):
        ctx=atelier.source_context(self.d,self.ctx['clock'],catalog=self.ctx['catalog']);self.score['source_token']=ctx['source_token']
        with patch.object(atelier.inventory,'catalog',return_value=self.ctx['catalog']):atelier.apply(self.d,score=self.score,clock=self.ctx['clock'])
        self.assertEqual(len(atelier.verify(self.d,self.ctx['clock'])['shots']),3);p=read(self.d/'plan.json');p['beats'][1]['shots'][1]['at']=.2;write(self.d/'plan.json',p)
        with self.assertRaisesRegex(ValueError,'creative shots changed'):atelier.verify(self.d,self.ctx['clock'])
    def test_failed_native_bake_preserves_plan(self):
        self.score['source_token']=atelier.source_context(self.d,self.ctx['clock'],catalog=self.ctx['catalog'])['source_token'];h=digest(self.d/'plan.json')
        with patch.object(atelier.inventory,'catalog',return_value=self.ctx['catalog']),patch.object(atelier,'native_bake',side_effect=ValueError('fixture native rejection')):
            with self.assertRaises(ValueError):atelier.apply(self.d,score=self.score,clock=self.ctx['clock'])
        self.assertEqual(digest(self.d/'plan.json'),h);self.assertFalse((self.d/'creative_direction.json').exists())
    def test_model_path_authorization(self):
        with self.assertRaisesRegex(ValueError,'authorization'):atelier.model_score(self.d,self.ctx,'https://example.invalid','test',allow_external=False)
    def test_model_uses_existing_endpoint_contract(self):
        from director_engine import planner
        with patch.object(planner,'request_model',return_value=self.score) as req:
            result=atelier.model_score(self.d,self.ctx,'https://example.invalid','test',allow_external=True);self.assertEqual(result,self.score);self.assertIn('Cinematic',req.call_args.args[3][0]['content'].replace('native Roblox Reference Studio','Cinematic Atelier'))
    def test_scoped_revision(self):
        self.score['source_token']=atelier.source_context(self.d,self.ctx['clock'],catalog=self.ctx['catalog'])['source_token']
        with patch.object(atelier.inventory,'catalog',return_value=self.ctx['catalog']):
            atelier.apply(self.d,score=self.score,clock=self.ctx['clock']);s=copy.deepcopy(self.score);s['beats'][1]['performance']='A deliberate slower head turn.';atelier.apply(self.d,score=s,clock=self.ctx['clock'],revise=[1]);self.assertEqual(atelier.verify(self.d,self.ctx['clock'])['revision']['beats'],[1]);s['beats'][0]['intent']='Unapproved change'
            with self.assertRaisesRegex(ValueError,'outside its scope'):atelier.apply(self.d,score=s,clock=self.ctx['clock'],revise=[1])


class GraphTests(unittest.TestCase):
    def test_creative_graph_after_clock(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t)
            for n in ('s.txt','a.wav','t.json','score.json'):(p/n).write_text('fixture')
            d={'schema':coordination.SCHEMA,'project':'creative_test','mode':'script','source':'s.txt','direction':{'kind':'creative','score':'score.json'},'voice':{'kind':'prepared','audio':'a.wav','timings':'t.json'},'deliverable':'preview'}
            graph=coordination.compile_recipe(d,p);ids=[x['id'] for x in graph['tasks']];self.assertLess(ids.index('clock'),ids.index('creative_direction'));self.assertLess(ids.index('creative_direction'),ids.index('direction_review'));self.assertEqual(ids[-1],'preview')
            d['direction']={'kind':'creative','endpoint':'https://example.invalid','model':'test','allow_external':False};self.assertRaises(ValueError,coordination.compile_recipe,d,p)


class GroupTests(unittest.TestCase):
    def test_group_contiguous_before_clock(self):
        with tempfile.TemporaryDirectory() as t:
            d=Path(t);(d/'script.txt').write_text('She waits. She turns. She smiles.')
            write(d/'plan.json',{'cast':{},'beats':[{'text':x,'set':'baseplate','place':{},'do':[]} for x in ('She waits.','She turns.','She smiles.')]})
            with self.assertRaisesRegex(ValueError,'cover every'):atelier.group_beats(d,[1,1])
            r=atelier.group_beats(d,[2,1]);self.assertEqual(r['grouped_beats'],2);self.assertEqual(read(d/'plan.json')['beats'][0]['text'],'She waits. She turns.')
            write(d/'timings.json',{});self.assertRaisesRegex(ValueError,'before its clock',atelier.group_beats,d,[2])



@unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'),'FFmpeg required')
class EditorialTests(unittest.TestCase):
    def test_real_encoded_fade_audio_and_frame_clock(self):
        import cv2,numpy as np
        from reference_engine.render import audio_hash
        with tempfile.TemporaryDirectory() as t:
            p=Path(t)/'fixture.mp4';run(['ffmpeg','-v','error','-y','-f','lavfi','-i','color=red:s=90x160:r=24:d=1','-f','lavfi','-i','color=blue:s=90x160:r=24:d=1','-f','lavfi','-i','sine=frequency=440:sample_rate=48000:duration=2','-filter_complex_threads','1','-filter_complex','[0:v][1:v]concat=n=2:v=1:a=0[v]','-map','[v]','-map','2:a:0','-c:v','libx264','-threads','1','-pix_fmt','yuv420p','-c:a','aac',p]);h=audio_hash(p);r=editorial.finish(p,{'fps':24,'total_frames':48},[{'frame':24,'kind':'fade_black','out_frames':5,'in_frames':5,'reason':'test'}]);self.assertEqual(r['frames'],48);self.assertEqual(audio_hash(p),h)
            cap=cv2.VideoCapture(str(p));frames=[]
            while True:
                ok,f=cap.read()
                if not ok:break
                frames.append(f)
            cap.release();self.assertEqual(len(frames),48);self.assertLess(float(frames[23].mean()),5);self.assertLess(float(frames[24].mean()),5);self.assertGreater(float(frames[0].mean()),60);self.assertGreater(float(frames[-1].mean()),60)
    def test_integrated_production_render_and_review(self):
        import os,sys
        if os.name!='posix':self.skipTest('POSIX executable test double')
        name='test_creative_native_workflow';d=B/'clips'/name;self.assertFalse(d.exists());self.addCleanup(shutil.rmtree,d,True)
        with tempfile.TemporaryDirectory() as t:
            work=Path(t);source=work/'script.txt';source.write_text('Mira waits. She sees the chair.')
            fake=work/'blender-test-double';fake.write_text('#!'+sys.executable+'\n'+"""import sys,json
from pathlib import Path
from PIL import Image,ImageDraw
args=sys.argv
if '--version' in args: print('Blender 5.2.5 (synthetic fixture)');sys.exit(0)
idx=args.index('--');b=json.loads(Path(args[idx+1]).read_text());f=Path(args[idx+2]);f.mkdir(parents=True,exist_ok=True);res=list(map(int,args[args.index('--res')+1].split('x')))
for i in range(len(b['frames'])):
    im=Image.new('RGB',tuple(res),(40,70,120));ImageDraw.Draw(im).rectangle((res[0]//4,res[1]//4,3*res[0]//4,3*res[1]//4),fill=(220,150,80));im.save(f/f'{i+1:04d}.png')
(f.parent/'cinematic_render_report.json').write_text(json.dumps({'vignette':0,'standin':True}))
print('RENDERED')
""");fake.chmod(0o755)
            workflow.initialize(name,'script',source)
            run(['ffmpeg','-v','error','-y','-f','lavfi','-i','sine=frequency=440:sample_rate=48000:duration=4',d/'audio/vo.wav'])
            write(d/'timings.json',{'words':['Mira','waits.','She','sees','the','chair.'],'times':[[0,.6],[.7,1.3],[2,2.3],[2.4,2.7],[2.8,3],[3.1,3.8]],'duration':4})
            write(d/'cinematic.json',{'version':1,'defaults':{'profile':'standard','preview_resolution':'90x160','final_resolution':'90x160'},'shots':{}})
            orig,ctx,score=fixture();score['source_token']=atelier.source_context(d,catalog=ctx['catalog'])['source_token'];score['beats'][1]['shots'][0]['transition']={'kind':'fade_black','reason':'Synthetic time passage','out_frames':4,'in_frames':4}
            score['beats'][1]['native']['props']=[{'name':'chair','pos':[3,0,0],'size':[1,1,1]}];score['beats'][1]['shots'][1]['camera']['on']='prop:chair';score['sound_design']={'music':'none','foley':'authored_only','ambience':False,'captions':'none'}
            score['beats'][1]['native']['sound_cues']=[{'frame':7,'name':'wood_knock','gain':.1,'reason':'Synthetic cue'}]
            with patch.object(atelier.inventory,'catalog',return_value=ctx['catalog']):atelier.apply(d,score=score)
            p=read(d/'plan.json')
            for b in p['beats']:b['review']={'visual':True,'notes':'Synthetic renderer fixture, not actual creative acceptance'}
            write(d/'plan.json',p)
            with patch.dict(os.environ,{'BLENDER':str(fake)}):
                for q in ('preview','final'):
                    with self.assertRaises(ValueError):workflow.render(d,q)
                rp=d/'test_review.json';write(rp,{'approved':True,'reviewer':'fixture'})
                for fn in (workflow.approve,workflow.release):
                    with self.assertRaises(ValueError):fn(d,rp)
                self.assertFalse((d/'release.json').exists())
    def test_white_fade_30fps(self):
        import cv2
        from reference_engine.render import audio_hash
        with tempfile.TemporaryDirectory() as t:
            p=Path(t)/'fixture.mp4';run(['ffmpeg','-v','error','-y','-f','lavfi','-i','color=green:s=90x160:r=30:d=2','-f','lavfi','-i','sine=frequency=440:sample_rate=48000:duration=2','-c:v','libx264','-threads','1','-pix_fmt','yuv420p','-c:a','aac',p]);h=audio_hash(p);r=editorial.finish(p,{'fps':30,'total_frames':60},[{'frame':30,'kind':'fade_white','out_frames':4,'in_frames':4,'reason':'test'}]);self.assertEqual(r['frames'],60);self.assertEqual(audio_hash(p),h)
            cap=cv2.VideoCapture(str(p));cap.set(cv2.CAP_PROP_POS_FRAMES,29);ok,f=cap.read();cap.release();self.assertTrue(ok);self.assertGreater(float(f.mean()),245)
    def test_hard_cut_no_reencode(self):
        self.assertIsNone(editorial.finish('unused.mp4',{'fps':24,'total_frames':24},[]))

if __name__=='__main__':unittest.main()
