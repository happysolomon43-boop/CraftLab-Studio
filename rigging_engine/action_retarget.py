"""Rest-aware skeletal action retargeting with explicit semantic correspondence.

The output is the existing skeletal-action/v1 format; it is not a new rig
registry. Source/target rest matrices are armature-space XYZ rotations.
Unmapped target bones have an explicit rest policy; source shape tracks must
be mapped or explicitly excluded. No inferred translation or IK guarantees.
"""
import copy
import math
import numpy as np
from scipy.spatial.transform import Rotation
from .native_armature import validate_action
from reference_engine.common import read,write,digest
from fabrication_engine.contracts import require,fields,number,vector,text
from director_engine.creative.contracts import token

def proper(v,label):
    R=np.asarray(v,dtype=float)
    require(R.shape==(3,3) and np.isfinite(R).all() and np.allclose(R.T@R,np.eye(3),atol=1e-6,rtol=0) and abs(np.linalg.det(R)-1)<=1e-6,'Invalid proper rotation: '+label)
    return R

def skeleton(rig):
    require(isinstance(rig,dict) and isinstance(rig.get('bones'),list) and 1<=len(rig['bones'])<=256,'Invalid target skeleton')
    rest={};parents={}
    for b in rig['bones']:
        n=b['name'];par=b.get('parent')
        require(isinstance(n,str) and n and n not in rest and (par is None or par in rest),'Skeleton must be unique and parent first')
        rest[n]=proper(b['rest_rotation'],n);parents[n]=par
    return rest,parents

def _matrix(q):return Rotation.from_quat([q[1],q[2],q[3],q[0]]).as_matrix()
def _quat(R):
    q=Rotation.from_matrix(R).as_quat();return np.array([q[3],q[0],q[1],q[2]])

def worlds(rotations,rest,parents):
    result={}
    for n,R in rest.items():
        par=parents[n]
        result[n]=(result[par]@rest[par].T if par else np.eye(3))@R@_matrix(rotations[n])
    return result

