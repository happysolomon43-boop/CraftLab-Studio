import copy, json, tempfile, unittest, subprocess, sys
from pathlib import Path
from unittest.mock import patch
from reference_engine.common import ROOT, write, digest
from production_engine import kernel as k, kernel_graph as graph, workflow


def fixture(root, mode='script'):
    root=Path(root);(root/'source.txt').write_text('He opens the chest.');src={'id':'source','role':'primary','path':'source.txt','sha256':digest(root/'source.txt')}
    auth={'mode':mode,'sources':[src],'scope':'Fixture only; not native acceptance','rights':'Authored fixture','clock':{'fps_num':30,'fps_den':1,'frames':120}}
    if mode=='hybrid':
        (root/'reference.mp4').write_bytes(b'fixture visual evidence');auth['sources'].append({'id':'ref','role':'visual_reference','path':'reference.mp4','sha256':digest(root/'reference.mp4')})
    req=[];obs=[];prev=None
    for i,p in enumerate(k.PASSES):
        if p in ('engineer','manufacture','integrate','realize'):continue
        rid='r_'+p;req.append({'id':rid,'kind':'technical','description':p,'mandatory':True,'basis':'authored','source_ids':[]});name='t_'+p;obs.append({'id':name,'requirement':rid,'pass':p,'depends_on':[],'inputs':[],'checks':[{'id':'result','kind':'nonempty_file','path':name+'.txt'}]});(root/(name+'.txt')).write_text(p)
    req.append({'id':'chest','kind':'geometry','description':'Chest fixture with complete lifecycle','mandatory':True,'basis':'stated','source_ids':['source'],'subject':'chest','interval':[0,120]})
    for m,p in k.MATURITY_PASS.items():
        name='m'+str(m);file=name+'.json';write(root/file,{'value':m});edges=[] if prev is None else [{'producer':prev,'kind':'dimension','interface':'stage_value','check':'value','expected':m-1,'tolerance':0}]
        obs.append({'id':name,'requirement':'chest','pass':p,'maturity':m,'depends_on':edges,'inputs':[] if prev is None else [prev+'.json'],'checks':[{'id':'value','kind':'json_equals','path':file,'key':['value'],'expected':m}]});prev=name
    return {'schema':k.SCHEMA,'authority':auth,'subjects':[{'id':'chest','kind':'prop','description':'Articulated chest fixture'}],'requirements':req,'obligations':obs}


class ContractTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name);self.doc=fixture(self.root)
    def ob(self,name):return next(o for o in self.doc['obligations'] if o['id']==name)
    def test_valid_contract(self):
        g=k.validate_contract(self.doc);self.assertEqual(len(g['mandatory']),12);self.assertEqual(g['dependencies']['m7'],['m6'])
    def test_all_modes(self):
        for mode in ('reference','script','hybrid'):k.validate_contract(fixture(self.root,mode))
    def test_empty_requirements_rejected(self):
        self.doc['requirements']=[];self.assertRaises(ValueError,k.validate_contract,self.doc)
    def test_missing_pass_rejected(self):
        self.doc['obligations']=[o for o in self.doc['obligations'] if o['pass']!='elevate'];self.assertRaises(ValueError,k.validate_contract,self.doc)
    def test_missing_maturity_rejected(self):
        self.ob('m5').pop('maturity');self.assertRaises(ValueError,k.validate_contract,self.doc)
    def test_wrong_maturity_pass(self):
        self.ob('m5')['pass']='engineer';self.assertRaises(ValueError,k.validate_contract,self.doc)
    def test_missing_previous_maturity(self):
        self.ob('m3')['depends_on']=[];self.assertRaises(ValueError,k.validate_contract,self.doc)
    def test_untyped_interface_rejected(self):
        self.ob('m3')['depends_on'][0].pop('check');self.assertRaises(ValueError,k.validate_contract,self.doc)
    def test_missing_producer_check(self):
        self.ob('m3')['depends_on'][0]['check']='absent';self.assertRaises(ValueError,k.validate_contract,self.doc)
    def test_unknown_producer(self):
        self.ob('m3')['depends_on'][0]['producer']='missing';self.assertRaises(ValueError,k.validate_contract,self.doc)
    def test_later_pass_dependency(self):
        self.ob('t_understand')['depends_on']=[{'producer':'m7','kind':'constraint','interface':'x'}];self.assertRaises(ValueError,k.validate_contract,self.doc)
    def test_cycle_same_pass(self):
        self.ob('m2')['depends_on'].append({'producer':'m3','kind':'constraint','interface':'x'});self.assertRaisesRegex(ValueError,'cycle',k.validate_contract,self.doc)
    def test_bad_interval(self):
        self.doc['requirements'][-1]['interval']=[0,121];self.assertRaises(ValueError,k.validate_contract,self.doc)
    def test_path_traversal(self):
        for name in ('../bad','/bad','x/../../bad','x\\bad','unified_kernel/state.json','x//bad'):
            self.ob('m0')['checks'][0]['path']=name;self.assertRaises(ValueError,k.validate_contract,self.doc)
    def test_duplicate_producer(self):
        self.ob('m3')['checks'][0]['path']='m2.json';self.assertRaisesRegex(ValueError,'Multiple producers',k.validate_contract,self.doc)
    def test_undeclared_producer_dependency(self):
        self.ob('m0')['inputs']=['t_understand.txt'];self.assertRaisesRegex(ValueError,'explicit producer',k.validate_contract,self.doc)
    def test_protected_source_output(self):
        self.ob('m0')['checks'][0]['path']='source.txt';self.assertRaises(ValueError,k.validate_contract,self.doc)
    def test_no_receipt_only_verifier(self):
        self.ob('m0')['checks'][0]['kind']='agent_says_ok';self.assertRaises(ValueError,k.validate_contract,self.doc)
    def test_duplicate_keys_nonfinite(self):
        p=self.root/'bad.json'
        for raw in ('{"a":1,"a":2}','{"a":NaN}'):
            p.write_text(raw);self.assertRaises(ValueError,k.read,p)
    def test_optional_dependency_mandatory(self):
        self.doc['requirements'].append({'id':'opt','kind':'technical','description':'Required dependency','mandatory':False,'basis':'authored','source_ids':[]});self.doc['obligations'].append({'id':'opt','requirement':'opt','pass':'understand','depends_on':[],'inputs':[],'checks':[{'id':'x','kind':'nonempty_file','path':'opt.txt'}]});self.ob('t_understand')['depends_on']=[{'producer':'opt','kind':'constraint','interface':'x'}];self.assertIn('opt',k.validate_contract(self.doc)['mandatory'])
    def test_unknown_source_reference(self):
        self.doc['requirements'][-1]['source_ids']=['missing'];self.assertRaises(ValueError,k.validate_contract,self.doc)
    def test_unresolved_observed(self):
        self.doc['requirements'][-1]['source_ids']=[];self.assertRaises(ValueError,k.validate_contract,self.doc)


class StateTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name);self.doc=fixture(self.root);k.initialize(self.root,self.doc)
    def view(self):return k.status(self.root)
    def run_task(self,name):return k.verify_task(self.root,name,self.view()['generation'])
    def until(self,name):
        for _ in range(20):
            v=self.view();self.assertTrue(v['ready']);t=v['ready'][0];self.run_task(t)
            if t==name:return
        self.fail('Not reached')
    def complete(self):self.until('t_accept');return self.view()
    def test_gate_progression(self):
        self.assertEqual(self.view()['ready'],['t_understand']);self.until('m5');v=self.view();self.assertEqual(v['subject_maturity']['chest'],5);self.assertEqual(v['current_pass'],'integrate');self.assertFalse(v['gates']['integrate']);self.assertFalse(v['release_authorized'])
    def test_complete_foundation_never_release(self):
        v=self.complete();self.assertTrue(v['foundation_contract_verified']);self.assertEqual(v['subject_maturity']['chest'],7);self.assertIsNone(v['current_pass']);self.assertFalse(v['release_authorized'])
    def test_no_skipping(self):self.assertRaisesRegex(ValueError,'not ready',self.run_task,'m5')
    def test_stale_generation(self):
        n=self.view()['generation'];self.run_task('t_understand');self.assertRaisesRegex(ValueError,'Stale generation',k.verify_task,self.root,'t_previsualize',n)
    def test_source_tamper_all_blocked(self):
        self.complete();(self.root/'source.txt').write_text('Changed source');v=self.view();self.assertIn('Protected source changed',v['authority_error']);self.assertFalse(v['foundation_contract_verified']);self.assertEqual(set(v['tasks'].values()),{'blocked'})
    def test_artifact_invalidation_preserves_unaffected(self):
        self.complete();write(self.root/'m3.json',{'value':99});v=self.view();self.assertEqual(v['tasks']['m2'],'verified');self.assertEqual(v['tasks']['m3'],'stale');self.assertEqual(v['tasks']['m7'],'stale');self.assertEqual(v['tasks']['t_understand'],'verified');self.assertEqual(v['current_pass'],'manufacture');self.assertEqual(v['subject_maturity']['chest'],2)
    def test_input_change_without_producer(self):
        d=copy.deepcopy(self.doc);o=next(x for x in d['obligations'] if x['id']=='m0');o['inputs']=['design.txt'];(self.root/'design.txt').write_text('old');k.amend(self.root,d,self.view()['generation'],'new design');self.until('m0');(self.root/'design.txt').write_text('new');self.assertEqual(self.view()['tasks']['m0'],'stale')
    def test_snapshot_corruption(self):
        self.run_task('t_understand');h=digest(self.root/'t_understand.txt');(self.root/k.STORE/'artifacts'/h).write_bytes(b'corrupt');self.assertEqual(self.view()['tasks']['t_understand'],'stale')
    def test_input_snapshot_corruption(self):
        d=copy.deepcopy(self.doc);next(x for x in d['obligations'] if x['id']=='m0')['inputs']=['design.txt'];(self.root/'design.txt').write_text('design');k.amend(self.root,d,self.view()['generation'],'new input');self.until('m0');(self.root/k.STORE/'artifacts'/digest(self.root/'design.txt')).unlink();self.assertEqual(self.view()['tasks']['m0'],'stale')
    def test_failure_retry(self):
        self.until('m2');write(self.root/'m3.json',{'value':99});self.assertRaisesRegex(ValueError,'JSON value mismatch',self.run_task,'m3');self.assertEqual(self.view()['tasks']['m3'],'failed');write(self.root/'m3.json',{'value':3});self.run_task('m3');self.assertEqual(self.view()['tasks']['m3'],'verified')
    def test_interface_expected_failure(self):
        d=copy.deepcopy(self.doc);next(o for o in d['obligations'] if o['id']=='m1')['depends_on'][0]['expected']=50;k.amend(self.root,d,self.view()['generation'],'test conflicting interface');self.until('m0');self.assertRaisesRegex(ValueError,'outside tolerance',self.run_task,'m1');self.assertFalse(self.view()['gates']['manufacture'])
    def test_block_unblock(self):
        self.until('m0');k.block(self.root,'m1',self.view()['generation'],'Native evidence unavailable');v=self.view();self.assertEqual(v['tasks']['m1'],'blocked');self.assertNotIn('m1',v['ready']);self.assertFalse(v['gates']['manufacture']);k.unblock(self.root,'m1',v['generation'],'Fixture is available');self.run_task('m1')
    def test_amend_scoped_invalidation(self):
        self.complete();old=k.load(self.root)[0]['receipts']['m2'];d=copy.deepcopy(self.doc);next(o for o in d['obligations'] if o['id']=='m3')['checks'][0]['expected']=9;write(self.root/'m3.json',{'value':9});v=k.amend(self.root,d,self.view()['generation'],'revise refinement');self.assertEqual(v['tasks']['m2'],'verified');self.assertEqual(k.load(self.root)[0]['receipts']['m2'],old);self.assertEqual(v['subject_maturity']['chest'],2);s=k.load(self.root)[0];self.assertIn('m3',s['history'][-1]['previous_receipts']);self.assertIn('m7',s['history'][-1]['invalidated']);self.assertNotIn('t_understand',s['history'][-1]['invalidated'])
    def test_mandatory_requirement_not_removed(self):
        d=copy.deepcopy(self.doc);d['requirements'][-1]['mandatory']=False;self.assertRaises(ValueError,k.amend,self.root,d,self.view()['generation'],'shortcut')
    def test_authority_not_changed(self):
        d=copy.deepcopy(self.doc);d['authority']['clock']['frames']=121;self.assertRaisesRegex(ValueError,'Protected authority',k.amend,self.root,d,self.view()['generation'],'change clock')
    def test_candidate_preserved(self):
        self.until('m3');old=digest(self.root/'m3.json');d=copy.deepcopy(self.doc);next(o for o in d['obligations'] if o['id']=='m3')['checks'][0]['expected']=9;k.amend(self.root,d,self.view()['generation'],'new candidate');write(self.root/'m3.json',{'value':9});self.run_task('m3');self.assertEqual(digest(self.root/k.STORE/'artifacts'/old),old)
    def test_interrupted_operation_recovery(self):
        with patch.object(k,'snapshot',side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):self.run_task('t_understand')
        v=self.view();self.assertEqual(v['active'],'t_understand');self.assertFalse(v['ready']);self.assertRaises(ValueError,k.recover,self.root,v['generation']);k.recover(self.root,v['generation'],True);self.run_task('t_understand')
    def test_locked_project(self):
        with workflow.lock(self.root):self.assertRaisesRegex(ValueError,'locked',self.run_task,'t_understand')
    def test_enroll_twice(self):self.assertRaises(ValueError,k.initialize,self.root,self.doc)
    def test_source_symlink(self):
        original=self.root/'source.txt';other=self.root/'other';original.rename(other);original.symlink_to(other);self.assertIn('Linked artifact',self.view()['authority_error'])
    def test_forged_receipt_rejected(self):
        self.run_task('t_understand');s=k.load(self.root)[0];s['receipts']['t_understand']['artifacts']['t_understand.txt']='0'*64;write(k.state_path(self.root),s);self.assertEqual(self.view()['tasks']['t_understand'],'stale')
    def test_legacy_validate_no_pass_and_promotion_disabled(self):
        self.assertFalse(workflow.validate(self.root)['release_authorized']);self.assertRaisesRegex(ValueError,'compiled production design',workflow.verify,self.root);review=self.root/'review.json';write(review,{});self.assertRaisesRegex(ValueError,'compiled production design',workflow.approve,self.root,review);self.assertRaisesRegex(ValueError,'compiled production design',workflow.release,self.root,review)
    def test_source_metadata_mismatch(self):
        write(self.root/'production.json',{'schema':1,'mode':'script','source_sha256':'0'*64});self.assertIn('Authority does not match',self.view()['authority_error'])
    def test_status_contract_hash_mismatch(self):
        s=k.load(self.root)[0];s['contract']['authority']['scope']='tampered';write(k.state_path(self.root),s);self.assertRaisesRegex(ValueError,'fingerprint',k.status,self.root)
    def test_atomic_initialization_failure(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);doc=fixture(root)
            # Simulate failure only for kernel state, not the existing Studio lock owner.
            original=k.write
            def fail(path,obj):
                if Path(path).name=='state.json':raise OSError('test write failure')
                return original(path,obj)
            with patch.object(k,'write',side_effect=fail):self.assertRaises(OSError,k.initialize,root,doc)
            self.assertFalse(k.enrolled(root));k.initialize(root,doc)



