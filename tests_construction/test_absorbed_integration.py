"""Offline source-bound import, measured member and dialogue checks."""
import copy,json,math,shutil,struct,sys,tempfile,unittest,wave
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
from visual_asset_engine.construction.contracts import *
from visual_asset_engine.modeling.construction_donors import read_glb,fit_bounds,validate as validate_donor
from visual_asset_engine.modeling.construction_geometry import span_vertices,aabb
from visual_asset_engine.construction.recipe import compile_recipe
from visual_asset_engine.construction import specification as workshop, assertions
from production_engine import construction_timing as motion

class Integration(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)/'work';shutil.copytree(ROOT/'examples/construction/assembly',self.root);self.d=read(self.root/'specification.json');self.s=read(self.root/'scene.json')
    def comp(self,name):return next(x for x in self.s['components'] if x['id']==name)
    def validate(self):write(self.root/'scene.json',self.s);return workshop.validate(self.root,self.d)
    def modify_glb(self,update):
        p=self.root/'donor.glb';data=p.read_bytes();n=struct.unpack('<I',data[12:16])[0];doc=json.loads(data[20:20+n]);update(doc);j=json.dumps(doc).encode();j+=b' '*(-len(j)%4);payload=struct.pack('<II',len(j),0x4E4F534A)+j+data[20+n:];p.write_bytes(b'glTF'+struct.pack('<II',2,12+len(payload))+payload);return p
    def test_example_and_inputs(self):
        c,inputs,stages,blockers=self.validate();self.assertFalse(blockers);self.assertEqual(c['logical']['left'],['left_block']);self.assertIn('donor.glb',inputs);self.assertEqual(len(c['components']),4)
    def test_source_mesh_valid(self):self.assertEqual(read_glb(self.root/'donor.glb',True)['nodes'][0]['name'],'DonorBlock')
    def test_external_buffer_rejected(self):
        p=self.modify_glb(lambda d:d['buffers'][0].update(uri='outside.bin'))
        with self.assertRaisesRegex(ValueError,'embedded geometry'):read_glb(p,True)
    def test_animation_rejected(self):
        p=self.modify_glb(lambda d:d.update(animations=[{}]))
        with self.assertRaisesRegex(ValueError,'Static donor'):read_glb(p,True)
    def test_unmapped_node_rejected(self):
        self.comp('left')['parts']={'wrong':'left_block'}
        with self.assertRaisesRegex(ValueError,'every GLB mesh node'):self.validate()
    def test_hash_change_rejected(self):
        p=self.modify_glb(lambda d:d['asset'].update(generator='changed'))
        with self.assertRaisesRegex(ValueError,'Source bytes changed'):self.validate()
    def test_missing_ledger_rejected(self):
        self.d['sources'].pop();self.d['requirements'][1]['sources']=['brief']
        with self.assertRaisesRegex(ValueError,'Donor must be registered'):self.validate()
    def test_missing_donor_assertion(self):
        self.d['requirements'][1]['assertions'].pop(0)
        with self.assertRaisesRegex(ValueError,'fingerprint assertion'):self.validate()
    def test_preserve_cannot_override(self):
        self.comp('left')['material']='metal'
        with self.assertRaisesRegex(ValueError,'Preserved donor'):self.validate()
    def test_replace_finish(self):
        self.comp('left').update(finish='replace',material='metal');self.validate()
    def test_fit_measurement(self):
        s,t,b=fit_bounds([[-2,-1,-3],[2,1,5]],2,2,[4,1,0]);self.assertEqual(s,.25);self.assertEqual(b,[[3.5,.75,0],[4.5,1.25,2]])
    def test_degenerate_fit(self):
        with self.assertRaisesRegex(ValueError,'zero extent'):fit_bounds([[0,0,1],[1,1,1]],2,1,[0,0,0])
    def boxes(self):return {'left':[[-1.3,-.3,0],[-.7,.3,.6]],'right':[[.7,-.3,0],[1.3,.3,.6]]}
    def test_span_bounds_and_length(self):
        c=self.comp('connector');v,f,r=span_vertices(self.boxes(),c['anchors'],c['section'],c['embed']);self.assertEqual(len(v),8);self.assertEqual(len(f),6);self.assertAlmostEqual(r['length'],1.42);self.assertAlmostEqual(aabb(v)[0][0],-.71)
        # Signed volume must be positive with outward winding.
        volume=0
        for face in f:
            a=v[face[0]]
            for i in range(1,len(face)-1):
                b,c=v[face[i]],v[face[i+1]];volume+=sum(x*y for x,y in zip(a,[b[1]*c[2]-b[2]*c[1],b[2]*c[0]-b[0]*c[2],b[0]*c[1]-b[1]*c[0]]))/6
        self.assertAlmostEqual(volume,1.42*.16*.16)
    def test_diagonal_span(self):
        c=self.comp('connector');b=self.boxes();b['right']=[[.7,.7,1],[1.3,1.3,1.6]];v,f,r=span_vertices(b,c['anchors'],c['section'],c['embed']);self.assertAlmostEqual(r['length'],math.sqrt(1.4**2+1+1)+.02)
    def test_embedding_beyond_neighbour_rejected(self):
        c=self.comp('connector')
        with self.assertRaisesRegex(ValueError,'embedding'):span_vertices(self.boxes(),c['anchors'],c['section'],[10,0])
    def test_later_dependency_rejected(self):
        self.comp('right')['stage']='detail'
        with self.assertRaisesRegex(ValueError,'Span neighbour must be built'):self.validate()
    def test_missing_span_assertion(self):
        self.d['requirements'][-1]['assertions']=[]
        with self.assertRaisesRegex(ValueError,'fit/contact assertion'):self.validate()
    def test_span_receipt_missing_contact(self):
        a={'kind':'span','neighbours':['left','right']};r={'spans':{'connector':{'pass':True,'contacts':{'left':True,'right':False}}}};self.assertFalse(assertions.check(a,'connector',r));r['spans']['connector']['contacts']['right']=True;self.assertTrue(assertions.check(a,'connector',r))
    def test_donor_receipt_wrong_hash(self):
        a={'kind':'donor','sha256':'a'*64};r={'donors':{'left':{'pass':True,'source_sha256':'b'*64}}};self.assertFalse(assertions.check(a,'left',r))
    def audio(self):
        with wave.open(str(self.root/'audio.wav'),'wb') as f:f.setnchannels(1);f.setsampwidth(2);f.setframerate(8000);f.writeframes(b'\0'*16000)
        doc={'schema':'craft-dialogue/1','audio_sha256':sha(self.root/'audio.wav'),'segments':[{'start_seconds':.1,'end_seconds':.25,'text':'Test fixture only.'}]};write(self.root/'transcript.json',doc);return {'fps':24,'start':1,'end':36,'audio':{'path':'audio.wav','start_frame':5,'transcript':'transcript.json'}}
    def test_dialogue_exact_clock(self):
        c=self.audio();r=motion.dialogue_evidence(c,self.root);self.assertEqual((r['segments'][0]['start_frame'],r['segments'][0]['end_frame_exclusive']),(7,11));self.assertEqual(r['audio_sha256'],sha(self.root/'audio.wav'))
    def test_dialogue_outside_clock(self):
        c=self.audio();c['end']=9
        with self.assertRaisesRegex(ValueError,'exceeds production clock'):motion.dialogue_evidence(c,self.root)
    def test_dialogue_wrong_audio(self):
        c=self.audio();(self.root/'audio.wav').write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError,'different audio'):motion.dialogue_evidence(c,self.root)
    def test_dialogue_source_registration(self):
        self.s['timeline']=self.audio()
        with self.assertRaisesRegex(ValueError,'Register audio and supplied transcript'):self.validate()
        for name in ('audio.wav','transcript.json'):self.d['sources'].append({'id':name.split('.')[0],'kind':'design','path':name,'sha256':sha(self.root/name),'inspection':'Synthetic fixture only','rights':'Original'})
        c,inputs,stages,b=self.validate();self.assertIn('transcript.json',inputs);self.assertIn('performance',stages)
    def test_local_transcription_binding(self):
        from audio_tools.construction_dialogue import prepare
        from types import SimpleNamespace
        self.audio();self.d['sources'].append({'id':'audio','kind':'design','path':'audio.wav','sha256':sha(self.root/'audio.wav'),'rights':'Original synthetic silence','inspection':'Test only'});model=self.root/'checkpoint.pt';model.write_bytes(b'Simulated checkpoint; not executed');seen=[]
        def load(path,device):
            seen.append((path,device));return SimpleNamespace(transcribe=lambda path,**kw:{'language':'en','segments':[{'start':0.1,'end':0.25,'text':' Test fixture only. '}]})
        r=prepare(self.root,self.d,'audio.wav','new_transcript.json',str(model),'cpu','en',trusted_model=True,loader=load);self.assertEqual(seen,[(model,'cpu')]);self.assertTrue(r['review_required']);d=read(self.root/'new_transcript.json');self.assertEqual(d['audio_sha256'],sha(self.root/'audio.wav'));self.assertEqual(d['segments'][0]['text'],'Test fixture only.');self.assertEqual(d['provenance']['checkpoint_sha256'],sha(model))
        with self.assertRaisesRegex(ValueError,'fresh local transcript'):prepare(self.root,self.d,'audio.wav','new_transcript.json',str(model),'cpu','en',trusted_model=True,loader=load)
    def test_untrusted_checkpoint_rejected(self):
        from audio_tools.construction_dialogue import prepare
        with self.assertRaisesRegex(ValueError,'trusted-model authorization'):prepare(self.root,self.d,'audio.wav','new.json','missing.pt','cpu','en')
    def test_dialogue_overlap_rejected(self):
        c=self.audio();d=read(self.root/'transcript.json');d['segments'].append({'start_seconds':.2,'end_seconds':.4,'text':'Overlap'});write(self.root/'transcript.json',d)
        with self.assertRaisesRegex(ValueError,'non-overlapping'):motion.dialogue_evidence(c,self.root)

if __name__=='__main__':unittest.main()
