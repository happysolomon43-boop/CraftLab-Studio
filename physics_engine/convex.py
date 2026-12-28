"""Bounded convex-polyhedral rigid body simulation, including angular impulses.

Hull geometry, not bounding spheres, determines separating axes and floor contacts.
The solver is discrete and uses a representative contact point, not a persistent
contact manifold; it is intended for reviewable stylized small-prop motion.
"""
import itertools
import math
import numpy as np
from scipy.spatial import ConvexHull, QhullError
from scipy.spatial.transform import Rotation
from .metric import STANDARD_GRAVITY,clock,fps_value
from .sequence_writer import publish as publish_sequence


def number(x,low,high,label):
    if type(x) not in (int,float) or not math.isfinite(x) or not low<=x<=high:raise ValueError('Invalid '+label)
    return float(x)


def integer(x,low,high,label):
    if type(x) is not int or not low<=x<=high:raise ValueError('Invalid '+label)
    return x


def vec(x,label,limit=1000):
    a=np.asarray(x,float)
    if a.shape!=(3,) or not np.isfinite(a).all() or np.max(abs(a))>limit:raise ValueError('Invalid '+label)
    return a


def axes_unique(v):
    v=np.asarray(v,float).reshape(-1,3);length=np.linalg.norm(v,axis=1);v=v[length>1e-9]/length[length>1e-9,None]
    if not len(v):return v
    first=np.argmax(abs(v)>1e-8,axis=1);v*=np.where(v[np.arange(len(v)),first]<0,-1,1)[:,None]
    _,i=np.unique(np.round(v,8),axis=0,return_index=True)
    return v[np.sort(i)]


def geometry(vertices,mass):
    p=np.asarray(vertices,float)
    if p.ndim!=2 or p.shape[1]!=3 or not 4<=len(p)<=64 or not np.isfinite(p).all() or np.max(abs(p))>100:raise ValueError('Require 4..64 finite convex hull points')
    try:h=ConvexHull(p)
    except QhullError as e:raise ValueError('Degenerate convex hull') from e
    if h.volume<1e-6:raise ValueError('Convex hull volume too small')
    # Use only hull vertices; orient all boundary triangles outward.
    used=h.vertices;remap={int(x):i for i,x in enumerate(used)};faces=h.simplices.copy()
    for i,f in enumerate(faces):
        a,b,c=p[f]
        if np.dot(np.cross(b-a,c-a),h.equations[i,:3])<0:faces[i,1],faces[i,2]=faces[i,2],faces[i,1]
    origin=p[used].mean(axis=0);q=p-origin;tri=q[faces];a,b,c=tri.transpose(1,0,2);vol=np.einsum('ij,ij->i',a,np.cross(b,c))/6
    if np.any(vol<=0):raise ValueError('Invalid oriented convex hull')
    total=vol.sum();summed=tri.sum(axis=1);centroid=np.sum(vol[:,None]*summed/4,axis=0)/total
    second=(np.einsum('nki,nkj->nij',tri,tri)+np.einsum('ni,nj->nij',summed,summed))/20
    cov=np.sum(vol[:,None,None]*second,axis=0)/total-np.outer(centroid,centroid)
    inertia=mass*(np.trace(cov)*np.eye(3)-cov)
    if np.min(np.linalg.eigvalsh(inertia))<1e-10:raise ValueError('Degenerate convex inertia')
    verts=q[used]-centroid;triangles=np.array([[remap[int(x)] for x in f] for f in faces],int)
    # Hull triangle diagonals are harmless extra candidate SAT axes.
    ed=sorted({tuple(sorted(e)) for f in triangles for e in itertools.combinations(f,2)})
    edges=axes_unique([verts[j]-verts[i] for i,j in ed]);normals=axes_unique(h.equations[:,:3])
    return {'vertices':verts,'triangles':triangles,'edges':edges,'normals':normals,'inverse_inertia':np.linalg.inv(inertia),'inertia':inertia,'volume':float(total),'centroid':(origin+centroid).tolist(),'radius':float(np.max(np.linalg.norm(verts,axis=1))),'minimum_width':float(min(np.ptp(verts@axis) for axis in normals))}


