"""Local reference evidence and calibrated uncertainty for the production director."""
from pathlib import Path
import math
import numpy as np
import cv2
from PIL import Image
from reference_engine.common import read,digest,write
from production_engine.evidence import metrics


from reference_engine.intake import pair  # noqa: F401 - re-exported canonical ORB matcher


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