def transfer(source,target,mapping):
    validate_action(source);S,sp=skeleton(source['rig']);T,tp=skeleton(target)
    fields(mapping,('basis','bones','unmapped','shape_tracks','excluded_shapes'),('root_motion',),label='retarget mapping')
    C=proper(mapping['basis'],'source-to-target basis')
    rows=mapping['bones'];unmapped=mapping['unmapped']
    require(isinstance(rows,dict) and rows and isinstance(unmapped,dict) and not set(rows)&set(unmapped) and set(rows)|set(unmapped)==set(T),'Every target bone needs explicit correspondence or rest policy')
    used=set()
    for n,row in rows.items():
        fields(row,('source','mode'),('correction',),'bone correspondence')
        require(row['source'] in S and row['source'] not in used,'Source bone must map to at most one target bone')
        used.add(row['source']);require(row['mode'] in ('global_delta','local_delta'),'Unknown rotation transfer mode')
        if 'correction' in row:proper(row['correction'],n+' correction')
    for n,r in unmapped.items():text(r,'Unmapped target bone rest rationale',512)
    old_shapes={(s['object'],s['shape']):s for s in source.get('shape_tracks',[])}
    shapes=[];handled=set();target_shapes=set()
    require(isinstance(mapping['shape_tracks'],list) and isinstance(mapping['excluded_shapes'],list),'Shape mapping must be explicit')
    for row in mapping['shape_tracks']:
        fields(row,('source_object','source_shape','target_object','target_shape'),label='shape correspondence')
        key=(row['source_object'],row['source_shape']);dest=(row['target_object'],row['target_shape'])
        require(key in old_shapes and key not in handled and dest not in target_shapes and all(isinstance(x,str) and x for x in dest),'Invalid shape correspondence')
        handled.add(key);target_shapes.add(dest);shapes.append({'object':dest[0],'shape':dest[1],'keys':copy.deepcopy(old_shapes[key]['keys'])})
    for row in mapping['excluded_shapes']:
        fields(row,('object','shape','reason'),label='excluded shape')
        key=(row['object'],row['shape']);require(key in old_shapes and key not in handled,'Unknown or repeated excluded shape')
        text(row['reason'],'Shape exclusion reason',512);handled.add(key)
    require(handled==set(old_shapes),'Unmapped source facial tracks require explicit exclusion')
    out=[];prev={};max_residual=0.;max_pose_delta=0.
    for frame in source['frames']:
        src=worlds(frame['rotation_quaternions'],S,sp);dst={};rots={}
        for n,R in T.items():
            par=tp[n];base=(dst[par]@T[par].T if par else np.eye(3))@R
            row=rows.get(n)
            if row:
                sn=row['source'];cor=proper(row.get('correction',np.eye(3).tolist()),n+' correction')
                if row['mode']=='global_delta':
                    # Compare relative motion in common armature axes, not
                    # the absolute source rest orientation or source bone length.
                    D=C@src[sn]@S[sn].T@C.T;goal=D@R
                    local=base.T@goal;local=cor@local@cor.T
                else:
                    local=cor@_matrix(frame['rotation_quaternions'][sn])@cor.T
            else:local=np.eye(3)
            q=_quat(local)
            if n in prev and np.dot(q,prev[n])<0:q=-q
            prev[n]=q;rots[n]=q.tolist();dst[n]=base@_matrix(q)
            residual=float(np.max(np.abs(dst[n]-base@local)))
            max_residual=max(max_residual,residual);max_pose_delta=max(max_pose_delta,float(Rotation.from_matrix(dst[n]@R.T).magnitude()))
        out.append({'time':frame['time'],'rotation_quaternions':rots,'missing_bones':[]})
    action={'schema':'skeletal-action/v1','rig':copy.deepcopy(target),'bone_names':list(T),'frames':out}
    if shapes:action['shape_tracks']=shapes
    if 'root_motion' in source:
        require('root_motion' in mapping,'Source root motion requires explicit transfer mapping')
        r=fields(mapping['root_motion'],('target_bone','scale'),label='root motion correspondence')
        n=r['target_bone'];require(n in rows and tp[n] is None and rows[n]['source']==source['root_motion']['bone'],'Root motion must map the explicit source root to a target root')
        scale=number(r['scale'],.000001,1000,'root displacement scale')
        action['root_motion']={'bone':n,'space':'armature_rest_delta','keys':[[t,(scale*C@np.asarray(v,dtype=float)).tolist()] for t,v in source['root_motion']['keys']]}
    else:require('root_motion' not in mapping,'Root motion mapping has no source translation')
    validate_action(action)
    require(max_residual<1e-5,'Retargeted pose does not reproduce computed rotations')
    return action,{'schema':'studio-action-retarget/v1','source_action_sha256':token(source),'target_rig_sha256':token(target),'mapping_sha256':token(mapping),'action_sha256':token(action),'mapped_bones':len(rows),'rest_bones':len(unmapped),'frames':len(out),'maximum_rotation_matrix_residual':max_residual,'maximum_pose_delta_radians':max_pose_delta,'production_approved':False,'scope':'Rest-aware rotation and explicit root-displacement transfer; reach and contact require their own native evidence'}

def run(source,target,mapping,output):
    """Publish action/receipt pair atomically without replacing any existing file."""
    import os,tempfile
    from pathlib import Path
    inputs=[Path(p).resolve(strict=True) for p in (source,target,mapping)];before=[digest(p) for p in inputs]
    action,report=transfer(*(read(p) for p in inputs));dest=Path(output).resolve();side=dest.with_suffix('.receipt.json')
    require(dest.suffix.lower()=='.json' and dest!=side and not dest.exists() and not side.exists() and dest not in inputs and side not in inputs,'Choose a fresh action JSON')
    dest.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.retarget-',dir=dest.parent) as temp:
        a=Path(temp)/'action.json';r=Path(temp)/'receipt.json';write(a,action)
        report.update(source_files=before,output_sha256=digest(a));write(r,report)
        require([digest(p) for p in inputs]==before,'Retarget input changed')
        linked=[]
        try:
            os.link(a,dest);linked.append(dest);os.link(r,side);linked.append(side)
        except BaseException:
            for p in linked:p.unlink(missing_ok=True)
            raise
    return {'output':str(dest),'receipt':str(side),**report}
