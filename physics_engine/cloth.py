"""Deterministic position-based sheet simulation, rendered as animated mesh geometry."""
import math
import numpy as np

from .metric import STANDARD_GRAVITY,clock,retention


def _root_track(spec,frames,timing):
    """Rigid motion of the pinned edge: ``[t, dx, dy, dz, yaw_deg]`` rows from rest at t=0."""
    raw=spec.get('root_keys')
    if raw is None:return None
    keys=np.asarray(raw,float)
    if keys.ndim!=2 or keys.shape[1]!=5 or not 2<=len(keys)<=10000 or not np.isfinite(keys).all() or np.max(abs(keys[:,1:4]))>1000 or keys[0,0]!=0 or np.any(keys[0,1:]!=0) or keys[-1,0]<timing.time(frames-1)-1e-9 or np.any(np.diff(keys[:,0])<=0):raise ValueError('Root keys must start at rest at t=0 and cover the simulation')
    return keys


def _pins(keys,t,rest,origin):
    if keys is None:return rest
    dx,dy,dz,yaw=(np.interp(t,keys[:,0],keys[:,j]) for j in (1,2,3,4))
    c,n=math.cos(math.radians(yaw)),math.sin(math.radians(yaw))
    return origin+(rest-origin)@np.array([[c,n,0],[-n,c,0],[0,0,1]])+[dx,dy,dz]


