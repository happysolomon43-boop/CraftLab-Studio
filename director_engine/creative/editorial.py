"""Canonical-clock optical finishing and bounded two-source compositing."""
import tempfile
from pathlib import Path
from reference_engine.common import run,digest,probe
from reference_engine.render import audio_hash,audio_stream,video_stream,stream_start
from production_engine.verify.audit import video_report
from studio_core.types import need,integer


def finish(video,clock,transitions,quality='preview',project=None):
    if not transitions:return None
    from studio_core.types import parse_fps
    video=Path(video);before=video_report(video);fps=clock['fps'];fps_val=parse_fps(fps);fps_f=fps_val.to_float();n=clock['total_frames']
    need(before['frames']==n and parse_fps(before['fps'])==fps_val,'transition input clock mismatch')
    old=probe(video);old_audio=audio_stream(old);audio=audio_hash(video) if old_audio else None
    from .compositing import OVERLAPS, encode, window, mesh, check_retime
    advanced=any(t['kind'] in OVERLAPS or t['kind'] in ('retime','replace') for t in transitions)
    last=0
    for t in sorted(transitions,key=lambda t:window(t)[0]):
        if t['kind']=='replace':
            a,z=window(t);integer(a,last,n-1,'visual edit start');integer(z,a+1,min(n,a+240),'visual edit end');need(project is not None,'visual replacement requires registered project media');last=z;continue
        if t['kind']=='retime':
            edit=check_retime({k:v for k,v in t.items() if k!='kind'},n);a,z=window(edit);need(a>=last,'overlapping edit windows');last=z;continue
        f=integer(t['frame'],1,n-1,'transition frame');a=integer(t['out_frames'],2,f,'fade out');b=integer(t['in_frames'],2,n-f,'fade in')
        need(t['kind'] in {'fade_black','fade_white'}|OVERLAPS and f-a>=last,'unsupported or overlapping edit');last=f+b
        if t['kind'] in OVERLAPS:
            need(t.get('resample') in ('stretch','handles'),'overlap resampling must be explicit');need(t['resample']!='handles' or project is not None,'registered handles require project media')
            if t['kind']=='morph':mesh(t.get('landmarks'))
        # Sequential fade filters affect frames outside their window. Use per-window
        # trim/concat below instead; applying both global fades would blacken unrelated frames.
    transitions=sorted(transitions,key=lambda t:window(t)[0])
    with tempfile.TemporaryDirectory(prefix='.editorial_',dir=video.parent) as tmp:
        target=Path(tmp)/'edit.mp4'
        if advanced:
            encode(video,target,clock,transitions,before['size'],quality,project)
        else:
            graph=[];parts=[];cursor=0
            def segment(a,z,fade=None):
                if a==z:return
                k=len(parts);chain=f'[v{k}]trim=start_frame={a}:end_frame={z},setpts=PTS-STARTPTS'
                if fade:
                    direction,colour=fade;chain+=f',fade=t={direction}:s=0:n={z-a-1}:color={colour}'
                label=f'p{k}';graph.append(chain+f'[{label}]');parts.append(f'[{label}]')
            for t in transitions:
                f=t['frame'];a=f-t['out_frames'];z=f+t['in_frames'];colour='black' if t['kind']=='fade_black' else 'white'
                segment(cursor,a);segment(a,f,('out',colour));segment(f,z,('in',colour));cursor=z
            segment(cursor,n)
            count=len(parts);graph.insert(0,'[0:v:0]split='+str(count)+''.join(f'[v{k}]' for k in range(count)))
            graph.append(''.join(parts)+f'concat=n={count}:v=1:a=0[outv]')
            run(['ffmpeg','-v','error','-y','-filter_complex_threads','1','-i',video,'-filter_complex',';'.join(graph),'-map','[outv]','-map','0:a:0?','-c:a','copy','-c:v','libx264','-threads','2','-preset','fast','-crf','17' if quality=='preview' else '15','-pix_fmt','yuv420p','-r',fps_val.as_str(),'-movflags','+faststart',target],capture_output=True)
        after=video_report(target);new=probe(target);new_audio=audio_stream(new)
        need(all(after[k]==before[k] for k in ('frames','fps','size','audio_present')),'editorial finish changed output contract')
        if old_audio:
            need(new_audio is not None and audio_hash(target)==audio,'editorial finish changed decoded audio')
            need(abs((stream_start(old_audio)-stream_start(video_stream(old)))-(stream_start(new_audio)-stream_start(video_stream(new))))<=1/fps_f+1e-8,'editorial finish changed audio offset')
        need(digest(video)==before['sha256'],'editorial input changed during processing');target.replace(video)
    return {'input_sha256':before['sha256'],'output_sha256':after['sha256'],'audio_sha256':audio,'frames':n,'fps':fps,'transitions':transitions,'method':'frame-addressed composition and visual remapping; audio stream copy' if advanced else 'frame-local fades; audio stream copy'}
