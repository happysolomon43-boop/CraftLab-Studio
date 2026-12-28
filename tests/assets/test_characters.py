import os
import copy,math,shutil,sys,tempfile,unittest
from pathlib import Path
from PIL import Image
from character_engine import geometry as g,faces; from roblox_adapter.characters import library as lib,inspection
from reference_engine.common import ROOT,B,read,write,digest
from reference_engine.runtime import load_clip
from roblox_adapter.adapter import story_module as town

class Geometry(unittest.TestCase):
    def test_proportions_validation(self):
        for v in ({'height':0},{'width':True},{'head':float('nan')},{'blah':1}):
            with self.assertRaises(ValueError):g.shape(v)
    def test_scaled_geometry_pivots_and_uv(self):
        raw=read(lib.asset('ben')/'avatar.json');data=g.reshape(raw,g.shape({'height':1.2,'width':.8,'torso_length':.85,'leg_length':1.1,'head':1.1}));self.assertEqual(data['parts']['Head']['uvs'],raw['parts']['Head']['uvs']);self.assertAlmostEqual(data['root_height'],1.2*(.85+2*1.1));self.assertAlmostEqual(data['parts']['Left Arm']['pivot'][0],-.96)
        self.assertTrue(all(abs(sum(x*x for x in n)-1)<1e-6 for p in data['parts'].values() for n in p['normals']))
    def test_all_procedural_types_valid_mesh(self):
        for kind in sorted(lib.HAIR|lib.CLOTH|lib.ACCESS):
            with self.subTest(kind=kind):
                for part,name,mesh in g.procedural(kind):
                    self.assertIn(part,g.PARTS);lib.safe_mesh(mesh)
    def test_shell_avoids_limb_interior_and_faces_outward(self):
        for part,_,mesh in g.procedural('jacket'):
            if 'Arm' in part:
                # The limb occupies |x|,|z| < .5 and |y| < 1; the sleeve may only close over its top.
                self.assertTrue(all(abs(x)>.5 or abs(z)>.5 or y>1 for x,y,z in mesh['verts']))
                for (x,y,z),(nx,ny,nz) in zip(mesh['verts'],mesh['normals']):
                    if y<.9:self.assertGreater(x*nx+z*nz,0)
                    elif y>1.03:self.assertGreater(ny,0)
    def test_obj_import_axis_uv_and_normals(self):
        from roblox_adapter.import_obj import convert
        with tempfile.TemporaryDirectory() as td:
            f=Path(td)/'x.obj';f.write_text('v 0 0 0\nv 1 0 0\nv 0 1 0\nvt 0 0\nvt 1 0\nvt 0 1\nf 1/1 2/2 3/3\n');mesh=convert(f);self.assertEqual(mesh['verts'][2],[0,0,-1]);self.assertEqual(mesh['uvs'][0],[0,1]);self.assertEqual(mesh['normals'][0],[0,1,0]);f.write_text(f.read_text()+'f 1 2 3 1\n')
            with self.assertRaisesRegex(ValueError,'triangulate'):convert(f)
    def test_bad_mesh_rejected(self):
        with self.assertRaises(ValueError):lib.safe_mesh({'verts':[[0,0,0]]*3,'uvs':[[0,0]]*3,'normals':[[0,1,0]]*3,'faces':[[0,1,99]]})

