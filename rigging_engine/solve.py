"""Calibrated landmark reconstruction and explicit skeletal retargeting.
Coordinate convention: right-handed world XYZ, Z up; source points in studs.
"""
import math
import numpy as np
from scipy.spatial.transform import Rotation
from studio_core.types import rotation_between as _rotation_between, xzy


def rotation_between(a,b):return np.asarray(_rotation_between(a,b))


def array(x,shape,label):
    a=np.asarray(x,dtype=float)
    if a.shape!=shape or not np.isfinite(a).all():raise ValueError('Invalid '+label)
    return a


def unit(v):
    n=np.linalg.norm(v)
    if n<1e-8:raise ValueError('Degenerate joint direction')
    return v/n


def triangulate(projections, observations, max_error=3.,min_confidence=.5):
    """Weighted DLT with reprojection and cheirality rejection. Pixel coordinates."""
    rows=[];used=[]
    for camera,obs in observations.items():
        if camera not in projections:raise ValueError('Unknown calibrated camera')
        x,y,c=array(obs,(3,),'observation')
        if not 0<=c<=1:raise ValueError('Invalid confidence')
        if c<min_confidence:continue
        p=array(projections[camera],(3,4),'projection')
        rows.extend([math.sqrt(c)*(x*p[2]-p[0]),math.sqrt(c)*(y*p[2]-p[1])]);used.append((p,x,y))
    if len(used)<2:raise ValueError('Need two confident calibrated views')
    _,s,v=np.linalg.svd(np.asarray(rows));h=v[-1]
    if s[-2]<1e-8 or abs(h[3])<1e-8:raise ValueError('Degenerate camera geometry')
    point=h[:3]/h[3];errors=[]
    for p,x,y in used:
        q=p@np.r_[point,1.]
        if q[2]<=1e-8:raise ValueError('Triangulated point behind camera')
        errors.append(float(np.linalg.norm(q[:2]/q[2]-[x,y])))
    if max(errors)>max_error:raise ValueError('Landmark reprojection exceeds tolerance')
    return point.tolist(),max(errors)


def frames_from_views(doc):
    cameras=doc['cameras'];out=[];last=-1
    for f in doc['frames']:
        t=f['time']
        if not isinstance(t,(int,float)) or not math.isfinite(t) or t<=last:raise ValueError('Frame times must increase')
        last=t;points={};errors={};rejected={}
        for joint,observations in f['joints'].items():
            try:points[joint],errors[joint]=triangulate(cameras,observations,doc.get('max_error',3.),doc.get('min_confidence',.5))
            except ValueError as e:rejected[joint]=str(e)
        out.append({'time':t,'joints':points,'reprojection_px':errors,'rejected':rejected})
    if len(out)<2:raise ValueError('Need at least two landmark frames')
    return {'schema':'world-landmarks/v1','frames':out,'coordinate_system':'XYZ_Z_UP','source':'calibrated_multiview_dlt'}


def retarget(doc,rig):
    """Direction-based retarget with explicit parent graph/rest orientations.
    Bone rest matrices are common armature-space rotations, column Y is longitudinal.
    Output quaternion deltas relative to rest local orientation; twist is minimal.
    """
    bones=rig['bones'];names=set();rest={}
    for b in bones:
        name=b['name'];parent=b.get('parent')
        if not isinstance(name,str) or not name or name in names or (parent is not None and parent not in names):raise ValueError('Bones must be unique and parent-first')
        r=array(b['rest_rotation'],(3,3),'rest rotation')
        if not np.allclose(r.T@r,np.eye(3),atol=1e-5) or not np.isclose(np.linalg.det(r),1,atol=1e-5):raise ValueError('Rest rotation must be proper orthonormal')
        names.add(name);rest[name]=r
    if not names:raise ValueError('Empty rig')
    out=[];previous={};last=-1
    for f in doc['frames']:
        t=f['time'];j=f['joints'];world={};rot={};missing=[]
        if not math.isfinite(t) or t<=last:raise ValueError('Frame times must increase')
        last=t
        for b in bones:
            n=b['name'];p=b.get('parent');a,z=b['from'],b['to'];R=rest[n]
            if a not in j or z not in j or (p and p in missing):missing.append(n);continue
            P=world[p] if p else np.eye(3);PR=rest[p] if p else np.eye(3)
            local_rest=PR.T@R;base=P@local_rest
            direction=unit(array(j[z],(3,),z)-array(j[a],(3,),a));target=rotation_between(base[:,1],direction)@base
            delta=local_rest.T@P.T@target;q=Rotation.from_matrix(delta).as_quat();q=np.r_[q[3],q[:3]]
            if n in previous and q@previous[n]<0:q=-q
            previous[n]=q;world[n]=target;rot[n]=q.tolist()
        out.append({'time':t,'rotation_quaternions':rot,'missing_bones':missing})
    if len(out)<2:raise ValueError('Need at least two frames')
    return {'schema':'skeletal-action/v1','frames':out,'bone_names':[b['name'] for b in bones],'rig':rig,'limits':'Direction-only; no inferred axial twist, root translation or skin binding. Missing bones are not invented.'}


def two_bone_ik(root,target,pole,lengths):
    """Analytic elbow/knee position; explicit reachable flag for clamped target."""
    r=array(root,(3,),'root');t=array(target,(3,),'target');p=array(pole,(3,),'pole');a,b=array(lengths,(2,),'lengths')
    if min(a,b)<=0:raise ValueError('Bone lengths must be positive')
    d=np.linalg.norm(t-r);axis=unit(t-r);plane=unit((p-r)-np.dot(p-r,axis)*axis)
    dist=float(np.clip(d,abs(a-b)+1e-8,a+b-1e-8));along=(a*a-b*b+dist*dist)/(2*dist);height=math.sqrt(max(0,a*a-along*along));joint=r+axis*along+plane*height
    return {'joint':joint.tolist(),'end':(r+axis*dist).tolist(),'reachable':abs(d-dist)<1e-6}
