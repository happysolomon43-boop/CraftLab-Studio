"""Publication and production compatibility tests. No film approval is synthesized."""
import copy,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from reference_engine.common import ROOT,read,digest
from physics_engine import assets
from fabrication_engine import publication,migration,production,displays

class ProductionCarriers(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp=tempfile.TemporaryDirectory();cls.addClassCleanup(cls.tmp.cleanup)
        cls.lib=Path(cls.tmp.name)/'registry'
        with patch.object(assets,'LIB',cls.lib):
            publication.publish(ROOT/'examples/fabrication/field_console.json')
            cls.old=publication.inspect('field_console_v1')
            cls.derived=migration.stream_revision('field_console_v1',2)
            publication.publish(ROOT/'examples/fabrication/instrument_console.json')
            cls.new=publication.inspect('instrument_console_v1')
    def setUp(self):
        p=patch.object(assets,'LIB',self.lib);p.start();self.addCleanup(p.stop)
    def test_immutable_migration(self):
        after=publication.inspect('field_console_v1',True)
        self.assertEqual(after,self.old|{'replayed':True})
        new=publication.inspect('field_console_v2',True)
        self.assertEqual(new['evidence']['mesh_sha256'],after['evidence']['mesh_sha256'])
        self.assertEqual(new['evidence']['resource_hashes'],after['evidence']['resource_hashes'])
        self.assertEqual(len(self.derived['comparisons']['display']['pixel_sha256']),24)
        self.assertIn('streamed_surface',new['capabilities'])
        self.assertNotIn('streamed_surface',after['capabilities'])
    def test_migration_does_not_overwrite(self):
        with self.assertRaises(ValueError):migration.stream_revision('field_console_v1',2)
        with self.assertRaises(ValueError):migration.stream_revision('field_console_v2',3)
    def design(self):
        return {'subjects':[{'id':'instrument','kind':'prop','route':'reuse','asset':'instrument_console_v1','revision':self.new['revision']}],
                'instances':[{'id':'carrier','subject':'instrument','instance':'console','interval':[0,24],'capabilities':['dynamic_display','streamed_surface','canonical_mechanism'],'content':[{'surface':'display','text':{'title':'FIELD CONTROL'}}]}],
                'requirements':[],'surface_studies':{'display_review':{'instance':'carrier','surface':'display','frames':[0,12,23]}}}
    def test_advanced_design_and_clock(self):
        d=self.design();clock={'fps':24,'total_frames':24}
        rows=production.verify_design(d,clock,strict=True)
        self.assertEqual(rows['carrier']['capabilities'],['streamed_surface','canonical_mechanism'])
        with self.assertRaisesRegex(ValueError,'clock'):production.verify_design(d,{'fps':30,'total_frames':24},strict=True)
        d['instances'][0]['capabilities'].remove('canonical_mechanism')
        with self.assertRaisesRegex(ValueError,'capabilities'):production.verify_design(d,clock,strict=True)
    def test_missing_exact_content_or_review(self):
        d=self.design();clock={'fps':24,'total_frames':24}
        d['instances'][0]['content']=[]
        with self.assertRaisesRegex(ValueError,'content'):production.verify_design(d,clock,strict=True)
        d=self.design();d['required_checks']=['surface_studies'];d['surface_studies']['display_review']['frames']=[0,12]
        with self.assertRaisesRegex(ValueError,'surface_studies'):production.verify_design(d,clock,strict=True)
    def test_legacy_schedule_remains_valid(self):
        e=self.old['evidence'];p={'prop':'field_console_v1','name':'console','display_tracks':{k:v['keys'] for k,v in e['functional_tracks'].items()}}
        displays.validate_plan({'beats':[{'props':[p]}]},{'fps':24,'total_frames':24})
    def test_lost_timeline_rejected(self):
        p={'kind':'premium','asset':'instrument_console_v1','name':'console'}
        with self.assertRaisesRegex(ValueError,'lost its canonical timeline'):
            production.verify_bake_contract({'props':[p],'frames':[None]*24,'fps':24})
    def test_wrong_exact_content_rejected_before_render(self):
        d=self.design();d['instances'][0]['content'][0]['text']['title']='WRONG'
        with self.assertRaises(ValueError):
            production.verify_design(d,{'fps':24,'total_frames':24},strict=True)
    def test_native_receipt_cannot_be_omitted(self):
        e=self.new['evidence'];p={'kind':'premium','asset':'instrument_console_v1','name':'console'}
        p['display_timeline']=displays.slice_tracks(p,{k:v['keys'] for k,v in e['functional_tracks'].items()},0,24)
        with self.assertRaisesRegex(ValueError,'instances differ'):production.verify_bake({'props':[p],'frames':[None]*24,'fps':24},{})
