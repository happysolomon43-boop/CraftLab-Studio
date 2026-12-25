"""Host-side contract tests. Native Blender outputs are explicitly simulated fixtures."""
import copy,json,math,sys,tempfile,shutil,subprocess,unittest,zipfile,hashlib,zlib,struct
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
from visual_asset_engine.construction.contracts import *
from visual_asset_engine.modeling.construction_geometry import wall_parts,weight_segments,edge_audit,relation
from visual_asset_engine.construction.recipe import compile_recipe
from visual_asset_engine.construction.techniques import resolve,obligations,CATALOG
from visual_asset_engine.construction import specification as workshop, assertions
from production_engine import construction_timing as motion
from rigging_engine import construction as rigging

def png(w,h):
    def chunk(kind,data):return struct.pack('>I',len(data))+kind+data+struct.pack('>I',zlib.crc32(kind+data)&0xffffffff)
    return b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR',struct.pack('>IIBBBBB',w,h,8,2,0,0,0))+chunk(b'IDAT',zlib.compress((b'\0'+b'\0'*(3*w))*h))+chunk(b'IEND',b'')

def glb_fixture():
    # Structural container fixture only; not a Blender export.
    raw=json.dumps({'asset':{'version':'2.0'},'buffers':[{'byteLength':36}],'bufferViews':[{'buffer':0,'byteLength':36}],'accessors':[{'bufferView':0,'componentType':5126,'count':3,'type':'VEC3','min':[0,0,0],'max':[1,1,0]}],'meshes':[{'primitives':[{'attributes':{'POSITION':0}}]}],'nodes':[{'mesh':0}],'scenes':[{'nodes':[0]}],'scene':0}).encode();raw+=b' '*(-len(raw)%4);binary=struct.pack('<9f',0,0,0,1,0,0,0,1,0);payload=struct.pack('<II',len(raw),0x4E4F534A)+raw+struct.pack('<II',len(binary),0x004E4942)+binary;return b'glTF'+struct.pack('<II',2,12+len(payload))+payload

class ProjectTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)/'project';shutil.copytree(ROOT/'examples/construction/gallery',self.root);self.d=read(self.root/'specification.json');self.scene=read(self.root/'scene.json')
    def save_scene(self):write(self.root/'scene.json',self.scene)
    def validate(self):return workshop.validate(self.root,self.d)
    def component(self,n):return next(x for x in self.scene['components'] if x['id']==n)
    def requirement(self,n):return next(x for x in self.d['requirements'] if x['component']==n)
    def test_valid_mixed_project(self):
        c,inputs,stages,blockers=self.validate();self.assertEqual(len(c['components']),36);self.assertEqual(stages,list(STAGES));self.assertFalse(blockers);self.assertIn('welcome.png',inputs)
    def test_unknown_field(self):self.scene['bogus']=True;self.save_scene();self.assertRaises(ValueError,self.validate)
    def test_invalid_transform(self):self.component('floor')['position']=[0,0,'x'];self.save_scene();self.assertRaises(ValueError,self.validate)
    def test_duplicate_component(self):self.scene['components'].append(self.scene['components'][0]);self.save_scene();self.assertRaises(ValueError,self.validate)
    def test_stage_dependency(self):self.component('eye_b')['stage']='structure';self.save_scene();self.assertRaises(ValueError,self.validate)
    def test_bad_material(self):self.component('floor')['material']='missing';self.save_scene();self.assertRaises(ValueError,self.validate)
    def test_wrong_text(self):self.component('nameplate')['body']='WRONG';self.save_scene();self.assertRaisesRegex(ValueError,'exact text',self.validate)
    def test_wrong_image(self):self.requirement('display')['assertions'][0]['sha256']='0'*64;self.assertRaisesRegex(ValueError,'image differs',self.validate)
    def test_missing_image_transition(self):self.requirement('display')['assertions'].pop(1);self.assertRaisesRegex(ValueError,'every transition',self.validate)
    def test_missing_text_assertion(self):self.requirement('nameplate')['assertions']=[];self.assertRaisesRegex(ValueError,'exact assertion',self.validate)
    def test_unassigned_component(self):self.d['sections'][0]['components'].remove('floor');self.assertRaises(ValueError,self.validate)
    def test_missing_requirement(self):self.d['requirements'].remove(self.requirement('floor'));self.assertRaisesRegex(ValueError,'Every component',self.validate)
    def test_style_conflict(self):self.d['sections'][0]['techniques']+=['realistic-style'];self.assertRaisesRegex(ValueError,'one style',self.validate)
    def test_source_changed(self):(self.root/'brief.txt').write_text('Changed');self.assertRaisesRegex(ValueError,'Source bytes changed',self.validate)
    def test_documented_identity_uncertainty(self):self.d['policy']='documented';r=self.requirement('floor');r['basis']='estimated';self.assertTrue(self.validate()[3]);r['identity_critical']=False;self.assertFalse(self.validate()[3])
    def test_unknown_camera_source(self):self.scene['cameras'][0]['source']='missing';self.save_scene();self.assertRaises(ValueError,self.validate)
    def test_wrong_rig_shape(self):self.scene['rigs'][0]['shapes'][0]['keys'][0]['value']=1;self.save_scene();self.assertRaises(ValueError,self.validate)
    def test_non_neutral_pose(self):self.scene['rigs'][0]['keys']['head'][0]['rotation']=[0,1,0];self.save_scene();self.assertRaises(ValueError,self.validate)
    def test_duplicate_bone_attachment(self):self.scene['rigs'][0]['attachments'].append(self.scene['rigs'][0]['attachments'][0]);self.save_scene();self.assertRaises(ValueError,self.validate)
    def test_motion_frame_budget(self):self.d['render'].update(sequence=True,size=[1280,720],max_frames=10);self.assertRaisesRegex(ValueError,'frame budget',self.validate)
    def test_motion_cut_order(self):self.scene['timeline']['cuts']=[{'frame':12,'camera':'wide'}];self.save_scene();self.assertRaises(ValueError,self.validate)
    def test_unsafe_path(self):self.d['inputs']=['../bad'];self.assertRaises(ValueError,self.validate)
    def test_catalogue_coverage(self):self.assertEqual(len(CATALOG),104);self.assertTrue(all(k in resolve([k]) for k in CATALOG));self.assertIn('environment-artist',resolve(['measured-architecture']))

