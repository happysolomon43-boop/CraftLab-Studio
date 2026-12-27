"""Bind local unrigged rest surfaces to an explicitly authored skeleton.

Blender automatic heat weights are supported as an initial candidate, not a
semantic skeleton solver. Explicit weights are also supported. No existing rig
is removed or guessed. Native evaluated pose evidence is required.
"""
import math
from studio_core.types import token
from visual_asset_engine.modeling.sculpt_pipeline.foundation import fields, need, number
from visual_asset_engine.modeling.sculpt_pipeline.recipe import vector
from rigging_engine.foundation_native import capture
from rigging_engine.native_reconstruction import evaluated


def validate(spec):
    fields(spec,('schema','source_sha256','mesh','geometry_sha256','bones','weight_method','poses'),('weights','parts'))
    need(spec['schema']=='studio-native-rebind/v1','Invalid native rig recipe')
    for k in ('source_sha256','geometry_sha256'):need(isinstance(spec[k],str) and len(spec[k])==64 and all(c in '0123456789abcdef' for c in spec[k]),'Exact source identity required')
    need(isinstance(spec['mesh'],str) and spec['mesh'],'Select explicit native mesh')
    bones=spec['bones'];need(isinstance(bones,list) and 1<=len(bones)<=128,'Invalid native bone budget');names=set();roots=0
    for b in bones:
        fields(b,('name','parent','head','tail'),('roll',));name=b['name'];need(isinstance(name,str) and 0<len(name.encode())<=63 and name not in names,'Invalid native bone name');need(b['parent'] is None or b['parent'] in names,'Parent must precede child');roots+=b['parent'] is None
        need(math.dist(vector(b['head']),vector(b['tail']))>1e-5,'Zero-length native bone');number(b.get('roll',0),-math.tau,math.tau);names.add(name)
    need(roots==1,'Require one explicit skeletal root')
    def skin(row,primary=False):
        method=row['weight_method'];need(method in (('heat','explicit') if primary else ('heat','explicit','rigid')) and ('weights' in row)==(method=='explicit') and ('bone' in row)==(method=='rigid'),'Select heat, explicit current-topology weights, or a named rigid bone for an accessory')
        if method=='rigid':need(row['bone'] in names,'Rigid accessory requires an authored bone')
        if method=='explicit':
            w=row['weights'];need(isinstance(w,list) and 3<=len(w)<=200000,'Invalid native weights')
            for r in w:need(isinstance(r,dict) and 1<=len(r)<=8 and set(r)<=names and all(type(x) in (int,float) and math.isfinite(x) and 0<x<=1 for x in r.values()) and abs(sum(r.values())-1)<=1e-6,'Explicit skin weights must be normalized known-bone weights')
    skin(spec,True)
    parts=spec.get('parts',[]);need(isinstance(parts,list) and len(parts)<=32,'Native rig assembly supports at most 32 additional meshes');selected={spec['mesh']}
    for row in parts:
        fields(row,('mesh','geometry_sha256','weight_method'),('weights','bone'))
        n=row['mesh'];h=row['geometry_sha256'];need(isinstance(n,str) and n and n not in selected and isinstance(h,str) and len(h)==64 and all(c in '0123456789abcdef' for c in h),'Each assembly mesh requires distinct exact geometry identity');selected.add(n);skin(row)
    poses=spec['poses'];need(isinstance(poses,list) and 2<=len(poses)<=24,'Require multiple authored native poses');last=-1
    for p in poses:
        fields(p,('frame','rotations'));need(type(p['frame'])is int and last<p['frame']<=100000 and p['frame']>=0,'Invalid native pose clock');last=p['frame'];need(isinstance(p['rotations'],dict) and set(p['rotations'])==names,'Pose must cover the authored skeleton')
        for q in p['rotations'].values():need(isinstance(q,list) and len(q)==4 and all(type(x) in (int,float) and math.isfinite(x) for x in q) and abs(sum(x*x for x in q)-1)<=1e-5,'Expected normalized native quaternion')
    need(any(p['rotations']!=poses[0]['rotations'] for p in poses[1:]),'Authored poses must differ')
    return spec


