"""World landmarks to rigid R6 motion channels (Town actors)."""
import math

import numpy as np

from rigging_engine.solve import array, rotation_between, unit
from studio_core.types import xzy

LIMBS={'larm':('left_shoulder','left_wrist',1),'rarm':('right_shoulder','right_wrist',-1),'lleg':('left_hip','left_ankle',1),'rleg':('right_hip','right_ankle',-1)}

def native_track(doc,actor,duration,avatar=None):
    """Convert complete world landmark frames to rigid R6 motion channels.
    Root position and facing are preserved relative to the supplied world basis.
    """
    from reference_engine.common import identifier
    identifier(actor)
    if not math.isfinite(duration) or duration<=0:raise ValueError('Invalid duration')
    from reference_engine.runtime import require_story_backend
    from motion_engine import kinematics as kin
    native=require_story_backend();model=native.anim.Actor(actor,avatar=avatar or 'red')
    keys=[];last=-1;previous={}
    for f in doc['frames']:
        t=f['time'];j=f['joints']
        if not 0<=t<=duration or t<=last:raise ValueError('Invalid native track times')
        last=t
        need={x for a,z,_ in LIMBS.values() for x in (a,z)}
        if not need<=set(j):raise ValueError('Missing joints; review/reconstruct occlusions before native retargeting')
        q={n:array(j[n],(3,),n) for n in need}
        # Native axes: +X to character's right, +Y forward, +Z up.
        side=q['right_shoulder']-q['left_shoulder'];yaw=math.atan2(side[1],side[0]);c,s=math.cos(yaw),math.sin(yaw);B=np.array([[c,-s,0],[s,c,0],[0,0,1.]])
        hip=(q['left_hip']+q['right_hip'])/2
        pose={'root.x':float(hip[0]),'root.y':float(hip[1]),'root.yaw':math.degrees(yaw)}
        for ch,(a,z,sign) in LIMBS.items():
            name={'larm':'Left Arm','rarm':'Right Arm','lleg':'Left Leg','rleg':'Right Leg'}[ch]
            _,half,center=kin.part(model,name);rest=np.array([center[0],center[1],center[2]-half[2]])
            R=rotation_between(rest.copy(),unit(B.T@(q[z]-q[a])));x,y,v=xzy(R)
            pose.update({ch+'.swing':float(x),ch+'.raise':float(y*sign),ch+'.twist':float(-v*sign)})
        for k,v in pose.items():
            if k not in ('root.x','root.y') and k in previous:pose[k]=previous[k]+((v-previous[k]+180)%360-180)
        previous=pose;keys.append({'u':t/duration,'pose':pose})
    if len(keys)<2 or abs(keys[0]['u'])>1e-8 or abs(keys[-1]['u']-1)>1e-8:raise ValueError('Native reconstruction needs exact start and end samples')
    keys[0]['u']=0.;keys[-1]['u']=1.
    # Native performance validator limits all channels, including root positions.
    require_story_backend();from motion_engine.runtime import prepare_clip
    track={'actor':actor,'at':0,'until':duration,'keys':keys,'fade_in':0,'fade_out':0,'interpolation':'linear','priority':50}
    prepare_clip(track,lambda t:t,duration)
    return track
