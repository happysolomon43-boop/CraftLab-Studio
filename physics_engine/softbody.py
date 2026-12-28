"""Bounded tetrahedral soft-body simulation with volume and edge constraints.

The resulting boundary mesh uses the existing integrity-checked sequence format.
This is a position-based solver, not a calibrated continuum material model.
"""
import itertools
import math

import numpy as np
from .metric import STANDARD_GRAVITY,clock,retention
from .sequence_writer import publish as publish_sequence


def _number(doc, key, default, low, high):
    x = doc.get(key, default)
    if type(x) not in (int, float) or not math.isfinite(x) or not low <= x <= high:
        raise ValueError(f'Invalid soft-body {key}')
    return float(x)


def _integer(doc, key, default, low, high):
    x = doc.get(key, default)
    if type(x) is not int or not low <= x <= high:
        raise ValueError(f'Invalid soft-body {key}')
    return x


def volumes(p, tetra):
    a,b,c,d = p[tetra].transpose(1,0,2)
    return np.einsum('ij,ij->i', b-a, np.cross(c-a,d-a))/6


def prepare(doc):
    allowed={'vertices','tetrahedra','pins','fps','frames','substeps','iterations','gravity','floor','damping','edge_stiffness','volume_stiffness','velocity','colliders'}
    if not isinstance(doc,dict) or set(doc)-allowed:
        raise ValueError('Unknown soft-body recipe field')
    v=np.asarray(doc['vertices'],float); t=np.asarray(doc['tetrahedra'])
    if v.ndim!=2 or v.shape[1]!=3 or not 4<=len(v)<=2048 or not np.isfinite(v).all() or np.max(abs(v))>1000:
        raise ValueError('Invalid soft-body vertices')
    if t.ndim!=2 or t.shape[1]!=4 or not np.issubdtype(t.dtype,np.integer) or not 1<=len(t)<=4096 or t.min()<0 or t.max()>=len(v) or any(len(set(x))!=4 for x in t):
        raise ValueError('Invalid tetrahedral connectivity')
    t=t.astype(int).copy()
    if len({tuple(sorted(x)) for x in t})!=len(t) or len(set(t.flat))!=len(v):
        raise ValueError('Duplicate tetrahedron or isolated vertex')
    vol=volumes(v,t)
    if np.any(abs(vol)<1e-8):raise ValueError('Degenerate tetrahedron')
    neg=vol<0;t[neg,0],t[neg,1]=t[neg,1].copy(),t[neg,0].copy();vol=abs(vol)
    face_map={}
    for a,b,c,d in t:
        for face in ((b,c,d),(a,d,c),(a,b,d),(a,c,b)):
            face_map.setdefault(tuple(sorted(face)),[]).append(face)
    if any(len(fs)>2 for fs in face_map.values()):raise ValueError('Nonmanifold tetrahedral face')
    # Adjacent tetrahedra must occupy opposite sides of their shared face.
    for fs in face_map.values():
        if len(fs)==2:
            a,b,c=fs[0];x=fs[1]
            if x in ((a,b,c),(b,c,a),(c,a,b)):raise ValueError('Overlapping tetrahedra at shared face')
    faces=[list(map(int,fs[0])) for fs in face_map.values() if len(fs)==1]
    if not faces:raise ValueError('No boundary surface')
    edges=np.asarray(sorted({tuple(sorted(pair)) for row in t for pair in itertools.combinations(row,2)}),int)
    rest=np.linalg.norm(v[edges[:,1]]-v[edges[:,0]],axis=1)
    pins=doc.get('pins',[])
    if not isinstance(pins,list) or any(type(i) is not int or not 0<=i<len(v) for i in pins) or len(set(pins))!=len(pins) or len(pins)==len(v):raise ValueError('Invalid soft-body pins')
    mass=np.zeros(len(v));np.add.at(mass,t.ravel(),np.repeat(vol/4,4));inv=1/mass;inv[pins]=0
    timing=clock(doc.get('fps',30));frames=_integer(doc,'frames',60,2,3600);requested=_integer(doc,'substeps',6,1,32);substeps=max(requested,timing.substeps);iterations=_integer(doc,'iterations',8,1,32)
    if frames*substeps*iterations*(len(edges)+len(t))>30_000_000:raise ValueError('Soft-body simulation budget exceeded')
    floor=_number(doc,'floor',0,-1000,1000)
    gravity=_number(doc,'gravity',STANDARD_GRAVITY,0,100);damping=_number(doc,'damping',.04,0,1)
    edge=_number(doc,'edge_stiffness',.9,.01,1);volume=_number(doc,'volume_stiffness',.95,.01,1)
    vel=np.asarray(doc.get('velocity',[0,0,0]),float)
    if vel.shape!=(3,) or not np.isfinite(vel).all() or np.linalg.norm(vel)>100 or np.any(v[:,2]<floor-1e-8):raise ValueError('Invalid soft-body initial state')
    spheres=[]
    for c in doc.get('colliders',[]):
        if not isinstance(c,dict) or set(c)!={'center','radius'}:raise ValueError('Invalid soft-body collider')
        center=np.asarray(c['center'],float);radius=_number(c,'radius',0,.001,100)
        if center.shape!=(3,) or not np.isfinite(center).all() or np.any(np.linalg.norm(v-center,axis=1)<radius-1e-8):raise ValueError('Initial collider penetration')
        spheres.append((center,radius))
    if len(spheres)>16:raise ValueError('Too many soft-body colliders')
    return locals()


