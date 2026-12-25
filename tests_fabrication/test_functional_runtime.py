"""Functional carrier, vector, editorial, evidence and native regression checks."""
import copy, hashlib, math, os, subprocess, sys, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
from reference_engine.common import ROOT,read,digest
from fabrication_engine import composition,publication,streaming,interaction,mechanisms
from physics_engine import assets
from production_engine import surface_studies
from PIL import Image

RECIPE=ROOT/'examples'/'fabrication'/'instrument_console.json'
def contour(x,y,w,h):
    return [['M',[x,y]],['L',[x+w,y]],['L',[x+w,y+h]],['L',[x,y+h]]]

class Graphics(unittest.TestCase):
    def test_boolean_hole_and_area(self):
        layer={'kind':'compound_vector','id':'ring','bounds':[0,0,101,101],'fill':'#ff0000','operands':[{'operation':'union','commands':contour(0,0,1,1)},{'operation':'difference','commands':contour(.25,.25,.5,.5)}]}
        im,r=composition.compose({'size':[101,101],'background':'#ffffff','layers':[layer]}, {}, {})
        self.assertEqual(im.getpixel((50,50)),(255,255,255,255));self.assertEqual(im.getpixel((10,10)),(255,0,0,255))
        self.assertEqual(r['layers'][0]['area'],7500);self.assertEqual(r['layers'][0]['holes'],1)
    def test_editorial_columns_and_wording(self):
        rs=read(RECIPE)['resources'];blobs=composition.resources(rs,RECIPE.parent)
        text='A measured editorial layout preserves every word of the original document. The text continues across columns without clipping.\nThe second paragraph has a deliberate break and a consistent reading order.'
        layer={'kind':'text','id':'editorial','bounds':[12,12,376,276],'text':text,'font':'display','font_size':16,'color':'#151515','flow':{'columns':2,'gutter':18,'paragraph_spacing':5,'first_line_indent':8,'justify':True}}
        im,r=composition.compose({'size':[400,300],'background':'#ffffff','layers':[layer]},rs,blobs)
        self.assertEqual(r['layers'][0]['text'],text);self.assertEqual(r['layers'][0]['flow']['used_columns'],2)
        layer['bounds']=[12,12,376,30]
        with self.assertRaises(ValueError):composition.compose({'size':[400,300],'background':'#ffffff','layers':[layer]},rs,blobs)

class Functional(unittest.TestCase):
    def test_contact_mapping_and_rejection(self):
        tri=[[0,0,0],[2,0,0],[0,2,0]];uv=[[0,0],[1,0],[0,1]];c={'region':[.1,.1,.3,.3],'tolerance':.01}
        hit=interaction.check_hit(c,[.5,.5,.005],tri,uv)
        self.assertAlmostEqual(hit['distance'],.005);self.assertEqual(hit['uv'],[.25,.25])
        for p in ([.5,.5,.1],[1.5,.25,0]):
            with self.assertRaises(ValueError):interaction.check_hit(c,p,tri,uv)
    def test_contact_response_delay_is_exact(self):
        s=read(RECIPE);s['interaction']={'controls':{'start':{'mapping':'screen:front','region':[.1,.1,.2,.2],'tolerance':.01}},'events':[{'id':'touch','control':'start','actor':'operator','contact':'finger','frame':2,'response_surface':'display','response_event':'start','delay':1}]}
        self.assertEqual(interaction.validate(s),s['interaction'])
        s['interaction']['events'][0]['delay']=0
        with self.assertRaises(ValueError):interaction.validate(s)
    def test_hinge_and_slider_travel(self):
        p=mechanisms.transform([1,0,0],[0,0,1],[0,0,0],'hinge',90)
        self.assertAlmostEqual(p[0],0);self.assertAlmostEqual(p[1],1)
        self.assertEqual(mechanisms.transform([1,2,3],[0,0,1],[0,0,0],'slider',2),[1,2,5])
        s=read(RECIPE);s['mechanisms']['indicator']['limits']=[0,20]
        with self.assertRaises(ValueError):mechanisms.validate(s)
    def test_recoverable_cache_and_protected_active_images(self):
        with tempfile.TemporaryDirectory() as d:
            payload=b'a'*600;row={'sha256':hashlib.sha256(payload).hexdigest()};cache=streaming.ImageCache(d,1024)
            p=cache.get(row,lambda out:out.write_bytes(payload));p.write_bytes(b'broken')
            self.assertEqual(cache.get(row,lambda out:out.write_bytes(payload)).read_bytes(),payload)
            data=b'b'*600;other={'sha256':hashlib.sha256(data).hexdigest()}
            with self.assertRaises(ValueError):cache.get(other,lambda out:out.write_bytes(data),protected={p})
            self.assertTrue(p.is_file())
            self.assertEqual(cache.get(other,lambda out:out.write_bytes(data)).read_bytes(),data);self.assertFalse(p.exists())
    def test_long_stream_exceeds_prepared_state_limit(self):
        s=read(RECIPE);s.pop('information',None);s.pop('mechanisms');s['resources']={};s['components']=s['components'][:2];s['assembly']['parts'].pop('lever');s['surfaces'].pop('lever')
        s['artworks']={'console':{'size':[320,16],'background':'#000000','data':{'progress':1},'layout':{'kind':'group','id':'root','children':[{'kind':'rectangle','id':'bar','bounds':[0,0,{'data':'progress'},16],'fill':'#ffffff'}]}}}
        p=s['programs']['display'];p.update(frames=300,initial={'progress':1},states={'ready':{}},initial_state='ready',events=[],transitions=[],tracks={'progress':{'keys':[[0,1],[299,300]],'interpolation':'linear','round':0}})
        with tempfile.TemporaryDirectory() as d,patch.object(assets,'LIB',Path(d)/'registry'):
            path=Path(d)/'r.json';import json;path.write_text(json.dumps(s))
            publication.publish(path);folder,m=assets.get(s['asset']);e=read(folder/'fabrication_evidence.json')
            self.assertEqual(len(e['streams']['display']['states']),300);self.assertEqual(len({r['sha256'] for r in e['streams']['display']['states'].values()}),300)
            self.assertFalse(list(folder.glob('fabrication_display_*.png')))
            for f in (299,0,150,299):
                output=Path(d)/'image.png';r=streaming.materialize(folder,'display',f,output);self.assertEqual(digest(output),r['sha256'])

