"""Actual Blender tests, skipped only if the supported runtime is absent.
These must pass on a supported host before native interoperability acceptance.
"""
import copy,subprocess,tempfile,unittest
from pathlib import Path
from reference_engine.common import ROOT,read,write,digest
from visual_asset_engine.interoperability import host,coordinates as co

FIX=ROOT/'examples/interoperability'

class NativeHostTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import settings
        cls.exe=settings.blender_exe(required=False)
        if not cls.exe:raise unittest.SkipTest('No configured supported Blender runtime; native interoperability unverified')
    def setUp(self):self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
    def native_fixtures(self):
        subprocess.run([self.exe,'--background','--factory-startup','--disable-autoexec','--python-exit-code','1','--python',str(FIX/'build_native_fixtures.py'),'--',str(self.root)],check=True,timeout=900)
    def capture_blend(self,name,components,frames,interfaces=None,coords=None):
        req=read(FIX/'capture.json');req.update(subject='fixture_subject',source={'kind':'blend','path':name+'.blend','attachments':[]},components=components,frames=frames,coordinates=coords or co.CANONICAL,interfaces=interfaces or {})
        p=self.root/'capture.json';write(p,req);out=self.root/'candidate';host.capture(p,out);return out
    def test_corner_uv_material_refine_and_reopen(self):
        first=self.root/'first';second=self.root/'second';host.capture(FIX/'capture.json',first);before=digest(first/'manifest.json');host.refine(first,FIX/'refine.json',second);self.assertEqual(digest(first/'manifest.json'),before)
        a=read(first/'snapshot.json');b=read(second/'snapshot.json');self.assertNotEqual(a['components']['plate']['mesh']['vertices'],b['components']['plate']['mesh']['vertices']);self.assertEqual(a['materials'],b['materials']);self.assertEqual(a['components']['plate']['mesh']['uv_layers'],b['components']['plate']['mesh']['uv_layers']);self.assertTrue(host.recheck(second)['native_recheck'])
    def test_packed_texture_roundtrip(self):
        self.native_fixtures();out=self.capture_blend('textured',{'plate':'plate'},[1]);snap=read(out/'snapshot.json');images=[n['image'] for m in snap['materials'].values() for n in m['nodes'] if 'image' in n];self.assertEqual(len(images),1);self.assertEqual(images[0]['sha256'],digest(self.root/'fixture_pattern.png'));self.assertTrue(host.recheck(out)['native_recheck'])
    def test_rig_deformation_and_bone_interface(self):
        self.native_fixtures();out=self.capture_blend('rigged',{'plate':'plate','rig':'rig'},[1,12],{'bone_tip':{'component':'rig','bone':'root','kind':'anchor','point':[0,0,1],'direction':[1,0,0]}});s=read(out/'snapshot.json');self.assertIn('root',s['components']['rig']['bones']);self.assertNotEqual(s['samples'][0]['components']['plate']['mesh']['vertices'],s['samples'][1]['components']['plate']['mesh']['vertices']);self.assertNotEqual(s['samples'][0]['interfaces'],s['samples'][1]['interfaces']);self.assertTrue(host.recheck(out)['native_recheck']);self.assertRaises((ValueError,subprocess.CalledProcessError),host.refine,out,FIX/'refine.json',self.root/'rejected');self.assertFalse((self.root/'rejected').exists())
    def test_noncanonical_rig_rejected(self):
        self.native_fixtures();self.assertRaises((ValueError,subprocess.CalledProcessError),self.capture_blend,'rigged',{'plate':'plate','rig':'rig'},[1,12],None,{**co.CANONICAL,'unit':'metre','studs_per_unit':2});self.assertFalse((self.root/'candidate').exists())
    def test_managed_glb_preservation(self):
        out=self.root/'managed';host.capture(FIX/'managed_capture.json',out);s=read(out/'snapshot.json');self.assertEqual(set(s['components']),{'body','lid'});self.assertTrue((out/'inputs/sculpt_assembly_recipe.json').is_file());self.assertIn('hinge',read(out/'provenance.json')['managed_behavior_source']['joints']);self.assertTrue(host.recheck(out)['native_recheck'])

    def test_managed_glb_then_native_brush(self):
        first=self.root/'managed';second=self.root/'refined';host.capture(FIX/'managed_capture.json',first);a=read(first/'snapshot.json');center=a['samples'][0]['components']['lid']['mesh']['vertices'][0];p=self.root/'edit.json';write(p,{'schema':'studio-native-refine/v1','component':'lid','normal_policy':'recompute','strokes':[{'center':center,'normal':[0,0,1],'radius':.2,'strength':.5}]});host.refine(first,p,second);b=read(second/'snapshot.json');self.assertEqual(a['components']['body'],b['components']['body']);self.assertNotEqual(a['components']['lid']['mesh']['vertices'],b['components']['lid']['mesh']['vertices']);self.assertTrue(host.recheck(second)['native_recheck'])
