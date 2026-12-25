"""Production graph, clock, isolation and transactional review contracts."""
import copy,json,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace
from production_engine import coordination as c
from production_engine import coordination_worker as w
from reference_engine.common import read,write,digest

class GraphTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.base=Path(self.temp.name)
        for n in ('script.txt','audio.wav','timings.json','plan.json','reference.mp4','cast.json','motion.json','rig.blend','action.json','world.json','sim.json','dialogue.json'):(self.base/n).write_text('{}')
        write(self.base/'world.json',{'name':'world'})
        self.recipe={'schema':c.SCHEMA,'project':'episode','mode':'script','source':'script.txt','direction':{'kind':'manual','plan':'plan.json'},'voice':{'kind':'prepared','audio':'audio.wav','timings':'timings.json'}}
    def graph(self):return c.compile_recipe(self.recipe,self.base)
    def test_determinism_and_topology(self):
        g=self.graph();self.assertEqual(g,self.graph());seen=set()
        for t in g['tasks']:
            self.assertLessEqual(set(t['depends_on']),seen);seen.add(t['id'])
        self.assertEqual([t['id'] for t in g['tasks'] if t['operation'] in c.GATES],['direction_review','preview_review','final_review'])
    def test_goal_stops_at_right_boundary(self):
        for goal,last in [('validate','direction_review'),('preview','preview'),('final','final'),('release','final_review')]:
            self.recipe['deliverable']=goal;self.assertEqual(self.graph()['tasks'][-1]['id'],last)
    def test_reference_no_voice(self):
        self.recipe.update(mode='reference',source='reference.mp4');self.recipe.pop('voice');ids=[t['id'] for t in self.graph()['tasks']];self.assertIn('reference_brief',ids);self.assertNotIn('voice',ids)
        self.recipe['voice']={'kind':'prepared'}
        with self.assertRaises(ValueError):self.graph()
    def test_hybrid_requires_visual_source(self):
        self.recipe['mode']='hybrid'
        with self.assertRaises(ValueError):self.graph()
        self.recipe['reference']='reference.mp4';self.assertIn('reference_brief',[x['id'] for x in self.graph()['tasks']])
    def test_external_direction_requires_permission(self):
        self.recipe['direction']={'kind':'model','endpoint':'https://example.invalid','model':'test','allow_external':False}
        with self.assertRaises(ValueError):self.graph()
    def test_path_escape(self):
        self.recipe['source']='../script.txt'
        with self.assertRaises(ValueError):self.graph()
    def test_duplicate_performance_rejected(self):
        self.recipe['motion']=[{'kind':'landmarks','file':'motion.json','beat':0,'actor':'hero'}];self.recipe['routes']=[{'world':'world.json','beat':0,'actor':'hero','goal':[2,3]}]
        with self.assertRaisesRegex(ValueError,'Conflicting'):self.graph()
    def test_wardrobe_dependency(self):
        write(self.base/'identity.json',{'kind':'identity','identity':'hero','version':1});write(self.base/'outfit.json',{'kind':'outfit','identity':'hero','version':1,'outfit_name':'winter'})
        self.recipe['characters']=[{'kind':'managed','recipe':'outfit.json'},{'kind':'managed','recipe':'identity.json'}];tasks={t['id']:t for t in self.graph()['tasks']};self.assertIn('character_1',tasks['character_0']['depends_on']);self.assertEqual(tasks['character_0']['params']['asset'],'hero_v1_winter')
    def test_rig_requires_measurements_for_attachment(self):
        self.recipe['rigs']=[{'asset':'rig','collection':'Character','armature':'Armature','license':'CC0','author':'test','source':'test','blend':'rig.blend','action':'action.json','placements':[{'beat':0,'actor':'hero','ground_mesh':True}]}]
        with self.assertRaisesRegex(ValueError,'measurements'):self.graph()
        self.recipe['rigs'][0]['measure']={'head_bone':'Head'};self.assertIn('rig_0',[t['id'] for t in self.graph()['tasks']])
    def test_ordered_fabrications(self):
        from reference_engine.common import ROOT
        write(self.base/'poster.json',read(ROOT/'examples/fabrication/event_poster.json'));write(self.base/'photo.json',read(ROOT/'examples/fabrication/family_portrait.json'));write(self.base/'venue.json',read(ROOT/'examples/world/event_venue.json'))
        self.recipe['fabrications']=[{'kind':'photograph','recipe':'photo.json'},{'kind':'prop','recipe':'poster.json'},{'kind':'world','recipe':'venue.json'}];tasks={t['id']:t for t in self.graph()['tasks']};self.assertIn('fabrication_0',tasks['fabrication_1']['depends_on']);self.assertIn('fabrication_1',tasks['fabrication_2']['depends_on']);self.assertIn('fabrication_2',tasks['direction']['depends_on'])
        self.recipe['fabrications'].append(self.recipe['fabrications'][1]);self.assertRaises(ValueError,self.graph)
    def test_unknown_fields(self):
        self.recipe['shell']='ls'
        with self.assertRaises(ValueError):self.graph()
    def test_nested_image_escape(self):
        write(self.base/'images.json',{'name':'images','images':[{'file':'../outside.png'}]});self.recipe['image_references']=['images.json']
        with self.assertRaises(ValueError):self.graph()

