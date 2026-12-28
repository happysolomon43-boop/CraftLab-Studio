"""Bounded signed-distance contact against closed oriented triangle meshes.

Supports concave solids without convexification. Discrete surface samples, not
continuous collision detection or a general rigid-body contact manifold.
"""
from collections import Counter
import numpy as np

from .metric import clock


class Solid:
    def __init__(self, vertices, triangles):
        v=np.asarray(vertices,dtype=float); f=np.asarray(triangles)
        if v.ndim!=2 or v.shape[1]!=3 or not 4<=len(v)<=20000 or not np.isfinite(v).all() or np.max(abs(v))>10000:
            raise ValueError('Invalid collider vertices')
        if f.ndim!=2 or f.shape[1]!=3 or f.dtype.kind not in 'iu' or not 4<=len(f)<=20000 or f.min()<0 or f.max()>=len(v):raise ValueError('Invalid collider triangles')
        edges=Counter((int(a),int(b)) for row in f for a,b in zip(row,np.roll(row,-1)))
        if any(a==b or n!=1 or edges.get((b,a))!=1 for (a,b),n in edges.items()):raise ValueError('Collider must be a closed consistently oriented manifold')
        self.v=v;self.f=f;self.t=v[f];self.a,self.b,self.c=self.t.transpose(1,0,2)
        cross=np.cross(self.b-self.a,self.c-self.a);length=np.linalg.norm(cross,axis=1)
        if np.any(length<1e-10):raise ValueError('Degenerate collider triangles')
        # Signed volume relative to a local origin avoids large-coordinate cancellation.
        t=self.t-v.mean(axis=0);vol=np.sum(np.einsum('ij,ij->i',t[:,0],np.cross(t[:,1],t[:,2])))/6
        if vol<=1e-9:raise ValueError('Collider must be outward oriented with positive volume')
        self.n=cross/length[:,None]

    def query(self, points):
        """Return signed distances, closest points and outward contact directions."""
        q=np.asarray(points,float)
        if q.ndim!=2 or q.shape[1]!=3 or not np.isfinite(q).all() or len(q)*len(self.f)>4_000_000:raise ValueError('Invalid mesh query or contact budget exceeded')
        ds=[];nearest=[];normals=[]
        ab=self.b-self.a;ac=self.c-self.a
        aa=np.einsum('ij,ij->i',ab,ab);bb=np.einsum('ij,ij->i',ab,ac);cc=np.einsum('ij,ij->i',ac,ac);den=aa*cc-bb*bb
        for p in q:
            offset=p-self.a;plane=p-np.einsum('ij,ij->i',offset,self.n)[:,None]*self.n
            ap=plane-self.a;d=np.einsum('ij,ij->i',ap,ab);e=np.einsum('ij,ij->i',ap,ac)
            u=(cc*d-bb*e)/den;w=(aa*e-bb*d)/den
            best=np.where(((u>=-1e-10)&(w>=-1e-10)&(u+w<=1+1e-10))[:,None],plane,np.inf)
            distance=np.sum((best-p)**2,axis=1)
            for a,b in ((self.a,self.b),(self.b,self.c),(self.c,self.a)):
                edge=b-a;z=a+np.clip(np.einsum('ij,ij->i',p-a,edge)/np.einsum('ij,ij->i',edge,edge),0,1)[:,None]*edge
                err=np.sum((z-p)**2,axis=1);hit=err<distance;best[hit]=z[hit];distance[hit]=err[hit]
            i=int(distance.argmin());closest=best[i];r=float(np.sqrt(distance[i]));normal=self.n[i]
            if r>1e-9:
                x,y,z=(self.t-p).transpose(1,0,2);lx,ly,lz=(np.linalg.norm(t,axis=1) for t in (x,y,z))
                num=np.einsum('ij,ij->i',x,np.cross(y,z));denom=lx*ly*lz+np.einsum('ij,ij->i',x,y)*lz+np.einsum('ij,ij->i',y,z)*lx+np.einsum('ij,ij->i',z,x)*ly
                winding=float(np.sum(2*np.arctan2(num,denom))/(4*np.pi))
                if abs(winding-round(winding))>1e-4 or round(winding) not in (0,1):raise ValueError('Ambiguous collider winding; overlapping or invalid surfaces')
                inside=winding>.5;normal=(p-closest)/r*(-1 if inside else 1);r=-r if inside else r
            ds.append(r);nearest.append(closest);normals.append(normal)
        return np.array(ds),np.array(nearest).reshape(-1,3),np.array(normals).reshape(-1,3)

    def project(self,points,clearance):
        if not np.isfinite(clearance) or not 0<clearance<=2:raise ValueError('Invalid mesh clearance')
        d,q,n=self.query(points);out=np.asarray(points,float).copy();hit=d<clearance-1e-9;out[hit]=q[hit]+clearance*n[hit];return out,hit


