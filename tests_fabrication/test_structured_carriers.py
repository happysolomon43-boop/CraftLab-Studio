"""Executable graphical, physical and canonical functional carrier contracts."""
import copy
import math
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from reference_engine.common import ROOT,read,write
from fabrication_engine import layout,composition,behavior,publication,surfaces,displays,assembly
from physics_engine import assets

RECIPE=ROOT/'examples'/'fabrication'/'field_console.json'

class GraphicalTests(unittest.TestCase):
    def setUp(self):
        self.spec=read(RECIPE);self.art=self.spec['artworks']['console']
    def test_nested_layout_and_local_component_data(self):
        draft=copy.deepcopy(self.art);draft['data'].update(status='RUNNING',progress=125)
        flat=layout.expand(draft);layers={l['id']:l for l in flat['layers']}
        self.assertEqual(layers['statebadge_label']['text'],'RUNNING')
        self.assertEqual(layers['fill']['bounds'][2],125)
        self.assertEqual(layers['trace']['kind'],'path')
        self.assertGreater(len(layers['trace']['points']),30)
        self.assertEqual(flat,layout.expand(draft))
    def test_responsive_layout_allocates_exact_pixels(self):
        def sample(w):
            return layout.expand({'size':[w,100],'background':'#ffffff','layout':{'id':'root','kind':'row','padding':5,'gap':3,'children':[{'id':'a','kind':'rectangle','fill':'#abcdef','weight':2},{'id':'b','kind':'rectangle','fill':'#112233','weight':1}]}})['layers']
        for w in (101,200,321):
            a,b=sample(w);self.assertEqual(a['bounds'][0]+a['bounds'][2]+3,b['bounds'][0]);self.assertEqual(b['bounds'][0]+b['bounds'][2],w-5)
    def test_recursive_component_rejected(self):
        x={'size':[100,100],'background':'#ffffff','components':{'loop':{'id':'again','kind':'component','component':'loop'}},'layout':{'id':'first','kind':'component','component':'loop'}}
        with self.assertRaisesRegex(ValueError,'recursive'):layout.expand(x)
    def test_unknown_binding_rejected(self):
        x=copy.deepcopy(self.art);x['data'].pop('status')
        with self.assertRaisesRegex(ValueError,'Unknown data'):layout.expand(x)
    def test_wrapping_preserves_exact_text(self):
        source=self.spec['resources'];blobs=composition.resources(source,RECIPE.parent)
        text='A complete sentence with exact wording.'
        art={'size':[200,160],'background':'#ffffff','layers':[{'id':'paragraph','kind':'text','bounds':[8,8,184,144],'font':'display','font_size':20,'color':'#000000','text':text,'wrap':'word','line_spacing':3}]}
        image,report=composition.compose(art,source,blobs)
        self.assertEqual(report['layers'][0]['text'],text);self.assertGreater(len(report['layers'][0]['ink_bounds']),1)
    def test_multistop_gradient(self):
        art={'size':[64,64],'background':'#ffffff','layers':[{'id':'color','kind':'gradient_stops','bounds':[0,0,64,64],'stops':[[0,'#ff0000'],[.5,'#00ff00'],[1,'#0000ff']],'axis':'x'}]}
        im,_=composition.compose(art,{},{});self.assertEqual(im.getpixel((0,15)),(255,0,0,255));self.assertEqual(im.getpixel((63,15)),(0,0,255,255))
    def test_layout_rejects_overflow(self):
        x=copy.deepcopy(self.art);x['layout']['padding']=160
        with self.assertRaises(ValueError):layout.expand(x)
    def test_vector_rejects_invalid_contour(self):
        x={'size':[100,100],'background':'#ffffff','layout':{'id':'v','kind':'vector','fill':'#ffffff','commands':[['M',[0,0]],['M',[1,1]]]}}
        with self.assertRaisesRegex(ValueError,'continuous'):layout.expand(x)

