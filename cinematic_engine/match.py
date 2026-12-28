"""Conservative colour matching from corresponding source/render frames; no semantic inference."""
import math
from pathlib import Path
from copy import deepcopy
from look_engine.color import srgb_to_linear
from . import config

def stats(path):
    import numpy as np
    from PIL import Image
    if isinstance(path,Image.Image): im=path.convert('RGB')
    else:
        with Image.open(path) as src: im=src.convert('RGB')
    im.thumbnail((320,320)); w,h=im.size; im=im.crop((int(w*.1),int(h*.1),max(int(w*.1)+1,int(w*.9)),max(int(h*.1)+1,int(h*.9))))
    rgb=np.asarray(im,dtype=float)/255.
    rgb=srgb_to_linear(rgb)
    y=rgb@np.array([.2126,.7152,.0722]); valid=(y>.015)&(y<.90)
    sat=(rgb.max(-1)-rgb.min(-1))/(rgb.max(-1)+1e-6)
    warm=(rgb[...,0]-rgb[...,2])/(rgb.sum(-1)+1e-6)
    return dict(luma=float(np.median(y)),spread=float(np.quantile(y,.85)-np.quantile(y,.15)),saturation=float(np.median(sat[valid])) if valid.any() else 0.,warmth=float(np.median(warm[valid])) if valid.any() else 0.,clipped=float(np.mean(y>.98)))

def adjustment(ref,render,current):
    import numpy as np
    if not ref or len(ref)!=len(render): raise ValueError('Matching requires paired reference and render measurements')
    def median(fn):return float(np.median([fn(a,b) for a,b in zip(ref,render)]))
    def clip(x,a,b):return max(a,min(b,x))
    # Conservative partial correction, to avoid forcing source materials/skin tones onto a different visual style.
    ev=clip(median(lambda a,b:math.log2((a['luma']+.02)/(b['luma']+.02)))*.35,-.35,.35)
    sat=clip(median(lambda a,b:a['saturation']-b['saturation'])*.20,-.12,.12)
    warm=clip(median(lambda a,b:a['warmth']-b['warmth'])*.20,-.06,.06)
    contrast=clip(median(lambda a,b:a['spread']-b['spread'])*.10,-.04,.04)
    return dict(exposure=clip(current['exposure']+ev,-3,3),saturation=clip(current['saturation']+sat,0,2),warmth=clip(current['warmth']+warm,-.4,.4),contrast=clip(current['contrast']+contrast,-.5,.5))

def propose(directory,shots=None):
    from reference_engine.common import read, digest, write
    from reference_engine.render import signature
    d=Path(directory); m=read(d/'reference.json'); manifest=read(d/'preview_manifest.json')
    original_signature=signature(d);preview_hash=digest(d/'preview.mp4')
    if manifest['signature']!=original_signature or manifest['output_sha256']!=preview_hash: raise ValueError('Preview stale; render before matching')
    available=[shot['id'] for shot in m['shots']]
    if shots is not None and (not shots or len(set(shots))!=len(shots) or not set(shots)<=set(available)):raise ValueError('Select unique known reference shots')
    selected=[shot for shot in m['shots'] if shots is None or shot['id'] in shots]
    if not selected:raise ValueError('No reference shots to match')
    # Sample the verified encoded preview, not mutable intermediates in its frames directory.
    import cv2
    from PIL import Image
    if digest(d/m['reference'])!=m['sha256']: raise ValueError('Source reference changed')
    def frame_index(shot,e): return min(shot['end_frame']-1,max(shot['start_frame'],round(e['seconds']*m['fps'])))
    wanted={frame_index(shot,e) for shot in selected for e in shot['evidence']}; measured={}; cap=cv2.VideoCapture(str(d/'preview.mp4'))
    try:
        if not cap.isOpened(): raise ValueError('Cannot decode verified preview')
        for i in range(max(wanted)+1):
            ok,frame=cap.read()
            if not ok: raise ValueError(f'Preview could not decode frame {i}')
            if i in wanted: measured[i]=stats(Image.fromarray(cv2.cvtColor(frame,cv2.COLOR_BGR2RGB)))
    finally: cap.release()
    doc=config.load_document(d/'cinematic.json'); proposal=deepcopy(doc); report=[]
    for shot in selected:
        sid=shot['id']; cfg=config.load(d/'cinematic.json',sid)
        if config.legacy(cfg): raise ValueError('Enable cinematic or ultra profile and render preview first')
        refs=[]; rendered=[]
        for e in shot['evidence']:
            i=frame_index(shot,e); refs.append(stats(d/e['path'])); rendered.append(measured[i])
        current=config.plan(cfg,'preview',16,.5)['grade']; patch=adjustment(refs,rendered,current); item=proposal['shots'].setdefault(sid,{}); item['grade_adjust']={**item.get('grade_adjust',{}),**patch}; config.resolve(proposal['defaults'],item)
        report.append(dict(shot=sid,reference=refs,rendered=rendered,suggested=patch))
    if signature(d)!=original_signature or digest(d/'preview.mp4')!=preview_hash or digest(d/m['reference'])!=m['sha256']:
        raise ValueError('Preview or reference inputs changed during matching')
    candidate=d/'cinematic.proposed.json';evidence=d/'cinematic_grade_report.json'
    write(candidate,proposal);write(evidence,report)
    write(d/'cinematic_grade_binding.json',{'schema':'grade-correction/v1','signature':original_signature,'preview_sha256':preview_hash,'source_sha256':m['sha256'],'shots':[shot['id'] for shot in selected],'candidate_sha256':digest(candidate),'report_sha256':digest(evidence),'requires_new_preview':True})
    return candidate


