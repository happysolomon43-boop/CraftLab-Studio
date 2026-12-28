"""Bounded deterministic translation-only prop physics (floor + optional rectangular walls)."""
import math

from .metric import STANDARD_GRAVITY,clock

def simulate(pos,velocity,frames,fps,gravity=STANDARD_GRAVITY,restitution=.25,friction=.45,floor=0.,bounds=None):
    timing=clock(fps);p=list(map(float,pos));v=list(map(float,velocity));sub=timing.substeps;h=timing.step;out=[];hits=0
    if p[2]<floor-1e-8:raise ValueError('Physics prop starts below its support plane')
    if bounds and not all(bounds[j]<=p[j]<=bounds[j+2] for j in (0,1)):raise ValueError('Physics prop starts outside bounds')
    for _ in range(frames):
        out.append(tuple(p))
        for _ in range(sub):
            v[2]-=gravity*h
            for j in range(3):p[j]+=v[j]*h
            if p[2]<floor:
                p[2]=floor
                if v[2]<0:
                    if abs(v[2])>.15:hits+=1
                    v[2]=-v[2]*restitution if abs(v[2])>.3 else 0.
                    if v[2]<.15:v[2]=0.
                    damp=max(0.,1-friction*h*20);v[0]*=damp;v[1]*=damp
            if bounds:
                for j in (0,1):
                    if p[j]<bounds[j] or p[j]>bounds[j+2]:
                        p[j]=min(bounds[j+2],max(bounds[j],p[j]));v[j]*=-restitution;hits+=1
            if not all(math.isfinite(x) for x in p+v):raise ValueError('Nonfinite physics state')
    return out,hits
