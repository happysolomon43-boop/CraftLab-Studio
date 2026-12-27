import copy,json,math,random,subprocess,sys,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from reference_engine.common import ROOT,read,write,digest
from visual_asset_engine.interoperability import coordinates as co,contracts as c,host

FIX=ROOT/'examples/interoperability'
I=[[1,0,0,0],[0,1,0,0],[0,0,1,0],[0,0,0,1]]
ROT=[[0,-1,0],[1,0,0],[0,0,1]]
C={'unit':'metre','studs_per_unit':2,'rotation':ROT,'translation':[5,-1,3]}


def g():return copy.deepcopy(read(FIX/'corner_mesh.json')['meshes']['plate'])


def snapshot():
    mesh=g();props={'edges':[[0,1],[1,2],[2,0],[2,3],[3,0]],'attributes':{},'active_uv':'UVMap','render_uv':['UVMap'],'custom_normals':False};ns=[[0,0,1]]*6
    base={'type':'MESH','parent':None,'parent_type':'OBJECT','parent_bone':'','world':I,'basis':I,'parent_inverse':I,'mesh':mesh,'mesh_properties':props,'normals':ns,'groups':[],'weights':[[] for v in mesh['vertices']],'shape_keys':[],'modifiers':[],'constraints':[],'animation':None}
    ev={k:copy.deepcopy(base[k]) for k in ('world','mesh','mesh_properties','normals')}
    interface={'component':'plate','kind':'anchor','point':[0,0,0],'direction':[0,0,1]}
    return copy.deepcopy({'schema':'studio-native-snapshot/v1','frames':[1],'clock':{'fps':30,'fps_base':1},'components':{'plate':base},'materials':{'copper':{},'paint':{}},'samples':[{'frame':1,'components':{'plate':ev},'interfaces':{'anchor':{'point':[0,0,0],'direction':[0,0,1]}}}],'interfaces':{'anchor':interface}})


def converted(s,raw=C):
    t=copy.deepcopy(s)
    for r in t['components'].values():r['world']=co.compose_world(raw,r['world']);r['basis']=r['world']
    for sample in t['samples']:
        for r in sample['components'].values():r['world']=co.compose_world(raw,r['world']);r['mesh']['vertices']=[co.point(raw,p) for p in r['mesh']['vertices']]
        for v in sample['interfaces'].values():v['point']=co.point(raw,v['point']);v['direction']=co.direction(raw,v['direction'])
    for v in t['interfaces'].values():v['point']=co.point(raw,v['point']);v['direction']=co.direction(raw,v['direction'])
    return t

