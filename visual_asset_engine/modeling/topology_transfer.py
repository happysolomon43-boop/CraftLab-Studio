"""Reconstruct portable attributes after an authored remesh or retopology.
Barycentric correspondence is verified against source surfaces and a distance bound.
This does not create the target topology, certify a UV unwrap, or transfer controls.
"""
import numpy as np
from visual_asset_engine.modeling.sculpt_pipeline.foundation import fields, need, number, validate_attributes, quantize
from visual_asset_engine.modeling.sculpt_pipeline.native_edit import geometry
from studio_core.types import token
from rigging_engine.surface_index import TriangleIndex


class CorrespondenceError(ValueError):
    """The target cannot be matched to the source surface within the authorized bound."""


NORMAL_CONE = 0.5    # cosine: matched faces must lie within 60 degrees of the target


def _matchable(points,triangles,target_faces,spec):
    """Restrict matches to the same part and layer, facing the same way.

    Without this a point on one side of a thin shell, or on a sleeve, can bind to
    the opposite side or the torso underneath.
    """
    face=np.cross(triangles[:,1]-triangles[:,0],triangles[:,2]-triangles[:,0])
    # A sliver has no trustworthy facing, so the cone does not constrain it.
    longest=np.max(np.sum((triangles-np.roll(triangles,1,axis=1))**2,axis=2),axis=1)
    sliver=np.linalg.norm(face,axis=1)<=1e-6*longest
    face=face/np.maximum(np.linalg.norm(face,axis=1,keepdims=True),1e-30)
    corners=points[target_faces];weighted=np.cross(corners[:,1]-corners[:,0],corners[:,2]-corners[:,0])
    normals=np.zeros_like(points)
    for k in range(3):np.add.at(normals,target_faces[:,k],weighted)
    length=np.linalg.norm(normals,axis=1,keepdims=True)
    normals=np.divide(normals,length,out=np.zeros_like(normals),where=length>1e-30)
    tags=None
    if 'source_face_tags' in spec:
        source,target=spec['source_face_tags'],spec['target_vertex_tags']
        need(isinstance(source,list) and len(source)==len(triangles) and isinstance(target,list) and len(target)==len(points) and all(isinstance(t,str) and t for t in source+target),'One part:layer tag per source face and target vertex')
        tags=(np.asarray(source),np.asarray(target))

    flat=np.linalg.norm(normals,axis=1)==0

    def allowed(point,triangle):
        mask=(np.sum(normals[point]*face[triangle],axis=1)>=NORMAL_CONE)|flat[point]|sliver[triangle]
        if tags is not None:mask&=tags[1][point]==tags[0][triangle]
        return mask
    return allowed


def transfer(spec):
    fields(spec,('schema','source','attributes','target','maximum_distance'),('correspondence','uv_policy','source_face_tags','target_vertex_tags'))
    need(spec['schema']=='studio-topology-transfer/v1','Invalid topology transfer schema')
    source=geometry(spec['source']);target=geometry(spec['target']);attrs=validate_attributes(spec['attributes'],len(source['vertices']));maximum=number(spec['maximum_distance'],1e-8,10)
    p=np.asarray(target['vertices'],float);v=np.asarray(source['vertices'],float);faces=np.asarray(source['faces']);tri=v[faces]
    tagged=[k for k in ('source_face_tags','target_vertex_tags') if k in spec]
    need(len(tagged)!=1 and not (tagged and 'correspondence' in spec),'Part tags need both sides and apply to automatic matching only')
    if 'correspondence' in spec:
        rows=spec['correspondence'];need(isinstance(rows,list) and len(rows)==len(p),'Correspondence must cover every target vertex')
        ids=[];weights=[]
        for row in rows:
            fields(row,('triangle','barycentric'));i=row['triangle'];need(type(i)is int and 0<=i<len(tri),'Invalid source triangle')
            w=row['barycentric'];need(isinstance(w,list) and len(w)==3,'Expected barycentric triple');w=[number(x,0,1) for x in w];need(abs(sum(w)-1)<=1e-7,'Barycentric weights must sum to one');ids.append(i);weights.append(w)
        ids=np.asarray(ids);weights=np.asarray(weights);q=np.sum(tri[ids]*weights[:,:,None],axis=1)
    else:
        index=TriangleIndex(tri);allowed=_matchable(p,tri,np.asarray(target['faces']),spec)
        q,ids=index.nearest(p,radius=maximum+1e-9,allowed=allowed)
        missing=np.flatnonzero(ids<0)
        if len(missing):
            # Say which rule failed: nothing eligible at all, or only too far away.
            sample=missing[:32]
            _,anywhere=index.nearest(p[sample],allowed=lambda point,triangle:allowed(sample[point],triangle))
            if (anywhere<0).any():raise CorrespondenceError(f'{len(missing)} target vertices have no source face with a matching part and facing')
            raise CorrespondenceError('Target exceeds authorized surface correspondence distance')
        a,b,c=np.moveaxis(tri[ids],1,0);ab=b-a;ac=c-a;d=q-a;aa=np.sum(ab*ab,axis=1);bb=np.sum(ab*ac,axis=1);cc=np.sum(ac*ac,axis=1);ad=np.sum(ab*d,axis=1);cd=np.sum(ac*d,axis=1);den=np.sum(np.cross(ab,ac)**2,axis=1);s=(cc*ad-bb*cd)/den;t=(aa*cd-bb*ad)/den;weights=np.clip(np.stack([1-s-t,s,t],axis=1),0,1);weights/=weights.sum(axis=1)[:,None]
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
