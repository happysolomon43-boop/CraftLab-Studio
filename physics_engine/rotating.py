"""Sphere inertia and contact-friction impulses with quaternion integration."""
import math
import numpy as np
from scipy.spatial.transform import Rotation

from .metric import STANDARD_GRAVITY,clock


def simulate(bodies,frames,fps,gravity=STANDARD_GRAVITY,floor=0.,restitution=.3,friction=.35,static_meshes=None):
    if not 1<=len(bodies)<=32 or not 1<=frames<=3600 or not all(math.isfinite(x) for x in (gravity,floor,restitution,friction)) or not 0<=gravity<=100 or not 0<=restitution<=1 or not 0<=friction<=1:raise ValueError('Invalid rotating simulation')
    p=np.asarray([b['pos'] for b in bodies],float);v=np.asarray([b['velocity'] for b in bodies],float);w=np.asarray([b.get('angular_velocity',[0,0,0]) for b in bodies],float);r=np.asarray([b['radius'] for b in bodies],float);m=np.asarray([b['mass'] for b in bodies],float);n=len(bodies)
    if p.shape!=(n,3) or v.shape!=p.shape or w.shape!=p.shape or not all(np.isfinite(x).all() for x in (p,v,w,r,m)) or np.any(r<.05) or np.any(m<=0) or np.max(abs(v))>100 or np.max(abs(w))>100 or np.any(p[:,2]<floor+r-1e-8):raise ValueError('Invalid rotating body state')
    if any(np.linalg.norm(p[i]-p[j])<r[i]+r[j]-1e-6 for i in range(n) for j in range(i)):raise ValueError('Initial overlap')
    inv=1/m;I=2.5*inv/r**2;q=Rotation.from_rotvec(np.array([[0.,0.,math.radians(b.get('yaw',0))] for b in bodies]));timing=clock(fps,minimum=4);sub=max(timing.substeps,math.ceil(4*np.max(np.linalg.norm(v,axis=1))/r.min()/timing.fps));dt=1/(timing.fps*sub);samples=[];hits=0
    if sub>256:raise ValueError('Excessive collision substeps')
    def contact(i,j,normal):
        # normal points from i to j (or down for static floor), arms at contact.
        ai=normal*r[i];aj=-normal*r[j] if j is not None else np.zeros(3)
        vi=v[i]+np.cross(w[i],ai);vj=v[j]+np.cross(w[j],aj) if j is not None else np.zeros(3);rel=vj-vi;vn=float(rel@normal)
        if vn>=0:return False
        den=inv[i]+(inv[j] if j is not None else 0);Jn=-(1+(restitution if vn<-.1 else 0))*vn/den;tan=rel-vn*normal;speed=np.linalg.norm(tan);J=normal*Jn
        if speed>1e-10:
            td=den+I[i]*r[i]**2+(I[j]*r[j]**2 if j is not None else 0);J-=tan/speed*min(speed/td,friction*Jn)
        v[i]-=inv[i]*J;w[i]-=I[i]*np.cross(ai,J)
        if j is not None:v[j]+=inv[j]*J;w[j]+=I[j]*np.cross(aj,J)
        return True
    meshes=[]
    if static_meshes is not None:
        from .mesh_cache import get,frame_at
        from .mesh_contact import Solid
        if not isinstance(static_meshes,list) or len(static_meshes)>4:raise ValueError('At most four static triangle mesh colliders')
        budget=0
        for spec in static_meshes:
            if not isinstance(spec,dict) or set(spec)-{'asset','frame','pos','scale','yaw'}:raise ValueError('Invalid static collider specification')
            d,manifest=get(spec['asset']);f=frame_at(d,manifest,spec.get('frame',0));pos=np.asarray(spec.get('pos',[0,0,0]),float);scale=spec.get('scale',1);yaw=spec.get('yaw',0)
            if pos.shape!=(3,) or not np.isfinite(pos).all() or type(scale) not in (float,int) or not .001<=scale<=100 or type(yaw) not in (float,int) or not math.isfinite(yaw):raise ValueError('Invalid collider transform')
            verts=Rotation.from_euler('z',yaw,degrees=True).apply(np.asarray(f['vertices'])*scale)+pos
            budget+=len(f['triangles'])*n*frames*sub*4
            if budget>15_000_000:raise ValueError('Static mesh collision budget exceeded')
            mesh=Solid(verts,f['triangles']);dist,_,_=mesh.query(p)
            if np.any(dist<r-1e-7):raise ValueError('Initial sphere intersects static mesh')
            meshes.append(mesh)
    last=None;mesh_hits=0
    for _ in range(frames):
        quat=q.as_quat();quat=quat[:,[3,0,1,2]]
        if last is not None:quat[(quat*last).sum(axis=1)<0]*=-1
        last=quat.copy();samples.append({'centers':p.tolist(),'quaternions':quat.tolist()})
        for _ in range(sub):
            v[:,2]-=gravity*dt
            if meshes and np.any(np.linalg.norm(v,axis=1)*dt>r*.25+1e-8):raise ValueError('Sphere mesh contact timestep too large; reduce speed or increase FPS')
            p+=v*dt
            for iteration in range(3):
                for i in range(n):
                    if p[i,2]<floor+r[i]:p[i,2]=floor+r[i];hits+=int(contact(i,None,np.array([0.,0.,-1.])))
                    for j in range(i+1,n):
                        delta=p[j]-p[i];dist=np.linalg.norm(delta);over=r[i]+r[j]-dist
                        if over<=0:continue
                        normal=delta/dist if dist>1e-9 else np.array([1.,0,0]);p[i]-=normal*over*inv[i]/(inv[i]+inv[j]);p[j]+=normal*over*inv[j]/(inv[i]+inv[j]);hits+=int(contact(i,j,normal))
                p[:,2]=np.maximum(p[:,2],floor+r)
                for mesh in meshes:
                    distances,nearest,normal=mesh.query(p)
                    for i in np.flatnonzero(distances<r-1e-9):
                        p[i]=nearest[i]+normal[i]*r[i];hit=int(contact(i,None,-normal[i]));hits+=hit;mesh_hits+=hit
            if meshes:
                if any(np.any(mesh.query(p)[0]<r-1e-5) for mesh in meshes) or np.any(p[:,2]<floor+r-1e-6) or any(np.linalg.norm(p[i]-p[j])<r[i]+r[j]-1e-5 for i in range(n) for j in range(i)):raise ValueError('Unresolved static mesh/floor/body contact')
            q=Rotation.from_rotvec(w*dt)*q
            if not all(np.isfinite(x).all() for x in (p,v,w)):raise ValueError('Nonfinite rotating state')
    return samples,{'contact_impulses':hits,'substeps':sub,'proxy':'rotating_spheres','final_angular_velocity':w.tolist(),**({'mesh_contact_impulses':mesh_hits,'mesh_contact_limits':'Bounded discrete sphere versus static closed triangle surface; not continuous collision or dynamic concave rigid body.'} if meshes else {})}