def simulate(spec,frames,fps):
    rows=spec.get('rows',12);cols=spec.get('cols',12);size=np.asarray(spec['size'],float);origin=np.asarray(spec['origin'],float)
    if type(rows) is not int or type(cols) is not int or not 3<=rows<=24 or not 3<=cols<=24 or size.shape!=(2,) or origin.shape!=(3,) or not np.isfinite(np.r_[size,origin]).all() or np.any(size<.1) or np.any(size>30) or not 1<=frames<=1800 or rows*cols*frames>400000:raise ValueError('Invalid cloth dimensions/budget')
    timing=clock(fps,minimum=4)
    if timing.rate>120:raise ValueError('Invalid cloth dimensions/budget')
    cadence=spec.get('cadence',1)
    if type(cadence) is not int or not 1<=cadence<=3:raise ValueError('Cloth cadence is 1, 2 or 3')
    gravity=float(spec.get('gravity',STANDARD_GRAVITY));damping=float(spec.get('damping',.03));floor=float(spec.get('floor',0));wind=np.asarray(spec.get('wind',[0,0,0]),float);stiffness=float(spec.get('stiffness',.9));pin=spec.get('pin','top');spheres=spec.get('spheres',[])
    if not all(math.isfinite(v) for v in (gravity,damping,floor,stiffness)) or not 0<=gravity<=40 or not 0<=damping<=.5 or not .1<=stiffness<=1 or wind.shape!=(3,) or not np.isfinite(wind).all() or np.max(abs(wind))>30 or pin not in ('top','corners','none') or not isinstance(spheres,list) or len(spheres)>16:raise ValueError('Invalid cloth solver parameters')
    # Sheet extends from origin downward, along the XZ plane.
    X,Z=np.meshgrid(np.linspace(-size[0]/2,size[0]/2,cols),np.linspace(0,-size[1],rows));p=origin+np.c_[X.ravel(),np.zeros(rows*cols),Z.ravel()];rest=p.copy();prev=p.copy();weights=np.ones(len(p));weights[:cols]=0 if pin=='top' else 1
    if pin=='corners':weights[[0,cols-1]]=0
    track=_root_track(spec,frames,timing);pinned=weights==0
    carried=spec.get('initial_state');velocity=np.zeros_like(p)
    if carried is not None:
        if not isinstance(carried,dict) or set(carried)!={'positions','velocities'}:raise ValueError('Initial cloth state needs positions and velocities')
        p=np.asarray(carried['positions'],float);velocity=np.asarray(carried['velocities'],float)
        if p.shape!=rest.shape or velocity.shape!=rest.shape or not np.isfinite(np.r_[p,velocity]).all() or np.max(abs(velocity))>100:raise ValueError('Initial cloth state does not match the grid')
        if pinned.any() and np.max(np.linalg.norm(p[pinned]-rest[pinned],axis=1))>1e-3:raise ValueError('Carried cloth pins do not meet this shot; move origin to the carried pins')
        p[pinned]=rest[pinned]
    if np.any(p[:,2]<floor-1e-9):raise ValueError('Initial cloth intersects floor')
    thickness=float(spec.get('self_collision_distance',0));spacing=min(size[0]/(cols-1),size[1]/(rows-1))
    if not math.isfinite(thickness) or not 0<=thickness<=spacing*.75:raise ValueError('Self-collision distance must not exceed 75% of rest grid spacing')
    if thickness:
        from scipy.spatial import cKDTree
        if rows*cols*frames>100000:raise ValueError('Self-collision budget exceeded')
    coll=[]
    for s in spheres:
        c=np.asarray(s['center'],float);r=float(s['radius'])
        if c.shape!=(3,) or not np.isfinite(c).all() or not .05<=r<=30 or np.any(np.linalg.norm(p-c,axis=1)<r-1e-6):raise ValueError('Invalid cloth collider or initial intersection')
        keys=np.asarray(s.get('keys',[[0,*c],[timing.time(frames),*c]]),float)
        if keys.ndim!=2 or keys.shape[1]!=4 or not 2<=len(keys)<=10000 or not np.isfinite(keys).all() or keys[0,0]!=0 or keys[-1,0]<timing.time(frames)-1e-8 or np.any(np.diff(keys[:,0])<=0) or not np.allclose(keys[0,1:],c):raise ValueError('Collider keys must start at center and cover simulation')
        coll.append((keys,r))
    meshes=[]
    specs=spec.get('mesh_colliders',[])
    if not isinstance(specs,list) or len(specs)>4:raise ValueError('At most four registered mesh colliders')
    if specs:
        from .mesh_cache import get,frame_at
        from .mesh_contact import Solid
        total=0
        for mc in specs:
            if not isinstance(mc,dict) or set(mc)-{'asset','start_frame','clearance'}:raise ValueError('Invalid mesh collider specification')
            start=mc.get('start_frame',0);clearance=mc.get('clearance',.025);d,m=get(mc['asset'])
            if type(start) is not int or start<0 or clock(m['fps']).rate!=timing.rate or start+frames>m['frame_count'] or not math.isfinite(clearance) or not .001<=clearance<=1:raise ValueError('Mesh collider must cover exact cloth clock')
            source=[frame_at(d,m,j) for j in range(start,start+frames)]
            faces0=source[0]['triangles'];nv=len(source[0]['vertices'])
            if any(f['triangles']!=faces0 or len(f['vertices'])!=nv for f in source):raise ValueError('Animated mesh collider requires stable vertex topology')
            total+=rows*cols*len(faces0)*frames*timing.substeps*max(3,math.ceil(24/timing.substeps))
            if total>12_000_000:raise ValueError('Cloth mesh collision budget exceeded')
            positions=np.asarray([f['vertices'] for f in source],float)
            initial=Solid(positions[0],faces0)
            distances,_,_=initial.query(p)
            if np.any(distances<clearance-1e-6):raise ValueError('Initial cloth intersects mesh clearance')
            meshes.append((positions,faces0,clearance))
    faces=[];constraints=[]
    for y in range(rows):
        for x in range(cols):
            a=y*cols+x
            if y+1<rows and x+1<cols:faces.extend([[a,a+1,a+cols+1],[a,a+cols+1,a+cols]])
            for dx,dy,scale in ((1,0,1),(0,1,1),(1,1,.8),(-1,1,.8),(2,0,.25),(0,2,.25)):
                if 0<=x+dx<cols and y+dy<rows:
                    b=(y+dy)*cols+x+dx;constraints.append((a,b,np.linalg.norm(rest[a]-rest[b]),scale))
    # Greedy edge coloring allows vectorized independent constraints without conflicting writes.
    batches=[];used=[]
    for a,b,L,k in constraints:
        i=next((i for i,s in enumerate(used) if a not in s and b not in s),len(used))
        if i==len(used):used.append(set());batches.append([])
        used[i].update((a,b));batches[i].append((a,b,L,k))
    packed=[]
    for batch in batches:
        v=np.asarray(batch);a=v[:,0].astype(int);b=v[:,1].astype(int);packed.append((a,b,v[:,2],v[:,3]*stiffness,weights[a]+weights[b]))
    n=timing.substeps;dt=timing.step;keep=retention(damping,n,4);iterations=max(3,math.ceil(24/n))
    out=[];states=[];prev=p-velocity*dt;force=wind+np.array([0,0,-gravity]);maxstretch=0.;final=None
    if track is not None:
        path=np.asarray([_pins(track,timing.time(i),rest,origin)[pinned] for i in range(frames)])
        travel=float(np.max(np.linalg.norm(np.diff(path,axis=0),axis=2),initial=0.))
        if travel/n>spacing*.5:raise ValueError('Cloth pins move more than half a grid cell per step; add rows/columns or slow the root')
    for i in range(frames):
        states.append(p.tolist())
        out.append(states[i-i%cadence])  # held on the owner's cadence, simulated on ones
        if i==frames-1:
            final={'positions':p.tolist(),'velocities':((p-prev)/dt).tolist()}
            break
        for sub in range(n):
            pins=_pins(track,timing.time(i+(sub+1)/n),rest,origin)
            q=p.copy();p+=(p-prev)*keep+force*dt**2*weights[:,None];prev=q;p[pinned]=pins[pinned]
            # Interpolate stable-topology body surfaces at the solver clock.
            colliders=[]
            for positions,triangles,clearance in meshes:
                blend=(sub+1)/n;v=(1-blend)*positions[i]+blend*positions[min(i+1,frames-1)]
                colliders.append((Solid(v,triangles),clearance))
            for _ in range(iterations):
                for a,b,L,k,w in packed:
                    diff=p[b]-p[a];dist=np.linalg.norm(diff,axis=1);corr=diff*((dist-L)/np.maximum(dist,1e-9)*k/np.maximum(w,1))[:,None];p[a]+=corr*weights[a,None];p[b]-=corr*weights[b,None]
                p[:,2]=np.maximum(p[:,2],floor)
                if thickness:
                    # Point-point proxy exclusion for non-neighboring vertices. Adjacent mesh edges retain their authored lengths.
                    for a,b in sorted(cKDTree(p).query_pairs(thickness)):
                        if np.linalg.norm(rest[b]-rest[a])<=spacing*1.01:continue
                        d=p[b]-p[a];dist=np.linalg.norm(d);w=weights[a]+weights[b]
                        if not w:continue
                        direction=d/dist if dist>1e-9 else (rest[b]-rest[a])/np.linalg.norm(rest[b]-rest[a])
                        corr=direction*(thickness-dist)/w;p[a]-=corr*weights[a];p[b]+=corr*weights[b]
                for keys,r in coll:
                    t=timing.time(i+(sub+1)/n);c=np.array([np.interp(t,keys[:,0],keys[:,j]) for j in (1,2,3)])
                    delta=p-c;dist=np.linalg.norm(delta,axis=1);hit=(dist<r)&(weights>0);direction=delta[hit]/np.maximum(dist[hit,None],1e-9);direction[dist[hit]<1e-9]=[0,0,1];p[hit]=c+r*direction
                for mesh,clearance in colliders:
                    p[weights>0],_=mesh.project(p[weights>0],clearance)
                p[pinned]=pins[pinned]
            for mesh,clearance in colliders:
                # Reject unresolved contact after other constraints/pinning.
                distances,_,_=mesh.query(p)
                if np.any(distances<clearance-1e-5) or np.any(p[:,2]<floor-1e-6):raise ValueError('Unresolved cloth/body or floor contact')
            if not np.isfinite(p).all():raise ValueError('Nonfinite cloth simulation')
        maxstretch=max(maxstretch,max(float(np.max(abs(np.linalg.norm(p[b]-p[a],axis=1)/L-1))) for a,b,L,k,w in packed))
    return {'vertices':out,'faces':faces,'final_state':final,'substeps':n,'max_relative_constraint_error':maxstretch,'limits':'Rigidly moving pinned sheet with structural/shear/bend constraints, floor, keyframed sphere colliders and optional non-neighbor point self-contact and sampled closed triangle mesh colliders; not continuous triangle collision.'}