class CoordinateTests(unittest.TestCase):
    def test_canonical(self):self.assertEqual(co.point(co.CANONICAL,[1,2,3]),[1,2,3])
    def test_point(self):self.assertEqual(co.point(C,[1,2,3]),[1,1,9])
    def test_direction(self):self.assertEqual(co.direction(C,[1,2,3]),[-2,1,3])
    def test_displacement(self):self.assertEqual(co.displacement(C,[1,2,3]),[-4,2,6])
    def test_normal(self):self.assertEqual(co.normal(C,[0,3,0]),[-1,0,0])
    def test_length(self):self.assertEqual(co.length(C,2.5),5)
    def test_inverse(self):
        rng=random.Random(5)
        for _ in range(100):
            v=[rng.uniform(-100,100) for _ in range(3)];self.assertTrue(all(abs(x-y)<1e-10 for x,y in zip(v,co.inverse_point(C,co.point(C,v)))))
    def test_affine(self):self.assertEqual(co.compose_world(C,I),co.matrix(C))
    def test_missing_scale(self):
        x=copy.deepcopy(C);del x['studs_per_unit'];self.assertRaises(ValueError,co.validate,x)
    def test_reflection(self):self.assertRaises(ValueError,co.validate,{**C,'rotation':[[-1,0,0],[0,1,0],[0,0,1]]})
    def test_shear(self):self.assertRaises(ValueError,co.validate,{**C,'rotation':[[1,1,0],[0,1,0],[0,0,1]]})
    def test_stud_scale(self):self.assertRaises(ValueError,co.validate,{**C,'unit':'stud'})
    def test_nan(self):self.assertRaises(ValueError,co.validate,{**C,'studs_per_unit':float('nan')})
    def test_zero_normal(self):self.assertRaises(ValueError,co.normal,C,[0,0,0])
    def test_managed_formula(self):
        m={'origin':[1,2,3],'studs_per_unit':3,'meters_per_unit':.5};self.assertEqual(co.point(co.managed_glb(m),[.5,1,1.5]),[0,0,0])
    def test_managed_real_asset(self):
        from physics_engine.assets import get
        d,m=get('core_sculpt_hinge_v1');self.assertEqual(c.static_glb(d/'model.glb')['leaf_mesh_names'],['body','lid']);self.assertEqual(co.matrix(co.managed_glb(m['model'])),I)
    def test_roblox_axis(self):
        from studio_core.obj_import import load_obj_mesh as convert
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'tri.obj';p.write_text('v 1 2 3\nv 2 2 3\nv 1 3 3\nf 1 2 3\n');self.assertEqual(convert(p)['verts'][0],co.direction({**co.CANONICAL,'rotation':co.BLENDER_TO_ROBLOX},[1,2,3]))
    def test_frame_exact(self):self.assertEqual(co.frame_map(31,[30,1],[24,1]),[25,1])
    def test_frame_fraction(self):self.assertEqual(co.frame_map(2,[30,1],[24,1]),[9,5])
    def test_frame_ntsc(self):self.assertEqual(co.frame_map(30001,[30000,1001],[30,1]),[30031,1])
    def test_bad_rate(self):self.assertRaises(ValueError,co.frame_map,1,[0,1],[30,1])

class GeometryTests(unittest.TestCase):
    def test_uv_seam(self):self.assertEqual(c.geometry(g())['uv_layers']['UVMap'][3],[.2,.1])
    def test_face_material(self):self.assertEqual(c.geometry(g())['material_indices'],[0,1])
    def test_uv_missing(self):
        a=g();a['uv_layers']['UVMap'].pop();self.assertRaises(ValueError,c.geometry,a)
    def test_face_repeated(self):
        a=g();a['faces'][0]=[0,0,1];self.assertRaises(ValueError,c.geometry,a)
    def test_face_outside(self):
        a=g();a['faces'][0][2]=5;self.assertRaises(ValueError,c.geometry,a)
    def test_zero_area(self):
        a=g();a['vertices'][1]=a['vertices'][0];self.assertRaises(ValueError,c.geometry,a)
    def test_loose_vertex(self):
        a=g();a['vertices'].append([0,0,2]);self.assertRaises(ValueError,c.geometry,a)
    def test_material_index(self):
        a=g();a['material_indices'][0]=2;self.assertRaises(ValueError,c.geometry,a)
    def test_nonfinite(self):
        a=g();a['vertices'][0][0]=float('inf');self.assertRaises(ValueError,c.geometry,a)
    def test_bool_index(self):
        a=g();a['faces'][0][0]=False;self.assertRaises(ValueError,c.geometry,a)
    def test_material_name_missing(self):
        a=read(FIX/'corner_mesh.json');a['materials'].pop('paint');self.assertRaises(ValueError,c.mesh_source,a,{'plate':'plate'})
    def test_mesh_source(self):self.assertEqual(c.mesh_source(read(FIX/'corner_mesh.json'),{'plate':'plate'})['schema'],'studio-corner-mesh/v1')
    def test_capture(self):self.assertEqual(c.capture_request(read(FIX/'capture.json'))['subject'],'seamed_plate')
    def test_duplicate_map(self):self.assertRaises(ValueError,c.component_map,{'one':'A','two':'A'})
    def test_invalid_id(self):self.assertRaises(ValueError,c.component_map,{'Name':'A'})
    def test_invalid_frame_order(self):self.assertRaises(ValueError,c.frames,[2,1])
    def test_invalid_duplicate_frame(self):self.assertRaises(ValueError,c.frames,[1,1])
    def test_bone_interface(self):self.assertTrue(c.interfaces({'root':{'component':'rig','kind':'anchor','point':[0,0,0],'direction':[0,0,1],'bone':'pelvis'}},{'rig':'Armature'}))
    def test_anchor_direction(self):self.assertRaises(ValueError,c.interfaces,{'a':{'component':'plate','kind':'anchor','point':[0,0,0],'direction':[0,0,2]}},{'plate':'A'})
    def test_brush_contract(self):self.assertTrue(c.brush_request(read(FIX/'refine.json')))
    def test_brush_extra(self):
        a=read(FIX/'refine.json');a['strokes'][0]['mask']=[];self.assertRaises(ValueError,c.brush_request,a)

