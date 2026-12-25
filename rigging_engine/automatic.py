"""Measured contact candidates and bounded gap repair for world-space landmarks."""
import copy
import numpy as np
from .refine import refine
from .solve import array


def _times(doc):
    t=np.asarray([f['time'] for f in doc['frames']],float)
    if len(t)<2 or not np.isfinite(t).all() or np.any(np.diff(t)<=0):
        raise ValueError('Increasing finite landmark times required')
    return t


def contacts(doc, floor=0., height=.15, speed=.3, minimum=.18):
    t=_times(doc); floor,height,speed,minimum=map(float,(floor,height,speed,minimum))
    if not np.isfinite([floor,height,speed,minimum]).all() or min(height,speed,minimum)<=0:
        raise ValueError('Invalid contact thresholds')
    result=[]
    for name in ('left_ankle','right_ankle'):
        p=np.array([array(f['joints'][name],(3,),name) if name in f['joints'] else [np.nan]*3 for f in doc['frames']])
        v=np.linalg.norm(np.diff(p,axis=0),axis=1)/np.diff(t)
        good=(np.abs(p[:,2]-floor)<=height)&np.r_[v<=speed,False]&np.r_[False,v<=speed]
        # Endpoints can be candidates when their sole adjacent interval is stationary.
        good[0]=abs(p[0,2]-floor)<=height and v[0]<=speed
        good[-1]=abs(p[-1,2]-floor)<=height and v[-1]<=speed
        for run in np.split(np.flatnonzero(good),np.where(np.diff(np.flatnonzero(good))!=1)[0]+1):
            if len(run)<2 or t[run[-1]]-t[run[0]]<minimum:continue
            anchor=np.median(p[run],axis=0)
            if np.max(np.linalg.norm(p[run]-anchor,axis=1))>height:continue
            result.append({'joint':name,'start':float(t[run[0]]),'end':float(t[run[-1]]),'anchor':anchor.tolist()})
    return sorted(result,key=lambda x:(x['start'],x['joint']))


def auto_refine(doc, floor=0., height=.15, speed=.3, minimum=.18, maximum=.6):
    c=contacts(doc,floor,height,speed,minimum)
    out=refine(doc,c,maximum)
    out['contact_refinement']['method']='height_speed_candidates'
    return out


def repair_gaps(doc, max_gap=.2):
    """Interpolate only short bounded internal gaps; identify every inferred sample."""
    t=_times(doc);max_gap=float(max_gap)
    if not 0<max_gap<=2:raise ValueError('Invalid gap duration')
    out=copy.deepcopy(doc); frames=out['frames'];names=sorted({n for f in frames for n in f['joints']});count=0
    for n in names:
        indices=[i for i,f in enumerate(frames) if n in f['joints']]
        for a,b in zip(indices,indices[1:]):
            if b==a+1 or t[b]-t[a]>max_gap:continue
            pa=array(frames[a]['joints'][n],(3,),n);pb=array(frames[b]['joints'][n],(3,),n)
            for i in range(a+1,b):
                q=(t[i]-t[a])/(t[b]-t[a]);frames[i]['joints'][n]=((1-q)*pa+q*pb).tolist()
                frames[i].setdefault('inferred_joints',{})[n]={'method':'linear_gap','support_seconds':[float(t[a]),float(t[b])], 'confidence':None};count+=1
    out['gap_repair']={'inferred_samples':count,'remaining_missing':sum(len(set(names)-set(f['joints'])) for f in frames),'requires_review':True,'limits':'Bounded temporal interpolation; no anatomical accuracy guarantee.'}
    return out
