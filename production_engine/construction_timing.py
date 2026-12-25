"""Shared frame clock, camera cuts and optional local movie encoding."""
from visual_asset_engine.construction.contracts import *
from pathlib import Path
import subprocess,shutil

def validate_clock(raw,cameras,root):
    fields(raw,('fps','start','end'),('cuts','audio'),'timeline');f0,f1,fps=raw['start'],raw['end'],raw['fps'];require(all(type(v)is int for v in (f0,f1,fps)) and 1<=fps<=120 and 1<=f0<=f1<=100000,'Invalid timeline');cuts=raw.get('cuts',[]);last=0
    require(isinstance(cuts,list) and len(cuts)<=1024,'Invalid cuts')
    for cut in cuts:
        fields(cut,('frame','camera'),label='cut');require(type(cut['frame'])is int and f0<=cut['frame']<=f1 and cut['frame']>last and cut['camera'] in cameras,'Invalid camera cut');last=cut['frame']
    if cuts:require(cuts[0]['frame']==f0,'Cuts must start at the first frame')
    if 'audio' in raw:
        a=fields(raw['audio'],('path','start_frame'),('transcript',),label='audio');file(root,a['path']);require(type(a['start_frame'])is int and f0<=a['start_frame']<=f1,'Audio starts outside scene clock')
    dialogue_evidence(raw,root)
    return raw

def camera_at(clock,cameras,frame):
    require(clock['start']<=frame<=clock['end'],'Frame outside canonical clock');name=next(iter(cameras))
    for cut in clock.get('cuts',[]):
        if cut['frame']<=frame:name=cut['camera']
    return name

def encode(clock,frames_dir,root,dest,ffmpeg=None):
    exe=ffmpeg or shutil.which('ffmpeg');require(exe,'FFmpeg unavailable; preserve PNG sequence instead');require(not dest.exists(),'Movie already exists');n=clock['end']-clock['start']+1;fps=clock['fps'];args=[exe,'-v','error','-n','-framerate',str(fps),'-start_number',str(clock['start']),'-i',str(frames_dir/'frame_%06d.png')]
    if 'audio' in clock:
        a=clock['audio'];delay=round((a['start_frame']-clock['start'])*1000/fps);args+=['-i',str(file(root,a['path'])),'-filter_complex',f'[1:a]adelay={delay}:all=1,apad[a]','-map','0:v:0','-map','[a]','-c:a','aac']
    else:args+=['-map','0:v:0']
    args+=['-frames:v',str(n),'-t',f'{n/fps:.9f}','-c:v','libx264','-pix_fmt','yuv420p','-movflags','+faststart',str(dest)];subprocess.run(args,check=True,timeout=600);require(dest.is_file() and dest.stat().st_size>0,'Movie encoding produced no output');return {'frames':n,'fps':fps,'duration_seconds':n/fps,'sha256':sha(dest),'audio_offset_seconds':(clock['audio']['start_frame']-clock['start'])/fps if 'audio' in clock else None}


def dialogue_evidence(clock,root):
    """Bind supplied, reviewed transcription segments to the actual local audio.
    Conversion is not speech recognition, phoneme extraction or truth verification.
    """
    from decimal import Decimal,ROUND_FLOOR,ROUND_CEILING
    audio=clock.get('audio',{})
    if 'transcript' not in audio:return None
    p=file(root,audio['transcript']);doc=read(p);fields(doc,('schema','audio_sha256','segments'),('provenance',),label='dialogue evidence');require(doc['schema']=='craft-dialogue/1','Unknown dialogue schema');actual=sha(file(root,audio['path']));require(actual==doc['audio_sha256'],'Dialogue transcript belongs to different audio bytes');segments=doc['segments'];require(isinstance(segments,list) and 1<=len(segments)<=10000,'Invalid dialogue segments');prev=Decimal(0);out=[];fps=clock['fps'];origin=audio['start_frame']
    for i,s in enumerate(segments):
        fields(s,('start_seconds','end_seconds','text'),label='dialogue segment');num(s['start_seconds'],0,100000);num(s['end_seconds'],0,100000);a,b=Decimal(str(s['start_seconds'])),Decimal(str(s['end_seconds']));require(prev<=a<b,'Dialogue segments must be ordered and non-overlapping');prev=b;lo=origin+int((a*fps).to_integral_value(rounding=ROUND_FLOOR));hi=origin+int((b*fps).to_integral_value(rounding=ROUND_CEILING));require(clock['start']<=lo<hi<=clock['end']+1,'Dialogue exceeds production clock; trim or extend deliberately');out.append({'index':i,'start_frame':lo,'end_frame_exclusive':hi,'text':text(s['text'],'dialogue text'),'start_seconds':s['start_seconds'],'end_seconds':s['end_seconds']})
    return {'audio_sha256':actual,'transcript_sha256':sha(p),'segments':out,'basis':'supplied timestamped transcript; speech accuracy requires review'}
