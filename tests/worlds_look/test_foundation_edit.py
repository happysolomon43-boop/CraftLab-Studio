"""Real CPU geometry execution; no simulated Blender approval."""
import copy, tempfile, shutil, unittest, subprocess, sys
from pathlib import Path
from unittest.mock import patch
import numpy as np
from visual_asset_engine.modeling.sculpt_pipeline import foundation as F
from rigging_engine import surface_fit as S
from character_engine import geometry as G; from roblox_adapter.characters import library as L; from visual_asset_engine.modeling.sculpt_pipeline import body as body_sculpt
from visual_asset_engine.construction.recipe import compile_recipe
from visual_asset_engine.construction import specification
from reference_engine.common import ROOT, read, write, digest


def tetra():
    return {'vertices':[[0,0,0],[1,0,0],[0,1,0],[0,0,1]],'faces':[[0,2,1],[0,1,3],[0,3,2],[1,2,3]],'uvs':[[0,0],[1,0],[0,1],[.5,.5]]}


def recipe():
    return {'schema':'studio-foundation-edit/v1','base':tetra(),'attributes':{'regions':{'tip':[0,0,0,1]},'weights':[{'base':1},{'base':1},{'base':1},{'tip':1}], 'shapes':{'bend':[[0,0,0]]*3+[[0,.1,0]]}},'operations':[{'tool':'subdivide'},{'tool':'move','region':'tip','direction':[0,0,.2],'strength':1}]}


def plane(z):return {'vertices':[[0,0,z],[1,0,z],[0,1,z]],'faces':[[0,1,2]],'uvs':[[0,0],[1,0],[0,1]]}


