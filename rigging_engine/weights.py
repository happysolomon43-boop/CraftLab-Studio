"""Generate normalized proximity skin weights from an explicit anatomical joint graph."""
import numpy as np


def generate(vertices, bones, max_influences=4, power=2., epsilon=.001):
    v=np.asarray(vertices,float)
    if v.ndim!=2 or v.shape[1]!=3 or not 1<=len(v)<=300000 or not np.isfinite(v).all() or not 1<=len(bones)<=128 or type(max_influences) is not int or not 1<=max_influences<=8 or not 1<=power<=8 or not 0<epsilon<=1:raise ValueError('Invalid skinning parameters')
    names=[];segments=[]
    for b in bones:
        name=b['name'];a=np.asarray(b['head'],float);z=np.asarray(b['tail'],float);parent=b.get('parent')
        if not isinstance(name,str) or not name or name in names or parent is not None and parent not in names or a.shape!=(3,) or z.shape!=(3,) or not np.isfinite(np.r_[a,z]).all() or np.linalg.norm(z-a)<epsilon:raise ValueError('Invalid parent-first skeletal segment')
        names.append(name);segments.append((a,z))
    rows=[];k=min(max_influences,len(names))
    for start in range(0,len(v),4096):
        points=v[start:start+4096];ds=[]
        for a,z in segments:
            d=z-a;q=np.clip((points-a)@d/(d@d),0,1);ds.append(np.linalg.norm(points-a-q[:,None]*d,axis=1))
        dist=np.asarray(ds).T;ix=np.argsort(dist,axis=1,kind='stable')[:,:k];w=(np.take_along_axis(dist,ix,axis=1)+epsilon)**(-power);w/=w.sum(axis=1,keepdims=True)
        rows.extend([{names[j]:float(x) for j,x in zip(ii,ww)} for ii,ww in zip(ix,w)])
    return {'schema':'proximity-skin/v1','bones':bones,'weights':rows,'requires_review':True,'limits':'Distance-based weights from authored bones; inspect topology, joint bending, garment fit and weight leakage.'}


def recipe(doc, max_influences=4):
    """Build bone endpoints from named rest landmarks, with triangulated mesh validation."""
    v=np.asarray(doc['vertices'],float);f=np.asarray(doc['faces'])
    if f.ndim!=2 or f.shape[1]!=3 or not np.issubdtype(f.dtype,np.integer) or not 1<=len(f)<=600000 or f.min()<0 or f.max()>=len(v) or np.any(f[:,0]==f[:,1]) or np.any(f[:,1]==f[:,2]) or np.any(f[:,0]==f[:,2]):raise ValueError('Require indexed triangles')
    joints=doc['joints'];bones=[]
    for b in doc['bones']:
        if b['from'] not in joints or b['to'] not in joints:raise ValueError('Missing authored joint landmark')
        bones.append({**b,'head':joints[b['from']],'tail':joints[b['to']]})
    r=generate(v,bones,max_influences)
    if 'rigid_parts' in doc:
        parts=doc['rigid_parts'];names={b['name'] for b in bones}
        if not isinstance(parts,list) or len(parts)!=len(v) or any(not isinstance(n,str) or n not in names for n in parts):raise ValueError('Invalid rigid part assignment')
        if any(len({parts[int(i)] for i in face})!=1 for face in f):raise ValueError('Rigid part triangle spans multiple bones')
        r['weights']=[{n:1.} for n in parts];r['schema']='rigid-segment-skin/v1';r['limits']='Explicit rigid part skinning; review joints and segment clearance.'
    if np.any(np.linalg.norm(np.cross(v[f[:,1]]-v[f[:,0]],v[f[:,2]]-v[f[:,0]]),axis=1)<1e-12):raise ValueError('Degenerate triangle')
    return {**r,'vertices':v.tolist(),'faces':f.tolist()}
