"""Reconstruct portable attributes after an authored remesh or retopology.
Barycentric correspondence is verified against source surfaces and a distance bound.
This does not create the target topology, certify a UV unwrap, or transfer controls.
"""
import numpy as np
from .foundation import fields, need, number, validate_attributes, quantize
from .native_edit import geometry
from studio_core.types import token
from rigging_engine.surface_fit import closest, MAX_PAIRS


class CorrespondenceError(ValueError):
    """The target cannot be matched to the source surface within the authorized bound."""


def transfer(spec):
    fields(spec,('schema','source','attributes','target','maximum_distance'),('correspondence','uv_policy'))
    need(spec['schema']=='studio-topology-transfer/v1','Invalid topology transfer schema')
    source=geometry(spec['source']);target=geometry(spec['target']);attrs=validate_attributes(spec['attributes'],len(source['vertices']));maximum=number(spec['maximum_distance'],1e-8,10)
    p=np.asarray(target['vertices'],float);v=np.asarray(source['vertices'],float);faces=np.asarray(source['faces']);tri=v[faces]
    need(len(p)*len(tri)<=MAX_PAIRS,'Topology transfer pair budget exceeded; partition the mesh into reviewed regions')
    if 'correspondence' in spec:
        rows=spec['correspondence'];need(isinstance(rows,list) and len(rows)==len(p),'Correspondence must cover every target vertex')
        ids=[];weights=[]
        for row in rows:
            fields(row,('triangle','barycentric'));i=row['triangle'];need(type(i)is int and 0<=i<len(tri),'Invalid source triangle')
            w=row['barycentric'];need(isinstance(w,list) and len(w)==3,'Expected barycentric triple');w=[number(x,0,1) for x in w];need(abs(sum(w)-1)<=1e-7,'Barycentric weights must sum to one');ids.append(i);weights.append(w)
        ids=np.asarray(ids);weights=np.asarray(weights);q=np.sum(tri[ids]*weights[:,:,None],axis=1)
    else:
        q,_,_,ids=closest(p,tri,correspondence=True);a,b,c=np.moveaxis(tri[ids],1,0);ab=b-a;ac=c-a;d=q-a;aa=np.sum(ab*ab,axis=1);bb=np.sum(ab*ac,axis=1);cc=np.sum(ac*ac,axis=1);ad=np.sum(ab*d,axis=1);cd=np.sum(ac*d,axis=1);den=np.sum(np.cross(ab,ac)**2,axis=1);s=(cc*ad-bb*cd)/den;t=(aa*cd-bb*ad)/den;weights=np.clip(np.stack([1-s-t,s,t],axis=1),0,1);weights/=weights.sum(axis=1)[:,None]
    distance=np.linalg.norm(p-q,axis=1)
    if not float(distance.max())<=maximum+1e-9:raise CorrespondenceError('Target exceeds authorized surface correspondence distance')
    idx=faces[ids];out={}
    if 'weights' in attrs:
        out['weights']=[]
        for vertices,w in zip(idx,weights):
            combined={}
            for i,factor in zip(vertices,w):
                for key,value in attrs['weights'][i].items():combined[key]=combined.get(key,0.)+float(factor)*value
            combined={k:x for k,x in combined.items() if x>1e-12};need(1<=len(combined)<=8,'Transferred vertex has unsupported skin influence count')
            total=sum(combined.values());out['weights'].append({k:val/total for k,val in sorted(combined.items())})
        need(set().union(*(set(w) for w in out['weights']))==set().union(*(set(w) for w in attrs['weights'])),'Retopology discarded a source skin influence; explicitly review bone coverage')
    for key in ('shapes','regions'):
        if key in attrs:
            out[key]={}
            for name,values in attrs[key].items():
                a=np.asarray(values,float)[idx];out[key][name]=quantize(np.sum(a*(weights[:,:,None] if key=='shapes' else weights),axis=1))
    policy=spec.get('uv_policy','authored');need(policy in ('authored','interpolate'),'Unknown UV transfer policy')
    if policy=='interpolate':
        need('correspondence' in spec,'UV interpolation requires explicit reviewed correspondence to avoid seam ambiguity');need(source['uvs'] is not None,'Source has no portable UVs');need(target['uvs'] is None,'Do not overwrite authored target UVs');target['uvs']=quantize(np.sum(np.asarray(source['uvs'])[idx]*weights[:,:,None],axis=1))
    elif source['uvs'] is not None:need(target['uvs'] is not None,'Provide a reviewed target UV unwrap or explicit UV transfer correspondence')
    out=validate_attributes(out,len(p));mapping=[{'triangle':int(i),'barycentric':quantize(w)} for i,w in zip(ids,weights)]
    return {'geometry':geometry(target),'attributes':out,'correspondence':mapping,'evidence':{'schema':'studio-topology-transfer-result/v1','recipe_sha256':token(spec),'source_sha256':token(source),'target_sha256':token(target),'attributes_sha256':token(out),'correspondence_sha256':token(mapping),'maximum_surface_distance':float(distance.max()),'uv_policy':policy,'requires_native_pose_and_uv_review':True}}
