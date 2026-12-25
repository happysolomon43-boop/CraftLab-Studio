"""Measured surface conservation and byte-bound visual review/correction contracts."""
from pathlib import Path
from collections import Counter
import copy
import json
import shutil
import tempfile
import unittest
from unittest.mock import patch
import numpy as np
from PIL import Image
from reference_engine.common import ROOT,read,write,digest,run
from physics_engine import liquid,mesh_cache
from production_engine.verify import audit
from cinematic_engine import match,config


class SurfaceFit(unittest.TestCase):
    def recipe(self):
        return read(ROOT/'examples/simulation/liquid_drop.json')

    def test_measured_full_example_and_unchanged_particle_dynamics(self):
        doc=self.recipe();fixed=list(liquid.simulate({**doc,'surface_volume_mode':'fixed_radius'}));fitted=list(liquid.simulate({**doc,'surface_volume_mode':'preserve_initial','surface_volume_tolerance':.005}))
        self.assertEqual(len(fitted),30)
        self.assertGreater(abs(fixed[-1][1]['relative_surface_volume_change']),.2)
        self.assertLessEqual(fitted[-1][1]['max_absolute_relative_surface_volume_change'],.005)
        self.assertAlmostEqual(fixed[0][1]['surface_volume_estimate'],fitted[0][1]['surface_volume_estimate'])
        for (f,a),(g,b) in zip(fixed,fitted):
            self.assertEqual(a['particle_count'],b['particle_count']);self.assertEqual(a['center'],b['center']);self.assertEqual(a['mean_velocity'],b['mean_velocity']);mesh_cache.validate_frame(g)
            v=np.asarray(g['vertices']);self.assertTrue(np.all(v>=np.asarray(doc['domain'][0])-1e-6));self.assertTrue(np.all(v<=np.asarray(doc['domain'][1])+1e-6))

    def test_closed_mesh_with_volume_fit(self):
        doc={**self.recipe(),'surface_volume_mode':'preserve_initial','frames':3};s=liquid.prepare(doc)
        p=s['p'];_,v0=liquid.surface(p,s);m,v=liquid.surface(p*1.15,s,v0)
        counts=Counter(tuple(sorted((f[i],f[(i+1)%3]))) for f in m['triangles'] for i in range(3));self.assertEqual(set(counts.values()),{2});self.assertLessEqual(abs(v/v0-1),.005)

    def test_unreachable_target_is_not_faked(self):
        s=liquid.prepare(self.recipe())
        with self.assertRaisesRegex(ValueError,'not reachable'):liquid.surface(s['p'],s,1000.)

    def test_input_validation(self):
        for spec in ({'surface_volume_mode':'fake'},{'surface_volume_tolerance':True},{'surface_volume_tolerance':.5},{'surface_volume_mode':'preserve_initial','frames':600,'surface_resolution':96}):
            with self.assertRaises(ValueError):liquid.prepare({**self.recipe(),**spec})

    def test_registered_sequence_records_maximum_error(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t);d={**self.recipe(),'frames':4,'surface_volume_mode':'preserve_initial'};a=liquid.publish(d,p/'a');b=liquid.publish(d,p/'b');self.assertEqual(a,b);self.assertLessEqual(a['source_evidence']['max_absolute_relative_surface_volume_change'],.005)
            with patch.object(mesh_cache,'LIB',p/'library'):
                m=mesh_cache.register('water',p/'a','CC0-1.0','Test','Numerical fixture');self.assertEqual(m['source_evidence'],a['source_evidence']);self.assertEqual(mesh_cache.compile_entry({'asset':'water'},4,30)['frame_count'],4)


def encode(p,frames):
    frames=np.asarray(frames,dtype=np.uint8);n,h,w,c=frames.shape
    run(['ffmpeg','-v','error','-y','-f','rawvideo','-pixel_format','rgb24','-video_size',f'{w}x{h}','-framerate','30','-i','-','-c:v','libx264','-crf','0','-pix_fmt','yuv420p',p],input=frames.tobytes())


