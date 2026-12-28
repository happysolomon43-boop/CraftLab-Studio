"""Blender-side Starter Rig probe and playback. Source controls stay intact; no add-ons.
Runs only inside Blender with autoexec disabled. A profile is not self-approving.
"""
import math, re, sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:sys.path.insert(0,str(ROOT))
from roblox_adapter.characters import starter_library as L
from roblox_adapter.rigging import starter_profile as P
from reference_engine.common import digest,write


def require(ok,msg):
    if not ok:raise ValueError(msg)


def named(items,name):
    # Blender appends .NNN on collisions. Refuse ambiguous matches instead of guessing.
    exact=[o for o in items if o.name==name]
    if len(exact)==1:return exact[0]
    matches=[o for o in items if re.fullmatch(re.escape(name)+r'\.\d{3,}',o.name)]
    require(len(matches)==1,'Missing or ambiguous appended datablock: '+name)
    return matches[0]


def append(bpy,scene,rig):
    src,row=L.asset('rigs',rig)
    before=set(bpy.data.objects)
    with bpy.data.libraries.load(str(src),link=False) as (a,b):
        require(row['collection'] in a.collections,'Starter source collection missing')
        b.collections=[row['collection']]
    coll=b.collections[0];require(coll is not None,'Starter collection not loaded');scene.collection.children.link(coll)
    objects=list(coll.all_objects);require(objects and not any(o in before for o in objects),'Starter import reused another actor object')
    arm=named([o for o in objects if o.type=='ARMATURE'],row['armature_candidate'])
    require(all(o.library is None and (o.parent is None or o.parent in objects) for o in objects),'External parent or library linkage in starter collection')
    # Clear source animation only; keep constraints and drivers, which implement the rig.
    for o in objects:
        ad=o.animation_data
        if ad:
            ad.action=None
            for track in ad.nla_tracks:track.mute=True
    for o in objects:
        if o.type=='MESH' and o.data.shape_keys and o.data.shape_keys.animation_data:
            ad=o.data.shape_keys.animation_data;ad.action=None
            for track in ad.nla_tracks:track.mute=True
    # Driver variables and constraints may reference custom-shape helpers outside the collection.
    # Reject external object dependencies used for evaluation; custom display shapes alone are not render geometry.
    for o in objects:
        for con in list(o.constraints)+(list(c for b in o.pose.bones for c in b.constraints) if o.type=='ARMATURE' else []):
            targets=[getattr(con,k,None) for k in ('target','pole_target','space_object')]
            targets.extend(getattr(x,'target',None) for x in getattr(con,'targets',[]))
            require(not any(t is not None and t not in objects for t in targets),'Constraint depends on external object: '+con.name)
    bpy.context.view_layer.update()
    return coll,objects,arm


def refresh(bpy,scene,arm):
    arm.update_tag();scene.frame_set(scene.frame_current);bpy.context.view_layer.update()


def effective_ik(c):
    return 0. if c.mute or not getattr(c,'enabled',True) else float(c.influence)


def ik_switches(bpy,scene,arm,rig):
    out=[];unresolved=[]
    for settings_name,prop,target in L.switch_controls(rig):
        bone=arm.pose.bones.get(target);settings=arm.pose.bones.get(settings_name)
        ik=[c for c in bone.constraints if c.type=='IK'] if bone else []
        if len(ik)!=1 or settings is None or prop not in settings:
            unresolved.append(target);continue
        values=[];old=settings[prop]
        for value in (0,1):
            settings[prop]=float(value) if isinstance(old,float) else value;refresh(bpy,scene,arm)
            e=arm.evaluated_get(bpy.context.evaluated_depsgraph_get());values.append(effective_ik(e.pose.bones[target].constraints[ik[0].name]))
        good=[v for v in (0,1) if values[v]<1e-4 and values[1-v]>.9]
        if prop=='ToeIK' and max(values)<1e-4:good=[0]
        if len(good)!=1:
            settings[prop]=old;refresh(bpy,scene,arm);unresolved.append(target);continue
        value=good[0];settings[prop]=float(value) if isinstance(old,float) else value;refresh(bpy,scene,arm)
        out.append({'bone':settings.name,'property':prop,'value':value,'target':target,'tested_influences':values})
    e=arm.evaluated_get(bpy.context.evaluated_depsgraph_get())
    unresolved.extend(b.name for b in e.pose.bones if any(c.type=='IK' and effective_ik(c)>1e-4 for c in b.constraints))
    return out,sorted(set(unresolved))


