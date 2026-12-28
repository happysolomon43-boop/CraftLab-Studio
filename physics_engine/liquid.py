"""Bounded particle liquid with compression constraints and implicit surface extraction.

The density target is calibrated to an interior cubic particle lattice. Only
compression is constrained (free surfaces may expand); no calibrated viscosity,
pressure, surface tension or fluid/rigid two-way coupling is claimed.
"""
import itertools
import math
import numpy as np
from scipy.spatial import cKDTree
from .convex import integer, number, vec
from .metric import STANDARD_GRAVITY, clock, retention
from .sequence_writer import publish as publish_sequence


def prepare(doc):
    allowed={'frames','fps','substeps','iterations','spacing','domain','fill','velocity','gravity','viscosity','spheres','surface_resolution','surface_volume_mode','surface_volume_tolerance'}
    if not isinstance(doc,dict) or set(doc)-allowed:raise ValueError('Unknown liquid recipe field')
    spacing=number(doc.get('spacing',.25),.05,2,'particle spacing');timing=clock(doc.get('fps',30));frames=integer(doc.get('frames',60),2,600,'frames');requested=integer(doc.get('substeps',4),2,16,'substeps');sub=max(requested,timing.substeps);iterations=integer(doc.get('iterations',4),1,10,'iterations');resolution=integer(doc.get('surface_resolution',40),16,96,'surface resolution')
    if timing.rate>120:raise ValueError('Invalid fps')
    volume_mode=doc.get('surface_volume_mode','fixed_radius')
    if volume_mode not in ('fixed_radius','preserve_initial'):raise ValueError('Unknown liquid surface volume mode')
    volume_tolerance=number(doc.get('surface_volume_tolerance',.005),.001,.05,'surface volume tolerance')
    if volume_mode=='preserve_initial' and frames*resolution**3*16>200_000_000:raise ValueError('Liquid volume-fit computation budget exceeded')
    gravity=vec(doc.get('gravity',[0,0,-STANDARD_GRAVITY]),'gravity',100);velocity=vec(doc.get('velocity',[0,0,0]),'initial velocity',40);viscosity=number(doc.get('viscosity',.08),0,1,'velocity smoothing');dt=1/(timing.fps*sub);smoothing=1-retention(viscosity,sub,requested)
    def box(key):
        raw=doc[key]
        if not isinstance(raw,list) or len(raw)!=2:raise ValueError('Require min/max for '+key)
        lo,hi=(vec(x,key,100) for x in raw)
        if np.any(hi<=lo):raise ValueError('Invalid '+key+' extents')
        return lo,hi
    lo,hi=box('domain');a,b=box('fill');radius=spacing*.46;lower=lo+radius;upper=hi-radius
    if max(hi-lo)/(resolution-3)>spacing*.8:raise ValueError('Surface resolution too low for particle spacing and domain')
    if np.any(upper<=lower) or np.any(a<lo) or np.any(b>hi):raise ValueError('Fill must be inside liquid domain')
    counts=np.floor((b-a)/spacing+1e-9).astype(int)
    if np.any(counts<1) or not 8<=math.prod(counts)<=1200:raise ValueError('Require 8..1200 initial particles')
    if frames*sub*iterations*math.prod(counts)>15_000_000 or frames*resolution**3>100_000_000:raise ValueError('Liquid computation budget exceeded')
    p=np.asarray(list(itertools.product(*(a[i]+spacing*(np.arange(n)+.5) for i,n in enumerate(counts)))),float)
    if np.any(p<lower-1e-8) or np.any(p>upper+1e-8):raise ValueError('Initial particle intersects domain wall')
    spheres=[]
    raw=doc.get('spheres',[])
    if not isinstance(raw,list) or len(raw)>8:raise ValueError('Require up to eight static sphere obstacles')
    for s in raw:
        if not isinstance(s,dict) or set(s)!={'center','radius'}:raise ValueError('Invalid sphere obstacle')
        c=vec(s['center'],'sphere center',100);r=number(s['radius'],.05,50,'sphere radius')
        if np.any(np.linalg.norm(p-c,axis=1)<r+radius-1e-8):raise ValueError('Initial liquid intersects sphere')
        spheres.append((c,r))
    h=2.1*spacing
    lattice=np.asarray(list(itertools.product(range(-2,3),repeat=3)),float)*spacing; q=np.sum(lattice*lattice,axis=1)/h**2;target=float(np.sum(np.maximum(0,1-q)**3))
    if np.linalg.norm(velocity)*dt>spacing*.45:raise ValueError('Initial particle speed exceeds substep resolution')
    return locals()