class Character(unittest.TestCase):
    base='cinema_hero_v1';variant='cinema_hero_v1_winter'
    def test_native_revision_without_pillow(self):
        import subprocess
        script="""import sys,importlib.abc
class NoPillow(importlib.abc.MetaPathFinder):
    def find_spec(self,fullname,path=None,target=None):
        if fullname=='PIL' or fullname.startswith('PIL.'):
            raise ModuleNotFoundError('Pillow unavailable in native runtime')
sys.meta_path.insert(0,NoPillow())
from director_engine.creative.requirements import revision
assert len(revision('character','ben')['revision'])==64
"""
        subprocess.run([sys.executable,'-c',script],cwd=ROOT,check=True,timeout=30,capture_output=True,env={**os.environ,'STUDIO_ADAPTERS':'roblox_adapter'})
    def test_real_identity_and_variant(self):
        a=lib.validate_asset(self.base);b=lib.validate_asset(self.variant);self.assertEqual(a['identity_hash'],b['identity_hash']);self.assertNotEqual(digest(lib.asset(self.base)/'body.png'),digest(lib.asset(self.variant)/'body.png'));lib.consistent(self.base,self.variant)
        self.assertEqual(lib.identity_payload(read(lib.asset(self.base)/'avatar.json')),lib.identity_payload(read(lib.asset(self.variant)/'avatar.json')))
    def test_identity_mismatch(self):
        with self.assertRaises(ValueError):lib.consistent(self.base,'ben')
    def test_files_immutable_and_no_overwrite(self):
        with self.assertRaises(ValueError):lib.build(ROOT/'examples'/'characters'/'identity.json')
        d=lib.asset(self.variant);p=d/'face.png';data=p.read_bytes()
        try:
            p.write_bytes(data+b'tamper')
            with self.assertRaisesRegex(ValueError,'changed/missing'):lib.validate_asset(self.variant)
        finally:p.write_bytes(data)
        self.assertTrue(lib.validate_asset(self.variant))
    def test_atomic_invalid_recipe(self):
        with tempfile.TemporaryDirectory() as td:
            p=Path(td)/'r.json';write(p,{'kind':'identity','identity':'characters_invalid','base':'ben','hair':[{'kind':'not_real'}]})
            with self.assertRaises(ValueError):lib.build(p)
            self.assertFalse((lib.ASSETS/'characters_invalid_v1').exists())
    def test_face_png_bank_complete(self):
        d=lib.asset(self.base)
        for e in faces.MOODS:
            for strength in faces.STRENGTH:
                for gaze in (-1,0,1):
                    for blink in (0,1,2):
                        for rel in faces.paths({'emotion':e,'strength':strength,'gaze':gaze,'blink':blink,'viseme':'rest'}):self.assertTrue((d/rel).is_file())
        for name in faces.VISEMES[1:]:self.assertTrue((d/f'faces/viseme_{name}.png').is_file())
        with Image.open(d/'body_normal.png') as im:self.assertEqual(im.size,(2048,1024));self.assertEqual(im.mode,'RGB')
        with Image.open(d/'body_roughness.png') as im:self.assertEqual(im.size,(2048,1024));self.assertEqual(im.mode,'L')
    def test_diagnostics_actual(self):
        r=inspection.inspect(self.variant);self.assertTrue(r['managed']);self.assertGreater(len(r['components']),4);self.assertTrue(all(0<=x['inside_attached_body_aabb_fraction']<=1 for x in r['components']));self.assertIn('AABB',r['limits'])
    def test_facial_interpolation_and_blink(self):
        k=[{'at':0,'emotion':'happy','strength':0,'blink':0,'gaze':-1},{'at':1,'strength':1,'blink':1,'gaze':1,'viseme':'a'}];faces.validate_keys(k,1);s=faces.state_at(k,.5);self.assertEqual((s['strength'],s['gaze'],s['blink'],s['emotion'],s['viseme']),(2,0,1,'happy','rest'));self.assertEqual(faces.state_at(k,1)['viseme'],'a')
        self.assertEqual(faces.state_at([],0,'sleep',False)['blink'],2)
    def test_reject_facial_bad_keys(self):
        for keys in ([{'at':0,'gaze':2}],[{'at':2,'blink':0}],[{'at':0,'viseme':'invented'}],[{'at':0,'emotion':'invalid'}],[{'at':.5,'strength':1},{'at':.4,'strength':0}]):
            with self.assertRaises(ValueError):faces.validate_keys(keys,1)
    def test_viseme_schedule_bounded(self):
        k=faces.estimate_visemes([{'word':'hello','start':.1,'end':.5},{'word':'world','start':.6,'end':.95}],1);faces.validate_keys(k,1);self.assertEqual(k[-1],{'at':.95,'viseme':'rest'});self.assertGreater(len(k),3)
    def test_native_ground_and_camera_actual_geometry(self):
        p=town();s=p.anim.Scene('managed',duration=1);a=s.actor('hero',avatar=self.variant);a.key(0,{'torso.pitch':0});a.key(.7,{'torso.pitch':70});a.facial_keys=[{'at':0,'emotion':'happy'},{'at':.5,'emotion':'shock','viseme':'o'}];s.cut(0,tx=0,ty=0,tz=3,dist=20,az=0,el=8,fov=48);b=s.bake(30)
        for i in (0,15,29):
            st=b['frames'][i]['actors']['hero'];w=a.world(i/30);pts,_=p.anim.body_points(w['eul'],a.body_model);self.assertAlmostEqual(min(q[2] for q in pts)+w['loc'][2],0,places=6);self.assertEqual(tuple(st['head_world']),a.bounds(i/30)['head'])
        self.assertEqual(b['frames'][15]['actors']['hero']['facial']['viseme'],'o');self.assertEqual(len(b['frames']),30)
        from cinematic_engine.camera import actor_anchor
        self.assertEqual(actor_anchor(b['frames'][15]['actors']['hero'],[0,0,4.5]),b['frames'][15]['actors']['hero']['head_world'])
    def test_script_native_outfit_and_word_timed_face(self):
        p=town()
        with tempfile.TemporaryDirectory() as td:
            d=Path(td);write(d/'plan.json',{'cast':{'hero':self.base},'beats':[{'text':'Hello there friend','set':'baseplate','place':{'hero':[0,0,0]},'do':[],'outfit_assets':{'hero':self.variant},'facial':{'hero':[{'at':'w0','emotion':'happy'},{'at':'w1','viseme':'a'}]},'life':[0,0],'shots':[{'at':0,'on':'hero','size':'medium','move':'hold'}]}]});plan=p.Plan(str(d),fps=30);s=p.build_beat(plan,0);b=s.bake(30);self.assertEqual(b['actors']['hero'],self.variant);self.assertEqual(b['frames'][0]['actors']['hero']['facial']['emotion'],'happy');self.assertEqual(b['frames'][12]['actors']['hero']['facial']['viseme'],'a')
    def test_reference_adapter_outfit_and_frame_timing(self):
        with tempfile.TemporaryDirectory() as td:
            d=Path(td);write(d/'reference_plan.json',{'total_frames':30,'cast':{'hero':self.base},'characters':{'hero':{'wardrobe':{'winter':self.variant}}},'beats':[{'start_frame':0,'end_frame':30,'set':'baseplate','place':{'hero':[0,0,0]},'do':[],'wardrobe':{'hero':'winter'},'facial':{'hero':[{'at':0,'emotion':'sad'},{'at':.5,'viseme':'o'}]},'shots':[{'at':0,'on':'hero','size':'medium','move':'hold','amount':0}]}]});fps,_,_,build=load_clip(d);b=build(0).bake(fps);self.assertEqual(len(b['frames']),30);self.assertEqual(b['actors']['hero'],self.variant);self.assertEqual(b['frames'][15]['actors']['hero']['facial']['viseme'],'o')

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