def apply(directory):
    """Explicitly apply an intact, current candidate; never approve its render."""
    from reference_engine.common import read,digest,write
    from reference_engine.render import signature
    d=Path(directory);binding=read(d/'cinematic_grade_binding.json');meta=read(d/'reference.json');manifest=read(d/'preview_manifest.json');candidate=d/'cinematic.proposed.json';report=d/'cinematic_grade_report.json';target=d/'cinematic.json'
    if binding.get('schema')!='grade-correction/v1' or binding['signature']!=manifest['signature'] or binding['signature']!=signature(d) or binding['preview_sha256']!=manifest['output_sha256'] or binding['preview_sha256']!=digest(d/'preview.mp4') or binding['source_sha256']!=meta['sha256'] or digest(d/meta['reference'])!=meta['sha256']:
        raise ValueError('Grade correction stale; generate a fresh proposal from a verified preview')
    if digest(candidate)!=binding['candidate_sha256'] or digest(report)!=binding['report_sha256']:
        raise ValueError('Grade correction candidate or evidence changed')
    old=config.load_document(target);new=config.load_document(candidate,[s['id'] for s in meta['shots']]);selected=binding['shots']
    if not isinstance(selected,list) or not selected or len(set(selected))!=len(selected) or not set(selected)<={s['id'] for s in meta['shots']}:
        raise ValueError('Invalid grade correction shot selection')
    # Only bounded grade channels in selected shots may change; protect all camera,
    # material, render and lighting instructions even if a candidate was edited.
    if old.get('defaults',{})!=new.get('defaults',{}):raise ValueError('Grade correction changed project defaults')
    for sid in set(old.get('shots',{}))|set(new.get('shots',{})):
        a=old.get('shots',{}).get(sid,{});b=new.get('shots',{}).get(sid,{})
        if sid not in selected:
            if a!=b:raise ValueError('Grade correction changed an unselected shot')
            continue
        if {k:v for k,v in a.items() if k!='grade_adjust'}!={k:v for k,v in b.items() if k!='grade_adjust'}:raise ValueError('Grade correction changed non-grade settings')
        before=config.plan(config.resolve(old.get('defaults',{}),a),'preview',16,.5)['grade'];after=config.plan(config.resolve(new.get('defaults',{}),b),'preview',16,.5)['grade']
        caps={'exposure':.35,'saturation':.12,'warmth':.06,'contrast':.04,'bloom':0,'vignette':0}
        if any(abs(after[k]-before[k])>cap+1e-9 for k,cap in caps.items()):raise ValueError('Grade correction exceeds bounded change')
    if signature(d)!=binding['signature'] or digest(d/'preview.mp4')!=binding['preview_sha256'] or digest(candidate)!=binding['candidate_sha256'] or digest(report)!=binding['report_sha256'] or digest(d/meta['reference'])!=binding['source_sha256']:
        raise ValueError('Grade correction inputs changed during application')
    if old==new:return {'changed':False,'requires_new_preview':False,'shots':selected}
    write(target,new)
    # Existing signatures are invalidated by the config change; do not forge approval.
    return {'changed':True,'requires_new_preview':True,'shots':selected,'configuration_sha256':digest(target)}