class FoundationTests(unittest.TestCase):
    def test_real_geometry_and_attribute_transfer(self):
        r=recipe();old=copy.deepcopy(r);out=F.evaluate(r);self.assertEqual(r,old);g=out['geometry'];a=out['attributes'];self.assertEqual(len(g['vertices']),10);self.assertEqual(len(g['faces']),16);self.assertEqual(g['vertices'][3],[0,0,1.2]);self.assertEqual(g['vertices'][0],[0,0,0]);self.assertEqual(g['uvs'][:4],r['base']['uvs']);self.assertTrue(all(abs(sum(w.values())-1)<1e-9 for w in a['weights']));self.assertIn({'base':.5,'tip':.5},a['weights']);self.assertIn([0,.05,0],a['shapes']['bend']);self.assertEqual(out,F.evaluate(r))
    def test_all_brushes_modify_surface(self):
        for tool,extra in [('move',{'direction':[.1,0,0]}),('inflate',{}),('smooth',{}),('flatten',{'normal':[0,0,1]}),('pinch',{}),('crease',{}),('scale',{'factor':[1.2,1,1]})]:
            with self.subTest(tool=tool):
                r=recipe();r['attributes']={};r['operations']=[{'tool':tool,'center':[.2,.2,.2],'radius':2,'strength':.2,**extra}];result=F.evaluate(r);self.assertNotEqual(result['geometry']['vertices'],r['base']['vertices']);self.assertEqual(result['geometry']['faces'],r['base']['faces'])
    def test_empty_or_noop_rejected(self):
        for ops in ([{'tool':'subdivide'}],[{'tool':'move','center':[8,8,8],'radius':.1,'direction':[0,1,0],'strength':1}],[{'tool':'move','region':'tip','direction':[0,0,0],'strength':1}]):
            r=recipe();r['operations']=ops
            with self.assertRaises(ValueError):F.evaluate(r)
    def test_invalid_masks_and_weights(self):
        r=recipe();r['attributes']['regions']['tip']=[1]
        with self.assertRaises(ValueError):F.evaluate(r)
        r=recipe();r['attributes']['weights'][0]={'base':.5}
        with self.assertRaises(ValueError):F.evaluate(r)
    def test_region_from_bounds(self):
        r=recipe();r['attributes']={'regions':{'tip':{'min':[0,0,.8],'max':[1,1,1],'feather':.1}}};r['operations']=r['operations'][1:];g=F.evaluate(r)['geometry'];self.assertEqual(g['vertices'][0],[0,0,0]);self.assertEqual(g['vertices'][3],[0,0,1.2])
    def test_source_geometry_mismatch(self):
        r=recipe();self.assertTrue(F.validate_source(r,r['base']));bad=copy.deepcopy(r['base']);bad['vertices'][3][2]=2
        with self.assertRaisesRegex(ValueError,'exact source'):F.validate_source(r,bad)
    def test_skin_receipt_required_when_source_rig(self):
        from visual_asset_engine.modeling.sculpt_pipeline.rig_contract import evaluate_recipe
        raw=read(ROOT/'examples/authoring/sculpt_creature.json');g,e=evaluate_recipe(raw);doc={'recipe':raw,'evidence':e,'samples':[]};r=recipe();r['base']=g;r['attributes']={'weights':raw['weights'],'shapes':raw['shapes']};self.assertTrue(F.validate_source(r,doc));r['attributes'].pop('shapes')
        with self.assertRaisesRegex(ValueError,'discarded'):F.validate_source(r,doc)
    def test_nearest_triangle_surface_fit(self):
        spec={'schema':'studio-surface-fit/v1','body':plane(0),'garment':plane(-.02),'clearance':.05,'maximum':.2};r=S.fit(spec);self.assertEqual(r['geometry']['vertices'],plane(.05)['vertices']);self.assertEqual(r['evidence']['minimum_sampled_normal_clearance'],.05);self.assertEqual(r['geometry']['uvs'],spec['garment']['uvs']);self.assertEqual(r['evidence']['moved_vertices'],3)
        spec['maximum']=.01
        with self.assertRaisesRegex(ValueError,'displacement'):S.fit(spec)
    def test_avatar_actual_geometry_and_source(self):
        p=L.asset('ben')/'avatar.json';raw=read(p);g=F.avatar_geometry(raw,'Torso',.3);r=recipe();r['base']=g;self.assertTrue(F.validate_source(r,raw,'Torso',.3));self.assertEqual(len(g['vertices']),len(raw['parts']['Torso']['verts']));self.assertGreater(min(v[2] for v in g['vertices']),0)
        with self.assertRaises(ValueError):F.validate_source(r,raw,'Torso',.5)
    def test_actual_body_sculpt_and_pivots(self):
        p=L.asset('ben')/'avatar.json';raw=G.reshape(read(p),G.shape({}));s={'base_sha256':digest(p),'parts':{'Torso':{'regions':{'chest':{'min':[0,.5,0],'max':[1,1,1],'feather':.25}},'operations':[{'tool':'subdivide'},{'tool':'scale','region':'chest','factor':[1.2,1,1.1],'strength':1}]}}};d=body_sculpt.apply(raw,s);a=raw['parts']['Torso'];b=d['parts']['Torso'];self.assertGreater(len(b['verts']),len(a['verts']));self.assertNotEqual(b['verts'][:len(a['verts'])],a['verts']);self.assertEqual(b['pivot'],a['pivot']);self.assertEqual(b['uvs'][:len(a['uvs'])],a['uvs']);self.assertEqual(d['parts']['Head'],raw['parts']['Head']);self.assertEqual(d['root_height'],raw['root_height']);L.safe_mesh(b)
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);shutil.copytree(p.parent,root/'ben');path=root/'recipe.json';write(path,{'kind':'identity','identity':'sculpt_test','base':'ben','body_sculpt':s});
            with patch.object(L,'ASSETS',root):
                dest=L.build(path);self.assertTrue(L.validate_asset(dest.name));self.assertEqual(read(dest/'avatar.json')['parts']['Torso'],b);self.assertEqual(digest(root/'ben'/'avatar.json'),digest(p))
    def test_cli_executes_geometry(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);p=root/'recipe.json';out=root/'result.json';write(p,recipe());subprocess.run([sys.executable,str(ROOT/'visual_asset_studio.py'),'foundation-edit',str(p),str(out)],check=True,capture_output=True);self.assertEqual(read(out),F.evaluate(recipe()))


