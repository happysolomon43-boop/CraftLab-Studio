"""Local reference evidence and calibrated uncertainty for the production director."""
from pathlib import Path
import math
import numpy as np
import cv2
from PIL import Image
from reference_engine.common import read,digest,write
from production_engine.evidence import metrics


def pair(a,b):
    """Robust image-plane similarity transform; not a recovered 3D camera."""
    if a.shape!=b.shape or a.ndim!=2:raise ValueError('Reference evidence images must share grayscale dimensions')
    if np.array_equal(a,b):return {'status':'identical','inliers':0,'matches':0,'translation_fraction':[0.,0.],'scale':1.,'rotation_deg':0.}
    orb=cv2.ORB_create(nfeatures=900);ka,da=orb.detectAndCompute(a,None);kb,db=orb.detectAndCompute(b,None)
    if da is None or db is None or len(da)<2 or len(db)<2:return {'status':'insufficient_features','inliers':0,'matches':0}
    matches=cv2.BFMatcher(cv2.NORM_HAMMING,crossCheck=True).match(da,db);matches=sorted(matches,key=lambda m:m.distance)[:400];matches=[m for m in matches if m.distance<=55]
    n=len(matches)
    if n<8:return {'status':'insufficient_matches','inliers':0,'matches':n}
    p=np.array([ka[m.queryIdx].pt for m in matches]);q=np.array([kb[m.trainIdx].pt for m in matches]);cv2.setRNGSeed(0)
    matrix,mask=cv2.estimateAffinePartial2D(p,q,method=cv2.RANSAC,ransacReprojThreshold=2.5,maxIters=1000,confidence=.99,refineIters=10)
    if matrix is None or mask is None:return {'status':'unresolved','inliers':0,'matches':n}
    good=mask.ravel().astype(bool);count=int(good.sum());h,w=a.shape
    coverage=float(np.prod(np.ptp(p[good],axis=0))/(w*h)) if count else 0.
    if count<8 or count/n<.5 or coverage<.06:return {'status':'weak_spatial_support','inliers':count,'matches':n,'coverage':coverage}
    scale=math.hypot(matrix[0,0],matrix[1,0]);rot=math.degrees(math.atan2(matrix[1,0],matrix[0,0]));center=np.array([w/2,h/2]);shift=matrix[:,:2]@center+matrix[:,2]-center
    residual=np.linalg.norm((p[good]@matrix[:,:2].T+matrix[:,2])-q[good],axis=1)
    return {'status':'apparent_similarity','inliers':count,'matches':n,'coverage':coverage,'translation_fraction':[float(shift[0]/w),float(shift[1]/h)],'scale':scale,'rotation_deg':rot,'median_residual_px':float(np.median(residual))}


def build(ref):
    ref=Path(ref).resolve();source=ref/'reference.json';signature=digest(source);meta=read(source);rows=[];hashes={}
    if not 1<=len(meta['shots'])<=240:raise ValueError('Reference brief supports 1–240 shots')
    previous=None
    for s in meta['shots']:
        samples=[];images=[];evidence=s['evidence']
        if not 1<=len(evidence)<=64:raise ValueError('Missing or excessive shot evidence')
        for e in evidence:
            p=(ref/e['path']).resolve()
            if not p.is_relative_to(ref) or not p.is_file():raise ValueError('Reference evidence escapes project or is missing')
            hashes[str(p.relative_to(ref))]=digest(p)
            with Image.open(p) as im:
                im=im.convert('L');im.thumbnail((480,480));images.append(np.asarray(im).copy())
            samples.append({'path':str(p.relative_to(ref)),'seconds':e['seconds'],'metrics':metrics(p)})
        changes=[{'from_seconds':samples[i-1]['seconds'],'to_seconds':samples[i]['seconds'],**pair(images[i-1],images[i])} for i in range(1,len(samples))]
        rgb=np.mean([x['metrics']['mean_rgb'] for x in samples],axis=0);luma=float(np.mean([x['metrics']['luma_mean'] for x in samples]));contrast=float(np.mean([x['metrics']['luma_std'] for x in samples]));saturation=float(np.mean([x['metrics']['saturation_proxy'] for x in samples]))
        row={'id':s['id'],'start_frame':s['start_frame'],'end_frame':s['end_frame'],'samples':samples,'apparent_image_motion':changes,'appearance':{'mean_rgb':rgb.tolist(),'luma':luma,'contrast':contrast,'saturation':saturation}}
        if previous:
            row['cut_appearance_delta']={'prior_shot':previous['id'],'rgb_distance':float(np.linalg.norm(rgb-previous['appearance']['mean_rgb'])),'luma_delta':luma-previous['appearance']['luma']}
        previous=row;rows.append(row)
    if digest(source)!=signature or any(digest(ref/n)!=h for n,h in hashes.items()):raise ValueError('Reference evidence changed during brief construction')
    return {'schema':'reference-direction-brief/v1','reference_sha256':signature,'evidence_sha256':hashes,'shots':rows,'requires_review':True,'limits':['Image-plane similarity can be caused by moving subjects, camera motion or both.','Appearance differences across cuts do not establish identity, wardrobe change, lighting or location.','Missing evidence remains unresolved; no 3D camera or emotion inference is claimed.']}


def verify(ref,report):
    ref=Path(ref).resolve()
    if report.get('schema')!='reference-direction-brief/v1' or digest(ref/'reference.json')!=report['reference_sha256']:raise ValueError('Reference direction brief is stale')
    expected={str((ref/e['path']).resolve().relative_to(ref)) for s in read(ref/'reference.json')['shots'] for e in s['evidence']}
    if set(report['evidence_sha256'])!=expected:raise ValueError('Reference brief evidence inventory changed')
    for n,h in report['evidence_sha256'].items():
        p=(ref/n).resolve()
        if not p.is_relative_to(ref) or digest(p)!=h:raise ValueError('Reference direction evidence changed')
    return report
