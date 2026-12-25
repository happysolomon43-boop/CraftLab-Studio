"""Native rich editorial shaping and immutable publication tests."""
import copy
import unittest
from pathlib import Path
from fabrication_engine import composition,rich_text
from reference_engine.common import ROOT

class RichTypography(unittest.TestCase):
    def setUp(self):
        self.rs={'title':{'kind':'font','studio_font':'montserrat_900','license':'OFL','source':'Bundled','author':'Montserrat Project'},'copy':{'kind':'font','studio_font':'fredoka','license':'OFL','source':'Bundled','author':'Fredoka Project'}}
        self.blobs=composition.resources(self.rs,ROOT)
        runs=[{'text':'Field notes. ','font':'title','size':26,'color':'#167069'},
              {'text':'שלום עולם — ', 'font':'copy','language':'he','size':22},
              {'text':'A measured paragraph supports multiple styles, mixed-direction text, and exact wording. The reading order remains deliberate. ', 'font':'copy','size':18},
              {'text':'Read carefully.','font':'title','size':18,'underline':True}]
        self.layer={'kind':'text','id':'copy','bounds':[16,16,568,288],'text':''.join(r['text'] for r in runs),'font':'copy','font_size':18,'color':'#203040','rich':{'runs':runs,'columns':2,'gutter':20,'justify':True,'spacing':3}}
    def compose(self,layer=None):
        return composition.compose({'size':[600,320],'background':'#ffffff','layers':[layer or self.layer]},self.rs,self.blobs)
    def test_mixed_direction_styles_replay(self):
        a,r=self.compose();b,t=self.compose();self.assertEqual(a.tobytes(),b.tobytes());self.assertEqual(r,t)
        p=r['layers'][0];self.assertEqual(p['text'],self.layer['text']);self.assertEqual(p['rich_layout']['columns'],2)
        rich_text.receipt(self.layer,p,{k:composition.sha(v) for k,v in self.blobs.items()})
        p['font_resources']['copy']='0'*64
        with self.assertRaises(ValueError):rich_text.receipt(self.layer,p,{k:composition.sha(v) for k,v in self.blobs.items()})
    def test_optical_spacing_and_rtl_column_flow(self):
        layer=copy.deepcopy(self.layer)
        layer['rich'].update(justify_limit=0.02,column_order='rtl')
        im,r=self.compose(layer);layout=r['layers'][0]['rich_layout']
        self.assertEqual(layout['spacing_policy']['mode'],'ragged')
        self.assertGreater(layout['spacing_policy']['maximum_measured_expansion'],.02)
        self.assertEqual(layout['column_order'],'rtl')
        self.assertGreater(min(l['ink_bounds'][0] for l in layout['lines'] if l['column']==0),max(l['ink_bounds'][0] for l in layout['lines'] if l['column']==1))
        self.assertEqual(r['layers'][0]['text'],layer['text'])
        self.assertEqual(im.tobytes(),self.compose(layer)[0].tobytes())
    def test_exact_wording_required(self):
        layer=copy.deepcopy(self.layer);layer['rich']['runs'][0]['text']='Different.'
        with self.assertRaisesRegex(ValueError,'protected text'):self.compose(layer)
    def test_undeclared_glyph_rejected(self):
        layer=copy.deepcopy(self.layer);layer['rich']['runs'][0]['text']='مرحبا';layer['text']=''.join(r['text'] for r in layer['rich']['runs'])
        with self.assertRaisesRegex(ValueError,'glyphs missing'):self.compose(layer)
    def test_overflow_is_not_shrunk(self):
        layer=copy.deepcopy(self.layer);layer['bounds'][3]=24
        with self.assertRaises(ValueError):self.compose(layer)

    def test_physical_publication_replay(self):
        import json,tempfile
        from unittest.mock import patch
        from physics_engine import assets
        from fabrication_engine import publication
        spec=json.loads((ROOT/'examples/fabrication/field_guide.json').read_text())
        layer=next(l for l in spec['artworks']['face']['layers'] if l['id']=='title')
        layer.pop('line_spacing',None)
        layer['rich']={'runs':[{'text':layer['text'],'font':layer['font'],'size':40}],'columns':1}
        with tempfile.TemporaryDirectory() as d,patch.object(assets,'LIB',Path(d)/'registry'):
            file=Path(d)/'recipe.json';file.write_text(json.dumps(spec))
            publication.publish(file);self.assertTrue(publication.inspect(spec['asset'],True)['replayed'])