class NativeAuthorityTests(unittest.TestCase):
    def prepared(self,root,mode='script'):
        doc=fixture(root,mode);h=digest(root/'source.txt')
        meta={'schema':1,'mode':mode,'source_sha256':h}
        if mode=='reference':
            (root/'native_source.mp4').write_bytes((root/'source.txt').read_bytes());write(root/'reference.json',{'sha256':h,'reference':'native_source.mp4','fps':30,'total_frames':120,'shots':[]})
        else:
            (root/'original_script.txt').write_bytes((root/'source.txt').read_bytes());(root/'script.txt').write_bytes((root/'source.txt').read_bytes())
        write(root/'production.json',meta);return doc
    def test_native_script_copy_cannot_hide_original_change(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);doc=self.prepared(root);k.initialize(root,doc);(root/'original_script.txt').write_text('Different');self.assertIn('Actual native original script changed',k.status(root)['authority_error'])
    def test_native_metadata_removal(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);doc=self.prepared(root);k.initialize(root,doc);(root/'production.json').unlink();self.assertIn('Missing/empty artifact',k.status(root)['authority_error'])
    def test_reference_clock_mismatch(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);doc=self.prepared(root,'reference');doc['authority']['clock']['frames']=121;self.assertRaisesRegex(ValueError,'Reference clock',k.initialize,root,doc)
    def test_protected_reference_metadata(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);doc=self.prepared(root,'reference');k.initialize(root,doc);m=k.read(root/'reference.json');m['shots']=[{'id':'changed'}];write(root/'reference.json',m);self.assertIn('Protected reference analysis metadata changed',k.status(root)['authority_error'])
    def test_cli_end_to_end(self):
        import uuid,shutil
        name='kernel_test_'+uuid.uuid4().hex[:12];root=ROOT/'bounce/clips'/name;root.mkdir();self.addCleanup(shutil.rmtree,root,True);doc=self.prepared(root);write(root/'contract.json',doc)
        def cli(*args):
            result=subprocess.run([sys.executable,str(ROOT/'production_studio.py'),*args],capture_output=True,text=True);self.assertEqual(result.returncode,0,result.stderr);return json.loads(result.stdout)
        result=subprocess.run([sys.executable,str(ROOT/'production_studio.py'),'init',name,str(root/'contract.json')],capture_output=True,text=True);self.assertNotEqual(result.returncode,0);k.initialize(root,doc);self.assertEqual(cli('project','status',name)['workflow']['stage'],'understand');self.assertFalse(cli('plan','validate',name)['release_authorized']);result=subprocess.run([sys.executable,str(ROOT/'production_studio.py'),'verify-task',name,'t_understand','--generation','1'],capture_output=True,text=True);self.assertNotEqual(result.returncode,0)

