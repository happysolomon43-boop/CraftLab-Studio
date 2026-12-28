"""Blender execution for Contact Craft, against measured evaluated limb matrices."""
import math
from roblox_adapter.rigging.contact_craft import require,solve_fk,attachment_transform,root_shift_delta,ground_correction,FEET


def linear_keys(obj):
    action=obj.animation_data.action
    try:curves=action.fcurves
    except AttributeError:curves=[f for layer in action.layers for strip in layer.strips for bag in strip.channelbags for f in bag.fcurves]
    for curve in curves:
        for key in curve.keyframe_points:key.interpolation='LINEAR'


def grip_matrix(bpy,arm,grip):
    from mathutils import Matrix
    e=arm.evaluated_get(bpy.context.evaluated_depsgraph_get())
    return e.matrix_world@e.pose.bones[grip['bone']].matrix@Matrix(grip['matrix'])


def solve_contacts(bpy,scene,arm,data,role,anchors,contacts,anchor,root,meshes,height,base):
    from mathutils import Vector,Quaternion
    from roblox_adapter.rigging.starter_blender import bounds
    reports=[{'id':c['id'],'limb':c['limb'],'samples':[]} for c in contacts];events={};root_shifts=[];previous_offsets={}
    for idx,c in enumerate(contacts):
        for sample in c['samples']:events.setdefault(sample['frame'],[]).append((idx,c,sample))
    def reground(i):
        g=data['frames'][i]['actors'][role]['starter_ground'];root_z=float(root.matrix_world.translation.z);lo=bounds(bpy,meshes)['min'][2];cur=float(anchor.location.z-base.z)
        correction,expected=ground_correction(lo,cur,root_z,g['root_z'],g['weight'],height)
        anchor.location.z=base.z+correction;bpy.context.view_layer.update()
        return expected
    for i,rows in sorted(events.items()):
        scene.frame_set(i+1);bpy.context.view_layer.update()
        origins={idx:grip_matrix(bpy,arm,anchors[c['limb']]).translation.copy() for idx,c,s in rows}
        delta=root_shift_delta([(c,s,list(origins[idx])) for idx,c,s in rows]);shift_requested=any(c['root_shift'] for _,c,_ in rows)
        if shift_requested:
            before=anchor.matrix_world.translation.copy();local=root.matrix_world.to_3x3().inverted()@Vector((*delta,0.))
            require(abs(local.z)<1e-5,'native root orientation does not support horizontal shift');anchor.location.x+=local.x;anchor.location.y+=local.y;bpy.context.view_layer.update();after=anchor.matrix_world.translation
            measured=[float(after[k]-before[k]) for k in (0,1)];require(math.dist(delta,measured)<=1e-5,'horizontal shift did not evaluate');root_shifts.append({'frame':i,'world_delta':measured})
        # Feet establish the support pose before hands refine their reach.
        for idx,c,s in sorted(rows,key=lambda row:row[1]['limb'] not in FEET):
            grip=anchors[c['limb']];chain=[arm.pose.bones[n] for n in grip['chain']]
            authored=[b.rotation_quaternion.copy() for b in chain];origin=origins[idx];goal=origin.lerp(Vector(s['target']),s['weight'])
            def evaluate(offsets):
                for b,q,v in zip(chain,authored,offsets):
                    v=Vector(v);b.rotation_mode='QUATERNION';b.rotation_quaternion=q@Quaternion(v.normalized(),v.length) if v.length>1e-10 else q
                bpy.context.view_layer.update();reground(i);return tuple(grip_matrix(bpy,arm,grip).translation)
            prior=previous_offsets.get(idx);seed=None
            if prior is not None and prior[0]==i-1 and prior[1]==data['frames'][i].get('cut',0):
                ratio=min(1.,s['weight']/max(1e-9,prior[2]));seed=[[v*ratio for v in q] for q in prior[3]]
            answer=solve_fk(evaluate,tuple(goal),len(chain),c['limit'],c['tolerance'],seed);previous_offsets[idx]=(i,data['frames'][i].get('cut',0),s['weight'],answer['offsets']);require(answer['error']<=c['tolerance'],f'{role} {c["limb"]} unreachable at frame {i}: {answer["error"]:.5f} studs')
            for b in chain:b.keyframe_insert('rotation_quaternion',frame=i+1,group=b.name)
            reports[idx]['samples'].append({**s,'authored_position':list(origin),'goal':list(goal),'position':answer['position'],'error':answer['error']})
        anchor.keyframe_insert('location',frame=i+1)
    # Preserve quaternion hemisphere continuity across authored and corrected intervals.
    for name in {n for c in contacts for n in anchors[c['limb']]['chain']}:
        b=arm.pose.bones[name];previous=None
        for i in range(len(data['frames'])):
            scene.frame_set(i+1);q=b.rotation_quaternion.copy()
            if previous is not None and previous.dot(q)<0:
                q.negate();b.rotation_quaternion=q;b.keyframe_insert('rotation_quaternion',frame=i+1,group=b.name)
            previous=q
    linear_keys(arm);linear_keys(anchor)
    # A second evaluation after all keys have been written detects coupled constraint interference.
    for c,row in zip(contacts,reports):
        for s in row['samples']:
            scene.frame_set(s['frame']+1);bpy.context.view_layer.update();pos=list(grip_matrix(bpy,arm,anchors[c['limb']]).translation);err=math.dist(pos,s['goal']);require(err<=c['tolerance'],f'{role} contact changed after baking at frame {s["frame"]}')
            s.update(position=pos,error=err)
    # Recompute ground evidence after the solved poses and root corrections, not before them.
    corrections=[];residuals=[]
    for i,frame in enumerate(data['frames']):
        scene.frame_set(i+1);bpy.context.view_layer.update();g=frame['actors'][role]['starter_ground'];root_z=float(root.matrix_world.translation.z);lo=bounds(bpy,meshes)['min'][2];cur=float(anchor.location.z-base.z)
        correction,expected=ground_correction(lo,cur,root_z,g['root_z'],g['weight'],height);residual=abs(lo-expected)
        require(abs(cur-correction)<=max(1e-4,height*1e-4) and residual<=max(1e-4,height*1e-4),'evaluated contact invalidates the ground constraint')
        corrections.append(cur);residuals.append(residual)
    ground={'ground_samples':len(corrections),'maximum_ground_adjustment':max(map(abs,corrections)),'maximum_ground_step':max((abs(a-b) for a,b in zip(corrections,corrections[1:])),default=0.),'maximum_ground_residual':max(residuals),'grounding':'evaluated_mesh_vertical'}
    return reports,root_shifts,ground


