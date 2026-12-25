"""Apply an exact skeletal action to a verified native armature."""
import math

def apply(arm,doc,fps):
    from mathutils import Quaternion,Vector
    from .native_armature import validate_action
    from visual_asset_engine.construction.native_publication import curves
    validate_action(doc)
    if not math.isfinite(fps) or fps<=0:raise ValueError('Invalid action frame rate')
    if not {b['name'] for b in doc['rig']['bones']}<=set(arm.data.bones.keys()):raise ValueError('Native armature bone membership differs')
    for b in doc['rig']['bones']:
        bone=arm.data.bones[b['name']];R=bone.matrix_local.to_3x3().normalized()
        if (bone.parent.name if bone.parent else None)!=b.get('parent') or max(abs(R[i][j]-b['rest_rotation'][i][j]) for i in range(3) for j in range(3))>1e-4:raise ValueError('Native armature rest mapping differs')
    if any(b.constraints for b in arm.pose.bones):raise ValueError('Bake or remove source bone constraints before applying action')
    arm.animation_data_clear()
    for b in arm.pose.bones:b.matrix_basis.identity()
    for f in doc['frames']:
        for name,q in f['rotation_quaternions'].items():
            bone=arm.pose.bones[name];bone.rotation_mode='QUATERNION';bone.rotation_quaternion=Quaternion(q);bone.keyframe_insert('rotation_quaternion',frame=1+f['time']*fps,group=name)
    if 'root_motion' in doc:
        track=doc['root_motion'];bone=arm.pose.bones[track['bone']]
        inv=bone.bone.matrix_local.to_3x3().normalized().transposed()
        for t,delta in track['keys']:
            bone.location=inv@Vector(delta);bone.keyframe_insert('location',frame=1+t*fps,group=bone.name)
    for curve in curves(arm.animation_data.action):
        for k in curve.keyframe_points:k.interpolation='LINEAR'
    return arm.animation_data.action

def verify_root_motion(bpy,scene,arm,doc,fps,tolerance=.0001):
    """Measure the actual pose-bone head displacement, not keyframe labels."""
    from mathutils import Vector
    if 'root_motion' not in doc:return None
    row=doc['root_motion'];bone=arm.data.bones[row['bone']];rest=bone.head_local.copy();samples=[];maximum=0.
    frame,sub=scene.frame_current,scene.frame_subframe
    try:
        for t,delta in row['keys']:
            f=1+t*fps;whole=math.floor(f);scene.frame_set(whole,subframe=f-whole);bpy.context.view_layer.update()
            ev=arm.evaluated_get(bpy.context.evaluated_depsgraph_get());actual=ev.pose.bones[bone.name].head-rest;error=(actual-Vector(delta)).length
            if error>tolerance:raise ValueError('Native root displacement differs from authored action')
            maximum=max(maximum,error);samples.append({'time':t,'delta':list(actual),'residual':error})
    finally:scene.frame_set(frame,subframe=sub);bpy.context.view_layer.update()
    return {'bone':bone.name,'samples':samples,'maximum_residual':maximum}