class SchedulerTests(unittest.TestCase):
    def test_stable_topology(self):self.assertEqual(graph.order({'b':['a'],'a':[],'c':[]}),['a','b','c'])
    def test_ready_parallel(self):self.assertEqual(graph.ready_tasks({'b':['a'],'a':[],'c':[]},[]),['a','c'])
    def test_cycle(self):self.assertRaises(ValueError,graph.order,{'a':['b'],'b':['a']})
    def test_unknown(self):self.assertRaises(ValueError,graph.order,{'a':['x']})
    def test_duplicate(self):self.assertRaises(ValueError,graph.order,{'a':[],'b':['a','a']})
    def test_inconsistent_completed(self):self.assertRaises(ValueError,graph.ready_tasks,{'a':[],'b':['a']},['b'])
    def test_descendants(self):self.assertEqual(graph.descendants({'a':[],'b':['a'],'c':[],'d':['b']},{'a'}),{'a','b','d'})
    def test_cli_help(self):
        r=subprocess.run([sys.executable,str(ROOT/'production_studio.py'),'--help'],capture_output=True,text=True);self.assertEqual(r.returncode,0)
        for verb in ('project','intake','plan','verify','release'):
            self.assertIn(verb,r.stdout)
        self.assertNotIn('{kernel,',r.stdout)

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