def repair_legacy_drivers(objects, rig):
    """Remove dangling legacy channels from the appended copy only."""
    repairs = []
    for obj in objects:
        for owner in (obj, obj.data):
            animation = getattr(owner, 'animation_data', None)
            if not animation:
                continue
            for curve in list(animation.drivers):
                path = curve.data_path
                try:
                    owner.path_resolve(path)
                except ValueError:
                    # A deleted bone, constraint or modifier cannot receive a value.
                    reason = 'missing destination'
                else:
                    variables = list(curve.driver.variables)
                    if len(variables) != 1 or variables[0].type != 'SINGLE_PROP':
                        continue
                    target = variables[0].targets[0]
                    if (
                        obj.type == 'ARMATURE' and owner == obj
                        and path in {f'pose.bones["Spacing.{side}"].location' for side in ('L', 'R')}
                        and curve.array_index == 1 and curve.driver.expression == 'Spacing/0.5'
                        and target.id == obj
                        and target.data_path == path.replace('Spacing.', 'Fist Scaler.').removesuffix('.location') + '["Spacing"]'
                    ):
                        try:
                            target.id.path_resolve(target.data_path)
                        except ValueError:
                            reason = 'missing fist spacing setting; retain stored neutral offset'
                        else:
                            continue
                    elif (
                        obj.type == 'MESH' and owner == obj and target.id is None
                        and path == 'modifiers["WeightedNormal"].show_render'
                        and target.data_path == 'pose.bones["Settings"]["Subdivs. Render"]'
                        and curve.driver.expression == '(var>6) or (var<1)'
                    ):
                        reason = 'missing legacy subdivision target; retain stored render setting'
                    elif (
                        rig == 'blocky' and obj.type == 'MESH' and owner == obj
                        and re.fullmatch(r'(?:Head|Man Head|Woman Head)(?:\.\d{3,})?', obj.name)
                        and target.id is not None and target.id.type == 'ARMATURE'
                        and (path, target.data_path) in {
                            ('modifiers["WeightedNormal"].show_viewport', 'pose.bones["Settings"]["Less Lag"]'),
                            ('modifiers["Subdivision"].levels', 'pose.bones["Settings"]["Subdivs. Viewport"]'),
                            ('modifiers["Subdivision"].render_levels', 'pose.bones["Settings"]["Subdivs. Render"]'),
                            ('hide_viewport', 'pose.bones["Settings"]["Head Type"]'),
                            ('hide_render', 'pose.bones["Settings"]["Head Type"]'),
                        }
                    ):
                        reason = 'lock legacy Blocky head display setting to its stored default'
                    else:
                        continue
                repairs.append({'owner': owner.name, 'path': path, 'index': curve.array_index, 'reason': reason})
                animation.drivers.remove(curve)
    return sorted(repairs, key=lambda row: (row['owner'], row['path'], row['index']))


def calibrate_fk(bpy, scene, arm, objects, rig):
    repairs = repair_legacy_drivers(objects, rig)
    switches, unresolved = ik_switches(bpy, scene, arm, rig)
    repairs.extend(repair_legacy_drivers(objects, rig))
    refresh(bpy, scene, arm)
    return switches, unresolved, repairs


def driver_errors(bpy,objects):
    blocks=set(objects)
    for o in objects:
        if o.data is not None:blocks.add(o.data)
        if o.type=='MESH':
            if o.data.shape_keys:blocks.add(o.data.shape_keys)
            for mat in o.data.materials:
                if mat:blocks.add(mat)
                if mat and mat.node_tree:blocks.add(mat.node_tree)
    out=[]
    for b in blocks:
        ad=getattr(b,'animation_data',None)
        if ad:
            for f in ad.drivers:
                if not f.driver.is_valid:out.append(b.name+':'+f.data_path)
                for variable in f.driver.variables:
                    for target in variable.targets:
                        if isinstance(target.id,bpy.types.Object) and target.id not in objects:out.append(b.name+':external driver target:'+f.data_path)
    return sorted(set(out))


def visible_meshes(coll,arm):
    out=set()
    def scan(c):
        if c.hide_render:return
        out.update(o for o in c.objects if o.type=='MESH' and not o.hide_render)
        for child in c.children:scan(child)
    scan(coll)
    return sorted(out-{b.custom_shape for b in arm.pose.bones if b.custom_shape},key=lambda o:o.name)


