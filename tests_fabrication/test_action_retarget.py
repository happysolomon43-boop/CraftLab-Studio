import copy,unittest
import numpy as np
from scipy.spatial.transform import Rotation
from rigging_engine.action_retarget import transfer,worlds,skeleton

def R(axis,angle):return Rotation.from_euler(axis,angle,degrees=True).as_matrix().tolist()
def Q(axis,angle):
    a,b,c,d=Rotation.from_euler(axis,angle,degrees=True).as_quat();return [d,a,b,c]

def fixture():
    source_rig={'bones':[{'name':'hip','parent':None,'rest_rotation':R('z',20)},{'name':'forearm','parent':'hip','rest_rotation':R('x',40)}]}
    target={'bones':[{'name':'pelvis','parent':None,'rest_rotation':R('z',-20)},{'name':'twist','parent':'pelvis','rest_rotation':R('y',10)},{'name':'wrist','parent':'twist','rest_rotation':R('x',-35)}]}
    source={'schema':'skeletal-action/v1','rig':source_rig,'frames':[{'time':i/24,'missing_bones':[],'rotation_quaternions':{'hip':Q('z',i*7),'forearm':Q('x',i*11)}} for i in range(7)]}
    mapping={'basis':np.eye(3).tolist(),'bones':{'pelvis':{'source':'hip','mode':'global_delta'},'wrist':{'source':'forearm','mode':'global_delta'}},'unmapped':{'twist':'Target-only helper retains rest orientation.'},'shape_tracks':[],'excluded_shapes':[]}
    return source,target,mapping

class Retarget(unittest.TestCase):
    def test_global_delta_on_different_hierarchies(self):
        source,target,mapping=fixture();a,r=transfer(source,target,mapping)
        self.assertEqual(a,transfer(source,target,mapping)[0]);self.assertLess(r['maximum_rotation_matrix_residual'],1e-6)
        S,sp=skeleton(source['rig']);T,tp=skeleton(target)
        for x,y in zip(source['frames'],a['frames']):
            s=worlds(x['rotation_quaternions'],S,sp);t=worlds(y['rotation_quaternions'],T,tp)
            np.testing.assert_allclose(s['forearm']@S['forearm'].T,t['wrist']@T['wrist'].T,atol=1e-7)
            np.testing.assert_allclose(y['rotation_quaternions']['twist'],[1,0,0,0],atol=1e-7)
    def test_target_unmapped_policy_required(self):
        a,b,c=fixture();c['unmapped']={}
        with self.assertRaises(ValueError):transfer(a,b,c)
    def test_shape_tracks_cannot_disappear(self):
        a,b,c=fixture();a['shape_tracks']=[{'object':'face','shape':'smile','keys':[[0,0],[.25,1]]}]
        with self.assertRaises(ValueError):transfer(a,b,c)
        c['shape_tracks']=[{'source_object':'face','source_shape':'smile','target_object':'head','target_shape':'joy'}]
        action,_=transfer(a,b,c);self.assertEqual(action['shape_tracks'][0]['shape'],'joy')
    def test_improper_basis_rejected(self):
        a,b,c=fixture();c['basis'][0][0]=-1
        with self.assertRaises(ValueError):transfer(a,b,c)


class RootMotion(unittest.TestCase):
    def source(self):
        a,b,c=fixture()
        a['root_motion']={'bone':'hip','space':'armature_rest_delta','keys':[[f['time'],[i*.02,0,i*.01]] for i,f in enumerate(a['frames'])]}
        return a,b,c
    def test_explicit_mapping_and_scaled_basis(self):
        a,b,c=self.source()
        with self.assertRaisesRegex(ValueError,'explicit transfer'):transfer(a,b,c)
        c['basis']=R('z',90);c['root_motion']={'target_bone':'pelvis','scale':2}
        out,receipt=transfer(a,b,c)
        np.testing.assert_allclose(out['root_motion']['keys'][-1][1],[0,.24,.12],atol=1e-10)
        self.assertEqual(out['root_motion']['bone'],'pelvis')
    def test_root_motion_rejects_nonroot_and_wrong_clock(self):
        a,b,c=self.source();c['root_motion']={'target_bone':'wrist','scale':1}
        with self.assertRaises(ValueError):transfer(a,b,c)
        a['root_motion']['keys'][1][0]=.2
        with self.assertRaises(ValueError):transfer(a,b,c)


class NativeRootMotion(unittest.TestCase):
    def test_weighted_root_motion_reopen(self):
        import os,subprocess,tempfile,settings
        from pathlib import Path
        from reference_engine.common import ROOT,read,digest
        exe=settings.blender_exe(required=False)
        if not exe:self.skipTest('Supported Blender is required')
        with tempfile.TemporaryDirectory() as tmp:
            out=Path(tmp)
            p=subprocess.run([str(exe),'--background','--factory-startup','--disable-autoexec','--threads','2','--python-exit-code','1','--python',str(ROOT/'tests_fabrication/native_root_motion_worker.py'),'--',tmp],capture_output=True,text=True,timeout=120)
            self.assertEqual(p.returncode,0,p.stdout[-2500:]+p.stderr[-2500:])
            r=read(out/'root_motion_receipt.json')
            self.assertEqual(len(r['root_motion']['samples']),12)
            self.assertLess(r['root_motion']['maximum_residual'],1e-5)
            self.assertLess(r['weighted_mesh_translation_residual'],1e-5)
            self.assertEqual(r['model_sha256'],digest(out/'root_motion.blend'))
            self.assertTrue(r['reopened']);self.assertFalse(r['production_accepted'])