def attachment_pose(bpy,arm,grip,spec,yaw):
    from mathutils import Vector,Quaternion
    m=grip_matrix(bpy,arm,grip);anchor=list(m.translation);q=list(m.to_quaternion().normalized())
    pos,rotation=attachment_transform(spec,anchor,q,yaw)
    return Vector(pos),Quaternion(rotation).normalized(),{'anchor':anchor,'anchor_rotation':q}


def attach_props(bpy,scene,arm,data,role,grips,attachments,prop_roots):
    reports=[]
    for spec in attachments:
        name=spec['prop'];require(name in prop_roots,'missing named library prop root '+name);obj=prop_roots[name];p=next(p for p in data['props'] if p.get('name')==name);require(not p.get('path') and not p.get('orientation_path'),'competing prop path')
        from mathutils import Vector,Quaternion
        start=Vector(p['pos']);start_q=Quaternion((0,0,1),math.radians(p.get('yaw',0)));poses=[];anchors={};first,last=spec['first'],spec['last'];end=None;pickup=None;previous=None
        for i,fr in enumerate(data['frames']):
            if i<first:pos,q=start.copy(),start_q.copy()
            elif i<=last:
                scene.frame_set(i+1);bpy.context.view_layer.update();pos,q,anchors[i]=attachment_pose(bpy,arm,grips[spec['limb']],spec,fr['actors'][role]['yaw']);end=(pos.copy(),q.copy())
                if i==first:pickup=(pos-start).length;require(pickup<=spec['tolerance'],f'pickup {name} jumps {pickup:.5f} studs at canonical frame {i}')
            else:pos,q=end[0].copy(),end[1].copy()
            if previous is not None and previous.dot(q)<0:q.negate()
            previous=q.copy();poses.append((pos.copy(),q.copy()))
        obj.rotation_mode='QUATERNION'
        for i,(pos,q) in enumerate(poses):
            obj.location=pos;obj.rotation_quaternion=q;obj.keyframe_insert('location',frame=i+1);obj.keyframe_insert('rotation_quaternion',frame=i+1)
        linear_keys(obj)
        errors=[];rotation_errors=[];path=[]
        for i,(pos,q) in enumerate(poses):
            scene.frame_set(i+1);bpy.context.view_layer.update();e=obj.evaluated_get(bpy.context.evaluated_depsgraph_get());actual_pos=e.matrix_world.translation;actual_q=e.matrix_world.to_quaternion().normalized();errors.append((actual_pos-pos).length);rotation_errors.append(1-min(1.,abs(actual_q.dot(q))));path.append({'frame':i,'position':list(actual_pos),'rotation':list(actual_q),**anchors.get(i,{})})
        require(max(errors)<=1e-4 and max(rotation_errors)<=1e-5,'prop path failed evaluated transform check')
        reports.append({'prop':name,'first':first,'last':last,'samples':last-first+1,'pickup_error':float(pickup),'maximum_render_error':max(errors),'maximum_rotation_residual':max(rotation_errors),'path':path})
    return reports