def bind(bpy,obj,spec):
    validate(spec)
    rows=[spec,*spec.get('parts',[])];selected={obj.name:obj};need(obj.name==spec['mesh'],'Primary mesh differs from recipe')
    for row in rows[1:]:
        part=bpy.context.scene.objects.get(row['mesh']);need(part is not None and part.type=='MESH','Assembly mesh absent: '+row['mesh']);selected[part.name]=part
    before={}
    from visual_asset_engine.modeling.sculpt_pipeline.native_edit import geometry
    for row in rows:
        part=selected[row['mesh']];snap=capture(part);before[part.name]=snap
        need(snap['geometry_sha256']==row['geometry_sha256'],'Native rest mesh changed: '+part.name)
        need(part.library is None and part.data.library is None and part.mode=='OBJECT' and part.parent is None and not part.constraints and not part.animation_data and not part.modifiers and not part.vertex_groups,'Use isolated unrigged rest meshes; existing rigs require explicit migration: '+part.name)
        need(part.data.users==1 and part.matrix_world.to_3x3().determinant()>0,'Require unique meshes and positive transforms')
        keys=part.data.shape_keys
        need(keys is None or (keys.use_relative and not keys.animation_data and all(0<=k.value<=1 and not k.mute for k in keys.key_blocks if k!=keys.reference_key)),'Animated, absolute, muted or out-of-range source shapes require explicit migration')
        geometry(snap['geometry'])
        if row['weight_method']=='explicit':need(len(row['weights'])==len(part.data.vertices),'Explicit weights differ from actual topology: '+part.name)
    need(sum(len(part.data.vertices) for part in selected.values())*len(spec['bones'])<=10000000,'Native skin budget exceeded')
    name=obj.name+'__StudioRig';need(bpy.data.objects.get(name) is None,'Choose a new rig name');data=bpy.data.armatures.new(name);arm=bpy.data.objects.new(name,data);bpy.context.scene.collection.objects.link(arm);arm.matrix_world=obj.matrix_world.copy()
    for o in bpy.context.selected_objects:o.select_set(False)
    arm.select_set(True);bpy.context.view_layer.objects.active=arm;bpy.ops.object.mode_set(mode='EDIT')
    try:
        for b in spec['bones']:
            bone=data.edit_bones.new(b['name']);bone.head=b['head'];bone.tail=b['tail'];bone.roll=b.get('roll',0)
            if b['parent']:bone.parent=data.edit_bones[b['parent']]
    finally:bpy.ops.object.mode_set(mode='OBJECT')
    names={b['name'] for b in spec['bones']};covered=set()
    for row in rows:
        part=selected[row['mesh']];world=part.matrix_world.copy();method=row['weight_method']
        for o in bpy.context.selected_objects:o.select_set(False)
        if method=='heat':
            part.select_set(True);arm.select_set(True);bpy.context.view_layer.objects.active=arm
            need('FINISHED' in bpy.ops.object.parent_set(type='ARMATURE_AUTO'),'Native heat binding failed: '+part.name)
            # Normalize generated relative influences; do not invent missing weights.
            groups={g.index:g for g in part.vertex_groups}
            for vertex in part.data.vertices:
                weights={w.group:float(w.weight) for w in vertex.groups if w.weight>0}
                need(weights and all(groups[i].name in names and math.isfinite(w) for i,w in weights.items()),'Native heat binding left unsupported or unweighted vertices: '+part.name)
                total=sum(weights.values());need(total>0,'Native heat binding left an unweighted vertex')
                for i,w in weights.items():groups[i].add([vertex.index],w/total,'REPLACE')
        else:
            part.parent=arm;part.matrix_world=world
            for bone in spec['bones']:part.vertex_groups.new(name=bone['name'])
            weights=row['weights'] if method=='explicit' else [{row['bone']:1.} for _ in part.data.vertices]
            for i,w in enumerate(weights):
                for n,v in w.items():part.vertex_groups[n].add([i],v,'REPLACE')
            mod=part.modifiers.new('StudioSkin','ARMATURE');mod.object=arm
        part.matrix_world=world;bpy.context.view_layer.update();after=capture(part)
        need(len(after['armatures'])==1 and after['armatures'][0]['object']==name,'Native skin binding absent: '+part.name)
        for w in after['weights']:
            need(w and set(w)<=names and abs(sum(w.values())-1)<=1e-4,'Native binding produced an unweighted/non-normalized vertex: '+part.name);covered.update(w)
        for k in ('geometry','corner_uvs','corner_vertices','polygon_loops','shape_keys','materials','polygon_materials'):
            need(after[k]==before[part.name][k],'Native binding changed protected surface channel: '+part.name+' '+k)
    need(covered==names,'Native assembly lost a deform bone; review skeletal layout or weights')
    # Isolated collection is compatible with the existing mapped-rig registry.
    # Preserve the source scene; make the selected assembly appendable as a unit.
    collection=bpy.data.collections.new(name+'__Collection');bpy.context.scene.collection.children.link(collection)
    for o in (arm,*selected.values()):
        collection.objects.link(o)
        for old in list(o.users_collection):
            if old!=collection:old.objects.unlink(o)
    for n,part in selected.items():part['studio_rebind_part']=n
    for pose in spec['poses']:
        for n,q in pose['rotations'].items():
            bone=arm.pose.bones[n];bone.rotation_mode='QUATERNION';bone.rotation_quaternion=q;bone.keyframe_insert(data_path='rotation_quaternion',frame=pose['frame'])
    arm_action=arm.animation_data.action
    try:curves=arm_action.fcurves
    except AttributeError:curves=[fc for layer in arm_action.layers for strip in layer.strips for bag in strip.channelbags for fc in bag.fcurves]
    for fc in curves:
        for key in fc.keyframe_points:key.interpolation='LINEAR'
    frames=[p['frame'] for p in spec['poses']];results={};motion=0.
    for n,part in selected.items():
        poses=evaluated(bpy,part,frames);initial=poses[frames[0]]['vertices'];distance=max(math.dist(a,b) for f in frames[1:] for a,b in zip(initial,poses[f]['vertices']))
        need(all(poses[f]['polygons']==poses[frames[0]]['polygons'] and len(poses[f]['vertices'])==len(initial) for f in frames),'Native assembly topology changed during pose: '+n)
        motion=max(motion,distance);results[n]={'maximum_pose_displacement':distance,'pose_geometry_sha256':{str(f):token(g) for f,g in poses.items()}}
    need(motion>1e-5 and results[obj.name]['maximum_pose_displacement']>1e-5,'Native articulated deformation was not demonstrated')
    bpy.context.scene.frame_set(frames[0]);bpy.context.view_layer.update();fps=bpy.context.scene.render.fps/bpy.context.scene.render.fps_base
    duration=(frames[-1]-frames[0])/fps;tracks=[]
    for row in rows:
        part=selected[row['mesh']];final=capture(part);keys=part.data.shape_keys
        if keys:
            for k in keys.key_blocks:
                if k!=keys.reference_key and k.value!=0:tracks.append({'object':part.name,'shape':k.name,'keys':[[0.,float(k.value)],[duration,float(k.value)]]})
        results[part.name].update({'before_sha256':token(before[part.name]),'after_sha256':token(final),'geometry_sha256':final['geometry_sha256'],'vertices':len(part.data.vertices),'weight_method':row['weight_method'],'weights_sha256':token(final['weights'])})
    action={'schema':'skeletal-action/v1','rig':{'bones':[{'name':b['name'],'parent':b['parent'],'rest_rotation':[list(r) for r in data.bones[b['name']].matrix_local.to_3x3().normalized()]} for b in spec['bones']]},'frames':[{'time':(p['frame']-frames[0])/fps,'rotation_quaternions':p['rotations'],'missing_bones':[]} for p in spec['poses']]}
    if tracks:action['shape_tracks']=tracks
    from rigging_engine.native_armature import validate_action
    validate_action(action)
    return {'schema':'studio-native-rebind-result/v1','recipe_sha256':token(spec),**results[obj.name],'armature':arm.name,'collection':collection.name,'action':action,'action_sha256':token(action),'bones':len(names),'parts':results,'requires_artistic_deformation_review':True}
