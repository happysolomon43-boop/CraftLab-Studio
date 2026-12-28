import copy, math, tempfile, unittest
from pathlib import Path
from studio_core.types import token
from rigging_engine.foundation_native import plan_edit,shifted_shapes,validate_edits,verify_receipts
from visual_asset_engine.modeling.topology_transfer import transfer
from rigging_engine.surface_fit import fit_poses
from roblox_adapter.characters.foundation_catalog import catalog
from roblox_adapter.characters.atelier import intent


def plane(z=0.):
    return {'vertices':[[0.,0.,z],[1.,0.,z],[0.,1.,z]],'faces':[[0,1,2]],'uvs':[[0.,0.],[1.,0.],[0.,1.]]}


def sample():
    g=plane();g['uvs']=None
    row={'geometry_sha256':token(g),'regions':{'chest':{'groups':['upper']}},'operations':[{'tool':'move','region':'chest','direction':[0,0,.2],'strength':1}]}
    snap={'geometry':g,'geometry_sha256':token(g),'weights':[{'upper':1.},{'upper':.5,'lower':.5},{'lower':1.}], 'shape_keys':{'Basis':{'relative_key':'Basis','coordinates':g['vertices']},'Smile':{'relative_key':'Basis','coordinates':[[0.,0.,.1],[1.,0.,0.],[0.,1.,0.]]}},'relative_shapes':True}
    spec={'source_sha256':'a'*64,'meshes':{'Body':row}}
    return snap,row,spec


class NativeFoundationPlanning(unittest.TestCase):
    def test_actual_group_region_edit(self):
        snap,row,spec=sample();validate_edits(spec);r=plan_edit(snap,row)
        self.assertEqual(r['geometry']['vertices'],[[0.,0.,.2],[1.,0.,.1],[0.,1.,0.]])
        shapes=shifted_shapes(snap,r['geometry']);self.assertAlmostEqual(shapes['Smile'][0][2]-shapes['Basis'][0][2],.1)
        self.assertEqual(r['geometry']['faces'],snap['geometry']['faces'])
    def test_stale_mesh_and_unknown_groups(self):
        snap,row,_=sample();row['geometry_sha256']='b'*64
        with self.assertRaisesRegex(ValueError,'differs'):plan_edit(snap,row)
        row['geometry_sha256']=snap['geometry_sha256'];row['regions']['chest']['groups']=['missing']
        with self.assertRaisesRegex(ValueError,'Unknown'):plan_edit(snap,row)
    def test_subdivision_not_silently_applied_to_rig(self):
        _,_,spec=sample();spec['meshes']['Body']['operations']=[{'tool':'subdivide'}]
        with self.assertRaisesRegex(ValueError,'topology-preserving'):validate_edits(spec)
    def test_absolute_shape_rejected(self):
        snap,row,_=sample();snap['relative_shapes']=False
        with self.assertRaisesRegex(ValueError,'Absolute'):shifted_shapes(snap,plan_edit(snap,row)['geometry'])
    def test_explicit_foundation_no_contact_claim(self):
        _,_,spec=sample();intent({'body_style':'girl','foundation_edits':spec})
        for invalid in [{'body_style':'auto','foundation_edits':spec},{'body_style':'girl','foundation_edits':spec,'needs':['hand_contacts']}]:
            with self.assertRaises(ValueError):intent(invalid)
    def test_native_receipt_gate(self):
        snap,row,spec=sample();e=plan_edit(snap,row)['evidence'];r={'Body':{'operation':e,'authored_edit_sha256':token(row),'before_sha256':'a'*64,'after_sha256':'b'*64,'rest_geometry_sha256':'c'*64,'requires_pose_and_wardrobe_review':True}}
        self.assertTrue(verify_receipts(spec,r));r['Body']['operation']['operations'][0]['tool']='inflate'
        with self.assertRaises(ValueError):verify_receipts(spec,r)
    def test_discovery_all_seven_no_default(self):
        r=catalog();self.assertEqual(len(r['foundations']),7);self.assertEqual(len({x['foundation'] for x in r['foundations']}),7)
        self.assertTrue(all('available' in x and 'reviewed_calibration' in x for x in r['foundations']))


