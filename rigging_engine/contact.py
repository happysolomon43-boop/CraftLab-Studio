"""Explicit timed articulated hand/foot IK on world landmark tracks."""
import copy
import math
import numpy as np
from .solve import array,two_bone_ik,retarget


def solve(landmarks,recipe):
    frames=landmarks['frames'];constraints=recipe['contacts'];tol=recipe.get('tolerance',.005)
    if not 2<=len(frames)<=20000 or not isinstance(constraints,list) or not 1<=len(constraints)<=32 or not math.isfinite(tol) or not 1e-6<=tol<=.1:raise ValueError('Invalid contact budget/tolerance')
    result=copy.deepcopy(landmarks);times=np.asarray([f['time'] for f in frames],float)
    if not np.isfinite(times).all() or times[0]!=0 or np.any(np.diff(times)<=0):raise ValueError('Contact clock must start at zero and increase')
    prepared=[];written=set()
    for c in constraints:
        root,joint,end=(c[k] for k in ('root','joint','end'))
        if len({root,joint,end})!=3 or not all(isinstance(k,str) and k for k in (root,joint,end)):raise ValueError('Invalid limb chain')
        if {joint,end}&written:raise ValueError('Overlapping writable limb chains')
        written.update((joint,end));start,stop=float(c['start']),float(c['end_time']);blend=float(c.get('blend',0));lengths=array(c['lengths'],(2,),'contact lengths')
        if not 0<=start<stop<=times[-1] or not math.isfinite(blend) or not 0<=blend<=(stop-start)/2 or min(lengths)<=0:raise ValueError('Invalid contact timing/length')
        keys=np.asarray(c['targets'],float)
        if keys.ndim!=2 or keys.shape[1]!=4 or not 2<=len(keys)<=20000 or not np.isfinite(keys).all() or keys[0,0]>start or keys[-1,0]<stop or np.any(np.diff(keys[:,0])<=0):raise ValueError('Target path must cover contact interval')
        pole=array(c['pole'],(3,),'pole');prepared.append((root,joint,end,start,stop,blend,lengths,keys,pole))
    if any(r in written for r,*_ in prepared):raise ValueError('Nested writable limb chains require explicit hierarchy solver')
    max_error=0.;solved=0
    for frame in result['frames']:
        t=frame['time'];j=frame['joints']
        for root,joint,end,start,stop,blend,lengths,keys,pole in prepared:
            if not start<=t<=stop:continue
            a,b,e=(array(j[k],(3,),k) for k in (root,joint,end));target=np.array([np.interp(t,keys[:,0],keys[:,i]) for i in (1,2,3)])
            weight=min(1.,(t-start)/blend,(stop-t)/blend) if blend else 1.;target=e+(target-e)*weight
            # Pole is a world-space reference; root positions remain authored.
            answer=two_bone_ik(a,target,pole,lengths);error=float(np.linalg.norm(np.array(answer['end'])-target))
            if error>tol:raise ValueError(f'Unreachable articulated contact at {t:.6f}s for {end}: {error:.6f}')
            j[joint]=answer['joint'];j[end]=answer['end'];max_error=max(max_error,error);solved+=1
    if not solved:raise ValueError('No contact samples on supplied timeline')
    result['articulated_contact']={'solved_samples':solved,'max_target_error':max_error,'requires_review':True,'limits':'World-space two-bone endpoint positioning; no axial twist, finger grasp, skin collision or automatic target inference.'}
    return result


def action(landmarks,recipe,rig):
    # Each contact chain must correspond to two consecutive mapped bones.
    for c in recipe['contacts']:
        upper=[b for b in rig['bones'] if (b['from'],b['to'])==(c['root'],c['joint'])]
        lower=[b for b in rig['bones'] if (b['from'],b['to'])==(c['joint'],c['end'])]
        if len(upper)!=1 or len(lower)!=1 or lower[0].get('parent')!=upper[0]['name']:raise ValueError('Contact chain does not match consecutive mapped bones')
    result=solve(landmarks,recipe);output=retarget(result,rig)
    from .native_armature import validate_action
    validate_action(output)
    return output,result['articulated_contact']