def bounds(bpy,meshes):
    dg=bpy.context.evaluated_depsgraph_get();lo=[math.inf]*3;hi=[-math.inf]*3
    for o in meshes:
        e=o.evaluated_get(dg);mesh=e.to_mesh()
        try:
            for v in mesh.vertices:
                p=e.matrix_world@v.co
                for i in range(3):lo[i]=min(lo[i],p[i]);hi[i]=max(hi[i],p[i])
        finally:e.to_mesh_clear()
    require(all(math.isfinite(x) for x in lo+hi) and all(a<z for a,z in zip(lo,hi)),'No finite evaluated visible mesh envelope')
    return {'min':lo,'max':hi}


def image_nodes(meshes):
    out=[]
    def walk(nt,path,seen):
        if nt in seen:return
        for node in nt.nodes:
            p=path+[node.name]
            if node.type=='TEX_IMAGE':yield p
            if node.type=='GROUP' and node.node_tree:yield from walk(node.node_tree,p,seen|{nt})
    for o in meshes:
        for i,slot in enumerate(o.material_slots):
            mat=slot.material
            if mat and mat.use_nodes:
                for node in walk(mat.node_tree,[],set()):out.append({'object':o.name,'slot':i,'node':node})
    return out


def anatomy_evidence(bpy,arm,meshes):
    """Record evaluated neutral bone matrices, actual material sockets and UV coverage.
    This is diagnostic evidence for a human-reviewed mapping, not automatic fit approval.
    """
    sockets=[];uvs=[]
    def walk(nt,path,seen):
        if nt in seen:return
        for node in nt.nodes:
            names=path+[node.name]
            for sock in node.inputs:
                if sock.type=='RGBA' and not sock.is_linked:yield names,sock.name
            if node.type=='GROUP' and node.node_tree:yield from walk(node.node_tree,names,seen|{nt})
    for ob in meshes:
        for i,slot in enumerate(ob.material_slots):
            mat=slot.material
            if mat and mat.use_nodes:
                for names,sock in walk(mat.node_tree,[],set()):sockets.append({'object':ob.name,'slot':i,'node':names,'socket':sock})
            for layer in ob.data.uv_layers:
                pts=[layer.data[j].uv for face in ob.data.polygons if face.material_index==i for j in face.loop_indices]
                if pts:uvs.append({'object':ob.name,'slot':i,'layer':layer.name,'active':layer==ob.data.uv_layers.active,'bounds':[float(min(q.x for q in pts)),float(min(q.y for q in pts)),float(max(q.x for q in pts)),float(max(q.y for q in pts))],'loops':len(pts)})
    bpy.context.view_layer.update();dg=bpy.context.evaluated_depsgraph_get();a=arm.evaluated_get(dg)
    return {'skin_sockets':sockets,'uv_layers':uvs,'bone_world':{b.name:[[float(v) for v in row] for row in a.matrix_world@b.matrix] for b in a.pose.bones}}