def fit_frame(garment, body, clearance=.025, maximum=.5, max_stretch=.25, iterations=12):
    """Fit a garment pose, rejecting unresolved sampled surface penetration."""
    from .mesh_cache import validate_frame
    validate_frame(garment);validate_frame(body)
    if not np.isfinite([clearance,maximum,max_stretch]).all() or not 0<clearance<=2 or not 0<maximum<=10 or not 0<=max_stretch<=2 or type(iterations) is not int or not 1<=iterations<=32:raise ValueError('Invalid garment fit bounds')
    solid=Solid(body['vertices'],body['triangles']);v=np.asarray(garment['vertices'],float);f=np.asarray(garment['triangles'],int)
    if not len(v) or not len(f) or len(f)>10000:raise ValueError('Garment must contain bounded surface geometry')
    p=v.copy();edges=np.unique(np.sort(np.concatenate([f[:,[0,1]],f[:,[1,2]],f[:,[2,0]]]),axis=1),axis=0);length=np.linalg.norm(v[edges[:,0]]-v[edges[:,1]],axis=1)
    if np.any(length<1e-9):raise ValueError('Degenerate garment edge')
    if (len(v)+len(edges)+len(f))*len(solid.f)*(iterations+1)>12_000_000:raise ValueError('Garment fitting budget exceeded')
    for _ in range(iterations):
        p,hit=solid.project(p,clearance)
        if not hit.any():break
    displacement=float(np.max(np.linalg.norm(p-v,axis=1)));stretch=float(np.max(abs(np.linalg.norm(p[edges[:,0]]-p[edges[:,1]],axis=1)/length-1)))
    samples=np.concatenate([p,p[edges].mean(axis=1),p[f].mean(axis=1)])
    distances,_,_=solid.query(samples);minimum=float(distances.min())
    if displacement>maximum+1e-8 or stretch>max_stretch+1e-8 or minimum<clearance-1e-6:raise ValueError('Garment fit exceeds displacement/stretch or sampled clearance bound')
    return {'vertices':p.tolist(),'triangles':garment['triangles']},{'max_displacement':displacement,'max_relative_edge_change':stretch,'min_sample_clearance':minimum}


def sequence(doc):
    frames=doc['frames'];fps=doc.get('fps',30);pairs=doc['poses']
    if type(frames) is not int or not 1<=frames<=600 or clock(fps).rate>120 or len(pairs)!=frames:raise ValueError('Invalid garment pose clock')
    if sum(len(x['garment']['vertices'])*len(x['body']['triangles']) for x in pairs)>8_000_000:raise ValueError('Garment sequence contact budget exceeded')
    maximum=stretch=0.;minimum=float('inf');topology=None
    for pair in pairs:
        g=pair['garment'];key=(len(g['vertices']),g['triangles'])
        if topology is not None and topology!=key:raise ValueError('Garment topology changed between poses')
        topology=key
        frame,stats=fit_frame(g,pair['body'],doc.get('clearance',.025),doc.get('maximum',.5),doc.get('max_stretch',.25))
        maximum=max(maximum,stats['max_displacement']);stretch=max(stretch,stats['max_relative_edge_change']);minimum=min(minimum,stats['min_sample_clearance'])
        yield frame,{'max_displacement':maximum,'max_relative_edge_change':stretch,'min_sample_clearance':minimum}


def publish(doc,output):
    from .sequence_writer import publish as writer
    return writer(doc,output,sequence,'sampled-garment-mesh-contact/v1','Pose-by-pose sampled signed mesh clearance; no continuous collision, cloth dynamics, skin-weight recomputation or inter-frame smoothing.')
