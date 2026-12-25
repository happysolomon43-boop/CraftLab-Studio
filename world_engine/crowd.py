"""Prioritized collision-free scheduling of planar routes with continuous swept-distance checks."""
import math
import numpy as np
from reference_engine.common import identifier
from .layout import route,motion_tracks


def _path(route_doc,speed,delay,duration):
    p=np.asarray(route_doc['points'],float);d=np.linalg.norm(np.diff(p,axis=0),axis=1);t=delay+np.r_[0,np.cumsum(d)/speed]
    if t[-1]>duration+1e-8:return None
    if delay>0:p=np.vstack((p[0],p));t=np.r_[0,t]
    if t[-1]<duration-1e-8:p=np.vstack((p,p[-1]));t=np.r_[t,duration]
    return t,p


def minimum_distance(a,b):
    """Exact minimum center separation over piecewise-linear trajectories."""
    t=np.unique(np.r_[a[0],b[0]])
    def interp(path):return np.stack([np.interp(t,path[0],path[1][:,k]) for k in range(2)],axis=1)
    d=interp(a)-interp(b);v=np.diff(d,axis=0);q=np.einsum('ij,ij->i',v,v);u=np.clip(-np.einsum('ij,ij->i',d[:-1],v)/np.maximum(q,1e-12),0,1)
    return float(np.min(np.linalg.norm(d[:-1]+v*u[:,None],axis=1)))


def schedule(geometry,spec,duration):
    actors=spec['actors'];duration=float(duration);step=float(spec.get('step',.5));delay_step=float(spec.get('delay_step',.1));clearance=float(spec.get('clearance',.6));separation=float(spec.get('separation',2.))
    if not isinstance(actors,list) or not 1<=len(actors)<=16 or not 0<duration<=120 or not .1<=delay_step<=2 or not .25<=separation<=10 or not 0<=clearance<=4:raise ValueError('Invalid crowd scheduling bounds')
    paths=[];entries=[];seen=set()
    for a in actors:
        name=identifier(a['actor']);speed=float(a.get('speed',3.));gait=a.get('gait','walk')
        if name in seen or gait not in ('walk','run') or not .1<=speed<=(6 if gait=='walk' else 10):raise ValueError('Duplicate actor or invalid gait speed')
        seen.add(name);r=route(geometry,a['start'],a['goal'],clearance,step)
        if len(r['points'])<2 or len(r['points'])>1000 or math.dist(r['points'][0],a['start'])>1e-7 or math.dist(r['points'][-1],a['goal'])>1e-7:raise ValueError('Crowd endpoints must be distinct navigation grid points')
        # Check stationary starts/goals as part of each trajectory, not just motion segments.
        available=duration-r['distance']/speed
        for i in range(max(0,math.floor(available/delay_step+1e-9))+1):
            delay=i*delay_step;p=_path(r,speed,delay,duration)
            if p is not None and all(minimum_distance(p,q)>=separation-1e-8 for q in paths):break
        else:raise ValueError('No safe staggered schedule for '+name)
        if p is None or any(minimum_distance(p,q)<separation-1e-8 for q in paths):raise ValueError('No safe staggered schedule for '+name)
        paths.append(p);entries.append({'actor':name,'route':r,'delay':delay,'travel_time':r['distance']/speed,'speed':speed,'gait':gait})
    minimum=min((minimum_distance(a,b) for i,a in enumerate(paths) for b in paths[i+1:]),default=None)
    return {'schema':'crowd-schedule/v1','duration':duration,'spec':spec,'actors':entries,'min_center_separation':minimum,'requires_review':True,'limits':'Prioritized static planar paths, continuous center-distance checking, waits at starts/goals; not real-time replanning or mesh/body collisions.'}


def tracks(doc):
    duration=doc['duration'];out=[]
    for a in doc['actors']:
        travel=a['travel_time'];delay=a['delay'];end=delay+travel;root,gait=motion_tracks(a['route'],a['actor'],travel,a['gait'])
        keys=[{'u':(delay+k['u']*travel)/duration,'pose':dict(k['pose'])} for k in root['keys']]
        if delay>1e-8:keys.insert(0,{'u':0.,'pose':dict(keys[0]['pose'])})
        else:keys[0]['u']=0.
        if end<duration-1e-8:keys.append({'u':1.,'pose':dict(keys[-1]['pose'])})
        else:keys[-1]['u']=1.
        root.update(at=0,until=duration,keys=keys);gait.update(at=delay,until=min(duration,end));out.extend([root,gait])
    from reference_engine.runtime import require_story_backend
    require_story_backend();from motion_engine.runtime import prepare_clip
    for tr in out:prepare_clip(tr,lambda t:t,duration)
    return out
