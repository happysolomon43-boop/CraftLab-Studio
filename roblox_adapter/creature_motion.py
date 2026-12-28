"""Deterministic Town dog performance (adapter creature provider); sampled at native render FPS."""
import math
from motion_engine.clips import weight

JOINTS=('front_left','front_right','rear_left','rear_right','head','ear_left','ear_right','tail')
ACTIONS=('idle','walk','run','sit','lie','jump','scratch','bark','look','wag')

def pose(action,t,cycles=1.,strength=1.):
    if action not in ACTIONS:raise ValueError('Unknown dog action '+str(action))
    p={k:[0.,0.,0.] for k in JOINTS};p['body_z']=0.;p['body_pitch']=0.;p['air']=0.
    s=math.sin(2*math.pi*t*cycles);c=math.cos(2*math.pi*t*cycles)
    p['tail'][2]=12*s
    if action in ('walk','run'):
        a=24 if action=='walk' else 46
        for name,sign in zip(JOINTS[:4],(1,-1,-1,1)):p[name][0]=sign*a*s
        p['body_z']=.05*abs(s);p['head'][0]=4*c;p['ear_left'][0]=5*s;p['ear_right'][0]=-5*s
    elif action=='sit':
        p['rear_left'][0]=p['rear_right'][0]=-72;p['front_left'][0]=p['front_right'][0]=15;p['body_pitch']=-12;p['body_z']=-.16;p['head'][0]=8
    elif action=='lie':
        for k in JOINTS[:4]:p[k][0]=82
        p['body_z']=-.74;p['head'][0]=12
    elif action=='jump':
        for k in JOINTS[:4]:p[k][0]=28
        p['head'][0]= -8;p['air']=.6*max(0.,math.sin(math.pi*min(1.,t)))
    elif action=='scratch':p['front_right'][0]=65+25*s;p['head'][0]=-8
    elif action=='bark':p['head'][0]=-12*abs(s);p['ear_left'][0]=12*s;p['ear_right'][0]=12*s
    elif action=='look':p['head'][2]=35*s
    elif action=='wag':p['tail'][2]=45*s
    else:p['head'][0]=2*s
    return {k:([x*strength for x in v] if isinstance(v,list) else v*strength) for k,v in p.items()}

def sample(tracks,t):
    out=pose('idle',0,0,0)
    for tr in tracks:
        w=weight(t,tr['at'],tr['until'],tr['fade_in'],tr['fade_out'])*tr['weight']
        if w<=0:continue
        u=(t-tr['at'])/(tr['until']-tr['at']);v=pose(tr['action'],u,tr['cycles'])
        for k,val in v.items():out[k]=[a+(b-a)*w for a,b in zip(out[k],val)] if isinstance(val,list) else out[k]+(val-out[k])*w
    out['body_z']=-lowest(out)+out.pop('air')
    return out


def lowest(p):
    """Lowest point of the rigid body/leg/paw boxes in root coordinates before vertical offset.

    Uses the actual procedural pivots and box dimensions, not Blender mesh collisions.
    """
    def rz(y,z,degrees):
        r=math.radians(degrees);return y*math.cos(r)-z*math.sin(r),y*math.sin(r)+z*math.cos(r)
    def world(y,z):return rz(y,z-1.55,p['body_pitch'])[1]+1.55
    zs=[world(y,z) for y in (-1.3,1.3) for z in (.95,2.15)]
    for name in JOINTS[:4]:
        pivot_y=.9 if name.startswith('front') else -.9
        for y,z in [(y,z) for y in (-.19,.19) for z in (-1.,0.)]+[(y,z) for y in (-.17,.33) for z in (-1.,-.82)]:
            yy,zz=rz(y,z,p[name][0]);zs.append(world(pivot_y+yy,1.+zz))
    return min(zs)


def face_pose(t, identity, tracks=(), local_t=None):
    """Clock-locked pant, jaw, tongue and eye performance. Authored bark adds aperture."""
    import hashlib
    phase=int(hashlib.sha256(identity.encode()).hexdigest()[:8],16)/2**32
    pant=.5+.5*math.sin(math.tau*(1.8*t+phase))
    blink_distance=abs((t+phase*3.7+1.85)%3.7-1.85)
    openness=max(.09,min(1.,blink_distance/.105))
    activity=0.;u=t if local_t is None else local_t
    for tr in tracks:
        if tr['action']!='bark':continue
        w=weight(u,tr['at'],tr['until'],tr['fade_in'],tr['fade_out'])*tr['weight']
        if w>0:
            activity=max(activity,w*abs(math.sin(math.tau*tr['cycles']*(u-tr['at'])/(tr['until']-tr['at']))))
    return {'jaw':round(4+11*pant+19*activity,4),'tongue':round(.045*pant+.035*activity,5),
            'openness':round(openness,5),'gaze':round(.018*math.sin(math.tau*(.31*t+phase)),5)}
