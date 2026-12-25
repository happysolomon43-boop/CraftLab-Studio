"""Bounded unsupervised speaker-turn candidates from active mono audio windows."""
import math
import numpy as np
from scipy.cluster.hierarchy import linkage, fcluster
from scipy.signal import resample_poly
from .spatial import features
from reference_engine.common import digest


def diarize(x,rate,speakers,window=1.,hop=.5,energy_floor=.01):
    x=np.asarray(x,float)
    if x.ndim!=1 or not np.isfinite(x).all() or not 8000<=rate<=192000 or type(speakers) is not int or not 1<=speakers<=8 or not .5<=window<=3 or not .1<=hop<=window or not 0<energy_floor<1 or len(x)/rate>600:raise ValueError('Invalid diarization input')
    g=math.gcd(rate,16000);x=resample_poly(x,16000//g,rate//g);rate=16000;n=round(window*rate);step=round(hop*rate);peak=np.max(abs(x)) if len(x) else 0
    if peak<=1e-9:raise ValueError('Silent audio')
    samples=[];times=[]
    for i in range(0,len(x)-n+1,step):
        q=x[i:i+n]
        if np.sqrt(np.mean(q*q))<peak*energy_floor:continue
        try:f=features(q,rate)
        except ValueError:continue
        samples.append(f);times.append((i/rate,(i+n)/rate))
    if len(samples)<speakers or len(samples)>6000:raise ValueError('Insufficient or excessive active windows')
    a=np.array(samples);a=(a-a.mean(axis=0))/np.maximum(a.std(axis=0),.1)
    labels=np.ones(len(a),int) if speakers==1 else fcluster(linkage(a,method='ward'),speakers,criterion='maxclust')
    if len(set(labels))!=speakers:raise ValueError('Requested speaker clusters not distinguishable')
    mapping={};centers={k:a[labels==k].mean(axis=0) for k in set(labels)};out=[]
    for i,(l,(start,end)) in enumerate(zip(labels,times)):
        if l not in mapping:mapping[l]=f'speaker_{len(mapping)+1}'
        distances=sorted(float(np.linalg.norm(a[i]-v)) for v in centers.values());margin=None if len(distances)==1 else distances[1]-distances[0]
        out.append({'start':start,'end':end,'candidate':mapping[l],'cluster_margin':margin})
    return {'schema':'speaker-window-candidates/v1','windows':out,'requested_speakers':speakers,'requires_review':True,'limits':'Unsupervised acoustic clustering of possibly overlapping windows, not validated identity, overlap separation or exact turn boundaries.'}


def file(path,speakers,window=1.,hop=.5):
    import soundfile as sf
    with sf.SoundFile(path) as f:
        if f.frames/f.samplerate>600:raise ValueError('Audio duration exceeds limit')
        rate=f.samplerate;x=f.read(always_2d=True).mean(axis=1)
    return {**diarize(x,rate,speakers,window,hop),'audio_sha256':digest(path)}