class TopologyTransfer(unittest.TestCase):
    def spec(self):
        g=plane();target={'vertices':[[0.,0.,0.],[1.,0.,0.],[0.,1.,0.],[.5,.5,.001]],'faces':[[0,1,3],[0,3,2]],'uvs':[[0,0],[1,0],[0,1],[.5,.5]]}
        return {'schema':'studio-topology-transfer/v1','source':g,'target':target,'attributes':{'weights':[{'left':1},{'right':1},{'right':1}], 'regions':{'a':[1,0,0]},'shapes':{'fold':[[0,0,0],[0,0,.1],[0,0,.3]]}},'maximum_distance':.01}
    def test_reconstructed_attributes(self):
        r=transfer(self.spec());self.assertAlmostEqual(r['attributes']['shapes']['fold'][3][2],.2);self.assertEqual(r['attributes']['weights'][3],{'right':1.});self.assertEqual(r['geometry']['uvs'],self.spec()['target']['uvs']);self.assertAlmostEqual(r['evidence']['maximum_surface_distance'],.001)
    def test_distance_and_uv_guard(self):
        s=self.spec();s['maximum_distance']=.0001
        with self.assertRaisesRegex(ValueError,'distance'):transfer(s)
        s=self.spec();s['target']['uvs']=None
        with self.assertRaisesRegex(ValueError,'UV'):transfer(s)
        s['uv_policy']='interpolate'
        with self.assertRaisesRegex(ValueError,'explicit reviewed'):transfer(s)
    def test_explicit_uv_transfer(self):
        s=self.spec();s['target']['uvs']=None;s['uv_policy']='interpolate';s['correspondence']=[{'triangle':0,'barycentric':w} for w in [[1,0,0],[0,1,0],[0,0,1],[0,.5,.5]]];r=transfer(s);self.assertEqual(r['geometry']['uvs'][-1],[.5,.5])
    def test_bone_loss_rejected(self):
        s=self.spec();s['target']={'vertices':[[.5,0,0],[.6,.2,0],[0,.5,0]],'faces':[[0,1,2]],'uvs':[[0,0],[1,0],[0,1]]};s['correspondence']=[{'triangle':0,'barycentric':[0,1,0]}]*3;s['maximum_distance']=2
        with self.assertRaisesRegex(ValueError,'discarded'):transfer(s)


class PosedFit(unittest.TestCase):
    def spec(self):
        return {'schema':'studio-posed-surface-fit/v1','poses':[{'frame':1,'body':plane(0),'garment':plane(-.02)},{'frame':10,'body':plane(.1),'garment':plane(.09)}],'clearance':.05,'maximum':.2}
    def test_multiple_poses(self):
        r=fit_poses(self.spec());self.assertEqual(r['evidence']['frames'],[1,10]);self.assertAlmostEqual(r['poses'][0]['corrections'][0][2],.07);self.assertAlmostEqual(r['poses'][1]['corrections'][0][2],.06);self.assertTrue(r['evidence']['native_bake_and_review_required'])
    def test_pose_topology_mismatch(self):
        s=self.spec();s['poses'][1]['garment']['uvs'][0]=[.2,.2]
        with self.assertRaisesRegex(ValueError,'correspondence'):fit_poses(s)
    def test_nonmonotonic_clock(self):
        s=self.spec();s['poses'][1]['frame']=1
        with self.assertRaisesRegex(ValueError,'increase'):fit_poses(s)


class NativeGarmentContract(unittest.TestCase):
    def test_fit_receipt_binds_exact_config(self):
        from rigging_engine.foundation_native import verify_garment_receipts,validate_garment_fit
        cfg={'body_meshes':['Body'],'clearance':.02,'maximum':.1};validate_garment_fit(cfg)
        receipt={'schema':'studio-surface-fit-result/v1','minimum_sampled_normal_clearance':.02,'max_displacement':.03,'requires_pose_review':True,'authored_fit_sha256':token(cfg)}
        self.assertTrue(verify_garment_receipts({'jacket':cfg},{'jacket':receipt}))
        cfg['body_meshes']=['Other']
        with self.assertRaises(ValueError):verify_garment_receipts({'jacket':cfg},{'jacket':receipt})
    def test_bad_surface_selections(self):
        from rigging_engine.foundation_native import validate_garment_fit
        for names in ([],['Body','Body'],[42]):
            with self.assertRaises(ValueError):validate_garment_fit({'body_meshes':names,'clearance':.01,'maximum':.1})


class PortableExtraction(unittest.TestCase):
    def snapshot(self):
        g={'vertices':[[0.,0.,0.],[1.,0.,0.],[1.,1.,0.],[0.,1.,0.]],'faces':[[0,1,2],[0,2,3]],'uvs':None}
        return {'geometry':g,'geometry_sha256':token(g),'corner_uvs':{'UV':[[0,0],[1,0],[1,1],[.25,0],[1,1],[0,1]]},'corner_vertices':[0,1,2,0,2,3],'triangle_loops':[[0,1,2],[3,4,5]],'weights':[{'bone':1.}]*4,'armatures':[{'bones':[{'name':'bone','deform':True}]}],'shape_keys':{},'relative_shapes':None,'shape_reference':None,'parent_type':'OBJECT'}
    def test_uv_seam_lineage_and_skin(self):
        from rigging_engine.foundation_native import portable
        r=portable(self.snapshot(),'UV');self.assertEqual(len(r['geometry']['vertices']),5);self.assertEqual(r['source_vertex_lineage'],[0,1,2,0,3]);self.assertEqual(r['attributes']['weights'],[{'bone':1.}]*5);self.assertEqual(r['geometry']['uvs'][3],[.25,0])
    def test_missing_uv_or_weight_rejected(self):
        from rigging_engine.foundation_native import portable
        s=self.snapshot()
        with self.assertRaisesRegex(ValueError,'UV layer'):portable(s,None)
        s['weights'][0]={}
        with self.assertRaisesRegex(ValueError,'Unweighted'):portable(s,'UV')
