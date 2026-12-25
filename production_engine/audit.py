"""Verify output bytes, decode every frame, and flag suspicious visual samples for human review."""
from pathlib import Path
from fractions import Fraction
from reference_engine.common import read,write,digest,run,probe,FPS
from reference_engine.render import video_stream,audio_stream,audio_hash,stream_start,signature


def video_report(path):
    path=Path(path); source_hash=digest(path); p=probe(path);v=video_stream(p);a=audio_stream(p)
    counted=run(['ffprobe','-v','error','-select_streams','v:0','-count_frames','-show_entries','stream=nb_read_frames','-of','default=nw=1:nk=1',path],capture_output=True,text=True).stdout.strip()
    if not counted.isdigit(): raise ValueError('Cannot count decoded frames')
    run(['ffmpeg','-v','error','-xerror','-i',path,'-map','0:v:0','-map','0:a:0?','-f','null','-'],capture_output=True)
    if digest(path)!=source_hash:raise ValueError('Video changed during decode audit')
    return {'sha256':source_hash,'frames':int(counted),'fps':str(Fraction(v['avg_frame_rate'])),'size':[v['width'],v['height']],
            'video_seconds':float(v.get('duration') or 0),'audio_present':a is not None,'decode_ok':True}


def reference(d,quality='final'):
    d=Path(d);m=read(d/'reference.json');r=read(d/f'{quality}_manifest.json');p=d/('preview.mp4' if quality=='preview' else 'out.mp4');src=d/m['reference']
    def need(ok,msg):
        if not ok: raise ValueError(msg)
    need(digest(src)==m['sha256'],'Reference changed');need(r['signature']==signature(d),'Render manifest stale');need(r['output_sha256']==digest(p),'Output changed')
    from director_engine.creative.render_evidence import manifest_digest
    manifest_digest(read(d/'reference_plan.json'),r)
    report=video_report(p); need(report['frames']==m['total_frames'] and report['fps']==str(FPS) and report['size']==list(map(int,r['resolution'].split('x'))),'Encoded timeline or size mismatch')
    from cinematic_engine import config
    need(report['size']==list(map(int,config.production_resolution(config.load(d/'cinematic.json'),quality).split('x'))),'Production output is not the required HD resolution; re-render')
    need(abs(report['video_seconds']-m['total_frames']/FPS)<=1/FPS+1e-6,'Video duration mismatch')
    need(report['audio_present']==m['has_audio'],'Audio presence mismatch')
    if m['has_audio']:
        h=audio_hash(src); need(h==audio_hash(p)==r['audio']['audio_hash'],'Audio samples changed')
        s,t=probe(src),probe(p); delta=abs((stream_start(audio_stream(s))-stream_start(video_stream(s)))-(stream_start(audio_stream(t))-stream_start(video_stream(t))))
        need(delta<=1/FPS+1e-6,'Audio offset exceeds one frame'); report.update(audio_sha256=h,offset_error_seconds=delta)
    if (d/'creative_direction.json').is_file():
        from director_engine.creative.atelier import verify as creative_verify
        c=creative_verify(d)
        if c['transitions']:
            edit=r.get('editorial',{});need(edit.get('output_sha256')==report['sha256'] and edit.get('transitions')==c['transitions'] and edit.get('frames')==m['total_frames'] and edit.get('audio_sha256')==report.get('audio_sha256'),'Reference editorial evidence stale')
    need(report['sha256']==r['output_sha256'] and digest(p)==report['sha256'] and digest(src)==m['sha256'] and r['signature']==signature(d),'Reference or output changed during audit')
    report.update(quality=quality,visual_review='not inferred from decode checks');write(d/f'{quality}_audit.json',report);return report


