"""Deterministic translational sphere proxy collisions for native library props."""
import math
import numpy as np

from .metric import STANDARD_GRAVITY,clock


def simulate(bodies,frames,fps,gravity=STANDARD_GRAVITY,floor=0.,restitution=.4,friction=.2):
    if not isinstance(bodies,list) or not 2<=len(bodies)<=32 or type(frames) is not int or not 1<=frames<=18000 :raise ValueError('Invalid collision simulation size')
    timing=clock(fps,minimum=4)
    if not all(type(x) in (int,float) and math.isfinite(x) for x in (gravity,floor,restitution,friction)) or not 0<=gravity<=100 or not 0<=restitution<=1 or not 0<=friction<=1:raise ValueError('Invalid collision coefficients')
    p=np.asarray([b['pos'] for b in bodies],float);v=np.asarray([b['velocity'] for b in bodies],float);r=np.asarray([b['radius'] for b in bodies],float);m=np.asarray([b['mass'] for b in bodies],float)
    if p.shape!=(len(bodies),3) or v.shape!=p.shape or not all(np.isfinite(a).all() for a in (p,v,r,m)) or np.any(r<=0) or np.any(m<=0) or np.any(p[:,2]<floor+r-1e-8):raise ValueError('Invalid body state')
    if np.max(abs(v))>100 or np.min(r)<.05:raise ValueError('Collision proxy speed/radius outside solver bounds')
    for i in range(len(bodies)):
        for j in range(i+1,len(bodies)):
            if np.linalg.norm(p[i]-p[j])<r[i]+r[j]-1e-6:raise ValueError('Collision proxies overlap at initial placement')
    inv=1/m;sub=max(timing.substeps,math.ceil(4*np.max(np.linalg.norm(v,axis=1))/r.min()/timing.fps));dt=1/(timing.fps*sub);out=[];hits=0
    if sub>256:raise ValueError('Simulation requires smaller speed or larger proxies')
    for _ in range(frames):
        out.append(p.copy().tolist())
        for _ in range(sub):
            v[:,2]-=gravity*dt;p+=v*dt
            for iteration in range(4):
                for i in range(len(bodies)):
                    if p[i,2]<floor+r[i]:
                        p[i,2]=floor+r[i]
                        if v[i,2]<0:v[i,2]=-v[i,2]*restitution if v[i,2]<-.1 else 0.;v[i,:2]*=max(0,1-friction*dt*20)
                    for j in range(i+1,len(bodies)):
                        delta=p[j]-p[i];dist=np.linalg.norm(delta);overlap=r[i]+r[j]-dist
                        if overlap<=0:continue
                        n=delta/dist if dist>1e-9 else np.array([1.,0,0]);den=inv[i]+inv[j];p[i]-=n*overlap*inv[i]/den;p[j]+=n*overlap*inv[j]/den
                        rel=np.dot(v[j]-v[i],n)
                        if rel<0:
                            impulse=-(1+restitution)*rel/den;v[i]-=impulse*inv[i]*n;v[j]+=impulse*inv[j]*n;hits+=1
            p[:,2]=np.maximum(p[:,2],floor+r)
            if not np.isfinite(p).all() or not np.isfinite(v).all():raise ValueError('Nonfinite collision state')
    return out,{'pair_impulses':hits,'substeps_per_frame':sub,'proxy':'translation_only_spheres'}