class BehaviorTests(unittest.TestCase):
    def setUp(self):self.spec=read(RECIPE);self.raw=self.spec['programs']['display']
    def test_random_access_and_persistent_state(self):
        p=behavior.Program(self.raw);a=[p.at(f) for f in range(24)]
        for f in (23,0,18,3,12,1,12):self.assertEqual(p.at(f),a[f])
        self.assertEqual(a[0]['state'],'standby');self.assertEqual(a[3]['state'],'active');self.assertEqual(a[21]['state'],'complete')
        self.assertGreater(a[12]['data']['progress'],1);self.assertLess(a[12]['data']['progress'],320)
    def test_unregistered_event_rejected(self):
        x=copy.deepcopy(self.raw);x['events'][0]['event']='unknown'
        with self.assertRaisesRegex(ValueError,'no transition'):behavior.Program(x)
    def test_multiple_writers_rejected(self):
        x=copy.deepcopy(self.raw);x['states']['active']['progress']=24
        with self.assertRaisesRegex(ValueError,'multiple writers'):behavior.Program(x)
    def test_unknown_data_type_rejected(self):
        x=copy.deepcopy(self.raw);x['states']['active']['status']=12
        with self.assertRaisesRegex(ValueError,'type changed'):behavior.Program(x)
    def test_key_order_rejected(self):
        x=copy.deepcopy(self.raw);x['tracks']['progress']['keys'][1][0]=0
        with self.assertRaisesRegex(ValueError,'strictly increase'):behavior.Program(x)
    def test_compile_protects_source_and_deduplicates(self):
        original=copy.deepcopy(self.spec);a,keys=behavior.compile_recipe(self.spec)
        self.assertEqual(self.spec,original);self.assertEqual((a,keys),behavior.compile_recipe(self.spec))
        self.assertEqual(keys['display']['keys'][0],[0,'frame_0000'])
        self.assertLess(len(a['displays']['display']['states']),24)
        self.assertEqual(a['displays']['display']['states']['frame_0000'],'console')
    def test_exact_text_cannot_be_changed_by_animation(self):
        x=copy.deepcopy(self.spec);x['information']['protected_content'][0]['text']='WRONG'
        expanded,_=behavior.compile_recipe(x)
        with self.assertRaisesRegex(ValueError,'Protected wording differs'):assembly.verify_information(x,expanded)

class PhysicalTests(unittest.TestCase):
    def setUp(self):self.spec=read(RECIPE)
    def test_closed_rounded_profile_and_winding(self):
        c=self.spec['components'][0];tris=list(surfaces.triangles(c));edges={}
        volume=0.
        for _,_,v,_ in tris:
            a,b,c=v
            cross=lambda u,w:(u[1]*w[2]-u[2]*w[1],u[2]*w[0]-u[0]*w[2],u[0]*w[1]-u[1]*w[0])
            volume+=sum(x*y for x,y in zip(a,cross(b,c)))/6
            for x,y in zip(v,v[1:]+v[:1]):
                k=tuple(sorted((tuple(x),tuple(y))));edges[k]=edges.get(k,0)+1
        self.assertTrue(all(v==2 for v in edges.values()));self.assertGreater(volume,0)
    def test_mount_relation_and_role_coverage(self):
        proof=assembly.validate_contract(self.spec)
        self.assertAlmostEqual(proof['relations']['panel_mount']['metrics']['mount_gap'],0,places=8)
        self.assertEqual(proof['relations']['panel_mount']['measurement'],'analytic_aabb')
        x=copy.deepcopy(self.spec);x['components'][1]['center'][1]-=.1
        with self.assertRaisesRegex(ValueError,'relation failed'):assembly.validate_contract(x)
    def test_material_bounds(self):
        x=copy.deepcopy(self.spec['surfaces']);x['display']['ior']=.5
        with self.assertRaisesRegex(ValueError,'ior'):surfaces.surface_specs(x,self.spec['artworks'])
    def test_art_direction_fingerprint(self):
        from production_engine.art_direction import DIMENSIONS
        x=copy.deepcopy(self.spec);x['art_direction']={k:{'description':'Original intentionally stylized instrument design','basis':'authored','source_ids':[]} for k in DIMENSIONS}
        a=assembly.validate_contract(x)['art_direction_sha256'];x['art_direction']['visual_identity']['description']='A different visual identity';b=assembly.validate_contract(x)['art_direction_sha256']
        self.assertNotEqual(a,b)
    def test_portable_geometry_uv_origin_and_fingerprint(self):
        from director_engine.creative.contracts import token
        g={'vertices':[[0,0,0],[1,0,0],[0,0,1]],'faces':[[0,1,2]],'uvs':[[0,0],[1,0],[0,1]]}
        portable={'geometry':g,'attributes':{},'source_vertex_lineage':[0,1,2],'evidence':{'schema':'studio-native-portable-foundation/v1','source_sha256':'a'*64,'inspection_sha256':'b'*64,'geometry_sha256':token(g),'attributes_sha256':token({})}}
        c={'id':'part','kind':'native_surface','portable':portable,'surface':'display','studs_per_unit':2,'offset':[0,0,0]}
        _,_,v,uv=next(surfaces.triangles(c));self.assertEqual(v[1],[2,0,0]);self.assertEqual(uv,[[0,1],[1,1],[0,0]])
        portable['geometry']['vertices'][1][0]=2
        with self.assertRaisesRegex(ValueError,'fingerprint'):list(surfaces.triangles(c))

class PublishedCarrierTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp=tempfile.TemporaryDirectory();cls.addClassCleanup(cls.temp.cleanup)
        cls.library=Path(cls.temp.name)/'registry'
        with patch.object(assets,'LIB',cls.library):cls.m=publication.publish(RECIPE)
    def setUp(self):
        p=patch.object(assets,'LIB',self.library);p.start();self.addCleanup(p.stop)
        self.asset=self.m['asset'];self.e=publication.inspect(self.asset)['evidence'];self.track={k:v['keys'] for k,v in self.e['functional_tracks'].items()}
    def test_actual_publication_replay(self):
        r=publication.inspect(self.asset,True);self.assertTrue(r['replayed']);self.assertFalse(r['rendered_readability_verified']);self.assertEqual(len(r['evidence']['face_surfaces']),352)
    def test_protected_schedule_and_slice(self):
        plan={'beats':[{'props':[{'name':'carrier','prop':self.asset,'display_tracks':self.track}]}]}
        displays.validate_plan(plan,{'fps':24,'total_frames':24})
        p={'kind':'premium','asset':self.asset};p['display_timeline']=displays.slice_tracks(p,self.track,8,16);displays.validate_baked(p,8)
        p['display_timeline']['tracks']['display'][0][1]='frame_0000'
        with self.assertRaisesRegex(ValueError,'protected schedule'):displays.validate_baked(p,8)
    def test_program_cannot_be_suppressed_or_retimed(self):
        p={'name':'carrier','prop':self.asset}
        with self.assertRaisesRegex(ValueError,'requires its canonical'):displays.validate_plan({'beats':[{'props':[p]}]},{'fps':24,'total_frames':24})
        p['display_tracks']=self.track
        with self.assertRaisesRegex(ValueError,'protected canonical'):displays.validate_plan({'beats':[{'props':[p]}]},{'fps':30,'total_frames':24})
    def test_evaluated_frame_inspection(self):
        with tempfile.TemporaryDirectory() as d:
            r=publication.compose_frame(RECIPE,'display',12,Path(d)/'frame')
            self.assertEqual(r['evaluation']['state'],'active')
            self.assertTrue((Path(d)/'frame/artwork.png').is_file())
            expected=displays.state_at(self.track['display'],12)
            name=self.e['displays']['display']['states'][expected]['artwork']
            self.assertEqual(r['artwork']['pixel_sha256'],self.e['artworks'][name]['pixel_sha256'])

if __name__=='__main__':unittest.main()