class GeometryTests(unittest.TestCase):
    def wall(self):return {'id':'wall','start':[0,0],'end':[4,0],'height':3,'thickness':.2,'material':'plaster','openings':[{'id':'door','span':[1,2],'vertical':[0,2]}]}
    def test_wall_volume(self):p=wall_parts(self.wall());self.assertAlmostEqual(sum(math.prod(x['size']) for x in p),2.0)
    def test_wall_real_aperture(self):
        for p in wall_parts(self.wall()):x,y,z=p['position'];w,d,h=p['size'];self.assertFalse(x-w/2<1.5<x+w/2 and z-h/2<1<z+h/2)
    def test_angled_wall(self):s=self.wall();s['end']=[0,4];p=wall_parts(s);self.assertTrue(all(x['rotation'][2]==90 for x in p));self.assertAlmostEqual(sum(math.prod(x['size']) for x in p),2.)
    def test_overlapping_apertures(self):s=self.wall();s['openings'].append({'id':'other','span':[1.5,2.5],'vertical':[1,2]});self.assertRaises(ValueError,wall_parts,s)
    def test_weights_normalized(self):
        b={'left':([0,0,0],[0,0,1]),'right':([1,0,0],[1,0,1])};w=weight_segments([([0,0,.5],{'left'}),([.5,0,.5],{'left','right'})],b,.2);self.assertEqual(w[0],{'left':1.0});self.assertAlmostEqual(sum(w[1].values()),1);self.assertAlmostEqual(w[1]['left'],.5)
    def test_weight_mask_empty(self):self.assertRaises(ValueError,weight_segments,[([0,0,0],set())],{'a':([0,0,0],[0,0,1])},.1)
    def test_edge_audit(self):r=edge_audit([[0,0,0],[1,0,0]],[[0,0,0],[2,0,0]],[(0,1)],.7,1.3);self.assertEqual(r['violations'],1);self.assertEqual(r['max_ratio'],2)
    def test_degenerate_edge(self):self.assertRaises(ValueError,edge_audit,[[0,0,0],[0,0,0]],[[0,0,0],[1,0,0]],[(0,1)],.7,1.3)
    def test_support_footprint(self):b={'a':[[0,0,1],[1,1,2]],'b':[[-1,-1,0],[2,2,1]]};self.assertTrue(relation({'a':'a','b':'b','kind':'support','tolerance':.001},b)[0]);b['a'][1][0]=3;self.assertFalse(relation({'a':'a','b':'b','kind':'support','tolerance':.001},b)[0])
    def test_mount_side(self):b={'a':[[0,0,.1],[1,0,.8]],'b':[[-.1,0,0],[1.1,.1,1]]};self.assertTrue(relation({'a':'a','b':'b','kind':'mount','axis':1,'side':-1,'tolerance':.001},b)[0]);self.assertFalse(relation({'a':'a','b':'b','kind':'mount','axis':1,'side':1,'tolerance':.001},b)[0])
    def test_clearance(self):b={'a':[[0,0,0],[1,1,1]],'b':[[2,0,0],[3,1,1]]};self.assertTrue(relation({'a':'a','b':'b','kind':'clearance','distance':1,'tolerance':0},b)[0])
    def test_camera_cut_clock(self):t={'start':1,'end':24,'fps':24,'cuts':[{'frame':1,'camera':'a'},{'frame':12,'camera':'b'}]};motion.validate_clock(t,{'a':1,'b':1},ROOT);self.assertEqual(motion.camera_at(t,{'a':1,'b':1},11),'a');self.assertEqual(motion.camera_at(t,{'a':1,'b':1},12),'b')
    def test_path_traversal(self):self.assertRaises(ValueError,rel,ROOT,'../../x')

if __name__=='__main__':unittest.main()
