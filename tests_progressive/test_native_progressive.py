"""Real native progressive preview and export diagnostics; no fabricated native receipts.

The actual Blender tests skip if the supported runtime is unavailable. The
request-validation tests use labelled dummy bytes only and never certify a film.
"""
import copy
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from blender import studio_progressive_export as exporter
from production_engine import kernel as K, progressive as F, progressive_design as D, progressive_native as N
from reference_engine.common import ROOT, digest, write
from visual_asset_engine.construction import service, publication as P
from director_engine.creative import atelier
from tests_progressive.test_progressive import script_fixture, design, understanding, previs_review, register_capability_fixture, mock_exploration


def export_job(candidate, output):
    m = K.read(candidate / 'manifest.json')
    return {'operation': 'publication', 'source': str(candidate / 'model.blend'),
            'snapshot': str(candidate / 'inputs'), 'expected': str(candidate / 'native_receipt.json'),
            'reopened': str(candidate / 'reopened.json'), 'output': str(output),
            'kind': 'prop', 'coordinates': m['coordinates_to_studs'], 'clock': m['clock']}


class ExportContractTests(unittest.TestCase):
    def setUp(self):
        mock_exploration(self)
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve(); self.candidate = self.root / 'candidate'; self.candidate.mkdir()
        inputs = self.candidate / 'inputs'; inputs.mkdir()
        (inputs / 'specification.json').write_text('{}')
        for name in ('model.blend', 'native_receipt.json', 'reopened.json'):
            (self.candidate / name).write_bytes(b'OFFLINE TEST FIXTURE, NOT NATIVE EVIDENCE')
        self.output = self.root / 'output'; self.output.mkdir()
        self.manifest = {'schema': service.BUNDLE, 'stage': 'final', 'status': 'construction_candidate',
                         'production_accepted': False, 'files': service.scan(self.candidate),
                         'snapshot_files': service.scan(inputs, exclude=()),
                         'coordinates_to_studs': {}, 'clock': {}}
        write(self.candidate / 'manifest.json', self.manifest)
        self.job = export_job(self.candidate, self.output)

    def test_exact_candidate_preflight(self):
        candidate, output, h, manifest = exporter.validate_job(self.job)
        self.assertEqual((candidate, output, h, manifest),
                         (self.candidate, self.output, digest(self.candidate/'manifest.json'), self.manifest))

    def test_changed_source_rejected(self):
        (self.candidate / 'model.blend').write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError, 'bytes changed'): exporter.validate_job(self.job)

    def test_failed_candidate_rejected(self):
        self.manifest['status'] = 'failed'; write(self.candidate/'manifest.json', self.manifest)
        with self.assertRaisesRegex(ValueError, 'successful final'): exporter.validate_job(self.job)

    def test_output_reuse_rejected(self):
        (self.output/'model.blend').write_bytes(b'prior diagnostic')
        with self.assertRaisesRegex(ValueError, 'Fresh isolated'): exporter.validate_job(self.job)

    def test_clock_mismatch_rejected(self):
        self.job['clock'] = {'mode': 'other'}
        with self.assertRaisesRegex(ValueError, 'clock contract'): exporter.validate_job(self.job)

    def test_old_export_operation_rejected(self):
        self.job['operation'] = 'export_glb'
        with self.assertRaisesRegex(ValueError, 'Only native collection'): exporter.validate_job(self.job)

    def test_cross_candidate_receipt_rejected(self):
        p = self.root/'unrelated.json'; p.write_text('{}'); self.job['expected'] = str(p)
        with self.assertRaisesRegex(ValueError, 'one construction candidate'): exporter.validate_job(self.job)


class NativeProgressiveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import settings
        cls.exe = settings.blender_exe(required=False)
        if not cls.exe:
            raise unittest.SkipTest('Supported Blender unavailable; native progressive render and publication not certified')

    def setUp(self):
        mock_exploration(self)
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup); self.root = Path(tmp.name).resolve()

    def test_actual_static_export_roundtrip(self):
        root = self.root/'assembly'; shutil.copytree(ROOT/'examples/construction/assembly', root)
        K.initialize(root, K.read(root/'kernel_contract.json'))
        result = service.build(root, 'construction_request.json', 'final', 'native', timeout=1800)
        self.assertEqual(result['status'], 'construction_candidate', result)
        self.assertTrue(service.verify(root,'assembly','native')['current'])
        candidate = service.candidate_path(root, 'assembly', 'native')
        before = service.scan(candidate, exclude=())
        out = self.root/'export'; out.mkdir(); req = self.root/'request.json'; write(req, export_job(candidate,out))
        cmd = [self.exe, '--background', '--factory-startup', '--disable-autoexec', '--python-exit-code', '1',
               '--python', str(ROOT/'blender/studio_progressive_export.py'), '--', str(req)]
        log = self.root/'export.log'
        with log.open('wb') as f:
            proc = subprocess.run(cmd, cwd=self.root, stdout=f, stderr=subprocess.STDOUT, timeout=1800)
        self.assertEqual(proc.returncode, 0, log.read_text(errors='replace')[-12000:])
        receipt = K.read(out/'native_receipt.json'); surfaces = K.read(out/'surfaces.json')
        P.verify_receipt(receipt, surfaces, digest(out/'model.blend'))
        self.assertFalse(receipt['timing']['animated']); self.assertIn('native_collection',receipt['capabilities'])
        self.assertEqual(receipt['source_sha256'], before['model.blend'])
        self.assertEqual(service.scan(candidate,exclude=()),before)
        self.assertFalse((out/'release.json').exists()); self.assertFalse((out/'manifest.json').exists())

    def test_actual_preview_candidate(self):
        if not shutil.which('ffmpeg') or not shutil.which('ffprobe'):
            self.skipTest('FFmpeg and FFprobe required for actual preview')
        d = self.root/'film'; d.mkdir(); _,ctx,score = script_fixture(d); src = D.source(d); draft = design(src)
        F.initialize(d,draft); gen=lambda: K.status(d)['generation']
        # Explicit synthetic source/design review inputs in an isolated test project.
        # Native preview is actually rendered; no preview or final review is fabricated.
        F.understanding(d,gen(),understanding(draft)); F.verify_task(d,'pf_understand',gen())
        v=F.previsualize(d,'animatic',gen()); F.review_previs(d,gen(),previs_review(draft,Path(v['path'])/'report.json'))
        register_capability_fixture(d)
        self.assertTrue(F.advance(d,gen())['kernel']['gates']['engineer'])
        score['source_token']=atelier.source_context(d,src['clock'],catalog=ctx['catalog'])['source_token']
        with patch.object(atelier.inventory,'catalog',return_value=ctx['catalog']): N.apply(d,score)
        F.review_direction(d,gen(),{'reviewer':'native test fixture','remaining':[],
            'direction_sha256':digest(d/'creative_direction.json'),
            'beats':[{'index':i,'observation':'Fixture staging input; not a film quality review'} for i in range(len(draft['beats']))]})
        F.rehearse(d,'rehearsal',gen()); result=F.preview(d,jobs=1)
        self.assertFalse(result['production']['production_accepted'])
        state,_=K.load(d); report,event=N.verify_preview(d,state)
        self.assertEqual(report['audit']['frames'],src['clock']['total_frames'])
        self.assertEqual(report['audit']['fps'],str(src['clock']['fps']))
        self.assertEqual(report['audit']['size'],[720,1280]); self.assertTrue(report['audit']['decode_ok'])
        self.assertEqual(report['fingerprint']['video_sha256'],digest(d/'preview.mp4'))
        self.assertEqual(report['audit']['sha256'],result['audit']['sha256'])
        self.assertFalse(K.status(d)['release_authorized']); self.assertFalse((d/'release.json').exists())
