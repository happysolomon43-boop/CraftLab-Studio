"""Analyze an isolated, explicitly assigned speech interval without modifying the source audio."""
import math,subprocess
import numpy as np


def energy(samples,rate=16000,fps=30,threshold_db=-36.):
    if type(rate) is not int or rate<=0 or type(fps) is not int or not 1<=fps<=120 or not math.isfinite(threshold_db) or not -90<=threshold_db<=0:raise ValueError('Invalid audio analysis settings')
    a=np.asarray(samples,dtype=np.float64)
    if a.ndim!=1 or not len(a) or not np.isfinite(a).all():raise ValueError('Expected nonempty finite mono PCM')
    n=math.ceil(len(a)*fps/rate);out=[]
    for i in range(n):
        lo=round(i*rate/fps);hi=min(len(a),round((i+1)*rate/fps));q=a[lo:hi]
        rms=float(np.sqrt(np.mean(q*q))) if len(q) else 0.;db=20*math.log10(max(1e-8,rms));out.append({'at':i/fps,'dbfs':round(db,3),'active':db>=threshold_db})
    # Hysteresis: ignore isolated one-frame spikes and gaps in the interior.
    flags=[x['active'] for x in out]
    for i in range(1,len(out)-1):
        if flags[i-1]==flags[i+1] and flags[i]!=flags[i-1]:out[i]['active']=flags[i-1]
    return out

def analyze(source,start,end,fps=30,threshold_db=-36.):
    if any(type(x) not in (int,float) or not math.isfinite(x) for x in (start,end)) or not 0<=start<end or end-start>600:raise ValueError('Audio segment must be 0–600 seconds long')
    cmd=['ffmpeg','-v','error','-nostdin','-ss',str(start),'-i',str(source),'-t',str(end-start),'-map','0:a:0','-vn','-ac','1','-ar','16000','-f','f32le','-']
    r=subprocess.run(cmd,check=True,capture_output=True);a=np.frombuffer(r.stdout,dtype='<f4');report=energy(a,16000,fps,threshold_db)
    if abs(len(a)/16000-(end-start))>max(.06,1/fps):raise ValueError('Source audio does not cover the requested interval')
    keys=[];active=None
    for f in report:
        if f['active']!=active:
            active=f['active'];keys.append({'at':f['at'],'viseme':'a' if active else 'rest'})
    if keys and keys[-1]['viseme']!='rest':keys.append({'at':min(end-start,len(a)/16000),'viseme':'rest'})
    return {'source_start':start,'source_end':end,'duration':len(a)/16000,'fps':fps,'threshold_dbfs':threshold_db,'frames':report,'rough_open_close_keys':keys,'limitations':'Energy only; no speaker, phoneme or language inference. Use isolated dialogue, review and replace with phoneme timings for final production.'}
