"""Comparative route contract checks. Synthetic views are not artistic evidence."""
import copy,tempfile,unittest,shutil
from pathlib import Path
from unittest.mock import patch
from PIL import Image
from production_engine import design_selection as S, progressive as F, progressive_design as D, kernel as K, progressive_native as N
from director_engine.creative.requirements import revision
from tests_progressive.test_progressive import script_fixture,design,design_selection_fixture,mock_exploration
from reference_engine.common import write


class SelectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        t=tempfile.TemporaryDirectory();cls.addClassCleanup(t.cleanup);cls.base=Path(t.name);script_fixture(cls.base);F.initialize(cls.base,design(D.source(cls.base)))
    def setUp(self):
        mock_exploration(self)
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup);self.root=Path(t.name);shutil.copytree(self.base,self.root,dirs_exist_ok=True);self.s=K.load(self.root)[0];self.r=design_selection_fixture(self.root)
    def check(self):return S.validate(self.root,self.s,self.r)
    def register(self):return S.register(self.root,K.load(self.root)[0]['generation'],self.r)
    def route(self,route='reuse',subject='actor'):return self.r['subjects'][subject]['alternatives'][route]
    def reject(self,msg):
        with self.assertRaisesRegex(ValueError,msg):self.check()
    def test_all_subjects(self):self.assertEqual(set(self.check()),{'stage','actor'})
    def test_pending_template_fails(self):self.r=S.template(self.root);self.reject('nonempty text')
    def test_omitted_subject(self):self.r['subjects'].pop('actor');self.reject('every managed subject')
    def test_omitted_route(self):self.r['subjects']['actor']['alternatives'].pop('construct');self.reject('adaptation and original construction')
    def test_omitted_fact(self):self.route()['fit'].pop('design');self.reject('every requirement')
    def test_unfulfilled_selection(self):self.route()['fit']['design']['status']='deficit';self.reject('unresolved mandatory fit')
    def test_superior_alternative(self):self.route('construct')['comparison']='superior';self.reject('superior or unresolved')
    def test_unresolved_alternative(self):self.route('adapt')['comparison']='unresolved';self.reject('superior or unresolved')
    def test_equivalent_deficit(self):self.route('adapt')['fit']['design']['status']='deficit';self.reject('Equivalent alternative')
    def test_inferior_requires_evidence(self):self.route('construct')['comparison']='inferior';self.reject('comparative visual study')
    def test_fit_layer_accepts_equivalent(self):self.assertFalse(self.route('construct')['views']);self.check()
    def test_distinct_alternatives(self):self.route('construct')['proposal']=self.route('adapt')['proposal'];self.reject('distinct designs')
    def test_missing_inspection(self):self.route()['views']=[];self.reject('Inspect actual reused geometry')
    def test_design_sketch_not_inspection(self):self.route()['views'][0]['kind']='design';self.reject('Inspect actual reused geometry')
    def test_false_registry_revision(self):self.route()['asset']['revision']='0'*64;self.reject('revision changed')
    def test_wrong_selected_asset(self):self.route()['asset'].update(id='dad',revision=revision('character','dad')['revision']);self.reject('bind the selected revision')
    def test_capability_mismatch(self):
        s=copy.deepcopy(self.s);s['contract']['progressive']['design']['instances'][1]['capabilities']=['unavailable_native_capability'];self.s=s;self.r.update(S._identity(s));self.reject('lacks required native capabilities')
    def test_blocked_needs_fact(self):self.route('adapt').update(status='blocked',comparison='blocked',blocker='incompatible');self.reject('actual unresolved design fact')
    def test_blocked_needs_reason_code(self):self.route('adapt').update(status='blocked',comparison='blocked');self.reject('prerequisite category')
    def test_selected_cannot_block(self):self.route().update(status='blocked',comparison='blocked',blocker='rights');self.reject('Exactly one selected')
    def test_corrupt_view(self):
        (self.root/'fixture_actor.png').write_bytes(b'not an image')
        with self.assertRaises(OSError):self.check()
    def test_missing_view(self):self.route()['views'][0]['path']='missing.png';self.reject('Missing/empty artifact')
    def test_path_escape(self):self.route()['views'][0]['path']='../outside.png';self.reject('Unsafe or reserved')
    def test_missing_registration(self):
        with self.assertRaisesRegex(ValueError,'Missing controller-registered design_selection'):S.proof(self.root,self.s)
    def test_register_and_verify(self):
        r=self.register();self.assertIn({'kind':'character','id':'ben'},r['inventory_results']['actor']['exact:ben']);self.assertEqual(len(S.proof(self.root,K.load(self.root)[0])),64)
    def test_image_tamper_stale(self):
        self.register();Image.new('RGB',(8,8),'red').save(self.root/'fixture_actor.png')
        with self.assertRaisesRegex(ValueError,'dependencies changed'):S.proof(self.root,K.load(self.root)[0])
    def test_record_tamper_stale(self):
        self.register();s=K.load(self.root)[0];e=N.last_event(s,'design_selection');write(self.root/e['path'],{'forged':True})
        with self.assertRaisesRegex(ValueError,'changed'):S.proof(self.root,s)
    def test_wrong_generation(self):
        with self.assertRaisesRegex(ValueError,'Stale generation'):S.register(self.root,self.s['generation']+1,self.r)
    def test_revision_reopens_comparison(self):
        self.register();s=K.load(self.root)[0];d=copy.deepcopy(F.policy(s)['design']);d['subjects'][1].update(asset='dad',revision=revision('character','dad')['revision']);F.revise(self.root,s['generation'],d,'Synthetic revised identity treatment, preserving semantic subject')
        with self.assertRaisesRegex(ValueError,'comparison is stale'):S.proof(self.root,K.load(self.root)[0])
    def test_released_immutable(self):
        write(self.root/'release.json',{'fixture':True})
        with self.assertRaisesRegex(ValueError,'Released production is immutable'):self.register()
    def test_discovered_candidate_cannot_be_ignored(self):
        self.route()['asset']=None
        with self.assertRaisesRegex(ValueError,'discovered registry candidate'):S.discover(self.r,S.context(self.s))
    def test_all_kind_contexts_and_occurrences(self):
        s=copy.deepcopy(self.s);d=F.policy(s)['design'];sub=d['subjects'][1];base=d['instances'][1]
        for kind in ('prop','articulated_rig','effect'):
            d['subjects'].append({'id':kind,'kind':kind,'route':'reuse','description':kind+' fixture','asset':'sample','revision':'a'*64});d['instances'].append({**base,'id':kind+'_instance','subject':kind,'instance':kind})
        d['instances'].append({**base,'id':'actor_repeat','instance':'actor_repeat'});ctx=S.context(s)
        self.assertEqual(set(ctx),{'stage','actor','prop','articulated_rig','effect'});self.assertIn('instance:actor_repeat',ctx['actor']['facts'])
    def test_reuse_to_construct_preserves_requirements(self):
        d=copy.deepcopy(F.policy(self.s)['design']);write(self.root/'authored.json',{'fixture':'request path only'});d['subjects'][1].pop('asset');d['subjects'][1].pop('revision');d['subjects'][1].update(route='construct',request='authored.json');F.revise(self.root,self.s['generation'],d,'Replace convenience asset with original design');now=K.load(self.root)[0];self.assertEqual(F.policy(now)['design']['requirements'],F.policy(self.s)['design']['requirements']);self.assertEqual(F.policy(now)['design']['subjects'][1]['route'],'construct')
    def test_engineer_requires_selection(self):
        with patch.object(F,'_previs',return_value=({'interfaces':{}},{'report_sha256':'a'*64})),patch('production_engine.capability_utilization.plan_proof',return_value=({}, {'sha256':'b'*64})):
            with self.assertRaisesRegex(ValueError,'Missing controller-registered design_selection'):F._engineer(self.root,self.s)
        self.register();s=K.load(self.root)[0]
        with patch.object(F,'_previs',return_value=({'interfaces':{}},{'report_sha256':'a'*64})),patch('production_engine.capability_utilization.plan_proof',return_value=({}, {'sha256':'b'*64})):
            self.assertEqual(F._engineer(self.root,s)['design_selection_sha256'],S.proof(self.root,s))
