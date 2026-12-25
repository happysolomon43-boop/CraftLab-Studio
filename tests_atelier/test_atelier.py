"""Actual host assembly/PNG composition; rig-control evidence is synthetic only."""
import copy,io,shutil,tempfile,unittest,zipfile
from pathlib import Path
from unittest.mock import patch
from PIL import Image,ImageDraw,ImageChops
from character_engine import atelier,portrait,faces,library,geometry,starter_library as L
from rigging_engine import anatomy,starter_profile as P
from reference_engine.common import read,write,digest
from reference_engine.runtime import load_clip,town

class Atelier(unittest.TestCase):
    name='atelier_test_subject_v1';variant=name+'_winter'
    @classmethod
    def setUpClass(cls):
        cls.tmp=tempfile.TemporaryDirectory();cls.d=Path(cls.tmp.name);cls.lib=cls.d/'private'
        cls.addClassCleanup(cls.tmp.cleanup)
        for name in (cls.name,cls.variant):
            p=library.ASSETS/name
            if p.exists():raise RuntimeError('Fixture already exists')
            cls.addClassCleanup(shutil.rmtree,p,True)
        with zipfile.ZipFile(cls.d/'rigs.zip','w') as z:
            for r,(f,*_) in L.RIGS.items():z.writestr(f,b'BLENDER-v340'+r.encode())
        with zipfile.ZipFile(cls.d/'faces.zip','w') as z:
            for name in ('Neutral','Happy','Sad'):
                im=Image.new('RGBA',(128,128));d=ImageDraw.Draw(im)
                for x in (44,84):d.ellipse((x-5,24,x+5,40),fill='black')
                if name=='Happy':d.arc((44,60,84,94),0,180,fill='black',width=4)
                elif name=='Sad':d.arc((44,72,84,100),180,360,fill='black',width=4)
                else:d.line((48,76,80,76),fill='black',width=4)
                buf=io.BytesIO();im.save(buf,format='PNG');z.writestr(name+'.png',buf.getvalue())
        L.install_packs(cls.d/'rigs.zip',cls.d/'faces.zip',private=True,library=cls.lib)
        cls.ids={x['name']:x['id'] for x in L.catalog(cls.lib)['faces']}
        cls.portrait={'reviewed':True,'notes':'Synthetic image fixture only','resolution':384,'expressions':{x.lower():cls.ids[x] for x in ('Neutral','Happy','Sad')},'eyes':[.1,.1,.9,.45],'mouth':[.2,.45,.8,.85],'eye_motion':{'neutral':[[.25,.12,.44,.37],[.56,.12,.75,.37]],'happy':[[.25,.12,.44,.37],[.56,.12,.75,.37]]}}
        cls.matrix=[[1,0,0,0],[0,1,0,0],[0,0,1,0],[0,0,0,1]]
        cls.target={'object':'Face','slot':0,'node':['Image']};cls.body={'object':'Body','slot':0,'node':['Body Image']};cls.skin={'object':'Face','slot':0,'node':['Skin'],'socket':'Base Color'}
        for rig in L.RIGS:
            _,r=L.asset('rigs',rig,cls.lib);switches=[dict(bone=b,property=p,target=t,value=0,tested_influences=[0.,1.]) for b,p,t in L.switch_controls(rig)];names=set(L.PRIMARY.values())|set(L.EXTRA.values())|{x[k] for x in switches for k in ('bone','target')}
            probe=dict(schema='starter-blender-probe/v1',rig=rig,source_sha256=r['sha256'],collection=r['collection'],armature=r['armature_candidate'],blender='synthetic-fixture-only',bones={n:dict(axis=[1,0,0,0],neutral=[1,0,0,0],parent='Lowertorso' if n in L.PRIMARY.values() and n!='Lowertorso' else None) for n in names},control_responses={n:[.12]*3 for n in names},mesh_responses={n:[.01]*3 for n in names},fk_switches=switches,unresolved_ik=[],invalid_drivers=[],bounds={'min':[-1,-1,0],'max':[1,1,4]},visible_meshes=['Face','Body','Source Hair'],image_nodes=[cls.target,cls.body],anatomy_evidence={'skin_sockets':[cls.skin],'uv_layers':[{'object':name,'slot':0,'layer':'UV','active':True,'bounds':[0,0,1,1],'loops':6} for name in ('Face','Body')],'bone_world':{n:cls.matrix for n in names}})
            P.prepare_profile(rig,probe,dict(reviewed=True,notes='Synthetic fixture only',forward_yaw_degrees=0,face_target=cls.target,expressions={'neutral':cls.ids['Neutral']}),cls.lib)
            _,h=P.get(rig,cls.lib);r=cls.anatomy_review(h);anatomy.register(rig,r,cls.lib)
        recipe={'kind':'identity','identity':'atelier_test_subject','base':'ben','description':'Synthetic test assembly','skin':'#dbaf8c','hair':[{'kind':'short','color':'#322222'}],'identity_accessories':[{'kind':'glasses'}],'outfit':{'top':{'style':'tee','color':'#336699'},'bottom':{'style':'slacks','color':'#332244'}},'atelier':{'body_style':'auto','preferred_styles':['boy','blocky'],'portrait':cls.portrait}}
        write(cls.d/'recipe.json',recipe)
        with patch.object(L,'LIB',cls.lib):
            library.build(cls.d/'recipe.json');write(cls.d/'outfit.json',{'kind':'outfit','identity':'atelier_test_subject','outfit_name':'winter','outfit':{'top':{'style':'tee','color':'#884422'},'bottom':{'style':'slacks','color':'#442288'}},'clothing':[{'kind':'scarf','color':'#bb3355'}]});library.build(cls.d/'outfit.json')
    @classmethod
    def anatomy_review(cls,h):
        return {'reviewed':True,'notes':'Synthetic diagnostic fixture only','profile_sha256':h['profile'],'body_targets':[{'target':cls.body,'size':[128,64],'patches':[{'source':[0,0,1,1],'destination':[0,0,1,1],'rotation':0,'flip_x':False}]}],'face_uv':[0,0,1,1],'skin_targets':[cls.skin],'attachments':{k:{'bone':v,'matrix':cls.matrix,'categories':['hair','identity','accessory','clothing']} for k,v in L.PRIMARY.items()},'omit_meshes':['Source Hair']}
    def data(self):return read(library.asset(self.name)/'avatar.json')
    def test_seven_component_foundations(self):
        data=self.data()
        for rig in L.RIGS:
            r=atelier.resolve(data,{'body_style':rig},library.asset(self.name),self.lib);self.assertEqual(r['foundation'],rig);self.assertIn('anatomy',r['profile_files'])
    def test_sculpted_foundation_explicit_selection(self):
        _,source=L.asset('rigs','girl',self.lib)
        edits={'source_sha256':source['sha256'],'meshes':{'Body':{'geometry_sha256':'a'*64,'regions':{'upper':{'groups':['Uppertorso']}},'operations':[{'tool':'scale','region':'upper','factor':[1.1,1.,1.],'strength':1}]}}}
        r=atelier.resolve(self.data(),{'body_style':'girl','foundation_edits':edits},library.asset(self.name),self.lib)
        self.assertEqual(r['foundation'],'girl');self.assertEqual(r['foundation_edits'],edits)
        wrong=copy.deepcopy(edits);wrong['source_sha256']='b'*64
        with self.assertRaisesRegex(ValueError,'source changed'):atelier.resolve(self.data(),{'body_style':'girl','foundation_edits':wrong},library.asset(self.name),self.lib)
        wrong=copy.deepcopy(edits);wrong['meshes']['Source Hair']=wrong['meshes'].pop('Body')
        with self.assertRaisesRegex(ValueError,'visible meshes'):atelier.resolve(self.data(),{'body_style':'girl','foundation_edits':wrong},library.asset(self.name),self.lib)
    def test_persistent_assembled_identity(self):
        d=self.data();self.assertEqual(d['atelier']['foundation'],'boy');self.assertEqual(d['atelier']['portrait']['artwork']['neutral']['id'],self.ids['Neutral']);self.assertGreater(len(d['accessories']),0)
        with patch.object(L,'LIB',self.lib):b=atelier.binding(self.name);self.assertEqual(b['component_count'],len(d['accessories']));self.assertEqual(b['starter'],'boy')
    def test_production_pins_calibrated_identity_and_native_load(self):
        from director_engine.creative import requirements as R
        with patch.object(L,'LIB',self.lib):
            dep=R.revision('character',self.name);spec=atelier.binding(self.name)
            self.assertEqual(dep['atelier']['starter'],spec['starter'])
            self.assertEqual(dep['atelier']['files'],spec['files'])
            self.assertIn('calibrated_atelier_foundation',dep['capabilities'])
            row={'id':'actor','kind':'character','asset_id':self.name,'instance':'subject','dependency':dep,'spans':[{'beat':0,'start_frame':0,'end_frame':1,'placement':{}}]}
            frames=[{'actors':{'subject':{'vis':True}}}]
            args=([row],0,24,'baseplate',{'subject':self.name},[],frames,{})
            with self.assertRaisesRegex(ValueError,'Pinned Atelier'):
                R.verify_bake(*args)
            bindings=R.verify_bake(*args,{'subject':spec})
            bake={'frames':frames,'requirement_bindings':bindings}
            report={'required_features_loaded':[{'id':'actor','kind':'character','instance':'subject','asset_id':self.name,'revision':dep['revision']}], 'starter_rigs':{'subject':{'atelier_avatar':self.name,'rig':spec['starter'],'files':spec['files'],'frames':1,'visible_meshes':2}}}
            R.verify_render(bake,report)
            report['starter_rigs']['subject']['visible_meshes']=0
            with self.assertRaisesRegex(ValueError,'Missing evaluated Atelier'):
                R.verify_render(bake,report)
    def test_foundation_resolution_is_not_implicit_artistic_approval(self):
        d=self.data();root=library.asset(self.name)
        r=atelier.resolve(d,{'body_style':'auto'},root,self.lib)
        self.assertFalse(r['foundation_explicit']);self.assertEqual(r['foundation_candidates'],['blocky'])
        r=atelier.resolve(d,{'body_style':'auto','preferred_styles':['boy','blocky']},root,self.lib)
        self.assertTrue(r['foundation_explicit']);self.assertEqual(r['foundation_candidates'],['boy','blocky'])
    def test_outfit_preserves_identity(self):
        library.consistent(self.name,self.variant);a=self.data();b=read(library.asset(self.variant)/'avatar.json');self.assertEqual(a['atelier'],b['atelier']);self.assertNotEqual(a['atelier_surfaces'][0]['sha256'],b['atelier_surfaces'][0]['sha256']);self.assertGreater(len(b['accessories']),len(a['accessories']))
    def test_native_capability_fallback(self):
        r=atelier.resolve(self.data(),{'body_style':'auto','preferred_styles':['boy'],'needs':['precise_contacts']},library.asset(self.name),self.lib);self.assertEqual(r['foundation'],'native');self.assertIn('precise_contacts',r['candidate_failures'][0]['reason'])
    def test_strict_body_requirement(self):
        with self.assertRaisesRegex(ValueError,'Cannot assemble'):atelier.resolve(self.data(),{'body_style':'boy','needs':['held_objects']},library.asset(self.name),self.lib)
    def test_custom_geometry_retained(self):
        d=self.data();d['proportions']['width']=1.1;r=atelier.resolve(d,{'body_style':'auto'},library.asset(self.name),self.lib);self.assertEqual(r['foundation'],'native');self.assertIn('proportions',r['candidate_failures'][0]['reason'])
    def test_no_calibration_no_claim(self):
        r=atelier.resolve(self.data(),{'body_style':'auto'},library.asset(self.name),self.d/'uninstalled_library')
        self.assertEqual(r['foundation'],'native')

    def test_measured_atlas_coordinates_and_skin_padding(self):
        source=Image.new('RGBA',(2,1),'red')
        source.putpixel((1,0),(0,0,255,255))
        uv=Image.new('RGB',(3,1))
        uv.putdata([(63,127,255),(191,127,239),(255,255,255)])
        path=self.d/'uv-test.png'
        uv.save(path)
        target=atelier.geometry_texture(source,path,[3,1],(10,20,30))
        self.assertEqual(list(target.getdata()),[(255,0,0,255),(0,0,255,255),(10,20,30,255)])
    def test_unsupported_material(self):
        d=self.data();d['body_pbr']={'normal':'foo'};self.assertRaises(ValueError,atelier.resolve,d,{'body_style':'boy'},library.asset(self.name),self.lib)
    def test_anatomy_stale(self):
        _,h=P.get('boy',self.lib);r=self.anatomy_review(h);r['profile_sha256']='0'*64;self.assertRaises(ValueError,anatomy.validate,'boy',r,self.lib)
    def test_uv_overlap(self):
        _,h=P.get('boy',self.lib);r=self.anatomy_review(h);r['body_targets'][0]['patches']*=2;self.assertRaisesRegex(ValueError,'Overlapping',anatomy.validate,'boy',r,self.lib)
    def test_attachment_reflection(self):
        m=copy.deepcopy(self.matrix);m[0][0]=-1;self.assertRaises(ValueError,anatomy.transform,m)
    def test_unmeasured_skin_socket(self):
        _,h=P.get('boy',self.lib);r=self.anatomy_review(h);r['skin_targets'][0]=dict(self.skin,socket='Unmeasured');self.assertRaisesRegex(ValueError,'measured probe',anatomy.validate,'boy',r,self.lib)
    def test_cannot_omit_body(self):
        _,h=P.get('boy',self.lib);r=self.anatomy_review(h);r['omit_meshes']=['Body'];self.assertRaisesRegex(ValueError,'Cannot omit',anatomy.validate,'boy',r,self.lib)
    def test_texture_flip(self):
        im=Image.new('RGBA',(4,2),'red');im.paste('blue',(2,0,4,2));out=atelier.remap_image(im,[4,2],[{'source':[0,0,1,1],'destination':[0,0,1,1],'rotation':0,'flip_x':True}],(0,0,0));self.assertEqual(out.getpixel((0,0)),(0,0,255,255));self.assertEqual(out.getpixel((3,0)),(255,0,0,255))
    def test_portrait_overlap(self):
        r=copy.deepcopy(self.portrait);r['mouth']=[.1,.1,.8,.8];self.assertRaises(ValueError,portrait.validate,r,self.lib)
    def test_eye_mask_no_clipped_feature(self):
        im=Image.new('RGBA',(100,100));ImageDraw.Draw(im).rectangle((20,10,40,30),fill='black');self.assertRaisesRegex(ValueError,'clips artwork',portrait.deform_eyes,im,[[.2,.1,.4,.3],[.6,.1,.8,.3]],[.1,.05,.9,.45],0,1)
    def state(self,viseme='rest',blink=0,gaze=0):return {'emotion':'happy','strength':4,'gaze':gaze,'blink':blink,'viseme':viseme}
    def test_speech_preserves_hd_eyes(self):
        d=library.asset(self.name);a=portrait.compose_frame(d,self.state());b=portrait.compose_frame(d,self.state('a'));self.assertIsNone(ImageChops.difference(a.crop((0,0,384,172)),b.crop((0,0,384,172))).getbbox(alpha_only=False));self.assertIsNotNone(ImageChops.difference(a,b).getbbox(alpha_only=False))
    def test_blink_retains_mouth(self):
        d=library.asset(self.name);a=portrait.compose_frame(d,self.state('o'));b=portrait.compose_frame(d,self.state('o',2));self.assertIsNone(ImageChops.difference(a.crop((0,173,384,384)),b.crop((0,173,384,384))).getbbox(alpha_only=False));self.assertIsNotNone(ImageChops.difference(a,b).getbbox(alpha_only=False))
    def test_gaze_moves_independent_art(self):
        d=library.asset(self.name);a=portrait.compose_frame(d,self.state('m'));b=portrait.compose_frame(d,self.state('m',0,1));self.assertIsNone(ImageChops.difference(a.crop((0,173,384,384)),b.crop((0,173,384,384))).getbbox(alpha_only=False));self.assertIsNotNone(ImageChops.difference(a,b).getbbox(alpha_only=False))
    def test_viseme_relative_size(self):
        d=library.asset(self.name);a=Image.open(d/'faces/viseme_a.png').getbbox();m=Image.open(d/'faces/viseme_m.png').getbbox();self.assertGreater(a[3]-a[1],2*(m[3]-m[1]))
    def reference(self,root):
        doc={'total_frames':30,'cast':{'hero':self.name,'native':'ben'},'characters':{'hero':{'wardrobe':{'winter':self.variant}}},'beats':[{'start_frame':0,'end_frame':30,'set':'baseplate','place':{'hero':[0,0,0],'native':[3,0,0]},'do':[],'wardrobe':{'hero':'winter'},'facial':{'hero':[{'at':0,'emotion':'happy','blink':0},{'at':.2,'viseme':'a'},{'at':.4,'viseme':'rest'}]},'articulation':{'hero':{'elbow.left':[[0,[1,0,0,0]],[.5,[.9238795325,.3826834324,0,0]]]}},'shots':[{'at':0,'on':'hero','size':'medium','move':'hold','amount':0}]}]}
        fps,_,_,build=load_clip(root,doc);return build(0).bake(fps)
    def test_reference_identity_and_canonical_clock(self):
        with patch.object(L,'LIB',self.lib),tempfile.TemporaryDirectory() as td:
            root=Path(td);data=self.reference(root);self.assertEqual(len(data['frames']),30);self.assertEqual(data['actors']['hero'],self.variant);self.assertEqual(set(data['articulated']),{'hero'});self.assertIn('Lowerarm.L',data['articulated']['hero']['controls']);self.assertEqual(data['frames'][6]['actors']['hero']['facial']['viseme'],'a');self.assertEqual(data['frames'][12]['actors']['hero']['facial']['viseme'],'rest');out=root/'bake.json';atelier.prepare_portraits(data,out);ev,images=atelier.validate_portrait_timeline(data,'hero',data['articulated']['hero'],out);self.assertNotEqual(ev['frames'][0],ev['frames'][6]);self.assertGreater(len(set(ev['frames'][12:])),1);self.assertGreater(len(images),2)
            ev['frames'][6]=ev['frames'][0];self.assertRaises(ValueError,atelier.validate_portrait_timeline,data,'hero',data['articulated']['hero'],out)
    def test_reject_changed_portrait_image(self):
        with patch.object(L,'LIB',self.lib),tempfile.TemporaryDirectory() as td:
            root=Path(td);data=self.reference(root);out=root/'bake.json';atelier.prepare_portraits(data,out);ev,images=atelier.validate_portrait_timeline(data,'hero',data['articulated']['hero'],out);next(iter(images.values())).write_bytes(b'broken');self.assertRaises(ValueError,atelier.validate_portrait_timeline,data,'hero',data['articulated']['hero'],out)
    def test_script_clock_and_mixed_actors(self):
        with patch.object(L,'LIB',self.lib),tempfile.TemporaryDirectory() as td:
            root=Path(td);write(root/'plan.json',{'cast':{'hero':self.name,'native':'ben'},'beats':[{'text':'Hello there friend','set':'baseplate','place':{'hero':[0,0,0],'native':[3,0,0]},'do':[],'facial':{'hero':[{'at':'w0','emotion':'happy'},{'at':'w1','viseme':'o'}]},'life':[0,0],'shots':[{'at':0,'on':'hero','size':'medium','move':'hold'}]}]});p=town();plan=p.Plan(str(root));data=p.build_beat(plan,0).bake(24);self.assertEqual(data['fps'],24);self.assertEqual(set(data['articulated']),{'hero'});self.assertTrue(any(f['actors']['hero']['facial']['viseme']=='o' for f in data['frames']))
    def test_semantic_joint_requires_supported_calibration(self):
        with patch.object(L,'LIB',self.lib):
            raw={'starter':'boy','atelier_avatar':self.name,'joint_tracks':{'unknown':[[0,[1,0,0,0]]]}};self.assertRaises(ValueError,P.placement,raw,1);raw['joint_tracks']={'wrist.left':[[0,[1,0,0,0]],[2,[1,0,0,0]]]};self.assertRaises(ValueError,P.placement,raw,1)
    def test_missing_renderer_evidence_rejected(self):
        with patch.object(L,'LIB',self.lib),tempfile.TemporaryDirectory() as td:
            data=self.reference(Path(td));self.assertRaises(ValueError,P.render_report,data,{})

    def test_inspection_discloses_proxy(self):
        from character_engine.inspection import inspect
        with patch.object(L,'LIB',self.lib):
            r=inspect(self.name);self.assertEqual(r['diagnostic_geometry'],'native_staging_proxy');self.assertEqual(r['binding']['starter'],'boy')
    def test_quality_evaluated_geometry_evidence(self):
        from production_engine.visual_quality import atelier_camera_evidence,better
        r={'starter_rigs':{'hero':{'atelier':self.name,'geometry_method':'evaluated_mesh_world_aabb','geometry_samples':30,'screen_out_of_frame':[2,3],'screen_behind_camera':[3]}}};e=atelier_camera_evidence(r,60,30);self.assertEqual(e['hero']['screen_behind_camera'],[63]);self.assertEqual(e['hero']['screen_out_of_frame'],[62,63]);r['starter_rigs']['hero']['screen_behind_camera']=[30];self.assertRaises(ValueError,atelier_camera_evidence,r,60,30)
        row={'appearance_error':.4,'camera':{'available':True,'unresolved_framing':1,'unresolved_collision':0,'atelier_geometry':e}}
        old={**{k:'same' for k in ('plan_sha256','audio_sha256','frames','fps','size','mode','quality')},'shots':{'a':row},'flags':[]};new=copy.deepcopy(old);new['shots']['a']['appearance_error']=.2;self.assertTrue(better(old,new,'grade','a')[0]);new['shots']['a']['camera']['atelier_geometry']['hero']['screen_behind_camera'].append(64);self.assertFalse(better(old,new,'grade','a')[0])

if __name__=='__main__':unittest.main()