def visual_flags_for_video(path,segments,fps,output,expected_sha256=None):
    import cv2
    import numpy as np
    import math
    if not math.isfinite(fps) or not 1<=fps<=120 or not segments:
        raise ValueError('Invalid visual review clock')
    end=0;wanted={};ranges={}
    for s in segments:
        a,z=s['start_frame'],s['end_frame'];sid=s.get('shot_id',s.get('id'))
        if type(a) is not int or type(z) is not int or a!=end or z<=a:
            raise ValueError('Visual review segments must be contiguous and nonempty')
        end=z;ranges[a]=(z,sid)
        for f in sorted(set(range(a,z,max(1,int(fps)//4)))|{z-1}):wanted[f]=sid
    if Path(path).resolve()==Path(output).resolve() or (Path(output).exists() and Path(path).samefile(output)):
        raise ValueError('Visual report must not overwrite video')
    source_hash=digest(path)
    if expected_sha256 is not None and source_hash!=expected_sha256:raise ValueError('Visual review video differs from audited output')
    flags={};seen=set();cap=cv2.VideoCapture(str(path));i=0
    anchor=None;run_start=0;sid=None;extreme={};previous=None;older=None
    def add(frame,shot,reason,**details):
        row=flags.setdefault(frame,{'shot_id':shot,'frame':frame,'seconds':frame/fps,'reasons':[]})
        if reason not in row['reasons']:row['reasons'].append(reason)
        row.update(details)
    def close_run(stop):
        if anchor is not None and stop-run_start>=max(2,math.ceil(.75*fps)):
            add(run_start,sid,'sustained near-static image / possible frozen frame',static_end_frame=stop-1,static_seconds=(stop-run_start)/fps)
    def close_extreme(reason,stop):
        if reason in extreme:
            start=extreme.pop(reason)
            key='black' if reason=='nearly black' else 'white'
            add(start,sid,reason,**{key+'_end_frame':stop-1,key+'_seconds':(stop-start)/fps})
    try:
        if not cap.isOpened():raise ValueError('Cannot decode output for pixel checks')
        while True:
            ok,im=cap.read()
            if not ok:break
            if i>=end:raise ValueError('Decoded visual review frame sequence exceeds clock')
            # Full-color thumbnail catches chromatic motion too. Anchor to the first
            # image of a run rather than only the previous frame (avoids slow drift).
            x=cv2.resize(im,(64,64),interpolation=cv2.INTER_AREA).astype(np.float32)/255
            if i in ranges:
                close_run(i)
                for reason in list(extreme):close_extreme(reason,i)
                _,sid=ranges[i];anchor=x;run_start=i;previous=older=None
            elif np.mean(abs(x-anchor))>.004 or np.max(abs(x-anchor))>.04:
                close_run(i);anchor=x;run_start=i
            gray=cv2.cvtColor(x,cv2.COLOR_BGR2GRAY)
            for reason,active in (('nearly black',(gray<.025).mean()>.95),('nearly white',(gray>.975).mean()>.95)):
                if active:extreme.setdefault(reason,i)
                else:close_extreme(reason,i)
            # A one-frame excursion between similar neighbors is a review flag,
            # not evidence of an unwanted flash. Never compare across cuts.
            if older is not None and previous is not None:
                if np.mean(abs(older-x))<.035 and min(np.mean(abs(previous-older)),np.mean(abs(previous-x)))>.18:
                    add(i-1,sid,'isolated visual discontinuity / possible flash')
            older,previous=previous,x
            if i in wanted:
                seen.add(i)
                if gray.std()<.035:add(i,wanted[i],'low contrast / possible obstruction')
            i+=1
        close_run(i)
        for reason in list(extreme):close_extreme(reason,i)
    finally:cap.release()
    if seen!=set(wanted) or i!=end:raise ValueError('Decoded visual review frame sequence incomplete')
    if digest(path)!=source_hash:raise ValueError('Video changed during visual review')
    result=[flags[k] for k in sorted(flags)]
    write(output,{'output_sha256':source_hash,'flags':result,'decoded_frames':i,'static_min_seconds':.75,'extreme_frames_checked':i,'note':'Heuristic flags on encoded frames. Intentional dark, flat, flash or held shots are possible; inspect flagged intervals, no semantic visual match claimed.'});return result


def visual_flags(d,quality='preview',expected_sha256=None):
    d=Path(d);m=read(d/'reference.json');path=d/('preview.mp4' if quality=='preview' else 'out.mp4')
    return visual_flags_for_video(path,m['shots'],FPS,d/f'{quality}_visual_flags.json',expected_sha256)
