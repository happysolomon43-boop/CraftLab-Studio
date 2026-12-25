"""Render-dependency inspection and deterministic still sampling; no Blender import here."""
from pathlib import Path
import math


def sample_frames(bake, budget=12):
    """Zero-based local frames. Every cut gets first/middle/last, optional events
    are prioritized, and omissions are disclosed. Does not interpolate across cuts.
    """
    from studio_core.types import parse_fps
    frames=bake['frames'];fps=bake['fps'];n=len(frames)
    try:
        fps_val=parse_fps(fps)
    except ValueError as exc:
        raise ValueError('Invalid still sampling budget or bake clock') from exc
    fps_f=fps_val.to_float()
    if type(budget) is not int or not 3<=budget<=120 or not n:
        raise ValueError('Invalid still sampling budget or bake clock')
    starts=[0]+[i for i in range(1,n) if frames[i].get('cut',0)!=frames[i-1].get('cut',0)]
    mandatory=set(); reasons={}
    def add(i,why):
        if 0<=i<n:reasons.setdefault(i,set()).add(why)
    for a,z in zip(starts,starts[1:]+[n]):
        for i,why in ((a,'cut_start'),((a+z-1)//2,'cut_middle'),(z-1,'cut_end')):
            mandatory.add(i);add(i,why)
    if len(mandatory)>budget:raise ValueError('Still budget too small for all cut start/middle/end frames')
    for e in bake.get('effects',[]):
        t=e.get('t');
        if type(t) in (float,int) and math.isfinite(t) and 0<=t<n/fps_f:
            i=min(n-1,round(t*fps_f));add(i,'effect:'+str(e.get('kind','unknown')));add(i-1,'before_effect');add(i+1,'after_effect')
    for i in range(1,n):
        a,b=frames[i-1].get('actors',{}),frames[i].get('actors',{})
        if set(a)!=set(b) or any(a[k].get('face')!=b[k].get('face') or a[k].get('vis',True)!=b[k].get('vis',True) for k in set(a)&set(b)):
            add(i,'face_or_visibility_change');add(i-1,'before_change')
    for i in range(0,n,6):add(i,'interval_sample')
    # Events first. Then cover large gaps rather than sampling only the opening.
    selected=set(mandatory)
    while len(selected)<min(budget,len(reasons)):
        candidates=set(reasons)-selected
        i=max(candidates,key=lambda k:(any(r!='interval_sample' for r in reasons[k]),min(abs(k-j) for j in selected),-k))
        selected.add(i)
    return {'frames':[{'frame':i,'reasons':sorted(reasons[i])} for i in sorted(selected)],'omitted_candidates':sorted(set(reasons)-selected),'total_frames':n,'fps':fps}


def image_dependencies(images, abspath):
    """Check used external Blender image datablocks (not rendered pixel colours).
    Generated/packed images are not external dependencies. Sequences and movies
    need separate frame-range verification and are reported, not certified.
    """
    rows=[]
    for im in images:
        if not getattr(im,'users',0) or im.source not in ('FILE','TILED','SEQUENCE','MOVIE'):continue
        packed=list(getattr(im,'packed_files',[]) or [])
        if im.source=='TILED':
            tiles=[int(t.number) for t in im.tiles]
            if packed and len(packed)>=len(tiles)>0:
                rows.append({'name':im.name,'status':'packed','paths':[]});continue
            p=abspath(im.filepath,library=im.library)
            paths=[p.replace('<UDIM>',str(t)).replace('<UVTILE>',f'u{(t-1001)%10+1}_v{(t-1001)//10+1}') for t in tiles]
            if not paths or ('<UDIM>' not in p and '<UVTILE>' not in p):
                rows.append({'name':im.name,'status':'unverified_tiles','paths':paths});continue
        else:
            if getattr(im,'packed_file',None) and im.source=='FILE':rows.append({'name':im.name,'status':'packed','paths':[]});continue
            paths=[abspath(im.filepath,library=im.library)] if im.filepath else []
        missing=[p for p in paths if not Path(p).is_file()]
        status='missing' if missing or not paths else 'sequence_or_movie_unverified' if im.source in ('SEQUENCE','MOVIE') else 'present'
        rows.append({'name':im.name,'status':status,'paths':paths,'missing':missing})
    return {'images':rows,'missing':[x['name'] for x in rows if x['status']=='missing'],'unverified':[x['name'] for x in rows if x['status'].startswith('unverified') or x['status'].endswith('unverified')]}