class ProtectionTests(unittest.TestCase):
    def setUp(self):self.s=snapshot();self.t=copy.deepcopy(self.s);self.t['components']['plate']['mesh']['vertices'][2][2]=.05;self.t['samples'][0]['components']['plate']['mesh']['vertices'][2][2]=.05
    def test_snapshot_structure(self):self.assertEqual(host.validate_snapshot(self.s),self.s)
    def test_conversion(self):self.assertTrue(c.compare_conversion(self.s,converted(self.s),C))
    def test_conversion_bad_scale(self):self.assertRaises(ValueError,c.compare_conversion,self.s,converted(self.s,{**C,'studs_per_unit':3}),C)
    def test_conversion_uv_change(self):
        t=converted(self.s);t['samples'][0]['components']['plate']['mesh']['uv_layers']['UVMap'][0]=[.5,.5];self.assertRaises(ValueError,c.compare_conversion,self.s,t,C)
    def test_conversion_local_change(self):
        t=converted(self.s);t['components']['plate']['mesh']['vertices'][0]=[.2,0,0];self.assertRaises(ValueError,c.compare_conversion,self.s,t,C)
    def test_conversion_anchor_change(self):
        t=converted(self.s);t['samples'][0]['interfaces']['anchor']['point']=[0,0,0];self.assertRaises(ValueError,c.compare_conversion,self.s,t,C)
    def test_refinement(self):self.assertTrue(c.compare_refine(self.s,self.t,'plate'))
    def test_explicit_normal_recompute(self):
        for r in [self.s['components']['plate'],self.s['samples'][0]['components']['plate']]:
            r['mesh_properties']['custom_normals']=True;r['mesh_properties']['attributes']['custom_normal']={'type':'INT16_2D','domain':'CORNER','values':[[1,2]]*6}
        self.assertTrue(c.compare_refine(self.s,self.t,'plate','recompute'));self.assertRaises(ValueError,c.compare_refine,self.s,self.t,'plate')
    def test_recompute_cannot_drop_other_attributes(self):
        self.s['components']['plate']['mesh_properties']['attributes']['color']={'type':'FLOAT_COLOR','domain':'CORNER','values':[[0,0,1,1]]*6};self.assertRaises(ValueError,c.compare_refine,self.s,self.t,'plate','recompute')
    def test_refine_no_change(self):self.assertRaises(ValueError,c.compare_refine,self.s,self.s,'plate')
    def test_refine_topology_change(self):
        self.t['components']['plate']['mesh']['faces'][0]=[0,2,1];self.assertRaises(ValueError,c.compare_refine,self.s,self.t,'plate')
    def test_refine_material_change(self):
        self.t['materials']['paint']['foo']=3;self.assertRaises(ValueError,c.compare_refine,self.s,self.t,'plate')
    def test_refine_seam_change(self):
        self.t['components']['plate']['mesh']['uv_layers']['UVMap'][0]=[1,1];self.assertRaises(ValueError,c.compare_refine,self.s,self.t,'plate')
    def test_refine_weights_change(self):
        self.t['components']['plate']['groups']=['rig'];self.assertRaises(ValueError,c.compare_refine,self.s,self.t,'plate')
    def test_refine_interface_change(self):
        self.t['interfaces']['anchor']['point']=[1,0,0];self.assertRaises(ValueError,c.compare_refine,self.s,self.t,'plate')
    def test_snapshot_missing_samples(self):
        self.s['samples']=[];self.assertRaises(ValueError,host.validate_snapshot,self.s)
    def test_snapshot_missing_normals(self):
        self.s['components']['plate']['normals'].pop();self.assertRaises(ValueError,host.validate_snapshot,self.s)
    def test_snapshot_cycle(self):
        self.s['components']['plate']['parent']='plate';self.assertRaises(ValueError,host.validate_snapshot,self.s)
    def test_snapshot_wrong_weight(self):
        self.s['components']['plate']['weights'][0]=[[0,1]];self.assertRaises(ValueError,host.validate_snapshot,self.s)
    def test_snapshot_bad_matrix(self):
        self.s['components']['plate']['world']=[[1,2,3]];self.assertRaises(ValueError,host.validate_snapshot,self.s)

