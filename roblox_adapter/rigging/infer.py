"""Infer a rigid segmented humanoid rig from an upright symmetric T-pose mesh.

Only fifteen disconnected body segments are accepted. This does not infer anatomy
from arbitrary continuous meshes or automatically decide front orientation.
"""
import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components
from rigging_engine.weights import recipe


def infer(doc):
    if not isinstance(doc,dict) or set(doc)-{'vertices','faces'}:raise ValueError('Expected triangulated mesh only')
    v=np.asarray(doc['vertices'],float);f=np.asarray(doc['faces'])
    if v.ndim!=2 or v.shape[1]!=3 or not 45<=len(v)<=300000 or not np.isfinite(v).all() or f.ndim!=2 or f.shape[1]!=3 or not np.issubdtype(f.dtype,np.integer) or not 15<=len(f)<=600000 or f.min()<0 or f.max()>=len(v):raise ValueError('Invalid segmented humanoid mesh')
    if np.any(np.linalg.norm(np.cross(v[f[:,1]]-v[f[:,0]],v[f[:,2]]-v[f[:,0]]),axis=1)<1e-12):raise ValueError('Degenerate humanoid triangles')
    e=np.concatenate([f[:,[0,1]],f[:,[1,2]],f[:,[2,0]]]);n,labels=connected_components(coo_matrix((np.ones(len(e)),(e[:,0],e[:,1])),shape=(len(v),len(v))).tocsr(),directed=False)
    if n!=15:raise ValueError('Require exactly fifteen disconnected body segments (weld each component internally)')
    lo=np.array([v[labels==i].min(0) for i in range(n)]);hi=np.array([v[labels==i].max(0) for i in range(n)]);c=(lo+hi)/2;sz=hi-lo
    bounds=v.max(0)-v.min(0);width,_,height=bounds;mid=(v.max(0)[0]+v.min(0)[0])/2
    if height<=0 or not .6<=width/height<=2.4 or np.any(sz<=1e-5):raise ValueError('Require three-dimensional upright humanoid proportions')
    dx=c[:,0]-mid;central=np.argsort(abs(dx))[:3];central=central[np.argsort(c[central,2])];lower,upper,head=map(int,central)
    if max(abs(dx[central]))>width*.04 or min(np.diff(c[central,2]))<height*.045:raise ValueError('Ambiguous central body segments')
    rest=set(range(n))-set(central);side={};components={'lower_torso':lower,'upper_torso':upper,'head':head}
    for name,sign in [('right',1),('left',-1)]:
        ids=[i for i in rest if sign*dx[i]>width*.035]
        if len(ids)!=6:raise ValueError('Require six distinct components on each side')
        ids.sort(key=lambda i:c[i,2]);legs=ids[:3];arms=sorted(ids[3:],key=lambda i:abs(dx[i]));foot,shin,thigh=legs;arm,fore,hand=arms
        if max(c[legs,2])>=c[lower,2] or min(c[arms,2])<c[upper,2]-height*.12 or np.ptp(c[arms,2])>height*.1 or min(np.diff(abs(dx[arms])))<width*.035 or min(np.diff(c[legs,2]))<height*.035:raise ValueError('Mesh is not a separable horizontal-arm T-pose')
        side[name]=[arm,fore,hand,thigh,shin,foot]
        for suffix,i in zip(('upper_arm','lower_arm','hand','upper_leg','lower_leg','foot'),side[name]):components[f'{name}_{suffix}']=i
    # Bilateral consistency rejects asymmetrical accessories and ambiguous partitions.
    for a,b in zip(side['right'],side['left']):
        if abs(dx[a]+dx[b])>width*.06 or abs(c[a,2]-c[b,2])>height*.06 or np.max(abs(sz[a]-sz[b]))>height*.09:raise ValueError('Asymmetric body segment candidate; use explicit rig mapping')
    joints={};bones=[]
    def point(name,p):joints[name]=np.asarray(p,float).tolist()
    def bone(name,a,b,parent):bones.append({'name':name,'from':a,'to':b,'parent':parent})
    def seam(a,b,axis,sign):
        p=(c[a]+c[b])/2;p[axis]=((hi[a,axis]+lo[b,axis]) if sign>0 else (lo[a,axis]+hi[b,axis]))/2;return p
    pelvis=c[lower].copy();pelvis[2]=lo[lower,2];point('pelvis',pelvis);point('spine',seam(lower,upper,2,1));point('neck',seam(upper,head,2,1));top=c[head].copy();top[2]=hi[head,2];point('head_top',top)
    bone('lower_torso','pelvis','spine',None);bone('upper_torso','spine','neck','lower_torso');bone('head','neck','head_top','upper_torso')
    for name,sign in [('right',1),('left',-1)]:
        arm,fore,hand,thigh,shin,foot=side[name];p=name+'_'
        a=c[arm].copy();a[0]=(lo if sign>0 else hi)[arm,0];point(p+'shoulder',a);point(p+'elbow',seam(arm,fore,0,sign));point(p+'wrist',seam(fore,hand,0,sign));tip=c[hand].copy();tip[0]=(hi if sign>0 else lo)[hand,0];point(p+'hand_tip',tip)
        hip=c[thigh].copy();hip[2]=hi[thigh,2];point(p+'hip',hip);point(p+'knee',seam(thigh,shin,2,-1));point(p+'ankle',seam(shin,foot,2,-1));tip=c[foot].copy();tip[1]=hi[foot,1];point(p+'toe',tip)
        for suffix,a,b,parent in [('upper_arm','shoulder','elbow','upper_torso'),('lower_arm','elbow','wrist',p+'upper_arm'),('hand','wrist','hand_tip',p+'lower_arm'),('upper_leg','hip','knee','lower_torso'),('lower_leg','knee','ankle',p+'upper_leg'),('foot','ankle','toe',p+'lower_leg')]:bone(p+suffix,p+a,p+b,parent)
    inverse={i:name for name,i in components.items()};out={'vertices':v.tolist(),'faces':f.tolist(),'joints':joints,'bones':bones,'rigid_parts':[inverse[int(i)] for i in labels]};recipe(out)
    return out,{'schema':'segmented-rig-inference/v1','components':{name:{'vertices':int((labels==i).sum()),'bounds':[lo[i].tolist(),hi[i].tolist()]} for name,i in components.items()},'requires_review':True,'limits':'Fifteen disconnected symmetric rigid T-pose segments, XYZ Z-up, +X character right, +Y forward. Inferred seam joints; not continuous-skin anatomical inference or automatic front detection.'}
