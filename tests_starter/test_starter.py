"""Host-side integration checks; synthetic probe fixtures never certify Blender."""
import copy,io,json,tempfile,unittest,zipfile
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace
from PIL import Image
from character_engine import starter_library as L
from rigging_engine import starter_profile as P, starter_blender as B, native_armature as N
from reference_engine.common import write,digest
from reference_engine.runtime import town
from production_engine import coordination as C

class Starter(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp=tempfile.TemporaryDirectory();cls.d=Path(cls.tmp.name);cls.lib=cls.d/'private'
        cls.rigzip=cls.d/'rigs.zip';cls.facezip=cls.d/'faces.zip'
        with zipfile.ZipFile(cls.rigzip,'w') as z:
            for k,(file,*_) in L.RIGS.items():z.writestr(file,b'BLENDER-v340'+k.encode())
            z.writestr('addon.py','raise RuntimeError("never execute")');z.writestr('README.txt','Synthetic fixture only')
        with zipfile.ZipFile(cls.facezip,'w') as z:
            for name in ('Neutral','Happy','Mouth A'):
                b=io.BytesIO();Image.new('RGBA',(8,8),(0,0,0,0)).save(b,format='PNG');z.writestr(name+'.png',b.getvalue())
        L.install_packs(cls.rigzip,cls.facezip,private=True,library=cls.lib)
        cls.faces={r['name']:r['id'] for r in L.catalog(cls.lib)['faces']}
        for rig in L.RIGS:P.prepare_profile(rig,cls.probe(rig),cls.review(),cls.lib)
    @classmethod
    def tearDownClass(cls):cls.tmp.cleanup()
    @classmethod
    def probe(cls,rig):
        _,row=L.asset('rigs',rig,cls.lib);switches=[dict(bone=b,property=p,target=t,value=0,tested_influences=[0.,1.]) for b,p,t in L.switch_controls(rig)]
        names=set(L.PRIMARY.values())|set(L.EXTRA.values())|{r[k] for r in switches for k in ('bone','target')}
        return dict(schema='starter-blender-probe/v1',rig=rig,source_sha256=row['sha256'],collection=row['collection'],armature=row['armature_candidate'],blender='synthetic-test-only',bones={n:dict(axis=[1,0,0,0],neutral=[1,0,0,0],parent='Lowertorso' if n in L.PRIMARY.values() and n!='Lowertorso' else None) for n in names},control_responses={n:[.12]*3 for n in names},mesh_responses={n:[.01]*3 for n in names},fk_switches=switches,unresolved_ik=[],invalid_drivers=[],bounds={'min':[-1,-1,0],'max':[1,1,4]},visible_meshes=['Face'],image_nodes=[{'object':'Face','slot':0,'node':['Image']}])
    @classmethod
    def review(cls):return dict(reviewed=True,notes='Synthetic fixture, not actual calibration',forward_yaw_degrees=0,face_target={'object':'Face','slot':0,'node':['Image']},expressions={'neutral':cls.faces['Neutral'],'happy':cls.faces['Happy'],'viseme:a':cls.faces['Mouth A']})
    def test_install_all(self):
        self.assertEqual(L.audit(self.lib),dict(rigs=7,faces=3,verified=True,private_only=True));self.assertFalse(list(self.lib.rglob('*.py')))
    def test_private_authorization(self):
        self.assertRaises(ValueError,L.install_packs,self.rigzip,self.facezip,library=self.d/'denied')
    def test_no_overwrite(self):
        self.assertRaises(ValueError,L.install_packs,self.rigzip,self.facezip,private=True,library=self.lib)
    def test_seven_profiles(self):
        for r in L.RIGS:
            p,h=P.get(r,self.lib);self.assertEqual(p['primary'],L.PRIMARY);self.assertEqual(h['rig'],self.probe(r)['source_sha256'])
    def test_renderer_probe_requires_matching_calibration(self):
        rig='boy'
        profile,hashes=P.get(rig,self.lib)
        sha=hashes['profile']
        baseline=profile['probe']
        self.assertIs(P.renderer_probe(profile,sha,baseline['blender'],self.lib),baseline)
        self.assertRaisesRegex(ValueError,'No verified Starter calibration',P.renderer_probe,
                               profile,sha,'5.0.0',self.lib)
        path=self.lib/'blender_profiles'/'5.0.0'/(rig+'.json')
        self.addCleanup(path.unlink,missing_ok=True)
        measured=copy.deepcopy(baseline)
        measured['blender']='5.0.0'
        record={'schema':'starter-blender-compatibility/v1','profile_sha256':sha,'probe':measured}
        write(path,record)
        self.assertEqual(P.renderer_probe(profile,sha,'5.0.0',self.lib),measured)
        self.assertRaisesRegex(ValueError,'stale',P.renderer_probe,profile,'0'*64,'5.0.0',self.lib)
        measured['bounds']['max'][2]+=1
        write(path,record)
        self.assertRaisesRegex(ValueError,'calibration changed: bounds',P.renderer_probe,
                               profile,sha,'5.0.0',self.lib)

    def test_switch_variants(self):
        self.assertEqual(len(L.switch_controls('blocky')),4);self.assertEqual(len(L.switch_controls('boy')),6);self.assertIn(('Left Leg Settings','ToeIK','Toe.L'),L.switch_controls('man'));self.assertIn(('Foot Settings.R','IK/FK Switch','Lowerleg.R'),L.switch_controls('girl'))
    def test_missing_fk(self):
        r=self.probe('man');r['fk_switches'].pop();self.assertRaises(ValueError,P.probe_contract,r,'man',self.lib)
    def test_invalid_fk(self):
        r=self.probe('blocky');r['fk_switches'][0]['tested_influences']=[.5,1];self.assertRaises(ValueError,P.probe_contract,r,'blocky',self.lib)
    def test_toe_disabled(self):
        r=self.probe('girl');r['fk_switches'][-1]['tested_influences']=[0,0];P.probe_contract(r,'girl',self.lib)
    def test_effective_ik(self):
        self.assertEqual(B.effective_ik(SimpleNamespace(mute=False,enabled=False,influence=1)),0);self.assertEqual(B.effective_ik(SimpleNamespace(mute=False,influence=.8)),.8)
    def test_stale_probe(self):
        r=self.probe('woman');r['source_sha256']='0'*64;self.assertRaises(ValueError,P.probe_contract,r,'woman',self.lib)
    def test_invalid_driver(self):
        r=self.probe('boy');r['invalid_drivers']=['x'];self.assertRaises(ValueError,P.probe_contract,r,'boy',self.lib)
    def test_review_required(self):
        r=self.review();r['reviewed']=False;self.assertRaises(ValueError,P.prepare_profile,'blocky',self.probe('blocky'),r,self.lib)
    def test_placement_clock(self):
        spec={'starter':'man','controls':{'Hand.L':[[0,[1,0,0,0]],[.5,[1,0,0,0]]]},'face_keys':[[0,self.faces['Happy']]]};p=P.placement(spec,1,self.lib);self.assertEqual(p['files'][self.faces['Happy']],L.asset('faces',self.faces['Happy'],self.lib)[1]['sha256']);self.assertRaises(ValueError,P.placement,spec,.1,self.lib)
    def test_unknown_control(self):self.assertRaises(ValueError,P.placement,{'starter':'boy','controls':{'random':[[0,[1,0,0,0]]]}},1,self.lib)
    def test_bad_quaternion(self):self.assertRaises(ValueError,P.placement,{'starter':'boy','controls':{'Hand.L':[[0,[2,0,0,0]]]}},1,self.lib)
    def test_face_selection(self):
        e=self.review()['expressions'];self.assertEqual(P.select_face({'facial':{'emotion':'happy'}},e,[],0),self.faces['Happy']);self.assertEqual(P.select_face({'facial':{'viseme':'a'}},e,[],.1),self.faces['Mouth A']);self.assertRaises(ValueError,P.select_face,{'facial':{'viseme':'o'}},e,[],0)
    def test_native_bake_and_report(self):
        p=town();scene=p.anim.Scene('starter_fixture',duration=1,set_name='baseplate');a=scene.actor('hero',avatar='ben');scene.actor('other',avatar='ben',x=3);a.key(0,{'root.z':0,'rarm.swing':0});a.key(.5,{'rarm.swing':45});scene.cut(0,pos=(0,-10,4),target=(0,0,3))
        with patch.object(L,'LIB',self.lib):N.bind(scene,{'hero':{'starter':'blocky'}});data=scene.bake(24)
        self.assertEqual(len(data['frames']),24);self.assertIn('starter_ground',data['frames'][0]['actors']['hero']);self.assertNotIn('starter_ground',data['frames'][0]['actors']['other']);self.assertNotEqual(data['frames'][0]['actors']['hero']['joints'],data['frames'][12]['actors']['hero']['joints']);self.assertRaises(ValueError,P.render_report,data,{})
        row={'rig':'blocky','files':data['articulated']['hero']['files'],'frames':24,'ground_samples':24,'maximum_ground_adjustment':.1,'maximum_ground_step':.1,'maximum_ground_residual':0.,'grounding':'evaluated_mesh_vertical','private_only':True};P.render_report(data,{'starter_rigs':{'hero':row}})
    def test_native_contact_rejected(self):
        a=SimpleNamespace(name='hero',held=['prop']);s=SimpleNamespace(duration=1)
        with patch.object(L,'LIB',self.lib):self.assertRaises(ValueError,P.bind_actor,s,a,{'starter':'girl'})
    def test_coordination(self):
        for n in ('script.txt','plan.json','voice.wav','timings.json'):(self.d/n).write_text('{}')
        r={'schema':C.SCHEMA,'project':'episode','mode':'script','source':'script.txt','direction':{'kind':'manual','plan':'plan.json'},'voice':{'kind':'prepared','audio':'voice.wav','timings':'timings.json'},'starter_cast':{'hero':'girl'}}
        with patch.object(L,'LIB',self.lib):
            ids=[t['id'] for t in C.compile_recipe(r,self.d)['tasks']];self.assertLess(ids.index('clock'),ids.index('starter_cast'));self.assertLess(ids.index('starter_cast'),ids.index('direction_review'));r['starter_rigs']=[{'beat':0,'actor':'hero','starter':'boy'}];self.assertRaises(ValueError,C.compile_recipe,r,self.d)
    def test_no_deformation_rejected(self):
        r=self.probe('blocky');r['mesh_responses']['Head']=[0,0,0];self.assertRaises(ValueError,P.probe_contract,r,'blocky',self.lib)
    def test_bad_parent_rejected(self):
        r=self.probe('blocky');r['bones']['Head']['parent']=None;self.assertRaises(ValueError,P.probe_contract,r,'blocky',self.lib)
    def test_face_review_sheets(self):
        output=self.d/'sheets';r=L.face_sheets(output,self.lib);self.assertEqual((r['pages'],r['faces'],r['reviewed']),(1,3,0));self.assertTrue((output/'faces_01.png').exists())
    def test_mesh_displacement(self):
        self.assertAlmostEqual(B.mesh_displacement({'a':(2,[(0,0,0),(1,0,0)])},{'a':(2,[(0,0,.2),(1,0,0)])}),.2);self.assertRaises(ValueError,B.mesh_displacement,{'a':(1,[(0,0,0)])},{'a':(2,[(0,0,0)])})
    def test_atomic_script_cast(self):
        from production_engine import workflow
        from studio_tools import apply_starter_placements
        from reference_engine.common import B,read
        import shutil
        name='test_starter_cast_host';d=B/'clips'/name
        source=self.d/'cast_script.txt';source.write_text('Hello. Goodbye.')
        self.assertFalse(d.exists())
        try:
            workflow.initialize(name,'script',source);doc=read(d/'plan.json');doc['cast']={'hero':'ben','native':'ben'}
            for b in doc['beats']:b.update(set='baseplate',place={'hero':[0,0,0],'native':[3,0,0]},do=[],life=[0,0],shots=[{'at':0,'on':'hero','size':'medium','height':'chest','az':0,'move':'hold','amount':0,'drift':0}])
            write(d/'plan.json',doc);clock=workflow.script_clock(d)
            with patch.object(L,'LIB',self.lib):
                result=apply_starter_placements(d,cast={'hero':'woman'});self.assertEqual(len(result['placements']),2)
                before=digest(d/'plan.json');self.assertRaises(ValueError,apply_starter_placements,d,cast={'hero':'boy'});self.assertEqual(before,digest(d/'plan.json'))
            final=read(d/'plan.json');self.assertEqual(final['cast'],doc['cast']);self.assertEqual(clock,workflow.script_clock(d));self.assertTrue(all(b['articulated']=={'hero':{'starter':'woman'}} and not b['review']['visual'] for b in final['beats']))
        finally:shutil.rmtree(d,ignore_errors=True)
    def test_reference_bake_preserves_clock(self):
        from reference_engine.runtime import load_clip
        doc={'total_frames':30,'cast':{'hero':'ben'},'beats':[{'start_frame':0,'end_frame':30,'set':'baseplate','place':{'hero':[0,0,0]},'do':[],'life':[0,0],'shots':[{'at':0,'on':'hero','size':'medium','height':'chest','az':0,'move':'hold','amount':0,'drift':0}],'articulated':{'hero':{'starter':'superhero'}},'motion':{'dialogue':[{'actor':'hero','phonemes':[{'start':.2,'end':.4,'viseme':'a'}]}]}}]}
        with patch.object(L,'LIB',self.lib):
            fps,_,_,build=load_clip(self.d,doc);data=build(0).bake(fps)
        self.assertEqual((fps,len(data['frames'])),(30,30));self.assertEqual(data['frames'][6]['actors']['hero']['facial']['viseme'],'a');self.assertEqual(data['frames'][12]['actors']['hero']['facial']['viseme'],'rest')
    def test_no_calibration_no_binding(self):
        p=self.lib/'profiles'/'superhero.json';raw=p.read_bytes();p.unlink()
        try:self.assertRaises(ValueError,P.placement,{'starter':'superhero'},1,self.lib)
        finally:p.write_bytes(raw)

if __name__=='__main__':unittest.main()