def neighborhood(p,h):
    pairs=cKDTree(p).query_pairs(h,output_type='ndarray')
    i,j=pairs.T;d=p[i]-p[j];r2=np.einsum('ij,ij->i',d,d);q=np.maximum(0,1-r2/h**2);w=q**3;grad=-6*q[:,None]**2*d/h**2
    return i,j,w,grad


def density(p,h):
    i,j,w,_=neighborhood(p,h);rho=np.ones(len(p));np.add.at(rho,i,w);np.add.at(rho,j,w);return rho


def constrain(p,h,target,spacing):
    i,j,w,grad=neighborhood(p,h);rho=np.ones(len(p));np.add.at(rho,i,w);np.add.at(rho,j,w)
    grad/=target;g=np.zeros_like(p);np.add.at(g,i,grad);np.add.at(g,j,-grad);den=np.einsum('ij,ij->i',g,g);norm=np.einsum('ij,ij->i',grad,grad);np.add.at(den,i,norm);np.add.at(den,j,norm)
    lam=-np.maximum(rho/target-1,0)/(den+.01/spacing**2)
    corr=np.zeros_like(p);v=(lam[i]+lam[j])[:,None]*grad;np.add.at(corr,i,v);np.add.at(corr,j,-v)
    # A common scaling factor preserves the pairwise zero-sum correction.
    scale=min(1.,spacing*.20/max(float(np.max(np.linalg.norm(corr,axis=1))),1e-12));p+=scale*corr


def boundary(p,s):
    before=p.copy();np.clip(p,s['lower'],s['upper'],out=p)
    for c,r in s['spheres']:
        d=p-c;dist=np.linalg.norm(d,axis=1);hit=dist<r+s['radius'];direction=d[hit]/np.maximum(dist[hit,None],1e-12);direction[dist[hit]<1e-12]=[0,0,1];p[hit]=c+(r+s['radius'])*direction
    np.clip(p,s['lower'],s['upper'],out=p)
    return int(np.count_nonzero(np.linalg.norm(p-before,axis=1)>1e-10))


def surface_field(p,s,max_radius):
    """Build a common grid for all trial radii; clipping never moves the walls."""
    step=max(float(np.max(s['hi']-s['lo']))/(s['resolution']-3),s['spacing']/5)
    lower=s['lo']-2*step
    start=np.maximum(0,np.floor((p.min(0)-max_radius-2*step-lower)/step).astype(int))
    stop=np.ceil((np.minimum(p.max(0)+max_radius,s['hi'])+2*step-lower)/step).astype(int)
    axes=[lower[k]+np.arange(start[k],stop[k]+1)*step for k in range(3)];shape=tuple(map(len,axes))
    if math.prod(shape)>1000000:raise ValueError('Liquid surface grid budget exceeded')
    xyz=np.stack(np.meshgrid(*axes,indexing='ij'),axis=-1).reshape(-1,3)
    distance=cKDTree(p).query(xyz,k=1)[0]
    clip=np.min(np.minimum(xyz-s['lo'],s['hi']-xyz),axis=1)
    for c,r in s['spheres']:clip=np.minimum(clip,np.linalg.norm(xyz-c,axis=1)-r)
    return distance.reshape(shape),clip.reshape(shape),step,np.array([x[0] for x in axes])


def extract_surface(grid,radius):
    from skimage.measure import marching_cubes
    distance,clip,step,origin=grid
    field=np.minimum(radius-distance,clip)
    if field.max()<=0:return None,0.
    # The domain is padded by negative samples so the extracted surface is closed.
    vertices,triangles,_,_=marching_cubes(field,level=0,spacing=(step,)*3,allow_degenerate=False)
    vertices=vertices.astype(float)
    tri=vertices[triangles]
    volume=float(np.einsum('ij,ij->i',tri[:,0],np.cross(tri[:,1],tri[:,2])).sum()/6)
    if volume<0:triangles=triangles[:,[0,2,1]];volume=-volume
    if not math.isfinite(volume) or volume<=0:raise ValueError('Degenerate liquid surface')
    return ((vertices+origin),triangles),volume


