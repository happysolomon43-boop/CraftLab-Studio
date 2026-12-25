import copy,json,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from fabrication_engine import publication,linkages
from physics_engine import assets
from reference_engine.common import ROOT,read

class LinkageTests(unittest.TestCase):
    def test_publication_and_rejection(self):
        with tempfile.TemporaryDirectory() as d,patch.object(assets,'LIB',Path(d)/'registry'):
            path=ROOT/'examples/fabrication/linked_console.json'
            publication.publish(path);spec=read(path)
            e=publication.inspect(spec['asset'],True)['evidence']
            system=e['mechanism_system'];self.assertEqual(len(system['samples']),185)
            self.assertEqual(system['substeps'],8)
            self.assertGreater(len(system['clearances']),0)
            for name,c in spec['mechanism_system']['couplings'].items():
                for row in system['samples']:
                    self.assertAlmostEqual(row['values'][name],c['ratio']*row['values'][c['driver']]+c['offset'])
            rows=e['mechanisms'];bad=copy.deepcopy(spec)
            child,parent=next(iter(bad['mechanism_system']['parents'].items()))
            bad['mechanism_system']['parents'][parent]=child
            with self.assertRaisesRegex(ValueError,'Cyclic'):linkages.validate(bad,rows)
            bad=copy.deepcopy(spec)
            bad['mechanism_system']['clearances'][0]['distance']=100
            from fabrication_engine.mechanisms import validate
            folder,_=assets.get(spec['asset'])
            with self.assertRaisesRegex(ValueError,'Swept clearance'):
                linkages.simulate(bad,rows,read(folder/'mesh.json'),e['mappings'])

    def test_contact_stop_preserves_swept_clearance_and_restitution(self):
        with tempfile.TemporaryDirectory() as d,patch.object(assets,'LIB',Path(d)/'registry'):
            path=ROOT/'examples/fabrication/stopped_console.json'
            spec=read(path);publication.publish(path)
            e=publication.inspect(spec['asset'],True)['evidence'];system=e['mechanism_system']
            self.assertTrue(system['contact_stops'])
            for hit in system['contact_stops']:
                self.assertAlmostEqual(hit['outgoing_velocity'],-.1*hit['incoming_velocity'])
                self.assertGreaterEqual(hit['fraction'],0);self.assertLessEqual(hit['fraction'],1)
            self.assertGreaterEqual(system['clearances']['pointer_stop']['minimum_swept_aabb_gap']+1e-9,.02)
            self.assertLess(system['samples'][-1]['values']['indicator'],30)
            bad=copy.deepcopy(spec);bad['mechanism_system'].pop('contact_stops')
            folder,_=assets.get(spec['asset'])
            with self.assertRaisesRegex(ValueError,'Swept clearance'):
                linkages.simulate(bad,e['mechanisms'],read(folder/'mesh.json'),e['mappings'])