class ManagedFoundationTests(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup);self.root=Path(t.name);self.r=recipe();write(self.root/'edit.json',self.r);write(self.root/'base.json',self.r['base'])
        self.scene={'schema':'craft-scene/1','materials':{'skin':{'color':[.4,.5,.6]}},'components':[{'id':'body','kind':'mesh','group':'body','material':'skin','foundation':'edit.json','foundation_source':'base.json','smooth':True}],'cameras':[{'id':'front','position':[3,-5,2],'target':[0,0,.5],'size':[256,256],'projection':'ORTHO'}],'relations':[],'timeline':{'fps':24,'start':1,'end':4},'rigs':[{'id':'actor','mesh':'body','foundation_skin':True,'bones':[{'id':'base','head':[0,0,0],'tail':[0,0,.5],'deform':True},{'id':'tip','parent':'base','head':[0,0,.5],'tail':[0,0,1.2],'deform':True}],'regions':[],'temperature':.1,'samples':[2,3],'rest_frame':1,'limits':{'min_ratio':.5,'max_ratio':2,'rest_tolerance':.001},'keys':{'tip':[{'frame':1,'rotation':[0,0,0]},{'frame':2,'rotation':[0,20,0]}]},'shapes':[{'id':'bend','deltas':[],'keys':[{'frame':1,'value':0},{'frame':2,'value':1}]}]}]}
    def test_managed_compiler_runs_recipe_and_retains_data(self):
        c=compile_recipe(self.root,self.scene);result=F.evaluate(self.r);self.assertEqual(c['components'][0]['vertices'],result['geometry']['vertices']);self.assertEqual(c['edited']['body'],result);self.assertEqual(c['rigs'][0]['explicit_weights'],result['attributes']['weights']);self.assertEqual(c['source'],self.scene);self.assertEqual(c['inputs'],['base.json','edit.json']);self.assertEqual(len(c['rigs'][0]['shapes'][0]['deltas']),4)
    def test_no_discarded_skin(self):
        self.scene['rigs']=[]
        with self.assertRaisesRegex(ValueError,'require a foundation_skin'):compile_recipe(self.root,self.scene)
    def test_no_replaced_source(self):
        bad=copy.deepcopy(self.r['base']);bad['vertices'][3][2]=2;write(self.root/'base.json',bad)
        with self.assertRaisesRegex(ValueError,'exact source'):compile_recipe(self.root,self.scene)
    def test_no_injected_weights(self):
        self.scene['rigs'][0]['explicit_weights']=[{'base':1}]*10
        with self.assertRaisesRegex(ValueError,'compiled'):compile_recipe(self.root,self.scene)
    def test_no_injected_geometry(self):
        self.scene['components'][0]['vertices']=self.r['base']['vertices']
        with self.assertRaisesRegex(ValueError,'owns its topology'):compile_recipe(self.root,self.scene)
    def test_no_stale_shape_delta(self):
        self.scene['rigs'][0]['shapes'][0]['deltas']=[{'vertex':1,'offset':[1,0,0]}]
        with self.assertRaisesRegex(ValueError,'attribute transfer'):compile_recipe(self.root,self.scene)
    def test_surface_fit_binds_body_geometry(self):
        self.scene['rigs']=[];self.scene['components']=[{'id':'body','kind':'mesh','group':'body','material':'skin','vertices':plane(0)['vertices'],'faces':plane(0)['faces']},{'id':'garment','kind':'mesh','group':'body','material':'skin','surface_fit':'fit.json','surface_body':'body'}];r={'schema':'studio-surface-fit/v1','body':{**plane(0),'uvs':None},'garment':plane(-.02),'clearance':.05,'maximum':.2};write(self.root/'fit.json',r);self.assertEqual(compile_recipe(self.root,self.scene)['components'][1]['vertices'],plane(.05)['vertices']);r['body']['vertices'][0][2]=.1;write(self.root/'fit.json',r)
        with self.assertRaisesRegex(ValueError,'evaluated scene foundation'):compile_recipe(self.root,self.scene)

if __name__=='__main__':unittest.main()
