"""REA's actual shot detector + frame evidence; optional full upstream analysis."""
import os
import shutil
import sys
from pathlib import Path
from .common import *

def analyze(source, name, full=False, vlm=False, cuts=None, *, fps=30):
    add_rea()
    import cv2
    from rea_video.media import video_info, extract_frames
    from rea_video.shots import build_track, detect_shots, Shot
    from rea_video.features import global_motion
    from PIL import Image, ImageDraw
    from studio_core.types import parse_fps
    fps_val = parse_fps(fps)
    fps_f = fps_val.to_float()
    fps_out = fps_val.num if fps_val.den == 1 else fps_val.as_str()
    source = Path(source).resolve(strict=True)
    d = project(name)
    if d.exists():
        raise ValueError(f'{d} already exists; choose a new project name to protect prior work.')
    info = video_info(source)
    if info.duration <= 0:
        raise ValueError('Reference duration is unknown')
    d.mkdir(parents=True)
    src = d / ('reference' + source.suffix.lower())
    shutil.copy2(source, src)
    track = build_track(str(src), info)
    shots = detect_shots(track)
    detected=[s.to_dict() for s in shots]
    if cuts:
        # Explicit frame-index boundaries from visual review, not float guesses.
        cut_doc=read(cuts); inner=cut_doc['cuts']
        if not isinstance(inner,list) or any(type(x) is not int for x in inner) or inner!=sorted(set(inner)) or any(not 0<x<track.n for x in inner):
            raise ValueError('cuts must be strictly increasing source frame indices inside the video')
        bounds=[0]+inner+[track.n]
        shots=[Shot(i+1,a,z,track.fps,transition_in='start' if i==0 else 'cut',times=track.times,media_end=info.duration if z==track.n else None) for i,(a,z) in enumerate(zip(bounds,bounds[1:]))]
    if not shots:
        raise ValueError('No decodable shots')
    total = round(info.duration * fps_f)
    # Every internal boundary comes from the same absolute frame clock; never round lengths separately.
    boundaries = [0] + [round(s.start * fps_f) for s in shots[1:]] + [total]
    if any(b <= a for a,b in zip(boundaries,boundaries[1:])):
        raise ValueError(f'Shot boundary is below the {fps_out} FPS output grid; manually consolidate subframe shots.')
    records, picks = [], []
    for i,s in enumerate(shots):
        a,z=boundaries[i:i+2]
        span=s.end_frame-s.start_frame
        frames=sorted(set(s.start_frame + round((span-1)*q) for q in (0,.25,.5,.75,1)))
        paths=[f'evidence/shot_{i+1:03d}_{k+1:02d}.jpg' for k in range(len(frames))]
        picks.extend((f,d/p) for f,p in zip(frames,paths))
        records.append(dict(id=f'shot_{i+1:03d}',start_frame=a,end_frame=z,source=s.to_dict(),
                            evidence=[dict(path=p,source_frame=f,seconds=round(s.t(f),6)) for p,f in zip(paths,frames)]))
    # Independent dense overview catches missed cuts in long or morphing shots.
    grid_frames=sorted(set(range(0,track.n,max(1,round(track.fps*.5)))) | {track.n-1})
    grid_picks=[(f,d/f'overview/frame_{f:07d}.jpg') for f in grid_frames]
    extract_frames(src,picks+grid_picks,width=480)
    for i in range(0,len(grid_picks),20):
        page=grid_picks[i:i+20]; w,h=160,284; canvas=Image.new('RGB',(5*w,4*(h+22)),'#101620'); draw=ImageDraw.Draw(canvas)
        from PIL import ImageOps
        for j,(f,path) in enumerate(page):
            x=(j%5)*w;y=(j//5)*(h+22); im=Image.open(path).convert('RGB')
            canvas.paste(ImageOps.contain(im,(w,h)),(x,y+20)); t=float(track.times[f]) if track.times is not None else f/track.fps
            draw.text((x+3,y+3),f'f{f} / {t:.2f}s',fill='white')
        canvas.save(d/'overview'/f'page_{i//20+1:03d}.jpg',quality=90)
    for r in records:
        imgs=[cv2.imread(str(d/e['path'])) for e in r['evidence']]
        if any(x is None for x in imgs): raise RuntimeError('Missing extracted frame')
        motion=[global_motion(cv2.cvtColor(a,cv2.COLOR_BGR2GRAY),cv2.cvtColor(b,cv2.COLOR_BGR2GRAY)) for a,b in zip(imgs,imgs[1:])]
        # Measurements are evidence, not recovered 3D camera parameters.
        r['motion_estimates']=[m for m in motion if m is not None]
        tiles=[Image.open(d/e['path']).convert('RGB') for e in r['evidence']]
        w=240; h=round(tiles[0].height*w/tiles[0].width)
        sheet=Image.new('RGB',(w*len(tiles),h+28),'#111827'); draw=ImageDraw.Draw(sheet)
        for k,(im,e) in enumerate(zip(tiles,r['evidence'])):
            sheet.paste(im.resize((w,h)),(k*w,28)); draw.text((k*w+6,6),f"{e['seconds']:.3f}s / f{e['source_frame']}",fill='white')
        sheet.save(d/'evidence'/f"{r['id']}_sheet.jpg",quality=90)
    meta=dict(schema='reference-analysis/v1',reference=src.name,sha256=digest(src),fps=fps_out,
              source_fps=info.fps,source_duration=info.duration,total_frames=total,has_audio=info.has_audio,
              source_size=[info.width,info.height],shots=records,auto_detected=detected,boundaries_reviewed=bool(cuts))
    write(d/'reference.json',meta)
    plan=dict(schema='reference-plan/v1',source_sha256=meta['sha256'],fps=fps_out,total_frames=total,
              cast={},characters={},timeline_review=dict(approved=False,notes=''),beats=[dict(shot_id=r['id'],start_frame=r['start_frame'],end_frame=r['end_frame'],
                   description='',text='',set=None,place={},do=[],shots=[],life=[0,0],review=dict(visual=False,notes='')) for r in records])
    write(d/'reference_plan.json',plan)
    if info.has_audio:
        # An untouched packet copy for inspection; final mux maps directly from the copied reference.
        run(['ffmpeg','-v','error','-y','-i',src,'-map','0:a:0','-vn','-c:a','copy',d/'original_audio.mka'])
    if full or vlm:
        env=dict(os.environ,PYTHONPATH=str(REA),REA_VIDEO_HOME=str(d/'rea_memory'))
        cmd=[sys.executable,'-m','rea_video','decompose',src,'-o',d/'rea','--lang','en','--no-stems','--no-ocr','--no-packaging','--no-moments','--vlm' if vlm else '--no-vlm']
        run(cmd,cwd=ROOT,env=env)
        # Rich upstream findings are supplemental; the canonical reviewed timeline remains immutable.
    print(f'Analysis ready: {d}; {len(records)} shots, {total} output frames. Review every sheet and populate reference_plan.json.')
    return d
