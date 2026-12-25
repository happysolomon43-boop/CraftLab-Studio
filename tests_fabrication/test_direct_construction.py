"""Direct local fabrication into the normal native construction service."""
import copy,json,shutil,tempfile,unittest
from pathlib import Path
from reference_engine.common import ROOT,digest,read
from production_engine import kernel,craftsmanship
from visual_asset_engine.construction import service,specification,recipe,fabricated,assertions
from fabrication_engine.publication import _build,_mesh_normalized
from fabrication_engine.composition import resources

class DirectConstruction(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)/'fabricated_guide'
        shutil.copytree(ROOT/'examples/construction/fabricated_guide',self.root)
    def test_compiled_craftsmanship(self):
        kernel.initialize(self.root,read(self.root/'kernel_contract.json'))
        p=craftsmanship.plan(self.root,'construction_request.json')
        self.assertEqual(p['blockers'],[])
        self.assertEqual(p['native_obligations']['components']['guide']['operation'],'fabrication')
        self.assertIn('guide.json',p['input_sha256'])
    def test_exact_text_rejected_before_manufacture(self):
        d=read(self.root/'specification.json')
        d['requirements'][1]['assertions'][0]['value']='Incorrect title'
        with self.assertRaisesRegex(ValueError,'Required fabricated text differs'):specification.validate(self.root,d)
    def test_recipe_requires_source_registration(self):
        d=read(self.root/'specification.json');d['sources']=d['sources'][:1]
        with self.assertRaisesRegex(ValueError,'source-registered'):specification.validate(self.root,d)
    def test_static_route_never_discards_animation(self):
        shutil.copyfile(ROOT/'examples/fabrication/instrument_console.json',self.root/'guide.json')
        row=read(self.root/'scene.json')['components'][0]
        with self.assertRaisesRegex(ValueError,'cannot discard'):fabricated.validate(self.root,row)
    def test_welding_preserves_triangle_and_uv_identity(self):
        spec=read(self.root/'guide.json')
        with tempfile.TemporaryDirectory() as p:
            p=Path(p);e=_build(spec,resources(spec['resources'],self.root),p)
            mesh=_mesh_normalized(p/'fabrication_source.obj')
            verts,faces,uv=fabricated.geometry(mesh,e,.15)
            self.assertLess(len(verts),len(mesh['verts']));self.assertEqual(len(faces),624);self.assertEqual(len(uv),1872)
            self.assertAlmostEqual(max(v[2] for v in verts)-min(v[2] for v in verts),.495)
            for i,f in enumerate(mesh['faces']):
                for j,k in enumerate(f):
                    x,z,y=mesh['verts'][k];self.assertEqual(verts[faces[i][j]],[x*.15,-y*.15,z*.15]);self.assertEqual(uv[i*3+j],[mesh['uvs'][k][0],1-mesh['uvs'][k][1]])

class NativeDirectConstruction(unittest.TestCase):
    def test_actual_native_construction_and_publication(self):
        import os,settings
        from visual_asset_engine.construction import publication
        exe=settings.blender_exe(required=False)
        if not exe:self.skipTest('Supported Blender is required')
        with tempfile.TemporaryDirectory() as temp:
            p=Path(temp)/'fabricated_guide';shutil.copytree(ROOT/'examples/construction/fabricated_guide',p)
            kernel.initialize(p,read(p/'kernel_contract.json'))
            r=service.build(p,'construction_request.json','final','native',timeout=300)
            self.assertEqual(r['status'],'construction_candidate',r)
            q=service.candidate_path(p,'fabricated_guide','native');receipt=read(q/'reopened.json')
            self.assertEqual(receipt['errors'],[]);self.assertEqual(receipt['fabrication']['guide']['faces'],624)
            self.assertEqual(receipt['fabrication']['guide']['text']['face']['title'],'Design for\\nreal use'.replace('\\n','\n'))
            m=read(q/'manifest.json');out=Path(temp)/'publication';out.mkdir()
            job={'operation':'publication','source':str(q/'model.blend'),'snapshot':str(q/'inputs'),'expected':str(q/'native_receipt.json'),'reopened':str(q/'reopened.json'),'output':str(out),'kind':'prop','coordinates':m['coordinates_to_studs'],'clock':m['clock']}
            service.native_worker(out,job,300)
            proof=read(out/'native_receipt.json')
            publication.verify_receipt(proof,read(out/'surfaces.json'),digest(out/'model.blend'))
            self.assertEqual(proof['source_content'],receipt['content'])
            self.assertFalse((p/'release.json').exists())
