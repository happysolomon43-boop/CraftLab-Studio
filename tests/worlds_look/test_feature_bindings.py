import copy, math, tempfile, unittest, concurrent.futures
from pathlib import Path
from unittest.mock import patch
from reference_engine.common import ROOT, read, write, digest
from visual_asset_engine.modeling import sculpt
from physics_engine import assets, raincloud, runtime
from director_engine.creative import atelier, requirements
from tests.editorial_audio.test_creative import fixture
from world_engine.generate import recipe
from world_engine.layout import route
from blender_runtime import require_version, source_info

class FeatureBindingTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name);self.lib=self.root/'library'
        p=patch.object(assets,'LIB',self.lib);p.start();self.addCleanup(p.stop)
        self.spec=read(ROOT/'examples/authoring/sculpt_prop.json');self.path=self.root/'recipe.json';write(self.path,self.spec)

    def test_source_baseline(self):
        info=source_info()
        self.assertEqual(info.get('version',info.get('pinned_version')),[5,2,5])
        self.assertEqual(require_version((5,0,0)),(5,0,0))
        with self.assertRaises(ValueError):require_version((4,9,9))

    def test_existing_asset_binding_before_sculpt(self):
        assets.register(ROOT/'examples/physics/planter.obj','existing_v1','CC0','local','test')
        dep=requirements.revision('prop','existing_v1')
        for mode in ('script','hybrid','reference'):
            orig,ctx,score=fixture('reference' if mode=='reference' else 'script');ctx['mode']=mode
            ctx['catalog'].append({'kind':'prop','id':'existing_v1'})
            score['beats'][1]['native']['props']=[{'name':'test_object','prop':'existing_v1','pos':[3,0,0]}]
            a=ctx['clock']['segments'][1]['start_frame'];score['requirements']=[{'id':'existing_feature','description':'Named prop','status':'resolved','asset_kind':'prop','asset_id':'existing_v1','instance':'test_object','start_frame':a,'end_frame':a+2,'revision':dep['revision'],'capabilities':[]}]
            plan,doc=atelier.compile_score(score,ctx,orig);self.assertEqual(doc['requirement_bindings'][0]['dependency'],dep)
            score['requirements'][0]['instance']='wrong_object'
            with self.assertRaisesRegex(ValueError,'incorrect or missing'):atelier.compile_score(score,ctx,orig)
            score['requirements'][0]['instance']='test_object';score['requirements'][0]['revision']='stale'
            with self.assertRaisesRegex(ValueError,'revision mismatch'):atelier.compile_score(score,ctx,orig)
            score['requirements'][0]['status']='unresolved'
            with self.assertRaisesRegex(ValueError,'unresolved'):atelier.compile_score(score,ctx,orig)

    def test_sculpt_real_geometry_mask_and_symmetry(self):
        vertices=[[-1,0,0],[1,0,0],[0,0,0],[1,1,0]]
        out=sculpt.brush(vertices,[1,0,0],[0,0,1],1,1,mask=[0,0,0,1],symmetry='x')
        self.assertEqual(out,[[-1.,0.,.1],[1.,0.,.1],[0.,0.,0.],[1.,1.,0.]])
        negative=sculpt.brush(vertices,[1,0,0],[0,0,1],1,-1,symmetry='x');self.assertEqual(negative[1][2],-.1)
        self.assertEqual(out,sculpt.brush(vertices,[1,0,0],[0,0,1],1,1,mask=[0,0,0,1],symmetry='x'))
        p=sculpt.publish(self.path);d,_=assets.get(p['asset']);e=read(d/'sculpt_evidence.json');self.assertGreater(e['changed_vertices'],0);self.assertTrue(e['topology_preserved']);self.assertIn('custom_sculpted_geometry',requirements.revision('prop',p['asset'])['capabilities'])

    def test_publication_failure_and_concurrency(self):
        bad=copy.deepcopy(self.spec);bad['strokes'][0]['strength']=0;write(self.path,bad)
        with self.assertRaises(ValueError):sculpt.publish(self.path)
        self.assertFalse((self.lib/self.spec['asset']).exists());write(self.path,self.spec)
        def attempt(_):
            try:return sculpt.publish(self.path)['asset']
            except ValueError:return 'rejected'
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:res=list(pool.map(attempt,range(2)))
        self.assertEqual(sorted(res),[self.spec['asset'],'rejected']);assets.get(self.spec['asset']);self.assertFalse(any(p.name.startswith('.') for p in self.lib.iterdir()))
        d,_=assets.get(self.spec['asset']);before=digest(d/'manifest.json');r=copy.deepcopy(self.spec);r.update(asset='core_sculpt_prop_v2',revision=2,base_asset=self.spec['asset'],vertices=read(d/'sculpt_geometry.json')['vertices']);write(self.path,r);sculpt.publish(self.path);self.assertEqual(before,digest(d/'manifest.json'))

    def test_environment_traversal(self):
        spec=read(ROOT/'examples/authoring/beta_street.json');r=recipe(spec);p=route(r,[0,-8],[0,8]);self.assertGreaterEqual(p['distance'],16);self.assertTrue(any(o.get('color')=='#b55345' for o in r['objects']))

    def test_effect_cross_cut_and_isolation(self):
        orig,ctx,score=fixture();spec={'id':'hero_cloud','kind':'raincloud','start_frame':12,'end_frame':84,'anchor':{'space':'actor','actor':'mira'},'offset':[0,0,8],'seed':7,'count':8};score['timed_effects']=[spec]
        normalized=raincloud.definition(spec,96);score['requirements']=[{'id':'continuing_cloud','description':'Actor anchored cloud','status':'resolved','asset_kind':'effect','asset_id':'raincloud','instance':'hero_cloud','start_frame':12,'end_frame':84,'revision':raincloud.revision(normalized),'capabilities':['actor_anchored_effect']}]
        plan,report=atelier.compile_score(score,ctx,orig);a,b=[runtime.validate(x['physics'],2)['effects'][0] for x in plan['beats']]
        s=raincloud.cloud_state(b,0,[0,0,0]);self.assertEqual(s['global_frame'],48);self.assertAlmostEqual(s['age'],1.5)
        self.assertEqual(raincloud.cloud_state(a,48,[0,0,0]),s);self.assertEqual(raincloud.rain_samples(a,48,[0,0,0]),raincloud.rain_samples(b,0,[0,0,0]));self.assertIsNone(raincloud.cloud_state(b,36,[0,0,0]))
        other=copy.deepcopy(b);other['raincloud']['seed']=8;self.assertNotEqual(raincloud.rain_samples(b,0,[0,0,0]),raincloud.rain_samples(other,0,[0,0,0]))
        self.assertEqual(report['requirement_bindings'][0]['spans'][1]['start_frame'],48)

if __name__=='__main__':unittest.main()
