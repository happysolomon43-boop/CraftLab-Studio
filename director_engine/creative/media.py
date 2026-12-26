"""Immutable, explicitly authorized editorial media in the current project.

Registration normalizes footage to the production frame rate and stems to a
48 kHz stereo PCM clock. No model-generated filesystem paths are accepted.
"""
from fractions import Fraction
from pathlib import Path
import shutil
import tempfile
import wave
from reference_engine.common import read,write,digest,probe,run
from studio_core.types import need,text,ident,integer


def directory(d):return Path(d)/'editorial_media'


def catalog(d):
    root=directory(d);out=[]
    if not root.is_dir():return out
    for p in sorted(root.iterdir()):
        if not p.is_dir() or p.name.startswith('.'):continue
        need(not p.is_symlink() and ident(p.name)==p.name,'invalid editorial media identity')
        doc=read(p/'media.json');need(doc['id']==p.name and doc['kind'] in ('video','audio'),'invalid editorial media manifest')
        f=p/('video.mp4' if doc['kind']=='video' else 'audio.wav')
        need(f.is_file() and not f.is_symlink() and digest(f)==doc['sha256'],'editorial media changed: '+p.name)
        out.append(doc)
    return out


def file(d,doc):
    name=ident(doc['id']);p=directory(d)/name/('video.mp4' if doc['kind']=='video' else 'audio.wav')
    need(p.is_file() and not p.is_symlink() and p.resolve().is_relative_to(directory(d).resolve()) and digest(p)==doc['sha256'],'editorial media changed: '+name)
    return p


def register(d,name,source,kind,authorization,*,fps=None):
    from production_engine import workflow
    from studio_core.types import parse_fps
    d=Path(d);source=Path(source).resolve();ident(name);text(authorization,'media rights and authorization');need(kind in ('video','audio'),'choose video or audio');need(source.is_file() and source.stat().st_size<=2_000_000_000,'missing or oversized local media')
    with workflow.lock(d):
        need(not any((d/f).exists() for f in ('creative_direction.json','preview_manifest.json','script_preview_manifest.json','approval.json','script_approval.json')),'register media before compiling creative direction')
        mode=workflow.mode(d);need(kind!='audio' or mode!='reference','reference soundtrack is protected')
        if fps is None:
            if (d/'project_snapshot.json').is_file():
                fps=read(d/'project_snapshot.json').get('active_fps')
            elif mode=='reference' and (d/'reference.json').is_file():
                fps=read(d/'reference.json').get('fps')
            else:
                try:
                    fps=workflow.script_clock(d)[0]
                except Exception:
                    fps=None
        fps_val=parse_fps(fps if fps is not None else 24)
        fps_out=fps_val.num if fps_val.den==1 else fps_val.as_str()
        root=directory(d);root.mkdir(exist_ok=True);target=root/name;need(not target.exists(),'editorial media identity already exists');source_hash=digest(source);info=probe(source)
        stream=next((x for x in info['streams'] if x['codec_type']==kind and not x.get('disposition',{}).get('attached_pic')),None);need(stream is not None,'media stream missing')
        duration=float(stream.get('duration') or info['format'].get('duration') or 0);need(0<duration<=3600,'media duration must be positive and at most one hour')
        with tempfile.TemporaryDirectory(prefix='.media_',dir=root) as tmp:
            p=Path(tmp);doc={'id':name,'kind':kind,'authorization':authorization,'source_sha256':source_hash}
            if kind=='video':
                w,h=int(stream['width']),int(stream['height']);need(2<=max(w,h)<=7680 and 2<=min(w,h)<=4320 and w*h<=7680*4320,'unsupported editorial video dimensions');need(duration*fps_val.to_float()*w*h<=20_000_000_000,'editorial media pixel budget exceeded')
                dest=p/'video.mp4';run(['ffmpeg','-v','error','-xerror','-y','-i',source,'-map',f"0:{stream['index']}",'-an','-vf',f'fps={fps_val.as_str()},scale=trunc(iw/2)*2:trunc(ih/2)*2,setsar=1','-c:v','libx264','-threads','2','-crf','15','-pix_fmt','yuv420p',dest],capture_output=True)
                from production_engine.verify.audit import video_report
                r=video_report(dest);need(parse_fps(r['fps'])==fps_val and not r['audio_present'] and r['frames']>0,'editorial video normalization failed');doc.update(frames=r['frames'],fps=fps_out,size=r['size'])
            else:
                dest=p/'audio.wav';run(['ffmpeg','-v','error','-xerror','-y','-i',source,'-map',f"0:{stream['index']}",'-vn','-ar','48000','-ac','2','-c:a','pcm_s16le',dest],capture_output=True)
                with wave.open(str(dest),'rb') as f:
                    need(f.getframerate()==48000 and f.getnchannels()==2 and f.getsampwidth()==2 and f.getnframes()>0,'audio normalization failed');doc.update(samples=f.getnframes(),rate=48000,channels=2)
            need(digest(source)==source_hash,'source changed during registration');doc['sha256']=digest(dest);write(p/'media.json',doc);p.rename(target)
        return doc


def range_ref(row,n,ctx):
    from studio_core.types import parse_fps
    from studio_core.types import fields
    fields(row,('asset','start_frame'),label='render handle');m=next((m for m in ctx.get('editorial_media',[]) if m['id']==row['asset'] and m['kind']=='video'),None);need(m is not None,'unknown registered visual handle');need(parse_fps(m['fps'])==parse_fps(ctx['clock']['fps']),'handle frame rate differs from production');integer(row['start_frame'],0,m['frames']-n,'render handle start');return {**row,'sha256':m['sha256'],'kind':'video','id':m['id'],'size':m['size'],'fps':m['fps'],'frames':m['frames']}