class ClockTests(unittest.TestCase):
    def setUp(self):self.clock={'fps':24,'total_frames':60,'segments':[{'start_frame':0,'end_frame':12},{'start_frame':12,'end_frame':36},{'start_frame':36,'end_frame':60}]}
    def test_simulation_contiguous(self):
        n,ps=w.simulation_schedule({'asset':'cache','placements':[{'beat':0,'name':'box'},{'beat':1,'name':'box'},{'beat':2,'name':'box'}]},self.clock);self.assertEqual(n,60);self.assertEqual([p['start_frame'] for _,p in ps],[0,12,36])
    def test_simulation_cut_requires_offset(self):
        spec={'asset':'cache','placements':[{'beat':0,'name':'box'},{'beat':2,'name':'box'}]}
        with self.assertRaises(ValueError):w.simulation_schedule(spec,self.clock)
        spec['placements'][1]['start_frame']=30;self.assertEqual(w.simulation_schedule(spec,self.clock)[0],54)
    def test_manual_plan_protects_text(self):
        old={'cast':{},'beats':[{'text':'Hello.'}]};new=copy.deepcopy(old);new['beats'][0]['text']='Changed.'
        with self.assertRaises(ValueError):w.source_contract(new,old,'script')
    def test_dialogue_beat_relative(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t);(p/'stem.wav').write_bytes(b'fixture');write(p/'dialogue.json',{'segments':[{'actor':'hero','file':'stem.wav','beat':1,'offset':.25}]});doc,base=w.prepare_dialogue(p/'dialogue.json',p,self.clock);self.assertEqual(doc['duration'],2.5);self.assertEqual(doc['segments'][0]['at'],.75);self.assertEqual((base/'stem_000.wav').read_bytes(),b'fixture')
    def test_dialogue_out_of_range(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t);write(p/'d.json',{'segments':[{'actor':'hero','file':'stem.wav','beat':0,'offset':.5}]})
            with self.assertRaises(ValueError):w.prepare_dialogue(p/'d.json',p,self.clock)

class TransactionTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.job=Path(self.temp.name);self.runtime=self.job/'runtime';self.runtime.mkdir();(self.runtime/'data').write_text('original');(self.job/'inputs').mkdir();(self.job/'inputs'/'input').write_text('source');write(self.job/'recipe.json',{});self.task={'id':'test','operation':'test','params':{},'depends_on':[]};write(self.job/'graph.json',{'project':'episode','mode':'script','tasks':[self.task]});write(self.job/'state.json',{'recipe_sha256':digest(self.job/'recipe.json'),'graph_sha256':digest(self.job/'graph.json'),'inputs_sha256':c.tree(self.job/'inputs'),'runtime_sha256':c.tree(self.runtime),'history':[],'completed':[],'active':None,'status':'ready'})
    def call(self,code=0):
        def child(*a,**kw):(self.runtime/'data').write_text('changed');return SimpleNamespace(returncode=code)
        return child
    def test_commit(self):
        with patch.object(c.subprocess,'run',side_effect=self.call()):result=c.execute(self.job)
        self.assertEqual(result['status'],'completed');self.assertEqual(result['integrity'],'verified');self.assertEqual((self.runtime/'data').read_text(),'changed')
    def test_failure_rolls_back(self):
        with patch.object(c.subprocess,'run',side_effect=self.call(1)):
            with self.assertRaises(ValueError):c.execute(self.job)
        self.assertEqual(c.status(self.job)['status'],'failed');self.assertEqual((self.runtime/'data').read_text(),'original');self.assertFalse((self.job/'rollback').exists())
    def test_recover_interrupted(self):
        import shutil
        shutil.copytree(self.runtime,self.job/'rollback');s=c.state(self.job);s.update(status='running',active='test');write(self.job/'state.json',s);(self.runtime/'data').write_text('partial')
        with self.assertRaises(ValueError):c.recover(self.job)
        self.assertEqual(c.recover(self.job,True)['status'],'ready');self.assertEqual((self.runtime/'data').read_text(),'original')
    def test_external_edit_detected(self):
        (self.runtime/'data').write_text('tamper');self.assertTrue(c.status(self.job)['integrity'].startswith('invalid'))
        with self.assertRaises(ValueError):c.execute(self.job)
    def test_symlink_rollback(self):
        def child(*a,**kw):(self.runtime/'bad').symlink_to(self.runtime/'data');return SimpleNamespace(returncode=0)
        with patch.object(c.subprocess,'run',side_effect=child):
            with self.assertRaises(ValueError):c.execute(self.job)
        self.assertFalse((self.runtime/'bad').exists());self.assertEqual(c.status(self.job)['integrity'],'verified')
    def test_review_hash_is_retained(self):
        review=self.job/'review.json';write(review,{'reviewer':'test'});s=c.state(self.job)
        with patch.object(c.subprocess,'run',side_effect=self.call()):c.transact(self.job,s,self.task,review)
        self.assertEqual(c.state(self.job)['history'][0]['review_sha256'],digest(review));write(review,{});self.assertTrue(c.status(self.job)['integrity'].startswith('invalid'))

    def test_camera_amendment_preserves_pending_gate(self):
        d=self.runtime/'bounce/clips/episode';d.mkdir(parents=True);art=self.runtime/'coordination_artifacts';art.mkdir();write(art/'continuity.json',{});write(d/'plan.json',{'cast':{},'beats':[{'text':'Hi','shots':[{'on':'hero'}]}]})
        t={'id':'direction_review','operation':'direction_review','params':{},'depends_on':[]};write(self.job/'graph.json',{'project':'episode','mode':'script','deliverable':'release','tasks':[t]});s=c.state(self.job);s.update(graph_sha256=digest(self.job/'graph.json'),runtime_sha256=c.tree(self.runtime),status='review_required');write(self.job/'state.json',s)
        before=c.tree(self.runtime)
        with self.assertRaisesRegex(ValueError,'production controller'):c.execute(self.job)
        with self.assertRaisesRegex(ValueError,'production_studio.py revise'):c.amend(self.job,self.job/'camera.json')
        with self.assertRaisesRegex(ValueError,'production controller'):c.submit(self.job,self.job/'review.json')
        self.assertEqual(c.tree(self.runtime),before);self.assertEqual(c.state(self.job)['completed'],[])

    def test_worker_amendment_only_changes_camera(self):
        from unittest.mock import MagicMock
        d=self.runtime/'bounce/clips/episode';d.mkdir(parents=True);art=self.runtime/'coordination_artifacts';art.mkdir();p=d/'plan.json';orig={'cast':{},'beats':[{'text':'Hi','set':'baseplate','place':{},'do':[],'shots':[{'on':'hero'}],'review':{'visual':True,'notes':'old'}}]};write(p,orig);clock={'fps':24,'total_frames':24,'segments':[{'start_frame':0,'end_frame':24}]};write(art/'clock.json',clock);write(art/'environment.json',{});a=self.job/'amend.json';write(a,{'plan_sha256':digest(p),'amendments':[{'beat':0,'shots':[{'on':'hero','size':'close'}]}]});town=MagicMock();town.return_value.setinfo.SETS={}
        with patch.object(w,'ROOT',self.runtime),patch.object(w,'project',return_value=d),patch.object(w,'environment',return_value={}),patch.object(w,'clock',return_value=clock),patch('reference_engine.runtime.town',town):w.run_task({'project':'episode','mode':'script'},self.job/'inputs',{'operation':'amend_direction','id':'amend_direction','params':{}},a)
        new=read(p);self.assertEqual(new['beats'][0]['text'],'Hi');self.assertEqual(new['beats'][0]['set'],'baseplate');self.assertFalse(new['beats'][0]['review']['visual']);self.assertEqual(new['beats'][0]['shots'][0]['size'],'close');self.assertTrue((art/'continuity.json').is_file())

if __name__=='__main__':unittest.main()