def simulate(doc):
    s=prepare(doc);v=s['v'];t=s['t'];edges=s['edges'];rest=s['rest'];target=s['vol'];inv=s['inv'];pins=s['pins'];p=v.copy();velocity=np.broadcast_to(s['vel'],v.shape).copy();velocity[pins]=0
    dt=1/(s['timing'].fps*s['substeps']);keep=retention(s['damping'],s['substeps'],s['requested']);a,b=edges.T;weight=inv[a]+inv[b];active=weight>0
    # Jacobi averaging by the number of constraints incident on each vertex.
    edge_degree=np.maximum(1,np.bincount(edges.ravel(),minlength=len(v)))[:,None]
    tet_degree=np.maximum(1,np.bincount(t.ravel(),minlength=len(v)))[:,None]
    maximum_error=0.;minimum_ratio=1.;contacts=0
    for f in range(s['frames']):
        ratio=volumes(p,t)/target
        if np.any(p[:,2]<s['floor']-1e-5) or any(np.any(np.linalg.norm(p-center,axis=1)<radius-1e-5) for center,radius in s['spheres']):raise ValueError('Unresolved soft-body collider penetration')
        if not np.isfinite(p).all() or np.any(ratio<=.02):raise ValueError('Soft-body inversion or collapse; reduce timestep/impact or increase stiffness')
        maximum_error=max(maximum_error,float(np.max(abs(ratio-1))));minimum_ratio=min(minimum_ratio,float(np.min(ratio)))
        yield {'vertices':p.tolist(),'triangles':s['faces']},{'max_relative_volume_error':maximum_error,'min_volume_ratio':minimum_ratio,'contact_projections':contacts}
        if f==s['frames']-1:break
        for _ in range(s['substeps']):
            old=p.copy();velocity[:,2]-=s['gravity']*dt;p+=velocity*dt;p[pins]=v[pins]
            for _ in range(s['iterations']):
                delta=p[b]-p[a];length=np.linalg.norm(delta,axis=1);direction=delta/np.maximum(length[:,None],1e-12)
                correction=np.zeros(len(edges));correction[active]=s['edge']*(length[active]-rest[active])/weight[active]
                change=direction*correction[:,None];acc=np.zeros_like(p);np.add.at(acc,a,change*inv[a,None]);np.add.at(acc,b,-change*inv[b,None]);p+=acc/edge_degree
                A,B,C,D=p[t].transpose(1,0,2);g1=np.cross(C-A,D-A)/6;g2=np.cross(D-A,B-A)/6;g3=np.cross(B-A,C-A)/6;g0=-g1-g2-g3
                grad=np.stack([g0,g1,g2,g3],axis=1);w=inv[t];den=np.sum(w*np.sum(grad*grad,axis=2),axis=1);err=volumes(p,t)-target
                lam=np.divide(-s['volume']*err,den,out=np.zeros_like(err),where=den>1e-15)
                acc=np.zeros_like(p);np.add.at(acc,t.ravel(),(grad*(w*lam[:,None])[:,:,None]).reshape(-1,3));p+=acc/tet_degree
                hit=(p[:,2]<s['floor'])&(inv>0);contacts+=int(hit.sum());p[hit,2]=s['floor']
                for center,radius in s['spheres']:
                    d=p-center;length=np.linalg.norm(d,axis=1);hit=(length<radius)&(inv>0);contacts+=int(hit.sum());normal=d[hit]/np.maximum(length[hit,None],1e-12);normal[length[hit]<1e-12]=[0,0,1];p[hit]=center+normal*radius
                p[pins]=v[pins]
            if np.any(volumes(p,t)/target<=.02):raise ValueError('Soft-body inversion during substep')
            velocity=(p-old)/dt*keep;velocity[pins]=0
            if not np.isfinite(p).all() or np.max(abs(p))>10000:raise ValueError('Soft-body solver diverged')


def publish(doc, output):
    return publish_sequence(doc,output,simulate,'tetrahedral-position-based','Tetrahedral edge and volume constraints, floor and static sphere collisions; no self-collision, fracture, fluid or calibrated material behavior.')