def surface(p,s,target_volume=None,details=False):
    """Fit the implicit *render surface*, not the physical particle positions.

    Fixed-radius mode preserves the existing authoring behavior. The optional
    fit changes only the common field radius within a bounded interval. It
    cannot compensate for missing physical pressure or surface tension.
    """
    radius=s['spacing']*.92
    if target_volume is None:
        grid=surface_field(p,s,radius);mesh,volume=extract_surface(grid,radius)
    else:
        low,high=s['spacing']*.30,s['spacing']*1.8
        grid=surface_field(p,s,high)
        mesh,volume=extract_surface(grid,radius)
        best=(mesh,volume,radius)
        tolerance=s['volume_tolerance']*target_volume
        if abs(volume-target_volume)>tolerance:
            # Each trial uses the same nearest-neighbor distances and clipping field.
            for _ in range(14):
                if volume<target_volume:low=radius
                else:high=radius
                radius=(low+high)/2
                mesh,volume=extract_surface(grid,radius)
                if abs(volume-target_volume)<abs(best[1]-target_volume):best=(mesh,volume,radius)
                if abs(best[1]-target_volume)<=tolerance:break
            mesh,volume,radius=best
        if abs(volume-target_volume)>tolerance:
            raise ValueError(f'Liquid surface volume target not reachable within tolerance (target {target_volume:.6g}, best {volume:.6g}); adjust domain, resolution or use fixed_radius')
    if mesh is None:raise ValueError('Liquid surface not resolved; increase surface resolution')
    vertices,triangles=mesh
    result={'vertices':vertices.tolist(),'triangles':triangles.astype(int).tolist()}
    return (result,volume,radius) if details else (result,volume)


def simulate(doc):
    s=prepare(doc);p=s['p'];v=np.broadcast_to(s['velocity'],p.shape).copy();dt=s['dt'];contacts=0;peak=0.;initial_volume=None;max_volume_error=0.
    for frame in range(s['frames']):
        rho=density(p,s['h'])/s['target'];peak=max(peak,float(rho.max()));mesh,volume,radius=surface(p,s,initial_volume if s['volume_mode']=='preserve_initial' else None,details=True)
        if initial_volume is None:initial_volume=volume
        relative_error=(volume-initial_volume)/initial_volume;max_volume_error=max(max_volume_error,abs(relative_error))
        yield mesh,{'particle_count':len(p),'center':p.mean(0).tolist(),'mean_velocity':v.mean(0).tolist(),'max_relative_density':peak,'surface_volume_estimate':volume,'initial_surface_volume_estimate':initial_volume,'relative_surface_volume_change':relative_error,'max_absolute_relative_surface_volume_change':max_volume_error,'surface_radius':radius,'surface_volume_mode':s['volume_mode'],'surface_volume_tolerance':s['volume_tolerance'],'wall_obstacle_projections':contacts}
        if frame==s['frames']-1:break
        for _ in range(s['sub']):
            old=p.copy();v+=s['gravity']*dt
            if np.max(np.linalg.norm(v,axis=1))*dt>s['spacing']*.65:raise ValueError('Liquid substep speed exceeded; increase substeps or reduce velocity')
            p+=v*dt
            for __ in range(s['iterations']):
                constrain(p,s['h'],s['target'],s['spacing']);contacts+=boundary(p,s)
            if any(np.any(np.linalg.norm(p-c,axis=1)<r+s['radius']-1e-6) for c,r in s['spheres']):raise ValueError('Unresolved liquid obstacle overlap')
            v=(p-old)/dt;i,j,w,_=neighborhood(p,s['h']);dv=np.zeros_like(v);weight=np.zeros(len(p));np.add.at(weight,i,w);np.add.at(weight,j,w);change=s['smoothing']*w[:,None]*(v[j]-v[i])/np.maximum(1,np.maximum(weight[i],weight[j]))[:,None];np.add.at(dv,i,change);np.add.at(dv,j,-change);v+=dv
            if not np.isfinite(p).all() or not np.isfinite(v).all():raise ValueError('Liquid solver diverged')


def publish(doc,output):
    return publish_sequence(doc,output,simulate,'particle-compression-liquid','Bounded particle liquid with static domain and sphere contacts, compression constraints and approximate implicit surface with optional bounded initial-visible-volume fitting; no calibrated physical viscosity, surface tension, liquid/rigid coupling or physical incompressibility.')