def sat(a,b,ga,gb,ra,rb):
    """Return penetration, outward A-to-B axis, and representative support contact."""
    na=ga['normals']@ra.T;nb=gb['normals']@rb.T;ea=ga['edges']@ra.T;eb=gb['edges']@rb.T
    axes=axes_unique(np.concatenate([na,nb,np.cross(ea[:,None,:],eb[None,:,:]).reshape(-1,3)]))
    pa=a@axes.T;pb=b@axes.T;amin=pa.min(0);amax=pa.max(0);bmin=pb.min(0);bmax=pb.max(0)
    pos=amax-bmin;neg=bmax-amin
    if np.any(pos<=0) or np.any(neg<=0):return None
    depths=np.minimum(pos,neg);k=int(np.argmin(depths));n=axes[k] if pos[k]<=neg[k] else -axes[k]
    sa=a@n;sb=b@n;tol=max(1e-6,float(depths[k])*.05)
    aa=a[sa>=sa.max()-tol].mean(axis=0);bb=b[sb<=sb.min()+tol].mean(axis=0)
    return float(depths[k]),n,(aa+bb)/2


def prepare(doc):
    allowed={'bodies','frames','fps','substeps','iterations','gravity','floor','restitution','friction'}
    if not isinstance(doc,dict) or set(doc)-allowed:raise ValueError('Unknown convex simulation field')
    bodies=doc['bodies']
    if not isinstance(bodies,list) or not 1<=len(bodies)<=12:raise ValueError('Convex solver supports 1..12 bodies')
    timing=clock(doc.get('fps',30));frames=integer(doc.get('frames',60),2,1800,'frames');sub=max(integer(doc.get('substeps',8),2,32,'substeps'),timing.substeps);iterations=integer(doc.get('iterations',4),1,12,'iterations')
    gravity=number(doc.get('gravity',STANDARD_GRAVITY),0,100,'gravity');floor=number(doc.get('floor',0),-1000,1000,'floor');restitution=number(doc.get('restitution',.2),0,1,'restitution');friction=number(doc.get('friction',.4),0,1,'friction')
    gs=[];positions=[];velocities=[];angular=[];quats=[];inverse=[]
    for body in bodies:
        if not isinstance(body,dict) or set(body)-{'vertices','mass','position','velocity','angular_velocity','quaternion','fixed'}:raise ValueError('Unknown convex body field')
        m=number(body.get('mass',1),.001,100000,'mass');g=geometry(body['vertices'],m);fixed=body.get('fixed',False)
        if type(fixed) is not bool:raise ValueError('Fixed body flag must be boolean')
        p=vec(body['position'],'body position');v=vec(body.get('velocity',[0,0,0]),'linear velocity',100);w=vec(body.get('angular_velocity',[0,0,0]),'angular velocity',100);q=np.asarray(body.get('quaternion',[1,0,0,0]),float)
        if q.shape!=(4,) or not np.isfinite(q).all() or not np.isclose(np.linalg.norm(q),1,atol=1e-6) or fixed and (np.linalg.norm(v)+np.linalg.norm(w)>0):raise ValueError('Invalid orientation or moving fixed body')
        gs.append(g);positions.append(p);velocities.append(v);angular.append(w);quats.append(q[[1,2,3,0]]);inverse.append(0. if fixed else 1/m)
    if not any(inverse):raise ValueError('Require at least one dynamic body')
    p=np.asarray(positions);v=np.asarray(velocities);w=np.asarray(angular);rotation=Rotation.from_quat(np.asarray(quats));inv=np.asarray(inverse);rs=rotation.as_matrix();dt=1/(timing.fps*sub)
    # Bound pair complexity, even when bodies overlap repeatedly.
    pair_axes=sum(len(gs[i]['edges'])*len(gs[j]['edges'])+len(gs[i]['normals'])+len(gs[j]['normals']) for i in range(len(gs)) for j in range(i) if inv[i]+inv[j]>0)
    if frames*sub*iterations*max(1,pair_axes)>60_000_000:raise ValueError('Convex simulation computation budget exceeded')
    verts=[g['vertices']@R.T+x for g,R,x in zip(gs,rs,p)]
    if any(np.min(a[:,2])<floor-1e-7 for a in verts):raise ValueError('Initial floor penetration')
    for i in range(len(gs)):
        for j in range(i):
            if inv[i]+inv[j]==0:continue
            hit=sat(verts[j],verts[i],gs[j],gs[i],rs[j],rs[i]);
            if hit and hit[0]>1e-6:raise ValueError('Initial convex bodies overlap')
    return locals()