class VisualAudit(unittest.TestCase):
    def test_single_frame_extremes_and_discontinuity_between_samples(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t);base=np.zeros((64,64,3),np.uint8)+100;base[:32]=180;frames=np.repeat(base[None],20,axis=0);frames[3]=0;frames[10]=255;encode(p/'v.mp4',frames)
            flags=audit.visual_flags_for_video(p/'v.mp4',[{'id':'shot','start_frame':0,'end_frame':20}],30,p/'audit.json',digest(p/'v.mp4'));by={x['frame']:x for x in flags};self.assertEqual(by[3]['black_end_frame'],3);self.assertEqual(by[10]['white_end_frame'],10);self.assertIn('isolated visual discontinuity / possible flash',by[3]['reasons']);self.assertEqual(read(p/'audit.json')['extreme_frames_checked'],20)

    def test_extreme_ranges_split_at_cut(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t);frames=np.full((12,64,64,3),0,np.uint8);encode(p/'v.mp4',frames);flags=audit.visual_flags_for_video(p/'v.mp4',[{'id':'a','start_frame':0,'end_frame':6},{'id':'b','start_frame':6,'end_frame':12}],30,p/'a.json');self.assertEqual([(x['shot_id'],x['frame'],x['black_end_frame']) for x in flags if 'black_end_frame' in x],[('a',0,5),('b',6,11)])

    def test_no_flash_classification_across_cut(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t);frames=np.full((3,64,64,3),100,np.uint8);frames[1]=255;encode(p/'v.mp4',frames);r=audit.visual_flags_for_video(p/'v.mp4',[{'id':'a','start_frame':0,'end_frame':1},{'id':'b','start_frame':1,'end_frame':3}],30,p/'a.json');self.assertFalse(any('isolated visual discontinuity / possible flash' in x['reasons'] for x in r))

    def test_wrong_hash_or_same_path_rejected(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t);encode(p/'v.mp4',np.full((3,64,64,3),100,np.uint8));h=digest(p/'v.mp4');segments=[{'id':'a','start_frame':0,'end_frame':3}]
            with self.assertRaisesRegex(ValueError,'differs'):audit.visual_flags_for_video(p/'v.mp4',segments,30,p/'a.json','wrong')
            with self.assertRaisesRegex(ValueError,'overwrite'):audit.visual_flags_for_video(p/'v.mp4',segments,30,p/'v.mp4')
            self.assertEqual(digest(p/'v.mp4'),h);self.assertFalse((p/'a.json').exists())

    def test_decode_audit_rejects_changed_bytes(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t)/'v.mp4';encode(p,np.full((3,64,64,3),100,np.uint8));original=audit.run_checked
            def changed(cmd,**kw):
                r=original(cmd,**kw)
                if str(cmd[0])=='ffmpeg':
                    with p.open('ab') as f:f.write(b'changed')
                return r
            with patch.object(audit,'run_checked',side_effect=changed):
                with self.assertRaisesRegex(ValueError,'changed during decode'):audit.video_report(p)


class GradeCorrection(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.d=Path(self.temp.name)
        encode(self.d/'preview.mp4',np.full((10,64,64,3),60,np.uint8));shutil.copyfile(self.d/'preview.mp4',self.d/'source.mp4');Image.new('RGB',(64,64),(180,160,140)).save(self.d/'ref.png')
        self.doc={'version':1,'defaults':{'profile':'cinematic'},'shots':{'b':{'grade':'horror'}}};write(self.d/'cinematic.json',self.doc)
        write(self.d/'reference.json',{'reference':'source.mp4','sha256':digest(self.d/'source.mp4'),'fps':30,'shots':[{'id':'a','start_frame':0,'end_frame':5,'evidence':[{'path':'ref.png','seconds':0}]},{'id':'b','start_frame':5,'end_frame':10,'evidence':[{'path':'ref.png','seconds':.2}]}]})
        self.sig=lambda d:digest(Path(d)/'cinematic.json')
        self.patcher=patch('reference_engine.render.signature',side_effect=self.sig);self.patcher.start();self.addCleanup(self.patcher.stop)
        write(self.d/'preview_manifest.json',{'signature':self.sig(self.d),'output_sha256':digest(self.d/'preview.mp4')})

    def test_selective_grade_correction_and_stale_preview(self):
        match.propose(self.d,['a']);self.assertEqual(read(self.d/'cinematic.json'),self.doc);candidate=read(self.d/'cinematic.proposed.json');self.assertEqual(candidate['shots']['b'],self.doc['shots']['b']);self.assertGreater(candidate['shots']['a']['grade_adjust']['exposure'],0)
        r=match.apply(self.d);self.assertTrue(r['requires_new_preview']);self.assertEqual(read(self.d/'cinematic.json'),candidate);self.assertFalse((self.d/'approval.json').exists())
        with self.assertRaisesRegex(ValueError,'stale'):match.apply(self.d)

    def test_candidate_change_rejected_without_config_mutation(self):
        match.propose(self.d,['a']);p=self.d/'cinematic.proposed.json';candidate=read(p);candidate['shots']['a']['camera']={'aperture':2.8};write(p,candidate)
        with self.assertRaisesRegex(ValueError,'candidate or evidence'):match.apply(self.d)
        self.assertEqual(read(self.d/'cinematic.json'),self.doc)

    def test_reject_unselected_or_out_of_range_changes_even_with_changed_binding(self):
        match.propose(self.d,['a']);p=self.d/'cinematic.proposed.json';binding=self.d/'cinematic_grade_binding.json';candidate=read(p);candidate['shots']['b']['grade']='action';write(p,candidate);b=read(binding);b['candidate_sha256']=digest(p);write(binding,b)
        with self.assertRaisesRegex(ValueError,'unselected'):match.apply(self.d)
        self.assertEqual(read(self.d/'cinematic.json'),self.doc)
        match.propose(self.d,['a']);candidate=read(p);candidate['shots']['a']['grade_adjust']['exposure']=2;write(p,candidate);b=read(binding);b['candidate_sha256']=digest(p);write(binding,b)
        with self.assertRaisesRegex(ValueError,'bounded'):match.apply(self.d)

    def test_source_change_and_invalid_selection(self):
        for selection in ([],['a','a'],['not_a_shot']):
            with self.assertRaises(ValueError):match.propose(self.d,selection)
        match.propose(self.d,['a']);(self.d/'source.mp4').write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError,'stale'):match.apply(self.d)


if __name__=='__main__':unittest.main()
