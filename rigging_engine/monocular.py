"""Constrained single-camera motion inference. Depth is estimated, never observed."""
import numpy as np
from scipy.optimize import least_squares
from .solve import array


def reconstruct(doc):
    K=array(doc['intrinsics'],(3,3),'intrinsics');R=array(doc['camera_rotation'],(3,3),'camera rotation');C=array(doc['camera_center'],(3,),'camera center')
    if not np.allclose(R.T@R,np.eye(3),atol=1e-6) or np.linalg.det(R)<.999999 or K[0,0]<=0 or K[1,1]<=0 or not np.allclose(K[2],[0,0,1]):raise ValueError('Invalid calibrated camera')
    bones=doc['bones'];names=sorted({b[k] for b in bones for k in ('a','b')});idx={n:i for i,n in enumerate(names)}
    if not 2<=len(names)<=64 or not 1<=len(bones)<=128:raise ValueError('Invalid skeleton size')
    edges=[];seen=set()
    for b in bones:
        a,z=idx[b['a']],idx[b['b']];length=float(b['length']);key=tuple(sorted((a,z)))
        if a==z or key in seen or not np.isfinite(length) or length<=0:raise ValueError('Invalid bone constraint')
        seen.add(key);edges.append((a,z,length))
    root=idx[doc['root']];frames=doc['frames'];threshold=float(doc.get('min_confidence',.5));tol=float(doc.get('bone_tolerance',.08));smooth=float(doc.get('temporal_weight',.2))
    if not 2<=len(frames)<=10000 or not 0<=threshold<=1 or not 0<tol<1 or not 0<=smooth<=10:raise ValueError('Invalid inference limits')
    previous=None;last=-1;out=[]
    for f in frames:
        t=float(f['time']);depth=float(f['root_depth'])
        if not np.isfinite(t) or t<0 or t<=last or not np.isfinite(depth) or depth<=0:raise ValueError('Increasing times and positive root depth required')
        last=t;rays=[]
        for n in names:
            v=array(f['joints'][n],(3,),n)
            if not threshold<=v[2]<=1:raise ValueError('Low confidence or invalid joint: '+n)
            rays.append(np.linalg.solve(K,[v[0],v[1],1.]))
        rays=np.array(rays);initial=np.full(len(names),depth) if previous is None else np.maximum(previous+depth-previous[root],.001)
        def residual(d):
            p=rays*d[:,None];lengths=[(np.linalg.norm(p[a]-p[b])-L)/L for a,b,L in edges];anchor=(d[root]-depth)/depth*100
            temporal=[] if previous is None else list(smooth*(d-previous)/depth)
            return np.r_[lengths,anchor,temporal]
        fit=least_squares(residual,initial,bounds=(.0001,np.inf),max_nfev=150,ftol=1e-9,xtol=1e-9,gtol=1e-9)
        p=rays*fit.x[:,None];err=max(abs(np.linalg.norm(p[a]-p[b])-L)/L for a,b,L in edges)
        if not fit.success or err>tol or abs(fit.x[root]-depth)>depth*.001:raise ValueError(f'Inconsistent single-view constraints at {t:g}s: bone residual {err:.3g}')
        previous=fit.x;world=p@R.T+C;out.append({'time':t,'joints':dict(zip(names,world.tolist())),'max_relative_bone_error':float(err),'depth_estimated':True})
    return {'schema':'world-landmarks/v1','coordinate_system':'XYZ_Z_UP','source':'constrained_monocular_estimate','requires_review':True,'frames':out,'limits':'Ambiguous depth inferred from calibrated rays, authored root depths and bone lengths; not unique motion capture.'}