class Studies(unittest.TestCase):
    def test_actual_crop_and_source_ratio(self):
        with tempfile.TemporaryDirectory() as d:
            d=Path(d);im=Image.new('RGB',(100,100),'white');im.save(d/'ref.png');im.save(d/'frame.png')
            points={'a':[.1,.1],'b':[.9,.1],'c':[.1,.9]}
            design={'instances':[{'id':'i','subject':'p','interval':[0,1],'content':[{'surface':'display'}]}],'requirements':[{'id':'r','kind':'content','subject':'p','interval':[0,1]}],'surface_studies':{'study':{'instance':'i','requirement':'r','surface':'display','frames':[0],'purpose':'Recognize the information panel','basis':'observed','uncertainty':'Only visible landmarks are measured','source':{'image':'ref.png','crop':[0,0,1,1],'view':'Front view','points':points,'ratios':[{'id':'aspect','numerator':['a','b'],'denominator':['a','c'],'relative_tolerance':.05}]},'criteria':['information_readability','visual_identity']}}}
            s={'contract':{'progressive':{'design':design,'source':{'mode':'reference','reference_evidence':{'ref.png':digest(d/'ref.png')}}}}}
            registered={'samples':{'0':{'file':'frame.png','sha256':digest(d/'frame.png')}}}
            review=surface_studies.template(design);review['study']['frames']['0']={'crop':[0,0,1,1],'points':points,'observation':'Diagnostic image has a matching crop.'}
            review['study']['criteria']={k:{'status':'satisfies','observation':'Diagnostic fixture has exact image dimensions.'} for k in design['surface_studies']['study']['criteria']}
            result=surface_studies.assess(d,s,registered,review);self.assertTrue(result['study']['frames']['0']['ratios']['aspect']['pass'])
            review['study']['frames']['0']['points']={**points,'b':[.5,.1]}
            with self.assertRaises(ValueError):surface_studies.assess(d,s,registered,review)

class Native(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import settings
        cls.exe=settings.blender_exe(required=False)
        if not cls.exe:raise unittest.SkipTest('Configured Blender required for native checks')
    def run_worker(self,name,d):
        env={**os.environ,'STUDIO_FABRICATION_PYTHON':sys.executable}
        p=subprocess.run([str(self.exe),'-b','--factory-startup','--threads','2','--python-exit-code','1','--python',str(Path(__file__).with_name(name)),'--',str(d)],env=env,cwd=ROOT,capture_output=True,text=True,timeout=300)
        self.assertEqual(p.returncode,0,p.stdout[-3000:]+p.stderr[-3000:])
    def test_shader_and_weighted_donor_reopen(self):
        with tempfile.TemporaryDirectory() as d:
            self.run_worker('native_donor_worker.py',d);r=read(Path(d)/'receipt.json')
            self.assertTrue(r['pass']);self.assertGreater(r['rig_proofs']['rig']['maximum_displacement'],0)
    def test_stream_and_hinge_native(self):
        with tempfile.TemporaryDirectory() as d,patch.object(assets,'LIB',Path(d)/'registry'):
            publication.publish(RECIPE);self.run_worker('native_mechanism_worker.py',d)
            r=read(Path(d)/'mechanism_receipt.json')['fabricated_mechanisms'][0]
            self.assertEqual(len(r['samples']),24);self.assertLess(max(s['maximum_residual'] for s in r['samples']),.0001)
            with Image.open(Path(d)/'view_2_frame_12.png') as a,Image.open(Path(d)/'view_4_frame_12.png') as b:self.assertEqual(a.convert('RGBA').tobytes(),b.convert('RGBA').tobytes())
