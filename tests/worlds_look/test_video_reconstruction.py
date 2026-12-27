"""Local reconstruction with actual decoded views; no Blender or provider."""
import copy,json,tempfile,unittest
from pathlib import Path
import cv2
import numpy as np
from world_engine import video_reconstruction as vr, forms
from world_engine.architecture import compile_shell
from studio_registry import catalog as tool_selection


def images():
    rng=np.random.default_rng(219);w,h=900,640;f=900.;K=np.array([[f,0,(w-1)/2],[0,f,(h-1)/2],[0,0,1.]])
    points=[];patch=[]
    for z,xmin,xmax in [(7.,-2.8,-.15),(10.,.25,3.8)]:
        for y in np.linspace(-2.,2.,11):
            for x in np.linspace(xmin,xmax,9):
                points.append([x,y,z]);a=rng.integers(0,2,(7,7),dtype=np.uint8)*210+20;patch.append(cv2.resize(a,(21,21),interpolation=cv2.INTER_NEAREST))
    X=np.array(points);out=[]
    for c in [0.,.25,.52,.82]:
        q=X-[c,0,0];p=(K@q.T).T;p=p[:,:2]/p[:,2,None];im=np.full((h,w),110,np.uint8)
        for (x,y),a in zip(p,patch):
            x,y=int(round(x)),int(round(y))
            if 12<x<w-12 and 12<y<h-12:im[y-10:y+11,x-10:x+11]=a
        out.append(cv2.cvtColor(im,cv2.COLOR_GRAY2BGR))
    return out


class VideoReconstructionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cv2.setNumThreads(1);cls.tmp=tempfile.TemporaryDirectory();cls.root=Path(cls.tmp.name);cls.ims=images();cls.video=cls.root/'views.avi';w,h=cls.ims[0].shape[1::-1]
        writer=cv2.VideoWriter(str(cls.video),cv2.VideoWriter_fourcc(*'MJPG'),24,(w,h));assert writer.isOpened()
        for im in cls.ims:writer.write(im)
        writer.release();cls.report,decoded=vr.reconstruct_video(cls.video,0,4,1,span_m=3.,material='wall');cls.evidence=cls.root/'evidence';vr.write_review(cls.report,decoded,cls.evidence)
    @classmethod
    def tearDownClass(cls):cls.tmp.cleanup()
    def test_automatic_focal_pose_correspondence_and_topology(self):
        r=self.report;self.assertEqual(r['intrinsics']['origin'],'bounded_focal_search');self.assertEqual(len(r['cameras']),4);self.assertGreater(len(r['points']),35);self.assertGreater(len(r['forms']),0);self.assertGreaterEqual(r['anchor_occupied_cells'],8);self.assertTrue(r['review_required']);self.assertTrue(all(len(p['pixels'])>=3 and max(p['errors_px'].values())<=2.5 for p in r['points']));self.assertTrue(all(c['inlier_fraction']>=.75 for c in r['validation_views']))
        for f in r['forms']:self.assertGreater(forms.compile_form(f)[1]['volume'],0);self.assertEqual({e['confidence'] for e in f['evidence']},{'inferred','authored'})
    def test_review_evidence_and_fit(self):
        r=self.report;self.assertEqual(r['source_video']['frames'],[0,1,2,3]);self.assertEqual(r['source_video']['sha256'],vr._hash_file(self.video));self.assertTrue((self.evidence/'matches_000003.png').is_file())
        s={'schema':'world-shell/v2','name':'reconstruction_test','bounds_m':[-5,-5,5,5],'materials':{'floor':{'preset_or_shader_graph':'plaster','tile_size_m':[1,1]},'wall':{'preset_or_shader_graph':'plaster','tile_size_m':[1,1]}},'levels':[{'id':'ground','z_base_m':0,'clear_height_m':3,'slab_thickness_m':.2,'material':'floor'}]}
        patch=r['forms'][0]['id'];fit=vr.fit(s,self.evidence,[patch],rotation=[0,0,0],translation=[0,0,1.7],scale=1,review='Synthetic camera axes and closure verified; no claim of observed back face.');self.assertNotIn('forms',s);self.assertEqual(fit['forms'][0]['id'],patch);self.assertTrue(any('report sha256:' in x['source'] for x in fit['forms'][0]['evidence']))
        record=compile_shell(fit);self.assertEqual([f['id'] for f in record['evidence']['forms']],[patch])
        with self.assertRaises(ValueError):vr.fit(s,self.evidence,[patch],rotation=[0,0,0],translation=[0,0,100],scale=1,review='Outside the permitted construction envelope.')
        with self.assertRaisesRegex(ValueError,'world-shell/v2'):vr.fit({'kind':'architecture'},self.evidence,[patch],rotation=[0,0,0],translation=[0,0,0],scale=1,review='A stud recipe cannot accept metric surfaces.')
    def test_reject_tampered_review(self):
        p=self.evidence/'matches_000000.png';data=p.read_bytes();p.write_bytes(b'changed')
        try:
            with self.assertRaisesRegex(ValueError,'evidence changed'):vr.fit({},self.evidence,[self.report['forms'][0]['id']],rotation=[0,0,0],translation=[0,0,0],scale=1,review='Verified example support and alignment.')
        finally:p.write_bytes(data)
    def test_reject_stationary_views_and_blank(self):
        with self.assertRaisesRegex(ValueError,'No supported'):vr.reconstruct_images([self.ims[0]]*3,focal_px=900)
        with self.assertRaisesRegex(ValueError,'Insufficient'):vr.reconstruct_images([np.zeros_like(self.ims[0])]*3,focal_px=900)
    def test_frame_budget_and_tool_catalog(self):
        with self.assertRaises(ValueError):vr.reconstruct_video(self.video,0,2,1)
        self.assertEqual(tool_selection.match('set',['static_source_shot','estimated_scene_span'],exact_tool='world-reconstruct')['selected'],'world-reconstruct')
        self.assertEqual(tool_selection.match('set',['reviewed_reconstruction','architecture_recipe','measured_alignment'],exact_tool='world-fit')['selected'],'world-fit')
    def test_large_frames_are_tiled_not_downscaled(self):
        big=[cv2.resize(im,None,fx=4,fy=4,interpolation=cv2.INTER_CUBIC) for im in self.ims]
        h,w=big[0].shape[:2];tiles=vr._tiles(w,h);self.assertGreater(len(tiles),1)
        self.assertEqual(sum((x1-x0)*(y1-y0) for (x0,y0,x1,y1),_ in tiles),w*h)     # cores partition the frame
        report=vr.reconstruct_images(big,focal_px=3600,span_m=3.,material='wall')
        self.assertEqual(report['image_size'],[w,h]);self.assertEqual(report['detection'],{'tiles':len(tiles),'pixel_tolerance_scale':w/1600})
        self.assertGreater(len(report['points']),35)
        xs=[p['pixels']['0'][0] for p in report['points']];self.assertGreater(max(xs),1600)     # source pixels, not resized ones
        span=np.ptp(np.array([p['local_m'] for p in report['points']]),axis=0).max();self.assertAlmostEqual(float(span),3.,places=5)

    def test_nonplanar_relief_generates_topology(self):
        x,z=np.meshgrid(np.linspace(-1.5,1.5,16),np.linspace(-1,1,12));y=6+.25*x*x+.15*z*z;p=np.c_[x.ravel(),y.ravel(),z.ravel()];obs=[]
        for a,b,c in p:
            obs.append({'pixels':{str(i):[400+400*(a-offset)/b,300-400*c/b] for i,offset in enumerate([0.,.3,.6])}})
        meshes,proof=vr._relief(p,obs,np.zeros(3),(800,600),'wall',.1,'synthetic curved surface')
        self.assertTrue(meshes);self.assertTrue(all(x['common_views_min']>=3 for x in proof));self.assertTrue(all(forms.compile_form(m)[1]['volume']>0 for m in meshes));self.assertTrue(any(np.linalg.matrix_rank(np.array(m['vertices'][:len(m['vertices'])//2])-np.mean(m['vertices'][:len(m['vertices'])//2],axis=0),tol=.001)==3 for m in meshes))

    def test_sparse_surface_does_not_bridge_large_gap(self):
        x,y=np.meshgrid(np.linspace(0,1,6),np.linspace(0,1,6));p=np.c_[x.ravel(),y.ravel(),np.zeros(x.size)];p=np.vstack((p,p+[4,0,0]));f,_=vr._patches(p,'wall',.12,'synthetic plane');self.assertGreaterEqual(len(f),2)
        for mesh in f:self.assertLess(np.ptp(np.array(mesh['vertices'])[:,0]),2.)

if __name__=='__main__':unittest.main()
