"""Offline contract tests. No Blender process or fake native-render acceptance."""
import copy, tempfile, unittest, math
from pathlib import Path
from unittest.mock import patch
from reference_engine.common import ROOT,read,write,digest
from visual_asset_engine.modeling.sculpt_pipeline import native_edit; from visual_asset_engine.modeling.sculpt_pipeline import recipe as sculpt; from visual_asset_engine.modeling.sculpt_pipeline import assembly as sculpt_assembly
from visual_asset_engine.modeling.sculpt_pipeline import rig_contract as sculpt_authoring
from physics_engine import assets
from director_engine.creative import atelier, requirements, render_evidence
from production_engine import cache
from studio_registry import catalog as tool_selection
from blender_runtime import build_plan, source_info
from tests.editorial_audio.test_creative import fixture


class NativeAuthoringTests(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup);self.root=Path(t.name);self.lib=self.root/'premium';p=patch.object(assets,'LIB',self.lib);p.start();self.addCleanup(p.stop)
        self.sculpt=read(ROOT/'examples/authoring/sculpt_prop.json')
        self.rig=read(ROOT/'examples/authoring/sculpt_creature.json')
        self.hinge=read(ROOT/'examples/authoring/sculpt_hinge.json')
    def native_spec(self):
        s={k:self.sculpt[k] for k in ('asset','logical_id','revision','license','source','author','studs_per_unit')}
        return {**s,'operation':'brush','before':{'vertices':self.sculpt['vertices'],'faces':self.sculpt['faces'],'uvs':None},'after':copy.deepcopy(sculpt.evaluate(self.sculpt)[0])}
    def test_native_geometry_must_change_and_preserve_topology(self):
        spec=self.native_spec();g,e=native_edit.validate(spec);self.assertTrue(e['topology_preserved']);self.assertGreater(e['max_displacement'],0)
        broken=copy.deepcopy(spec);broken['after']=broken['before']
        with self.assertRaisesRegex(ValueError,'did not modify'):native_edit.validate(broken)
        broken=copy.deepcopy(spec);broken['after']['faces'][0].reverse()
        with self.assertRaisesRegex(ValueError,'ordered topology'):native_edit.validate(broken)
        broken['operation']='dyntopo';self.assertFalse(native_edit.validate(broken)[1]['topology_preserved'])
    def test_native_uv_failure(self):
        s=self.native_spec();s['before']['uvs']=[[0,0]]*len(s['before']['vertices'])
        with self.assertRaisesRegex(ValueError,'UV'):native_edit.validate(s)
        s['after']['faces'][0].reverse();s['operation']='voxel_remesh'
        with self.assertRaisesRegex(ValueError,'lost UV'):native_edit.validate(s)
    def test_native_source_not_fabricated(self):
        p=self.root/'fake.blend';p.write_bytes(b'not a Blender file')
        with self.assertRaisesRegex(ValueError,'uncompressed'):native_edit.publish(self.native_spec(),p)
        self.assertFalse(self.lib.exists())
    def test_hinge_publication_and_tracks(self):
        p=self.root/'hinge.json';write(p,self.hinge);m=sculpt_assembly.publish(p);d,_=assets.get(m['asset']);self.assertEqual(m['schema'],2)
        e=read(d/'sculpt_assembly_evidence.json');self.assertGreater(e['sculpted']['lid']['changed_vertices'],0)
        self.assertIn('articulated_prop',requirements.revision('prop',m['asset'])['capabilities'])
        placement=assets.resolve(m['asset'],'chest',[0,0,0]);tracks=assets.joint_tracks(placement,{'hinge':[[0,0],[.5,-75],[1,0]]},lambda t:t,1);self.assertEqual(tracks['hinge'][1],[.5,-75])
        with self.assertRaises(ValueError):assets.joint_tracks(placement,{'hinge':[[0,0],[.5,75]]},lambda t:t,1)
        original=digest(d/'manifest.json');bad=copy.deepcopy(self.hinge);bad['components'][1]['strokes'][0]['strength']=0;bad.update(asset='core_sculpt_hinge_v2',revision=2);write(p,bad)
        with self.assertRaises(ValueError):sculpt_assembly.publish(p)
        self.assertEqual(original,digest(d/'manifest.json'));self.assertFalse((self.lib/bad['asset']).exists())
    def test_rig_topology_uv_weights_shapes_and_attachments(self):
        g,e=sculpt_authoring.evaluate_recipe(self.rig);self.assertEqual(e['vertices'],len(g['vertices']));self.assertGreater(e['sculpt']['max_displacement'],0)
        for mutation,message in ((lambda x:x.update(index_topology='stale'),'ordered topology'),(lambda x:x['weights'][0].update(body=.2),'normalized'),(lambda x:x['shapes']['crest'].pop(),'Shape indices'),(lambda x:x['attachments']['crest_mount'].update(bone='missing'),'known bone'),(lambda x:x['sculpt'].pop('uvs'),'UV')):
            bad=copy.deepcopy(self.rig);mutation(bad)
            with self.assertRaisesRegex(ValueError,message):sculpt_authoring.evaluate_recipe(bad)
    def test_rig_requires_deformation_samples_contract_only(self):
        g,e=sculpt_authoring.evaluate_recipe(self.rig);r=self.rig;I=[[1,0,0],[0,1,0],[0,0,1]]
        action={'rig':{'bones':[{'name':b['name'],'rest_rotation':I,'parent':b['parent']} for b in r['bones']]},'frames':[{'time':p['time'],'rotation_quaternions':p['rotations']} for p in r['poses']],'shape_tracks':[{'object':'StudioSculptMesh','shape':n,'keys':[[p['time'],p['shapes'][n]] for p in r['poses']]} for n in r['shapes']]}
        doc={'recipe':r,'evidence':e,'samples':[{'time':p['time'],'vertices':copy.deepcopy(g['vertices'])} for p in r['poses']]}
        with self.assertRaisesRegex(ValueError,'did not deform'):sculpt_authoring.validate_receipt(doc,r['asset'],action)
        # Synthetic sample checks the validator only; no .blend or production evidence is generated.
        doc['samples'][1]['vertices'][8][0]+=.25;self.assertAlmostEqual(sculpt_authoring.validate_receipt(doc,r['asset'],action)['max_pose_displacement'],.25)
    def test_articulated_instance_binding_modes(self):
        descriptor={'revision':'a'*64,'files':{'model.blend':'b'*64,'action.json':'c'*64},'capabilities':['deforming_sculpt']}
        original= requirements.revision
        for mode in ('script','hybrid','reference'):
            orig,ctx,score=fixture('reference' if mode=='reference' else 'script');ctx['mode']=mode;ctx['catalog'].append({'kind':'articulated_rig','id':'creature_v1'})
            a=ctx['clock']['segments'][1]['start_frame'];score['beats'][1]['native']['articulated']={'mira':{'asset':'creature_v1','scale':1}};score['requirements']=[{'id':'creature_feature','description':'Sculpted deforming creature','status':'resolved','asset_kind':'articulated_rig','asset_id':'creature_v1','instance':'mira','start_frame':a,'end_frame':a+3,'revision':descriptor['revision'],'capabilities':['deforming_sculpt']}]
            with patch.object(requirements,'revision',side_effect=lambda k,n:descriptor if k=='articulated_rig' else original(k,n)):
                plan,report=atelier.compile_score(score,ctx,orig);r=report['requirement_bindings'][0];r['spans']=r['spans'][0:1]
                baked=requirements.verify_bake([r],a,ctx['clock']['fps'],'baseplate',{'mira':'ben'},[],[{'actors':{'mira':{'vis':True}}}]*3,{}, {'mira':{'asset':'creature_v1','files':descriptor['files']}})
                self.assertEqual(baked[0]['spans'][0]['local_end_frame'],3)
                with self.assertRaisesRegex(ValueError,'absent or hidden'):requirements.verify_bake([r],a,24,'baseplate',{'mira':'ben'},[],[{'actors':{'mira':{'vis':True}}}]*3,{}, {'mira':{'asset':'wrong','files':descriptor['files']}})
                score['requirements'][0]['instance']='wrong'
                with self.assertRaisesRegex(ValueError,'articulated instance'):atelier.compile_score(score,ctx,orig)
    def test_revision_receipt_invalidated_by_explicit_adoption(self):
        orig,ctx,score=fixture();p=self.root/'sculpt.json';write(p,self.sculpt);m=sculpt.publish(p);asset=m['asset'];d,_=assets.get(asset);old=requirements.revision('prop',asset)
        ctx['catalog'].append({'kind':'prop','id':asset});a=ctx['clock']['segments'][1]['start_frame'];score['beats'][1]['native']['props']=[{'name':'statue','prop':asset,'pos':[2,0,0]}];score['requirements']=[{'id':'statue','description':'Original shape','status':'resolved','asset_kind':'prop','asset_id':asset,'instance':'statue','start_frame':a,'end_frame':a+3,'revision':old['revision'],'capabilities':['custom_sculpted_geometry']}]
        plan,_=atelier.compile_score(score,ctx,orig);old_sig=cache.fingerprint(cache.managed_inputs(plan));r=plan['requirement_bindings'][0];loaded={'id':r['id'],'kind':r['kind'],'instance':r['instance'],'asset_id':r['asset_id'],'revision':old['revision']};reports=[{}, {'required_features_loaded':[loaded],'required_camera_observations':[{'id':'statue','global_frame':i} for i in range(a,a+3)]}];receipt=render_evidence.verify_receipts(plan,reports)
        # Synthetic report data tests binding, not Blender or picture acceptance.
        self.assertEqual(render_evidence.manifest_digest(plan,{'cinematic_reports':reports,'feature_receipt_sha256':receipt}),receipt)
        new=copy.deepcopy(self.sculpt);new.update(asset='core_sculpt_prop_v2',revision=2,base_asset=asset,vertices=read(d/'sculpt_geometry.json')['vertices']);write(p,new);sculpt.publish(p);self.assertEqual(old_sig,cache.fingerprint(cache.managed_inputs(plan)));self.assertEqual(old,requirements.revision('prop',asset))
        ctx['catalog'].append({'kind':'prop','id':new['asset']});score['beats'][1]['native']['props'][0]['prop']=new['asset'];score['requirements'][0].update(asset_id=new['asset'],revision=requirements.revision('prop',new['asset'])['revision']);adopted,_=atelier.compile_score(score,ctx,orig);self.assertNotEqual(old_sig,cache.fingerprint(cache.managed_inputs(adopted)))
        with self.assertRaisesRegex(ValueError,'differ from plan'):render_evidence.manifest_digest(adopted,{'cinematic_reports':reports,'feature_receipt_sha256':receipt})
    def test_camera_sample_intervals(self):
        bindings=[{'id':'x','spans':[{'local_start_frame':10,'local_end_frame':16}]}];self.assertEqual(render_evidence.sample_frames(bindings,0,24),{10:['x'],12:['x'],15:['x']});self.assertEqual(render_evidence.sample_frames(bindings,12,14),{12:['x'],13:['x']})
    def test_host_build_plan_no_execution(self):
        if not source_info().get('present'):
            with self.assertRaises(FileNotFoundError):build_plan(self.root/'build')
            self.skipTest('Externalized Blender source archive not present')
        plan=build_plan(self.root/'build');self.assertEqual(plan['source_version'],[5,2,5]);self.assertEqual(plan['commands'][0][0],'cmake');self.assertEqual(plan['commands'][2][1],'--install')
        self.assertFalse((self.root/'build').exists())
    def test_new_tool_selection_contract(self):
        m=tool_selection.match('prop',['rights','native_mesh','native_edit_recipe','blender'],capability='topology_changing_sculpt');self.assertEqual(m['selected'],'visual native-sculpt')
        m=tool_selection.match('identity',['rights','rig_sculpt_recipe','weights','blender'],capability='deforming_sculpt');self.assertEqual(m['selected'],'visual sculpt-rig')

if __name__=='__main__':unittest.main()
