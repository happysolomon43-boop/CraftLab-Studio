import json, tempfile, unittest, shutil, struct, sys
from pathlib import Path
from PIL import Image,ImageDraw
import numpy as np
from reference_engine.common import ROOT,read,write,digest,run
from character_engine import geometry as G; from roblox_adapter.characters import library as lib
from visual_asset_engine import images,projection,components,models
from reference_engine.runtime import load_clip
from roblox_adapter.adapter import story_module as town


def cube_obj(p,dimensions=(1,2,1)):
    m=G.Mesh();m.box((0,0,0),dimensions);g=m.json();lines=[]
    for v in g['verts']:lines.append('v '+' '.join(map(str,v)))
    for uv in g['uvs']:lines.append(f'vt {uv[0]} {1-uv[1]}')
    for n in g['normals']:lines.append('vn '+' '.join(map(str,n)))
    for f in g['faces']:lines.append('f '+' '.join(f'{j+1}/{j+1}/{j+1}' for j in f))
    p.write_text('\n'.join(lines)+'\n')

class Visual(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.d=Path(self.tmp.name);self.ref='visual_assets_test_reference';self.asset='visual_assets_test_model_v1';self.outfit='cinema_hero_v1_visual_assets_test';self.cleanup()
        self.img=self.d/'front.png';im=Image.new('RGB',(120,140),'#f8f8f8');dr=ImageDraw.Draw(im);dr.rectangle((10,10,109,129),fill='#a51b32');dr.rectangle((20,10,35,129),fill='#f5cf45');dr.rectangle((60,50,80,70),fill='#ffffff');im.save(self.img)
        self.reg=self.d/'register.json';write(self.reg,{'name':self.ref,'license':'Original synthetic test','source':'test fixture','images':[{'id':'front','view':'front','file':self.img.name}]})
    def cleanup(self):
        for p in (images.LIB/self.ref,lib.ASSETS/self.asset,lib.ASSETS/(self.asset+'_alt'),lib.ASSETS/self.outfit):shutil.rmtree(p,ignore_errors=True)
    def tearDown(self):self.cleanup();self.tmp.cleanup()
    def register(self):return images.register(self.reg)
    def outfit_recipe(self):
        p=self.d/'projection.json';write(p,{'reference_set':self.ref,'identity_asset':'cinema_hero_v1','outfit_name':'visual_assets_test','patches':[{'image':'front','part':'Torso','surface':'front','quad':[[10,10],[109,10],[109,129],[10,129]],'notes':'Synthetic shirt red with yellow vertical stripe and white badge.'}]});return p
    def model_recipe(self,fit='uniform',textured=False):
        p=self.d/'model.json';parts={}
        for i,part in enumerate(G.PARTS):
            f=self.d/(part.replace(' ','_')+'.obj');cube_obj(f,(1+i*.1,2,1));parts[part]={'mesh':f.name,'axes':'roblox',**({'texture':self.img.name} if textured else {'color':'#32a1c4'})}
        write(p,{'identity':'visual_assets_test_model','version':1,'license':'Original synthetic cube','source':'unit test','fit':fit,'parts':parts});return p
    def test_register_integrity_and_sheet(self):
        d=self.register();_,m=images.get(self.ref);self.assertEqual(m['images'][0]['size'],[120,140]);self.assertEqual(m['images'][0]['original_sha256'],digest(self.img));self.assertTrue(images.sheet(self.ref,self.d/'sheet.png').is_file())
        with self.assertRaises(ValueError):self.register()
        (d/m['images'][0]['normalized']).write_bytes(b'bad')
        with self.assertRaisesRegex(ValueError,'changed'):images.get(self.ref)
    def test_exif_and_alpha_palette(self):
        a=Image.new('RGBA',(20,20),(255,0,0,0));a.putpixel((1,1),(0,255,0,255));self.assertEqual(images.palette(a)[0]['color'],'#00ff00')
        f=self.d/'oriented.jpg';im=Image.new('RGB',(30,40),'red');ex=Image.Exif();ex[274]=6;im.save(f,exif=ex);self.assertEqual(images.load_image(f).size,(40,30))
    def test_projection_rectification_and_masks(self):
        im=Image.open(self.img).convert('RGBA');mask=Image.new('L',im.size);ImageDraw.Draw(mask).rectangle((10,10,60,129),fill=255);p=images.region(im,[[10,10],[109,10],[109,129],[10,129]],[100,120],mask);a=np.array(p);self.assertEqual(a[60,90,3],0);self.assertEqual(a[60,25,3],255)
        for q in ([[0,0],[0,20],[20,20],[20,0]],[[0,0],[200,0],[200,10],[0,10]],[[0,0],[10,10],[0,10],[10,0]]):
            with self.assertRaises(ValueError):images.region(im,q,[10,10])
    def test_projection_native_identity_and_unmapped_texels(self):
        self.register();out=projection.build(self.outfit_recipe(),self.d/'project');rep=read(out/'projection_report.json');self.assertGreater(rep['patches'][0]['painted_texels'],1000);self.assertEqual(len(rep['unmapped_surfaces']),29);self.assertAlmostEqual(rep['patches'][0]['coverage_fraction'],1);self.assertNotEqual(digest(out/'body.png'),digest(lib.asset('cinema_hero_v1')/'body.png'));dst=projection.publish(out/'outfit.json');lib.consistent('cinema_hero_v1',dst.name);self.assertTrue(lib.validate_asset(dst.name))
        a=np.array(Image.open(out/'body.png'));self.assertTrue((a[:,:,:3]==[245,207,69]).all(axis=2).any())
    def test_projection_publish_tamper_rejected(self):
        self.register();d=projection.build(self.outfit_recipe(),self.d/'project');(d/'body.png').write_bytes(b'bad')
        with self.assertRaisesRegex(ValueError,'workspace changed'):projection.publish(d/'outfit.json')
        self.assertFalse((lib.ASSETS/self.outfit).exists())
    def test_projection_duplicate_rejected_atomic(self):
        self.register();p=self.outfit_recipe();r=read(p);r['patches']*=2;write(p,r);out=self.d/'bad'
        with self.assertRaisesRegex(ValueError,'duplicate'):projection.build(p,out)
        self.assertFalse(out.exists())
    def test_two_sides_projection(self):
        self.register();p=self.outfit_recipe();r=read(p);r['patches'].append({**r['patches'][0],'surface':'back','notes':'Explicitly approximate back from the same test crop.'});write(p,r);o=projection.build(p,self.d/'both');self.assertEqual(len(read(o/'projection_report.json')['patches']),2)
    def test_component_crop_recipe(self):
        self.register();p=self.d/'component_recipe.json';write(p,{'reference_set':self.ref,'image':'front','quad':[[10,10],[109,10],[109,129],[10,129]],'category':'accessory','component':{'kind':'backpack'},'notes':'Use approximate backpack geometry and reviewed pattern.','mode':'texture'});d=components.build(p,self.d/'component');r=read(d/'component.json');self.assertEqual(r['accessories'][0]['texture'],'texture.png');self.assertTrue((d/'texture.png').is_file())
        # Consume the generated snippet using the existing managed-character builder.
        r.update(kind='outfit',identity='cinema_hero',version=1,outfit_name='visual_assets_test');write(d/'recipe.json',r);a=lib.build(d/'recipe.json');lib.consistent('cinema_hero_v1',a.name);self.assertTrue(any(x.get('category')=='accessory' for x in read(a/'avatar.json')['accessories']))
    def test_mask_and_comparison(self):
        p=self.d/'foreground.png';im=Image.new('RGB',(80,80),'white');ImageDraw.Draw(im).rectangle((25,25,55,55),fill='blue');im.save(p);m=components.segment(p,[15,15,50,50],self.d/'mask.png');a=np.array(Image.open(m));self.assertEqual(a[40,40],255);self.assertEqual(a[0,0],0);r=components.compare(p,p,self.d/'comparison.json');self.assertEqual(r['mean_delta_e76'],0)
    def test_model_inspection_glb_obj(self):
        p=self.d/'a.obj';cube_obj(p);r=models.inspect_file(p);self.assertEqual(r['counts']['faces'],12);self.assertFalse(r['animation_ready']);j=json.dumps({'asset':{'version':'2.0'},'skins':[{}],'nodes':[{'name':'Hero','mesh':0,'skin':0}],'meshes':[{}]}).encode();j+=b' '*((-len(j))%4);g=self.d/'a.glb';g.write_bytes(struct.pack('<4sIIII',b'glTF',2,20+len(j),len(j),0x4e4f534a)+j);r=models.inspect_file(g);self.assertEqual(r['skins'],1);self.assertFalse(r['animation_ready']);g.write_bytes(b'glTF');
        with self.assertRaises(ValueError):models.inspect_file(g)
    def test_import_rigid_model_and_identity(self):
        p=self.model_recipe(textured=True);d=models.build(p);m=lib.validate_asset(d.name);self.assertEqual(m['kind'],'identity');data=read(d/'avatar.json');self.assertTrue(data['imported_model']);self.assertEqual(data['parts']['Head']['texture'],'limb_head.png');self.assertEqual(Image.open(d/'body.png').size,(2048,1024));self.assertTrue((d/'import_report.json').is_file());self.assertFalse(data.get('face_design',False))
        with self.assertRaises(ValueError):models.build(p)
        q=self.d/'alt.json';write(q,{'kind':'outfit','identity':'visual_assets_test_model','version':1,'outfit_name':'alt','atlas':str(d/'body.png')});alt=lib.build(q);lib.consistent(d.name,alt.name)
        with self.assertRaises(ValueError):
            write(q,{'kind':'outfit','identity':'visual_assets_test_model','version':1,'outfit_name':'invalid','outfit':{'top':{'color':'#ffffff'},'bottom':{'color':'#000000'}}});lib.build(q)
        self.assertFalse((lib.ASSETS/'visual_assets_test_model_v1_invalid').exists())
    def test_model_invalid_parts_and_texture_uv(self):
        p=self.model_recipe();r=read(p);del r['parts']['Head'];write(p,r)
        with self.assertRaisesRegex(ValueError,'six'):models.build(p)
        self.assertFalse((lib.ASSETS/self.asset).exists());p=self.model_recipe(textured=True);r=read(p);mesh=self.d/r['parts']['Head']['mesh'];mesh.write_text('\n'.join(line for line in mesh.read_text().splitlines() if not line.startswith('vt ')).replace('/1/','//').replace('/2/','//'))
        with self.assertRaises(ValueError):models.build(p)
        self.assertFalse((lib.ASSETS/self.asset).exists())
    def test_import_actual_native_and_reference_bake(self):
        d=models.build(self.model_recipe());p=town();S=p.anim.Scene('test_visual_assets',duration=1,set_name='baseplate');a=S.actor('hero',avatar=d.name);a.key(0,{'larm.swing':0});a.key(.7,{'larm.swing':45});S.cut(0,tx=0,ty=0,tz=3,dist=15,az=0,el=5,fov=48);b=S.bake(30);self.assertEqual(b['actors']['hero'],d.name);self.assertEqual(len(b['frames']),30);self.assertIsNotNone(a.body_model)
        for i in (0,15,29):
            w=a.world(i/30);pts,_=p.anim.body_points(w['eul'],a.body_model);self.assertAlmostEqual(min(q[2] for q in pts)+w['loc'][2],0,places=6)
        clip=self.d/'clip';write(clip/'reference_plan.json',{'total_frames':30,'cast':{'hero':d.name},'characters':{'hero':{}},'beats':[{'start_frame':0,'end_frame':30,'set':'baseplate','place':{'hero':[0,0,0]},'do':[],'shots':[{'at':0,'on':'hero','size':'medium','move':'hold','amount':0}]}]});fps,_,_,build=load_clip(clip);out=build(0).bake(fps);self.assertEqual(out['actors']['hero'],d.name);self.assertEqual(len(out['frames']),30)
        script=self.d/'script_clip';write(script/'plan.json',{'cast':{'hero':d.name},'beats':[{'text':'Hello there friend','set':'baseplate','place':{'hero':[0,0,0]},'do':[],'life':[0,0],'shots':[{'at':0,'on':'hero','size':'medium','move':'hold'}]}]});b=p.build_beat(p.Plan(str(script)),0).bake(24);self.assertEqual(b['actors']['hero'],d.name);self.assertGreater(len(b['frames']),0)
    def test_shared_model_preserves_proportions_and_hair(self):
        p=self.model_recipe();r=read(p);r.update(fit='shared',origin=[0,0,0],scale=1.5)
        native=read(lib.asset('ben')/'avatar.json')
        for part,item in r['parts'].items():
            src=self.d/item['mesh'];center=native['parts'][part]['center'];lines=[]
            for line in src.read_text().splitlines():
                if line.startswith('v '):line='v '+' '.join(str(float(x)+y) for x,y in zip(line.split()[1:],center))
                lines.append(line)
            src.write_text('\n'.join(lines)+'\n')
            if part!='Torso':item['pivot']=native['parts'][part]['pivot']
        hair=self.d/'hair.obj';cube_obj(hair,(.8,.25,.8));r['attachments']=[{'name':'custom_hair','category':'hair','part':'Head','mesh':hair.name,'axes':'roblox','color':'#443322'}];write(p,r);d=models.build(p);data=read(d/'avatar.json');self.assertAlmostEqual(np.ptp(np.asarray(data['parts']['Torso']['verts']),axis=0)[1],3);self.assertEqual(data['parts']['Head']['pivot'],[x*1.5 for x in native['parts']['Head']['pivot']]);self.assertEqual(data['accessories'][0]['category'],'hair');lib.validate_asset(d.name)
    def test_grouped_obj_split_real_geometry(self):
        # Relative indices resolved in original order, even when other groups intervene.
        p=self.d/'whole.obj';mapping={};lines=[]
        for part in G.PARTS:
            label=part.replace(' ','_');mapping[part]=label;lines+=['o '+label,'v 0 0 0','v 1 0 0','v 0 1 0','f -3 -2 -1']
        p.write_text('\n'.join(lines)+'\n');m=self.d/'map.json';write(m,mapping);o=models.split_obj(p,m,self.d/'split',axes='roblox');i=read(o/'inventory.json');self.assertEqual(set(i['extracted']),set(G.PARTS));self.assertTrue(all(x['triangles']==1 for x in i['extracted'].values()))
    def test_imported_uv_overlap_fails_closed(self):
        d=models.build(self.model_recipe(textured=True));data=read(d/'avatar.json')
        with self.assertRaisesRegex(ValueError,'overlap'):projection.audit_imported_uv(data,(1024,2048))
    def test_imported_disjoint_uv_passes(self):
        # Independent non-overlapping islands for each triangle, across five parts.
        data={'parts':{}}
        for i,p in enumerate(sorted(projection.PARTS)):
            data['parts'][p]={'uvs':[[i*.2+.01,.02],[i*.2+.10,.02],[i*.2+.01,.15]],'faces':[[0,1,2]]}
        self.assertGreater(projection.audit_imported_uv(data,(128,256)),0)
    def test_capture_exact_frame(self):
        p=self.d/'clip.mp4';run(['ffmpeg','-v','error','-f','lavfi','-i','color=red:s=40x40:r=2:d=1','-f','lavfi','-i','color=blue:s=40x40:r=2:d=1','-filter_complex','[0:v][1:v]concat=n=2:v=1:a=0','-c:v','libx264','-pix_fmt','yuv420p',p]);out=images.capture(p,2,self.d/'frame.png');a=np.array(Image.open(out));self.assertGreater(a[:,:,2].mean(),240);self.assertLess(a[:,:,0].mean(),10)
    def test_missing_blender_fails_closed(self):
        from unittest.mock import patch
        from visual_asset_engine import turnaround
        with patch('settings.blender_exe',return_value=None):
            with self.assertRaisesRegex(ValueError,'Blender'):turnaround.render('cinema_hero_v1',self.d/'render')
            with self.assertRaisesRegex(ValueError,'Blender'):models.blender_bridge('inspect',self.model_recipe().parent/'Head.obj',self.d/'blender')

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