def simulate(doc):
    s=prepare(doc);gs=s['gs'];p=s['p'];v=s['v'];w=s['w'];rot=s['rotation'];inv=s['inv'];dt=s['dt'];n=len(gs);dynamic=inv>0
    offsets=np.cumsum([0]+[len(g['vertices']) for g in gs[:-1]]);faces=np.concatenate([g['triangles']+off for g,off in zip(gs,offsets)]).tolist();contacts=0;max_residual=0.
    # World inverse inertia depends on the current orientation.
    def inv_inertia(R):return [r@g['inverse_inertia']@r.T if inv[i]>0 else np.zeros((3,3)) for i,(r,g) in enumerate(zip(R,gs))]
    def points(R):return [g['vertices']@r.T+x for g,r,x in zip(gs,R,p)]
    def impulse(i,j,normal,at,I):
        ai=at-p[i];aj=at-p[j] if j is not None else np.zeros(3);vi=v[i]+np.cross(w[i],ai);vj=v[j]+np.cross(w[j],aj) if j is not None else np.zeros(3);rel=vj-vi;vn=float(rel@normal)
        if vn>=0:return False
        def effective(direction):
            val=inv[i]+np.dot(direction,np.cross(I[i]@np.cross(ai,direction),ai))
            if j is not None:val+=inv[j]+np.dot(direction,np.cross(I[j]@np.cross(aj,direction),aj))
            return val
        def apply(J):
            v[i]-=inv[i]*J;w[i]-=I[i]@np.cross(ai,J)
            if j is not None:v[j]+=inv[j]*J;w[j]+=I[j]@np.cross(aj,J)
        den=effective(normal)
        if den<=1e-12:return False
        jn=-(1+(s['restitution'] if vn<-.15 else 0))*vn/den;apply(normal*jn)
        rel=(v[j]+np.cross(w[j],aj) if j is not None else np.zeros(3))-(v[i]+np.cross(w[i],ai));t=rel-(rel@normal)*normal;speed=np.linalg.norm(t)
        if speed>1e-10:
            t=t/speed;den=effective(t)
            if den>1e-12:apply(-t*min(speed/den,s['friction']*jn))
        return True
    for f in range(s['frames']):
        R=rot.as_matrix();verts=points(R)
        yield {'vertices':np.concatenate(verts).tolist(),'triangles':faces},{'body_count':n,'contact_impulses':contacts,'max_residual_penetration':max_residual,'centers':p.tolist(),'linear_velocities':v.tolist(),'angular_velocities':w.tolist(),'quaternions':rot.as_quat()[:,[3,0,1,2]].tolist()}
        if f==s['frames']-1:break
        for _ in range(s['sub']):
            speed=np.linalg.norm(v,axis=1)+np.linalg.norm(w,axis=1)*np.array([g['radius'] for g in gs]);minwidth=min(g['minimum_width'] for g in gs)
            if np.max(speed)*dt>minwidth*.35:raise ValueError('Convex simulation timestep too large for current speed; increase substeps')
            v[dynamic,2]-=s['gravity']*dt;p+=v*dt
            old_R=rot.as_matrix();momentum=np.array([r@g['inertia']@r.T@omega for r,g,omega in zip(old_R,gs,w)])
            rot=Rotation.from_rotvec(w*dt)*rot;R=rot.as_matrix();I=inv_inertia(R)
            w[dynamic]=np.array([i@L for i,L in zip(I,momentum)])[dynamic]
            for _ in range(s['iterations']):
                verts=points(R)
                for i in range(n):
                    if inv[i]==0:continue
                    low=verts[i][:,2].min();dep=s['floor']-low
                    if dep>0:
                        at=verts[i][verts[i][:,2]<=low+1e-6].mean(axis=0);contacts+=int(impulse(i,None,np.array([0.,0.,-1.]),at,I));p[i,2]+=dep;verts[i][:,2]+=dep
                for i in range(n):
                    for j in range(i+1,n):
                        denom=inv[i]+inv[j]
                        if denom==0 or np.linalg.norm(p[j]-p[i])>gs[i]['radius']+gs[j]['radius']:continue
                        hit=sat(verts[i],verts[j],gs[i],gs[j],R[i],R[j]);
                        if hit is None:continue
                        depth,normal,at=hit;contacts+=int(impulse(i,j,normal,at,I));delta=normal*max(0.,depth-1e-6)/denom;di=-delta*inv[i];dj=delta*inv[j];p[i]+=di;p[j]+=dj;verts[i]+=di;verts[j]+=dj
            verts=points(R);res=max([0.]+[s['floor']-a[:,2].min() for i,a in enumerate(verts) if inv[i]>0])
            for i in range(n):
                for j in range(i+1,n):
                    if inv[i]+inv[j]==0 or np.linalg.norm(p[j]-p[i])>gs[i]['radius']+gs[j]['radius']:continue
                    hit=sat(verts[i],verts[j],gs[i],gs[j],R[i],R[j]);res=max(res,hit[0] if hit else 0.)
            max_residual=max(max_residual,float(res))
            if res>minwidth*.05 or not all(np.isfinite(a).all() for a in (p,v,w)):raise ValueError('Unresolved convex contact or divergent simulation')