def mesh_sample(bpy,meshes):
    """Bounded deterministic samples of evaluated visible geometry, not raw mesh control points."""
    out={};dg=bpy.context.evaluated_depsgraph_get()
    for o in meshes:
        e=o.evaluated_get(dg);mesh=e.to_mesh()
        try:
            n=len(mesh.vertices);step=max(1,n//128)
            indices=sorted(set(range(0,n,step))|({n-1} if n else set()))
            out[o.name]=(n,[tuple(e.matrix_world@mesh.vertices[i].co) for i in indices])
        finally:e.to_mesh_clear()
    return out


def mesh_displacement(before,after):
    require(set(before)==set(after),'Control probe changed visible mesh identities')
    values=[]
    for n,(size,pts) in before.items():
        other,qs=after[n];require(size==other and len(pts)==len(qs),'Control probe changed mesh topology')
        values.extend(math.dist(a,b) for a,b in zip(pts,qs))
    require(values and all(math.isfinite(x) for x in values),'Invalid evaluated mesh movement')
    return max(values)


def control_snapshot(bpy,scene,arm,meshes):
    from mathutils import Quaternion
    dg=bpy.context.evaluated_depsgraph_get();e=arm.evaluated_get(dg)
    names=set(L.PRIMARY.values())|set(L.EXTRA.values())
    rows={}
    for bone in arm.pose.bones:
        # Snapshot every bone for diagnostics, but only the declared controls are driven.
        rows[bone.name]={'parent':bone.parent.name if bone.parent else None,'axis':list((e.matrix_world@e.pose.bones[bone.name].matrix).to_quaternion().normalized()),'neutral':list(bone.matrix_basis.to_quaternion().normalized()),'constraints':[{'name':c.name,'type':c.type} for c in bone.constraints]}
    responses={};mesh_responses={};height=bounds(bpy,meshes);height=height['max'][2]-height['min'][2]
    for name in sorted(names & set(rows)):
        bone=arm.pose.bones[name];basis=bone.matrix_basis.copy();mode=bone.rotation_mode;bone.rotation_mode='QUATERNION';base=basis.to_quaternion().normalized();vals=[];moves=[]
        try:
            for axis in ((1,0,0),(0,1,0),(0,0,1)):
                bone.rotation_quaternion=base;refresh(bpy,scene,arm)
                before=arm.evaluated_get(bpy.context.evaluated_depsgraph_get()).pose.bones[name].matrix.to_quaternion().normalized();before_mesh=mesh_sample(bpy,meshes)
                bone.rotation_quaternion=base@Quaternion(axis,.12);refresh(bpy,scene,arm)
                after=arm.evaluated_get(bpy.context.evaluated_depsgraph_get()).pose.bones[name].matrix.to_quaternion().normalized()
                vals.append(float(2*math.acos(min(1.,abs(before.dot(after))))));moves.append(mesh_displacement(before_mesh,mesh_sample(bpy,meshes))/height)
        finally:bone.rotation_mode=mode;bone.matrix_basis=basis;refresh(bpy,scene,arm)
        responses[name]=vals;mesh_responses[name]=moves
    return rows,responses,mesh_responses


def limb_landmarks(bpy,arm):
    """Measured neutral endpoints for review, not approved grip or sole locations."""
    bpy.context.view_layer.update();a=arm.evaluated_get(bpy.context.evaluated_depsgraph_get())
    return {b.name:{'head_world':list(a.matrix_world@b.head),'tail_world':list(a.matrix_world@b.tail),'parent':b.parent.name if b.parent else None} for b in a.pose.bones if b.name.startswith(('Upperarm.','Lowerarm.','Hand.','Upperleg.','Lowerleg.','Foot.'))}


def probe(bpy,rig):
    bpy.ops.wm.read_factory_settings(use_empty=True);scene=bpy.context.scene
    coll,objects,arm=append(bpy,scene,rig);switches,unresolved,repairs=calibrate_fk(bpy,scene,arm,objects,rig)
    meshes=visible_meshes(coll,arm);require(meshes,'No visible starter mesh')
    b,resp,moves=control_snapshot(bpy,scene,arm,meshes);_,r=L.asset('rigs',rig)
    return {'schema':'starter-blender-probe/v1','rig':rig,'source_sha256':r['sha256'],'collection':r['collection'],'armature':arm.name,'blender':bpy.app.version_string,'bones':b,'control_responses':resp,'mesh_responses':moves,'fk_switches':switches,'unresolved_ik':unresolved,'invalid_drivers':driver_errors(bpy,objects),'bounds':bounds(bpy,meshes),'visible_meshes':[o.name for o in meshes],'image_nodes':image_nodes(meshes),'anatomy_evidence':anatomy_evidence(bpy,arm,meshes),'limb_landmarks':limb_landmarks(bpy,arm),'driver_repairs':repairs,'requires_review':True}


def pose_keys(bpy,scene,arm,spec,profile,data,role):
    from mathutils import Quaternion,Euler
    from bisect import bisect_right
    yaw=math.radians(profile['review']['forward_yaw_degrees']);turn=Quaternion((0,0,1),yaw)
    bones=profile['probe']['bones'];controls=spec.get('controls',{});previous={}
    def sample(rows,t):
        idx=bisect_right([k[0] for k in rows],t)-1
        if idx>=len(rows)-1:return Quaternion(rows[-1][1])
        a,b=rows[max(0,idx)],rows[max(0,idx)+1];return Quaternion(a[1]).slerp(Quaternion(b[1]),max(0.,min(1.,(t-a[0])/(b[0]-a[0]))))
    for i,frame in enumerate(data['frames']):
        st=frame['actors'][role];t=i/data['fps'];qmap={}
        for channel,n in profile['primary'].items():
            if channel not in st['joints']:raise ValueError('Missing native joint channel '+channel)
            q=Euler(st['joints'][channel],data.get('joint_order',{}).get(channel,'XYZ')).to_quaternion();axis=turn@Quaternion(bones[n]['axis']);qmap[n]=Quaternion(bones[n]['neutral'])@axis.inverted()@q@axis
        for channel,rows in controls.items():
            n=profile['extra'][channel];qmap[n]=Quaternion(bones[n]['neutral'])@sample(rows,t)
        for n,q in qmap.items():
            q.normalize()
            if n in previous and previous[n].dot(q)<0:q.negate()
            previous[n]=q.copy();bone=arm.pose.bones[n];bone.rotation_mode='QUATERNION';bone.rotation_quaternion=q;bone.keyframe_insert('rotation_quaternion',frame=i+1,group=n)
    action=arm.animation_data.action
    try:curves=action.fcurves
    except AttributeError:curves=[f for layer in action.layers for strip in layer.strips for bag in strip.channelbags for f in bag.fcurves]
    for c in curves:
        for k in c.keyframe_points:k.interpolation='LINEAR'


def ground_keys(bpy,scene,anchor,root,meshes,data,role,height):
    """Measure visible geometry on each canonical frame and correct only local Z.
    This is vertical mesh grounding, not a foot-lock/IK contact solver.
    """
    base=anchor.location.copy();corrections=[];residuals=[];max_step=0.;previous=None
    require(1<=len(data['frames'])<=20000,'Starter frame measurement limit exceeded')
    for i,frame in enumerate(data['frames']):
        scene.frame_set(i+1);anchor.location=base.copy();bpy.context.view_layer.update()
        st=frame['actors'][role];g=st['starter_ground'];weight=float(g['weight']);desired=float(g['root_z'])
        require(math.isfinite(desired) and 0<=weight<=1,'Invalid starter ground contract')
        root_z=float(root.matrix_world.translation.z);lo=bounds(bpy,meshes)['min'][2];local_low=lo-root_z
        correction=desired-root_z-weight*local_low
        require(math.isfinite(correction) and abs(correction)<=height*.5,'Starter proxy grounding correction exceeds safe range')
        anchor.location.z=base.z+correction;bpy.context.view_layer.update()
        after=bounds(bpy,meshes)['min'][2];expected=desired+(1-weight)*local_low
        residual=abs(after-expected);require(residual<=max(1e-4,height*1e-4),'Evaluated starter grounding did not converge')
        residuals.append(residual);corrections.append(correction)
        if previous is not None:max_step=max(max_step,abs(correction-previous))
        previous=correction
    for i,correction in enumerate(corrections):
        anchor.location=base.copy();anchor.location.z=base.z+correction;anchor.keyframe_insert('location',frame=i+1)
    ad=anchor.animation_data;action=ad.action
    try:curves=action.fcurves
    except AttributeError:curves=[f for layer in action.layers for strip in layer.strips for bag in strip.channelbags for f in bag.fcurves]
    for curve in curves:
        for key in curve.keyframe_points:key.interpolation='LINEAR'
    return {'ground_samples':len(corrections),'maximum_ground_adjustment':max(map(abs,corrections)),'maximum_ground_step':max_step,'maximum_ground_residual':max(residuals),'grounding':'evaluated_mesh_vertical'}


def face_node(objects,target):
    ob=named([o for o in objects if o.type=='MESH'],target['object']);slot=ob.material_slots[target['slot']]
    require(slot.material is not None and slot.material.use_nodes,'Reviewed face material missing')
    material=slot.material.copy();slot.link='OBJECT';slot.material=material;nt=material.node_tree
    for n in target['node'][:-1]:
        group=nt.nodes.get(n);require(group is not None and group.type=='GROUP' and group.node_tree is not None,'Face material group changed');group.node_tree=group.node_tree.copy();nt=group.node_tree
    node=nt.nodes.get(target['node'][-1]);require(node is not None and node.type=='TEX_IMAGE','Reviewed face image node missing');return node


def install(bpy,scene,rigs,data,bake_path=None,prop_roots=None):
    from mathutils import Matrix,Vector,Quaternion
    installed={};reports={};contact_reports={};dynamics_reports={}
    for role,spec in data.get('articulated',{}).items():
        if 'starter' not in spec:continue
        rig=spec['starter'];profile,files=P.get(rig);raw={k:v for k,v in spec.items() if k in ('starter','scale','controls','face_keys','atelier_avatar','joint_tracks')};
        if 'atelier_avatar' in raw:
            raw.pop('scale',None);raw.pop('controls',None)
        checked=P.placement(raw,len(data['frames'])/data['fps'])
        require(checked==spec,'Starter placement or assets changed after native bake')
        p=P.renderer_probe(profile,files['profile'],bpy.app.version_string)
        coll,objects,arm=append(bpy,scene,rig);switches,unresolved,repairs=calibrate_fk(bpy,scene,arm,objects,rig)
        def repair_signatures(rows):
            return sorted((row['path'], row['index'], row['reason']) for row in rows)

        require(repair_signatures(repairs)==repair_signatures(p.get('driver_repairs',[])),
                'Starter legacy driver repairs differ from calibration')
        require(switches==p['fk_switches'] and not unresolved and not driver_errors(bpy,objects),'Starter FK behavior or driver validity differs from probe')
        meshes=visible_meshes(coll,arm);require(len(meshes)==len(p['visible_meshes']),'Starter visible mesh set changed')
        for n in set(profile['primary'].values())|{profile['extra'][k] for k in spec.get('controls',{})}:
            require(n in arm.pose.bones,'Starter control missing: '+n)
            require(abs(arm.pose.bones[n].matrix_basis.to_quaternion().normalized().dot(Quaternion(p['bones'][n]['neutral'])))>1-1e-5,'Starter neutral control differs from calibration')
        actual=bounds(bpy,meshes);expected=p['bounds'];require(max(abs(a-b) for k in ('min','max') for a,b in zip(actual[k],expected[k]))<1e-4*max(1.,expected['max'][2]-expected['min'][2]),'Starter neutral bounds differ from probe')
        if 'atelier_avatar' in spec:
            from roblox_adapter.rigging.anatomy import get as get_anatomy
            anatomy,_=get_anatomy(rig)
            omitted={named(meshes,n) for n in anatomy.get('omit_meshes',[])}
            require(None not in omitted,'Reviewed omitted mesh missing')
            for ob in omitted:ob.hide_render=True
            meshes=[ob for ob in meshes if ob not in omitted];actual=bounds(bpy,meshes)
        # Normalize the source neutral envelope into the native proxy's foot-root coordinates.
        # Root translations/yaw continue to be owned by the native performance clock.
        # Avatar metadata height is a proportion multiplier, not a world-space height.
        parts=rigs[role]['data']['parts'];height=max(p['center'][1]+max(v[1] for v in p['verts']) for p in parts.values())-min(p['center'][1]+min(v[1] for v in p['verts']) for p in parts.values())
        require(math.isfinite(height) and height>0,'Invalid proxy height')
        scale=height*spec['scale']/(actual['max'][2]-actual['min'][2]);center=Vector(((actual['min'][0]+actual['max'][0])/2,(actual['min'][1]+actual['max'][1])/2,actual['min'][2]))
        anchor=bpy.data.objects.new(role+'_starter_root',None);scene.collection.objects.link(anchor);anchor.parent=rigs[role]['root'];anchor.matrix_basis=Matrix.Rotation(math.radians(profile['review']['forward_yaw_degrees']),4,'Z')@Matrix.Scale(scale,4)@Matrix.Translation(-center)
        for o in objects:
            if o.parent is None:
                source_matrix=o.matrix_world.copy();o.parent=anchor;o.matrix_parent_inverse=Matrix.Identity(4);o.matrix_basis=source_matrix
        node=None;images={};target=profile['review']['face_target'];expressions=profile['review']['expressions'];keys=spec.get('face_keys',[]);portrait_frames=None;extra_report={};components=[]
        if 'atelier_avatar' in spec:
            require(bake_path is not None,'Atelier renderer needs prepared bake path')
            from roblox_adapter.rigging.atelier_blender import apply_appearance,evaluated_geometry
            node,images,portrait_frames,components,helpers,extra_report=apply_appearance(bpy,scene,coll,objects,arm,rigs[role],spec,profile,bake_path,data,role)
            objects=objects+components+helpers
        elif target:
            node=face_node(objects,target)
            chosen={P.select_face(f['actors'][role],expressions,keys,i/data['fps']) for i,f in enumerate(data['frames'])}
            for face in chosen-{None}:
                path,_=L.asset('faces',face);images[face]=bpy.data.images.load(str(path),check_existing=True)
        pose_keys(bpy,scene,arm,spec,profile,data,role)
        neutral_anchor=anchor.location.copy()
        contact=data.get('contact_craft',{}).get('actors',{}).get(role)
        if contact is not None:
            require(not extra_report.get('foundation_sculpt'),'Edited Starter contact requires renewed calibration')
            require('atelier_avatar' in spec and contact['anchors']=={**anatomy.get('grips',{}),**anatomy.get('feet',{})},'Contact Craft mapping differs from reviewed anatomy')
            # Extra chain controls need canonical authored keys even without separate articulation tracks.
            for n in {n for c in contact['contacts'] for n in contact['anchors'][c['limb']]['chain']} - (set(profile['primary'].values())|{profile['extra'][k] for k in spec.get('controls',{})}):
                b=arm.pose.bones[n];b.rotation_mode='QUATERNION'
                for i in range(len(data['frames'])):
                    b.rotation_quaternion=Quaternion(p['bones'][n]['neutral']);b.keyframe_insert('rotation_quaternion',frame=i+1,group=n)
        ground=ground_keys(bpy,scene,anchor,rigs[role]['root'],meshes,data,role,height*spec['scale'])
        if contact is not None:
            from roblox_adapter.rigging.contact_blender import solve_contacts,attach_props
            c_report,root_shifts,ground=solve_contacts(bpy,scene,arm,data,role,contact['anchors'],contact['contacts'],anchor,rigs[role]['root'],meshes,height*spec['scale'],neutral_anchor)
            a_report=attach_props(bpy,scene,arm,data,role,contact['anchors'],contact['attachments'],prop_roots or {})
            contact_reports[role]={'contacts':c_report,'attachments':a_report,'root_shifts':root_shifts}
        dynamic=[s for s in data.get('physics',{}).get('atelier_secondary',[]) if s['actor']==role]
        if dynamic:
            require(not extra_report.get('foundation_sculpt'),'Edited Starter secondary dynamics requires renewed calibration')
            from roblox_adapter.rigging.component_blender import install as install_dynamics
            from roblox_adapter.rigging.component_dynamics import validate_parts
            require('atelier_avatar' in spec and anatomy.get('secondary_parts'),'Missing reviewed secondary correspondence')
            dynamics_reports[role]=install_dynamics(bpy,scene,meshes,components,data,role,dynamic)
        if 'atelier_avatar' in spec:extra_report.update(evaluated_geometry(bpy,scene,meshes+components,data,role))
        shown=set(meshes+components);installed[role]=(objects,shown,node,images,expressions,keys,portrait_frames)
        for ob in shown:ob['studio_atelier_instance']=role
        reports[role]={**({'atelier_avatar':spec['atelier_avatar']} if 'atelier_avatar' in spec else {}),'rig':rig,'files':spec['files'],'frames':len(data['frames']),'fk_controls':len(switches),'visible_meshes':len(shown),'face_images':len(images),'normalization_scale':scale,'bounds_source':'native_proxy_approximate','private_only':True,**ground,**extra_report}
    def update(fr):
        # Canonical frame index, not a rounded time from the bake JSON.
        t=max(0,min(len(data['frames'])-1,scene.frame_current-1))/data['fps']
        for role,(objects,shown,node,images,expressions,keys,portrait_frames) in installed.items():
            state=fr['actors'][role];vis=state.get('vis',True)
            for o in rigs[role]['collection'].objects:o.hide_render=True
            for o in objects:
                if o.type=='MESH':o.hide_render=o not in shown or not vis
            if node is not None:
                face=portrait_frames[max(0,min(len(portrait_frames)-1,scene.frame_current-1))] if portrait_frames is not None else P.select_face(state,expressions,keys,t)
                if face is not None:node.image=images[face]
    return update,reports,contact_reports,dynamics_reports


def main():
    import bpy
    rig,output=sys.argv[sys.argv.index('--')+1:];path=Path(output)
    require(not path.exists(),'Choose unused probe output');write(path,probe(bpy,rig))

if __name__=='__main__':main()
