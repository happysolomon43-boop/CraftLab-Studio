import json, tempfile, unittest, copy, math, subprocess, sys
from pathlib import Path
from cinematic_engine import config as c, camera, materials, match, light_track
from cinematic_engine.post import vignette
from reference_engine.common import B, ROOT, write, read, run
from PIL import Image


def frames(xs,cuts=None):
    cuts=cuts or [0]*len(xs)
    return [dict(t=i/30,cut=cuts[i],actors={'hero':{'loc':(0,0,0),'vis':True}},cam=dict(pos=(x,10,4.5),target=(0,0,4.5),roll=0,fov=45,sx=0,sy=0)) for i,x in enumerate(xs)]

class Profiles(unittest.TestCase):
    def test_legacy_exact_defaults(self):
        p=c.resolve(); self.assertTrue(c.legacy(p)); j=c.plan(p,'preview',8,0); self.assertEqual((j['backend'],j['samples'],j['blur']),('eevee',8,0)); self.assertEqual(p,c.resolve(p))
    def test_profile_matrix(self):
        for name,pre,fin,backend in [('standard',16,64,'eevee'),('cinematic',32,96,'eevee'),('ultra',48,128,'cycles')]:
            p=c.resolve({'profile':name}); self.assertEqual(p,c.resolve(p)); self.assertEqual(c.plan(p,'preview',16,.5)['samples'],pre); j=c.plan(p,'final',64,.5); self.assertEqual((j['samples'],j['backend']),(fin,backend))
        self.assertEqual(c.plan(c.resolve({'profile':'ultra','device':'cpu'}),'preview',8,0)['backend'],'cycles');self.assertEqual(c.plan(c.resolve({'profile':'ultra'}),'preview',8,0)['backend'],'cycles')
    def test_override_and_unknown_fields(self):
        p=c.resolve({'profile':'cinematic','lighting':{'softness':2}},{'camera':{'aperture':3.5},'final_samples':77}); self.assertEqual(p['lighting']['softness'],2);self.assertEqual(p['camera']['aperture'],3.5); self.assertEqual(c.plan(p,'final',8,0)['samples'],77)
        for patch in [{'profile':'invalid'},{'profile':[]},{'camera':{'missing':1}},{'lighting':{'volume_density':.03}},{'camera':{'blades':2}},{'camera':{'aperture':float('nan')}},{'device':'cpu','backend':'eevee'},{'lighting':{'hdri':'../outside.hdr'}},{'camera':{'focus_mode':'keys','focus_keys':[]}}]:
            with self.subTest(patch=patch):
                with self.assertRaises(ValueError): c.resolve(patch)
    def test_config_shots(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'cinematic.json'; write(p,{'version':1,'defaults':{'profile':'cinematic'},'shots':{'shot_001':{'grade':'horror'}}}); self.assertEqual(c.load(p,'shot_001')['grade'],'horror');self.assertEqual(c.load(p,'shot_002')['grade'],'balanced')
            with self.assertRaises(ValueError): c.load_document(p,['shot_002'])
    def test_resolution_and_colour_transform(self):
        p=c.resolve({'profile':'cinematic','final_resolution':'2160x3840','view_transform':'Filmic'}); self.assertEqual(p['final_resolution'],'2160x3840'); self.assertEqual(p['view_transform'],'Filmic')
        for x in ('1920x1080','3840x2160','7680x4320','2160x3840','1080x1080','1080x1350','2048x858','4096x1716','16:9','9:16','1:1','4:5','2.39:1'):
            with self.subTest(valid_res=x):
                self.assertTrue(c.resolution(x))
        for x in ('541x960','4x4','9000x16000','7682x4320'):
            with self.subTest(invalid_res=x):
                with self.assertRaises(ValueError):c.resolve({'final_resolution':x})
    def test_grade_presets_and_bounds(self):
        for grade in c.GRADES: self.assertEqual(c.plan(c.resolve({'grade':grade}),'final',24,.5)['grade'],c.GRADES[grade])
        with self.assertRaises(ValueError): c.resolve({'grade_adjust':{'saturation':9}})
    def test_explicit_material_rules_first(self):
        p=c.resolve({'materials':{'auto':True,'rules':[{'match':'water*','kind':'glass'}]}})['materials'];self.assertEqual(materials.choose('water_01',p)['kind'],'glass');self.assertEqual(materials.choose('floor_wood',p)['kind'],'wood');self.assertIsNone(materials.choose('hero_head',p)); self.assertIsNone(materials.choose('window',p))

class Camera(unittest.TestCase):
    def test_preserve_reference(self):
        f=frames([0,2,5,10,11]); orig=copy.deepcopy(f); out=camera.prepare(f,c.resolve({'profile':'cinematic'})['camera']); self.assertEqual(f,orig);self.assertEqual(out,orig)
    def test_cut_aware_smoothing(self):
        f=frames([0,4,0,100,104,100],[0,0,0,1,1,1]); cfg=c.resolve({'camera':{'smooth_frames':3}})['camera']; r=camera.prepare(f,cfg);self.assertEqual(len(r),len(f));self.assertEqual([v['cam']['pos'][0] for v in r],[0,2,0,100,102,100]);self.assertEqual([x['cut'] for x in f],[x['cut'] for x in r])
    def test_focal_override(self):
        cfg=c.resolve({'camera':{'focal_length':35}})['camera'];self.assertAlmostEqual(camera.prepare(frames([0]),cfg)[0]['cam']['fov'],math.degrees(2*math.atan(12/35)))
    def test_focus_projection(self):
        cfg=c.resolve({'camera':{'focus_mode':'point','focus_point':[5,0,4.5]}})['camera']; self.assertAlmostEqual(camera.focus(frames([0]),cfg)[0][0],10.)
    def test_focus_actor_and_keys(self):
        cfg=c.resolve({'camera':{'focus_mode':'actor','focus_actor':'hero','aperture':2.8}})['camera'];self.assertEqual(camera.focus(frames([0]),cfg),[[10.,2.8]])
        cfg=c.resolve({'camera':{'focus_mode':'keys','focus_keys':[{'frame':0,'distance':10,'aperture':2},{'frame':4,'distance':20,'aperture':6}]}})['camera']; self.assertEqual(camera.focus(frames([0]*5),cfg)[2],[15.,4.]); self.assertRaises(ValueError,camera.focus,frames([0]*4),cfg)
    def test_hidden_actor_rejected(self):
        cfg=c.resolve({'camera':{'focus_mode':'actor','focus_actor':'hero'}})['camera']; f=frames([0]); f[0]['actors']['hero']['vis']=False; self.assertRaises(ValueError,camera.focus,f,cfg)
    def test_collision_warn_and_dolly(self):
        box=[('wall',[-1,8.5,0],[1,9,8])]; f=frames([0]); cfg=c.resolve({'camera':{'collision':'warn'}})['camera']; self.assertFalse(camera.collision_adjust(f,box,cfg)[0]['corrected']);self.assertEqual(f[0]['cam']['pos'],(0,10,4.5));cfg=c.resolve({'camera':{'collision':'dolly','max_dolly_fraction':.3}})['camera']; self.assertTrue(camera.collision_adjust(f,box,cfg)[0]['corrected']); self.assertAlmostEqual(f[0]['cam']['pos'][1],8.)
    def test_framing_guard_and_correction(self):
        f=frames([0]);f[0]['actors']['hero']['loc']=(2.5,0,0); cfg=c.resolve({'camera':{'frame_subjects':['hero'],'max_reframe_degrees':20}})['camera']; r=camera.framing(f,cfg,9/16); self.assertTrue(r[0]['reframed']);self.assertLessEqual(r[0]['degrees'],20)
    def test_angle_unwrap(self): self.assertEqual(camera.unwrap([179,-179,-178]),[179,181,182])

class Lights(unittest.TestCase):
    def test_animated_light_track(self):
        p=c.resolve({'lighting':{'lights':[{'type':'area','position':[0,4,5],'target':[0,0,2],'power':100,'size':2,'keys':[{'frame':4,'power':500,'size':4},{'frame':6,'color':'#ff0000'}]}]}})['lighting']['lights'][0]
        s=light_track.samples(p,7); self.assertEqual(len(s),7);self.assertEqual(s[2]['power'],300);self.assertEqual(s[2]['size'],3); self.assertEqual(s[6]['color'],(1.,0.,0.));self.assertRaises(ValueError,light_track.samples,p,6)
    def test_light_key_rejection(self):
        light={'type':'point','position':[0,0,0],'power':100,'keys':[{'frame':1,'target':[1,0,0]}]}
        with self.assertRaises(ValueError):c.resolve({'lighting':{'lights':[light]}})

class Grading(unittest.TestCase):
    def test_vignette_preserves_dimensions_center(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'x.png';Image.new('RGB',(101,101),(200,180,160)).save(p);vignette(p,.25)
            with Image.open(p) as i: self.assertEqual(i.size,(101,101));self.assertEqual(i.getpixel((50,50)),(200,180,160));self.assertEqual(i.getpixel((0,0)),(150,135,120))
    def test_grade_match_bounded_and_directional(self):
        with tempfile.TemporaryDirectory() as d:
            a,b=[Path(d)/n for n in ('a.png','b.png')];Image.new('RGB',(64,64),(180,140,120)).save(a);Image.new('RGB',(64,64),(80,80,80)).save(b); ref=match.stats(a); ren=match.stats(b); g=match.adjustment([ref],[ren],c.GRADES['neutral']); self.assertGreater(g['exposure'],0);self.assertLessEqual(g['exposure'],.35);self.assertGreater(g['warmth'],0)
            self.assertEqual(match.adjustment([ref],[ref],c.GRADES['neutral'])['exposure'],0)

class Native(unittest.TestCase):
    def test_script_native_bake(self):
        sys.path.insert(0,str(B/'core')); import anim
        s=anim.Scene('test',duration=.5);s.actor('hero',avatar='ben');s.cut(0,tx=0,ty=0,tz=4,dist=15,az=0,el=5,fov=45); data=s.bake(30); cfg=c.resolve({'profile':'cinematic','camera':{'focus_mode':'actor','focus_actor':'hero'}}); f=camera.prepare(data['frames'],cfg['camera']); self.assertEqual(len(f),15);self.assertEqual(len(camera.focus(f,cfg['camera'])),15)
    def test_cli_and_doctor(self):
        r=subprocess.run([sys.executable,str(ROOT/'cinematic.py'),'--help'],capture_output=True,text=True);self.assertEqual(r.returncode,0);self.assertIn('match-grade',r.stdout)

if __name__=='__main__': unittest.main()