def publish(doc,output):
    return publish_sequence(doc,output,simulate,'convex-polyhedral-impulse','Convex hull SAT and discrete representative contact impulses; no concave mesh, continuous collision detection, full contact manifold, fluid or fracture stress model.')


def block_fragments(spec):
    """Construct a prepartitioned block with seeded, outward fragment velocities.
    This is a controlled stylized breakup, not stress-triggered fracture.
    """
    if not isinstance(spec,dict) or set(spec)-{'size','center','divisions','mass','speed','spin','seed','frames','fps','substeps','gravity','floor','friction','restitution'}:raise ValueError('Unknown block breakup field')
    size=vec(spec['size'],'block dimensions',100);center=vec(spec['center'],'block center');div=spec.get('divisions',[2,2,2])
    if np.min(size)<.05 or not isinstance(div,list) or len(div)!=3 or any(type(x) is not int or not 1<=x<=6 for x in div) or not 2<=math.prod(div)<=12:raise ValueError('Require 2..12 positive-volume block fragments')
    mass=number(spec.get('mass',1),.012,100000,'block mass');speed=number(spec.get('speed',1),0,20,'breakup speed');spin=number(spec.get('spin',.4),0,10,'breakup spin');seed=integer(spec.get('seed',0),0,2**32-1,'seed');rng=np.random.default_rng(seed);cell=size/np.asarray(div);half=cell/2;corners=[(half*np.asarray(x)).tolist() for x in itertools.product((-1,1),repeat=3)];bodies=[]
    for ix in itertools.product(*(range(x) for x in div)):
        relative=(np.array(ix)+.5)*cell-size/2;direction=relative/max(np.linalg.norm(relative),1e-9);bodies.append({'vertices':corners,'position':(center+relative).tolist(),'mass':mass/math.prod(div),'velocity':(direction*speed).tolist(),'angular_velocity':rng.uniform(-spin,spin,3).tolist()})
    # Remove net translation and spin bias from the seeded breakup.
    for key in ('velocity','angular_velocity'):
        mean=np.mean([b[key] for b in bodies],axis=0)
        for b in bodies:b[key]=(np.asarray(b[key])-mean).tolist()
    doc={k:spec[k] for k in ('frames','fps','substeps','gravity','floor','friction','restitution') if k in spec};doc['bodies']=bodies;prepare(doc);return doc
