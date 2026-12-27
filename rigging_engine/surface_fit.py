"""Bounded triangle-surface fitting in a common rest-pose coordinate space.

Exact nearest points on triangles; clearance is audited at vertices, edge
midpoints and face centres against consistently oriented surface normals.
This is not a watertight inside/outside classifier or a cloth simulator.
"""
import numpy as np
from visual_asset_engine.modeling.sculpt_pipeline.native_edit import geometry
from visual_asset_engine.modeling.sculpt_pipeline.foundation import number, need, fields, quantize
from studio_core.types import token

MAX_PAIRS = 8_000_000


def closest(points, triangles, *, correspondence=False, allowed=None):
    """Closest points on all triangles, including boundary segments.

    `allowed(start, stop)` may return a boolean (points, triangles) mask; a point
    with no allowed triangle gets index -1.
    """
    a,b,c=triangles[:,0],triangles[:,1],triangles[:,2]
    ab=b-a;ac=c-a;n=np.cross(ab,ac);area2=np.sum(n*n,axis=1);n=n/np.sqrt(area2)[:,None]
    result=[];normals=[];distances=[];indices=[]
    # Bound intermediate arrays and avoid huge all-pairs allocations.
    for start in range(0,len(points),max(1, min(128,100_000//len(a)))):
        p=points[start:start+max(1,min(128,100_000//len(a)))];p=p[:,None,:]
        d=p-a;plane=np.sum(d*n,axis=2);q=p-plane[:,:,None]*n
        z=q-a;uu=np.sum(ab*ab,axis=1);uv=np.sum(ab*ac,axis=1);vv=np.sum(ac*ac,axis=1);zu=np.sum(z*ab,axis=2);zv=np.sum(z*ac,axis=2);den=area2  # stable for slivers; uu*vv-uv*uv can cancel to zero
        s=(zu*vv-zv*uv)/den;t=(zv*uu-zu*uv)/den
        best=np.where((s>=0)&(t>=0)&(s+t<=1),plane**2,np.inf);chosen=q.copy()
        for u,v in ((a,b),(b,c),(c,a)):
            edge=v-u;w=np.clip(np.sum((p-u)*edge,axis=2)/np.sum(edge*edge,axis=1),0,1)
            q=u+w[:,:,None]*edge;dd=np.sum((p-q)**2,axis=2);take=dd<best;chosen=np.where(take[:,:,None],q,chosen);best=np.minimum(best,dd)
        if allowed is not None:best=np.where(allowed(start,start+len(p)),best,np.inf)
        ix=np.argmin(best,axis=1);rows=np.arange(len(p));q=chosen[rows,ix];nn=n[ix]
        result.extend(q);normals.extend(nn);distances.extend(np.sum((p[:,0,:]-q)*nn,axis=1));indices.extend(np.where(np.isfinite(best[rows,ix]),ix,-1))
    return (np.asarray(result),np.asarray(normals),np.asarray(distances),np.asarray(indices,dtype=int)) if correspondence else (np.asarray(result),np.asarray(normals),np.asarray(distances))


def fit(spec):
    fields(spec,('schema','body','garment','clearance','maximum'),('iterations',))
    need(spec['schema']=='studio-surface-fit/v1','Invalid surface fitting recipe')
    body=geometry(spec['body']);garment=geometry(spec['garment']);gap=number(spec['clearance'],0,1);maximum=number(spec['maximum'],1e-6,10)
    iterations=spec.get('iterations',4);need(type(iterations)is int and 1<=iterations<=16,'Invalid fitting iteration budget')
    p=np.asarray(garment['vertices'],float);initial=p.copy();f=np.asarray(garment['faces']);b=np.asarray(body['vertices']);tri=b[np.asarray(body['faces'])]
    need((len(p)*(iterations+1)+4*len(f))*len(tri)<=MAX_PAIRS,'Surface fitting pair budget exceeded; use a reviewed local body region')
    for _ in range(iterations):
        q,n,d=closest(p,tri);hit=d<gap-1e-8
        if not np.any(hit):break
        p[hit]=q[hit]+gap*n[hit]
        need(np.max(np.linalg.norm(p-initial,axis=1))<=maximum,'Surface correction exceeds authorized displacement')
    out=geometry({**garment,'vertices':quantize(p)});p=np.asarray(out['vertices'],float)
    samples=np.concatenate((p,(p[f[:,0]]+p[f[:,1]])/2,(p[f[:,1]]+p[f[:,2]])/2,(p[f[:,2]]+p[f[:,0]])/2,p[f].mean(axis=1)))
    _,_,signed=closest(samples,tri);min_gap=round(float(np.min(signed)),10);need(min_gap>=gap-1e-5,'Sampled garment clearance not satisfied; refine garment topology or use an appropriate local surface')
    delta=np.linalg.norm(p-initial,axis=1)
    return {'geometry':out,'evidence':{'schema':'studio-surface-fit-result/v1','recipe_sha256':token(spec),'body_sha256':token(body),'garment_sha256':token(garment),'result_sha256':token(out),'moved_vertices':int(np.sum(delta>1e-8)),'max_displacement':round(float(np.max(delta)),10),'sample_count':len(samples),'minimum_sampled_normal_clearance':min_gap,'requires_pose_review':True,'limits':'Oriented nearest triangle rest-pose samples only; not global collision, cloth draping or containment proof.'}}


def fit_poses(spec):
    """Fit explicitly evaluated garment/body poses; retain pose-local corrections.
    These are independent posed surface samples, not a temporal cloth simulation.
    The caller must bake or reauthor corrections into its actual rig and re-evaluate.
    """
    fields(spec,('schema','poses','clearance','maximum'),('iterations',))
    need(spec['schema']=='studio-posed-surface-fit/v1','Invalid posed fit schema');poses=spec['poses'];need(isinstance(poses,list) and 2<=len(poses)<=60,'Require multiple bounded pose samples')
    last=-1;results=[];base=None;total=0;iterations=spec.get('iterations',4)
    need(type(iterations)is int and 1<=iterations<=16,'Invalid fitting iteration budget')
    for row in poses:
        fields(row,('frame','body','garment'));frame=row['frame'];need(type(frame)is int and last<frame<=100000,'Pose frames must increase');last=frame
        b=geometry(row['body']);g=geometry(row['garment']);signature=(b['faces'],g['faces'],b['uvs'],g['uvs'],len(b['vertices']),len(g['vertices']))
        if base is None:base=signature
        need(signature==base,'Posed surfaces must retain topology and UV correspondence')
        total+=(len(g['vertices'])*(iterations+1)+4*len(g['faces']))*len(b['faces']);need(total<=4*MAX_PAIRS,'Posed fitting pair budget exceeded')
        fitted=fit({'schema':'studio-surface-fit/v1','body':b,'garment':g,'clearance':spec['clearance'],'maximum':spec['maximum'],'iterations':iterations});results.append({'frame':frame,'geometry':fitted['geometry'],'corrections':quantize(np.asarray(fitted['geometry']['vertices'])-np.asarray(g['vertices'])),'evidence':fitted['evidence']})
    return {'poses':results,'evidence':{'schema':'studio-posed-surface-fit-result/v1','recipe_sha256':token(spec),'poses_sha256':token(results),'frames':[r['frame'] for r in results],'minimum_sampled_clearance':min(r['evidence']['minimum_sampled_normal_clearance'] for r in results),'native_bake_and_review_required':True,'limits':'Independent evaluated pose corrections; not temporal simulation, collision certification or automatic rig-space conversion.'}}
