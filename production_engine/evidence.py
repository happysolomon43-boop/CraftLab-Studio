"""Local review intelligence: observations, candidate cuts and appearance evidence, not 3-D reconstruction."""
from pathlib import Path
import math
import numpy as np
from PIL import Image,ImageDraw,ImageOps
from reference_engine.common import add_rea, read, write, digest, run


def cut_candidates(track, selected, limit=80, *, fps=None):
    from studio_core.types import parse_fps
    out_fps = parse_fps(fps).to_float() if fps is not None else float(track.fps)
    score=.6*track.hist_dist+.4*np.clip(track.pix_diff*4,0,1)
    radius=max(4,round(track.fps*.5)); out=[]
    for i in range(1,track.n):
        if any(abs(i-j)<=2 for j in selected): continue
        s=float(score[i]); local=score[max(0,i-radius):min(track.n,i+radius+1)]
        baseline=float(np.median(local)); changed=float(track.changed[i]); contrast=s-baseline
        if s<.16 or changed<.17 or contrast<.07: continue
        if s<float(max(score[max(1,i-2):min(track.n,i+3)])): continue
        t=float(track.times[i]) if track.times is not None else i/track.fps
        out.append(dict(source_frame=i,seconds=round(t,6),output_frame=round(t*out_fps),score=round(s,5),local_baseline=round(baseline,5),changed_fraction=round(changed,5),priority=round(contrast*changed,5)))
    # Limit review workload, retain chronological order. Not a probability or an accepted cut.
    return sorted(sorted(out,key=lambda x:(-x['priority'],x['source_frame']))[:limit],key=lambda x:x['source_frame'])


def metrics(path):
    with Image.open(path) as source: im=source.convert('RGB')
    im.thumbnail((240,240)); x=np.asarray(im,dtype=np.float32)/255
    l=x@np.array([.2126,.7152,.0722]); sat=x.max(axis=2)-x.min(axis=2)
    palette=im.quantize(colors=6).convert('RGB').getcolors(im.width*im.height)
    return {'luma_mean':round(float(l.mean()),4),'luma_std':round(float(l.std()),4),'dark_fraction':round(float((l<.04).mean()),4),
            'bright_fraction':round(float((l>.96).mean()),4),'mean_rgb':[round(float(v),4) for v in x.mean(axis=(0,1))],
            'saturation_proxy':round(float(sat.mean()),4),'palette':[{'rgb':list(c),'fraction':round(n/(im.width*im.height),4)} for n,c in sorted(palette,reverse=True)]}


def audio_levels(path, step=.1):
    # Windowed RMS of the mix, not speech recognition or diarization.
    data=run(['ffmpeg','-v','error','-i',path,'-map','0:a:0','-ac','1','-ar','8000','-f','f32le','-'],capture_output=True).stdout
    x=np.frombuffer(data,dtype='<f4'); hop=round(step*8000)
    return [{'seconds':round(i/8000,4),'rms_dbfs':round(20*math.log10(max(1e-8,float(np.sqrt(np.mean(x[i:i+hop]**2))))),2)} for i in range(0,len(x),hop)]


def build(d,track=None):
    d=Path(d); m=read(d/'reference.json'); src=d/m['reference']
    if digest(src)!=m['sha256']: raise ValueError('Source changed')
    add_rea()
    from rea_video.media import video_info
    from rea_video.shots import build_track
    from reference_engine.intake import extract_frames_lossless
    if track is None: track=build_track(str(src),video_info(src))
    cuts=cut_candidates(track,[s['source']['start_frame'] for s in m['shots']],fps=m.get('fps',30))
    folder=d/'production_evidence';folder.mkdir(exist_ok=True)
    cs_folder=folder/'contact_sheets';cs_folder.mkdir(exist_ok=True)
    picks=[]
    for c in cuts:
        i=c['source_frame']; c['frames']=[f'production_evidence/cut_{i:07d}_{f:07d}.png' for f in (i-1,i)]
        picks.extend(zip((i-1,i),(d/p for p in c['frames'])))
    if picks: extract_frames_lossless(src,picks,preserve_full_res=True)
    sheet_files=[]
    for n in range(0,len(cuts),8):
        page=Image.new('RGB',(720,4*224),'#131923'); draw=ImageDraw.Draw(page)
        for j,c in enumerate(cuts[n:n+8]):
            x=j%2*360;y=j//2*224;draw.text((x+3,y+3),f"f{c['source_frame']} / {c['seconds']:.3f}s",fill='white')
            for k,p in enumerate(c['frames']):
                with Image.open(d/p) as im: page.paste(ImageOps.contain(im.convert('RGB'),(176,198)),(x+k*180,y+22))
        sname=f'candidate_page_{n//8+1:03d}.jpg'
        page.save(cs_folder/sname,quality=92)
        sheet_files.append(sname)
    write(cs_folder/'manifest.json',{'schema':'contact-sheets/v1','purpose':'visual_preview_only','geometry_safe':False,'sheets':sheet_files})
    shots=[]
    for s in m['shots']:
        shots.append({'shot_id':s['id'],'start_frame':s['start_frame'],'end_frame':s['end_frame'],
                      'samples':[dict(path=e['path'],seconds=e['seconds'],metrics=metrics(d/e['path'])) for e in s['evidence']],
                      'apparent_motion':s['motion_estimates'] if 'motion_estimates' in s else [],
                      'interpretation':'pending visual review'})
    doc={'schema':'production-evidence/v1','source_sha256':m['sha256'],'reference_sha256':digest(d/'reference.json'),'candidate_cuts':cuts,'shots':shots,
         'audio_levels':audio_levels(src) if m['has_audio'] else [],
         'image_hashes':{p:digest(d/p) for p in sorted({e['path'] for s in m['shots'] for e in s['evidence']}|{p for c in cuts for p in c['frames']})},'limitations':['Cut candidates are suggestions, not verified cuts.','Colour and optical flow describe image pixels, not subject identity or 3D camera pose.','Audio levels are mixed signal, not transcript or speaker labels.']}
    write(folder/'evidence.json',doc);return doc