class TransactionTests(unittest.TestCase):
    """Structural transaction tests only. Never treat simulated receipts as actual native evidence."""
    def setUp(self):self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
    def synthetic(self,out):
        def build(stage):
            (stage/'native.blend').write_bytes(b'BLENDER simulated test bytes');req=read(FIX/'capture.json');req['subject']='fixture';req['coordinates']=co.CANONICAL;write(stage/'inputs/capture_request.json',req);write(stage/'source_snapshot.json',snapshot());host.copy_exact(FIX/'corner_mesh.json',stage/'inputs/source.json');host.finish(stage,'fixture',1,None,'capture',{'snapshot':snapshot(),'runtime':[5,2,5],'runtime_sha256':'0'*64},{'capture':req,'coordinates_to_studs':co.CANONICAL,'input_hashes':{'inputs/capture_request.json':digest(stage/'inputs/capture_request.json'),'inputs/source.json':digest(stage/'inputs/source.json')}})
        return host.publish(out,build)
    def test_candidate_integrity_only(self):
        x=self.synthetic(self.root/'a');self.assertFalse(x['native_recheck']);self.assertEqual(x['status'],'construction_candidate')
    def test_artifact_tamper(self):
        p=self.root/'a';self.synthetic(p);(p/'native.blend').write_bytes(b'BLENDER modified');self.assertRaises(ValueError,host.verify,p)
    def test_extra_file(self):
        p=self.root/'a';self.synthetic(p);(p/'extra').write_text('extra');self.assertRaises(ValueError,host.verify,p)
    def test_no_overwrite(self):
        p=self.root/'a';self.synthetic(p);self.assertRaises(ValueError,self.synthetic,p)
    def test_failed_transaction(self):
        p=self.root/'a'
        def fail(stage):
            (stage/'partial').write_text('partial');raise RuntimeError('failure')
        self.assertRaises(RuntimeError,host.publish,p,fail);self.assertFalse(p.exists());self.assertEqual(list(self.root.iterdir()),[])
    def test_symlink_input(self):
        p=self.root/'x';p.write_text('x');q=self.root/'y';q.symlink_to(p);self.assertRaises(ValueError,host.regular,q)
    def test_copy_source_preserved(self):
        p=self.root/'a';p.write_text('data');q=self.root/'b';self.assertEqual(host.copy_exact(p,q),digest(p));self.assertEqual(p.read_bytes(),q.read_bytes())
    def test_missing_runtime_no_promotion(self):
        p=self.root/'a'
        with patch('visual_asset_engine.modeling.native_host.command',side_effect=RuntimeError('Blender unavailable')):self.assertRaises(RuntimeError,host.capture,FIX/'capture.json',p)
        self.assertFalse(p.exists());self.assertEqual(list(self.root.iterdir()),[])
    def test_cli_route(self):
        p=subprocess.run([sys.executable,'-m','visual_asset_engine.interoperability.host','--help'],capture_output=True,text=True);self.assertEqual(p.returncode,0);self.assertIn('recheck',p.stdout)

if __name__=='__main__':unittest.main()
