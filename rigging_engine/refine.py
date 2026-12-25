"""Explicit contact correction and measurable action evidence for reconstructed landmarks."""
import copy, math
import numpy as np
from .solve import array


def refine(doc,contacts,maximum=.6):
    """Translate each full skeleton to preserve authored foot-contact anchors.
    Multiple contacts must agree; preserve bone lengths rather than stretching limbs.
    """
    out=copy.deepcopy(doc);frames=out['frames'];times=np.array([f['time'] for f in frames]);maximum=float(maximum)
    if len(times)<2 or not np.isfinite(times).all() or np.any(np.diff(times)<=0) or not 0<maximum<=10:raise ValueError('Invalid refinement timeline')
    shifts=[[] for _ in frames]
    for c in contacts:
        joint=c['joint'];a,z=float(c['start']),float(c['end']);anchor=array(c['anchor'],(3,),'contact anchor')
        if joint not in ('left_ankle','right_ankle') or not times[0]<=a<z<=times[-1]+1e-8:raise ValueError('Invalid explicit foot contact')
        indices=np.flatnonzero((times>=a-1e-9)&(times<=z+1e-9))
        if not len(indices):raise ValueError('Contact interval has no samples')
        for i in indices:
            if joint not in frames[i]['joints']:raise ValueError('Missing contact landmark')
            shifts[i].append(anchor-array(frames[i]['joints'][joint],(3,),joint))
    corrected=0
    for i,f in enumerate(frames):
        if not shifts[i]:continue
        d=np.mean(shifts[i],axis=0)
        if np.linalg.norm(d)>maximum or any(np.linalg.norm(x-d)>.05 for x in shifts[i]):raise ValueError('Foot contacts conflict or exceed correction bound')
        f['joints']={k:(array(v,(3,),k)+d).tolist() for k,v in f['joints'].items()};f['contact_translation']=d.tolist();corrected+=1
    out['contact_refinement']={'corrected_frames':corrected,'contacts':contacts,'requires_review':True,'limits':'Explicit contact intervals; whole-skeleton translation preserves limb lengths. Review interval boundaries and depth.'};return out


def evidence(doc):
    """Kinematic observations, not inferred intentions/emotions or verified action labels."""
    frames=doc['frames'];times=np.array([f['time'] for f in frames]);need=('left_hip','right_hip','left_wrist','right_wrist','left_shoulder','right_shoulder','left_ankle','right_ankle')
    if len(frames)<2 or not np.isfinite(times).all() or np.any(np.diff(times)<=0):raise ValueError('Invalid evidence timeline')
    q=np.asarray([[array(f['joints'][n],(3,),n) for n in need] for f in frames]);root=q[:,:2].mean(axis=1);speed=np.r_[0,np.linalg.norm(np.diff(root[:,:2],axis=0),axis=1)/np.diff(times)];out=[]
    for i,t in enumerate(times):
        wrist=q[i,2:4,2]-q[i,4:6,2];foot=q[i,6:8,2];out.append({'time':float(t),'planar_speed':float(speed[i]),'raised_hands':[side for side,h in zip(('left','right'),wrist) if h>.15],'ankle_height':foot.tolist(),'locomotion_candidate':'stationary' if speed[i]<.2 else 'moving'})
    return {'schema':'kinematic-evidence/v1','frames':out,'requires_review':True,'limits':'Measurements only; walking/running, gesture meaning and emotion are not uniquely determined.'}
