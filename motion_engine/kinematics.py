"""One rigid-segment R6 aiming/contact solver. No invented elbows/knees."""
import math
import numpy as np
from studio_core import types as _core
from studio_core.types import continuous_euler

LIMBS={'left_hand':('Left Arm','larm'), 'right_hand':('Right Arm','rarm'), 'left_foot':('Left Leg','lleg'), 'right_foot':('Right Leg','rleg')}

def api():
    import anim
    return anim

def part(actor,name):
    a=api();return (actor.body_model['parts'] if actor.body_model else a.PARTS)[name]

def basis(actor,pose,limb):
    a=api(); name,ch=LIMBS[limb];pivot,half,center=part(actor,name)
    w=actor.world_from_pose(pose);T=np.asarray(a.euler_matrix(w['eul']['Torso']));Y=np.asarray(a._rz(w['yaw']));B=Y@T
    origin=np.asarray(w['loc'])+np.array([0,0,actor.body_model['root_height'] if actor.body_model else a.TORSO_H])+B@pivot
    local=np.array([center[0],center[1],center[2]-half[2]])
    M=np.asarray(a.joint_matrix(name,w['eul'][name]));return origin,B,M,local

def endpoint(actor,pose,limb):
    o,B,M,v=basis(actor,pose,limb);return o+B@M@v

def rotation_between(a,b):
    return np.array(_core.rotation_between(a,b))

def xzy(M):
    return np.array(_core.xzy(M))

def blend_angle(a,b,w):return a+((b-a+180)%360-180)*w

def aim(actor,pose,limb,target,w=1.,limit=180.):
    name,ch=LIMBS[limb];origin,B,M,v=basis(actor,pose,limb);desired=B.T@(np.array(target)-origin)
    if np.linalg.norm(desired)<1e-8:return dict(pose)
    R=rotation_between(M@v,desired)@M;x,y,z=xzy(R)
    # choose equivalent XZY branch that minimizes deviation from current semantic angles
    sign=1 if name.startswith('Left') else -1
    candidates=[(x,y*sign,-z*sign),(x+180,(y+180)*sign,-(180-z)*sign)]
    channels=[ch+'.swing',ch+'.raise',ch+'.twist']
    def score(c):return sum(((v-pose[k]+180)%360-180)**2 for k,v in zip(channels,c))
    vals=min(candidates,key=score);out=dict(pose)
    for k,v in zip(channels,vals):
        delta=(v-pose[k]+180)%360-180;out[k]=pose[k]+float(np.clip(delta,-limit,limit))*w
    return out

def gaze(actor,pose,target,w=1.,turn_limit=75.,nod_limit=55.):
    a=api();world=actor.world_from_pose(pose);T=np.asarray(a.euler_matrix(world['eul']['Torso']));B=np.asarray(a._rz(world['yaw']))@T
    pivot,_,center=part(actor,'Head');origin=np.asarray(world['loc'])+np.array([0,0,actor.body_model['root_height'] if actor.body_model else a.TORSO_H])+B@(np.array(pivot)+np.array(center))
    v=B.T@(np.array(target)-origin);out=dict(pose)
    if np.linalg.norm(v)<1e-8:return out
    turn=math.degrees(math.atan2(-v[0],v[1]));nod=math.degrees(math.atan2(-v[2],math.hypot(v[0],v[1])))
    out['head.turn']=blend_angle(pose['head.turn'],float(np.clip(turn,-turn_limit,turn_limit)),w);out['head.nod']=blend_angle(pose['head.nod'],float(np.clip(nod,-nod_limit,nod_limit)),w);return out


def continuity(frames,names):
    """Unwrap per-actor sampled Euler angles without modifying the scene clock."""
    prev={};peak={}
    for frame in frames:
        for name in names:
            st=frame['actors'][name];old=prev.get(name)
            if old:
                st['yaw']=old['yaw']+(st['yaw']-old['yaw']+math.pi)%(2*math.pi)-math.pi
                for joint,q in st['joints'].items():
                    st['joints'][joint]=continuous_euler(q,old['joints'][joint],api().JOINT_ORDER[joint])
                    peak[name]=max(peak.get(name,0.),max(abs(a-b) for a,b in zip(st['joints'][joint],old['joints'][joint])))
            prev[name]=st
    return {name:math.degrees(v) for name,v in peak.items()}


def quaternion(M):
    """Unit quaternion [w,x,y,z] from a proper rotation matrix; Blender order."""
    return np.asarray(_core.quaternion(M))
