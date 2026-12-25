"""Conservative static garment fitting against explicitly authored anatomical capsule proxies."""
import copy
import numpy as np
from .weights import recipe as skin_recipe


def fit(doc, clearance=.025, maximum=.5, iterations=16):
    """Project penetrating garment vertices out of capsules; audit edge/face samples.

    Input includes the same mesh/joint graph as build-rig, with a radius for each
    body-proxy bone. The returned recipe can be passed directly to build-rig.
    """
    data=skin_recipe(doc);v=np.asarray(data['vertices'],float);p=v.copy();f=np.asarray(data['faces'],int)
    if not np.isfinite([clearance,maximum]).all() or not 0<=clearance<=1 or not 0<maximum<=10 or type(iterations) is not int or not 1<=iterations<=64:raise ValueError('Invalid fitting bounds')
    capsules=[]
    for b in data['bones']:
        radius=b.get('radius')
        if radius is None:continue
        if type(radius) not in (float,int) or not np.isfinite(radius) or not .005<=radius<=10:raise ValueError('Invalid body capsule radius')
        a=np.asarray(b['head'],float);z=np.asarray(b['tail'],float);d=z-a;axis=d/np.linalg.norm(d)
        seed=np.eye(3)[np.argmin(abs(axis))];normal=np.cross(axis,seed);normal/=np.linalg.norm(normal)
        capsules.append((a,d,normal,radius+clearance))
    if not capsules:raise ValueError('At least one body capsule radius required')
    def distance(q,a,d):
        c=a+np.clip((q-a)@d/(d@d),0,1)[:,None]*d;delta=q-c;return c,delta,np.linalg.norm(delta,axis=1)
    for _ in range(iterations):
        changed=False
        for a,d,n,r in capsules:
            c,delta,dist=distance(p,a,d);hit=dist<r-1e-8
            if np.any(hit):
                direction=delta[hit]/np.maximum(dist[hit,None],1e-12);direction[dist[hit]<1e-12]=n;p[hit]=c[hit]+direction*r;changed=True
        if np.max(np.linalg.norm(p-v,axis=1))>maximum:raise ValueError('Garment correction exceeds allowed displacement')
        if not changed:break
    # Sample triangle edge midpoints and centroids, not just vertices. Reject coarse/penetrating faces.
    samples=np.concatenate([p,(p[f[:,0]]+p[f[:,1]])/2,(p[f[:,0]]+p[f[:,2]])/2,(p[f[:,1]]+p[f[:,2]])/2,p[f].mean(axis=1)])
    max_penetration=0.
    for a,d,n,r in capsules:
        _,_,dist=distance(samples,a,d);max_penetration=max(max_penetration,float(np.max(r-dist)))
    if max_penetration>max(.005,clearance*.5):raise ValueError('Garment faces still penetrate proxy; refine geometry or authored fit')
    out=copy.deepcopy(doc);out['vertices']=p.tolist();skin_recipe(out)
    return out,{'schema':'garment-fit/v1','vertices':len(p),'moved_vertices':int(np.sum(np.linalg.norm(p-v,axis=1)>1e-8)),'max_displacement':float(np.max(np.linalg.norm(p-v,axis=1))),'sampled_penetration':max_penetration,'requires_review':True,'limits':'Rest-pose capsule proxies and sampled mesh surfaces; not dynamic garment/body collision, exact body geometry, or cloth draping.'}
