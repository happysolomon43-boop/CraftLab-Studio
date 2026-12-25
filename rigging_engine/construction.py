"""Shared character/creature construction and sampled deformation checks.
No automatic anatomical inference; explicit segment and region masks are required.
"""
from visual_asset_engine.construction.contracts import *
from visual_asset_engine.modeling.construction_geometry import weight_segments, edge_audit


def validate_rig(raw,objects,timeline):
    fields(raw,('id','mesh','bones','regions','temperature','samples','rest_frame','limits'),('keys','max_influences','shapes','attachments','explicit_weights'),'rig');ident(raw['id']);require(raw['mesh'] in objects,'Unknown skinned component');bones=rows(raw['bones'],'bones',256);require(bones,'No bones');seen=set()
    for n,b in bones.items():
        fields(b,('id','head','tail','deform'),('parent','connected'),'bone');a,z=vec(b['head']),vec(b['tail']);require(math.dist(a,z)>1e-5,'Degenerate bone');require(type(b['deform'])is bool,'Bone deform flag');require(b.get('parent') is None or b['parent'] in seen,'Bone parent must precede child')
        if b.get('connected'):require(b.get('parent') and math.dist(bones[b['parent']]['tail'],a)<1e-6,'Connected bone endpoints differ')
        seen.add(n)
    require(any(b['deform'] for b in bones.values()),'No deform bones');num(raw['temperature'],.00001,100);require(type(raw.get('max_influences',4))is int and 1<=raw.get('max_influences',4)<=8,'Invalid max influences')
    require(isinstance(raw['regions'],list) and (raw['regions'] or 'explicit_weights' in raw),'Explicit eligible weight regions required')
    if 'explicit_weights' in raw:
        ws=raw['explicit_weights'];deforming={n for n,b in bones.items() if b['deform']};require(not raw['regions'] and isinstance(ws,list) and 3<=len(ws)<=200000,'Invalid transferred skin weights');require(all(isinstance(w,dict) and 1<=len(w)<=raw.get('max_influences',4) and set(w)<=deforming and all(type(v) in (int,float) and math.isfinite(v) and 0<v<=1 for v in w.values()) and abs(sum(w.values())-1)<=1e-6 for w in ws),'Invalid transferred normalized skin weights')
    for r in raw['regions']:
        fields(r,('min','max','bones'),label='weight region');lo,hi=vec(r['min']),vec(r['max']);require(all(a<b for a,b in zip(lo,hi)),'Empty weight region');require(isinstance(r['bones'],list) and r['bones'] and all(n in bones and bones[n]['deform'] for n in r['bones']),'Unknown/nondeforming weight bone')
    f0,f1=timeline['start'],timeline['end'];rest=raw['rest_frame'];require(type(rest)is int and rest==f0,'Rest frame must be the working first frame');samples=raw['samples'];require(isinstance(samples,list) and 1<=len(samples)<=256 and len(set(samples))==len(samples) and all(type(f)is int and f0<=f<f1 and f!=rest for f in samples),'Non-rest exercise frames required')
    limits=fields(raw['limits'],('min_ratio','max_ratio','rest_tolerance'),label='rig limits');num(limits['min_ratio'],.01,1);num(limits['max_ratio'],1,100);num(limits['rest_tolerance'],0,.1)
    for bone,keys in raw.get('keys',{}).items():
        require(bone in bones and isinstance(keys,list) and keys,'Invalid keyed bone');last=f0-1
        for k in keys:
            fields(k,('frame','rotation'),('location',),'bone key');require(type(k['frame'])is int and f0<=k['frame']<f1 and k['frame']>last,'Pose frames must increase');last=k['frame'];vec(k['rotation'],3,-3600,3600);vec(k.get('location',[0,0,0]));
        require(keys[0]['frame']==rest and all(abs(x)<1e-8 for x in keys[0]['rotation']+keys[0].get('location',[0,0,0])),'Keyed bones must begin at neutral rest')
    for name,s in rows(raw.get('shapes',[]),'shape keys',128).items():
        fields(s,('id','deltas','keys'),label='shape key');require(isinstance(s['deltas'],list) and s['deltas'] and len(s['deltas'])<=250000,'Shape needs vertex deltas');used=set()
        for delta in s['deltas']:
            fields(delta,('vertex','offset'),label='shape delta');i=delta['vertex'];require(type(i)is int and i>=0 and i not in used,'Duplicate/invalid shape vertex');used.add(i);vec(delta['offset'])
        require(isinstance(s['keys'],list) and s['keys'],'Shape needs keyframes');last=f0-1
        for key in s['keys']:
            fields(key,('frame','value'),label='shape key frame');require(type(key['frame'])is int and f0<=key['frame']<f1 and key['frame']>last,'Invalid shape frame');last=key['frame'];num(key['value'],0,1)
        require(s['keys'][0]=={'frame':rest,'value':0},'Shapes must begin at neutral rest')
    used=set()
    for attachment in raw.get('attachments',[]):
        fields(attachment,('object','bone'),label='rig attachment');require(attachment['object'] in objects and attachment['object']!=raw['mesh'] and attachment['object'] not in used and attachment['bone'] in bones,'Invalid or duplicate bone attachment');used.add(attachment['object'])
    return raw


def build(raw,ob,coll,objects):
    import bpy
    from mathutils import Matrix
    require(ob.type=='MESH' and ob.parent is None and not ob.modifiers and not ob.data.shape_keys and not len(ob.vertex_groups),'Declarative skinning requires an unparented, finalized, stable mesh')
    bpy.context.view_layer.update()
    # Bake object transform into mesh so bones, weights and region masks share world coordinates.
    ob.data=ob.data.copy();ob.data.transform(ob.matrix_world);ob.matrix_world=Matrix.Identity(4)
    arm=bpy.data.armatures.new(raw['id']);rig=bpy.data.objects.new(raw['id'],arm);coll.objects.link(rig);bpy.context.view_layer.objects.active=rig;rig.select_set(True)
    bpy.ops.object.mode_set(mode='EDIT')
    try:
        for b in raw['bones']:
            bone=arm.edit_bones.new(b['id']);bone.head=b['head'];bone.tail=b['tail'];bone.use_deform=b['deform']
            if b.get('parent'):bone.parent=arm.edit_bones[b['parent']];bone.use_connect=b.get('connected',False)
    finally:bpy.ops.object.mode_set(mode='OBJECT')
    deform={b['id']:(b['head'],b['tail']) for b in raw['bones'] if b['deform']};points=[]
    for v in ob.data.vertices:
        p=list(v.co);allowed=set()
        for r in raw['regions']:
            if all(a-1e-8<=x<=b+1e-8 for a,x,b in zip(r['min'],p,r['max'])):allowed.update(r['bones'])
        points.append((p,allowed))
    ws=raw['explicit_weights'] if 'explicit_weights' in raw else weight_segments(points,deform,raw['temperature'],raw.get('max_influences',4));require(len(ws)==len(ob.data.vertices),'Transferred weights do not cover native vertices');groups={k:ob.vertex_groups.new(name=k) for k in deform}
    for i,w in enumerate(ws):
        for k,v in w.items():groups[k].add([i],v,'REPLACE')
    mod=ob.modifiers.new('Skin','ARMATURE');mod.object=rig;mod.use_deform_preserve_volume=True
    for name,keys in raw.get('keys',{}).items():
        pb=rig.pose.bones[name];pb.rotation_mode='XYZ'
        for k in keys:
            pb.rotation_euler=[math.radians(v) for v in k['rotation']];pb.location=k.get('location',[0,0,0]);pb.keyframe_insert('rotation_euler',frame=k['frame']);pb.keyframe_insert('location',frame=k['frame'])
    if raw.get('shapes'):
        ob.shape_key_add(name='Basis')
        for shape in raw['shapes']:
            key=ob.shape_key_add(name=shape['id']);key.slider_min=0;key.slider_max=1
            for d in shape['deltas']:
                require(d['vertex']<len(key.data),'Shape delta vertex out of range');key.data[d['vertex']].co+=__import__('mathutils').Vector(d['offset'])
            for k in shape['keys']:
                key.value=k['value'];key.keyframe_insert('value',frame=k['frame'])
    bpy.context.scene.frame_set(raw['rest_frame']);bpy.context.view_layer.update()
    for a in raw.get('attachments',[]):
        target=objects[a['object']][0];require(target.parent is None,'Bone-attached object already parented');mw=target.matrix_world.copy();target.parent=rig;target.parent_type='BONE';target.parent_bone=a['bone'];target.matrix_world=mw
    bpy.context.view_layer.update();return rig


def audit(raw,ob,rig,objects):
    import bpy
    scene=bpy.context.scene;frame=scene.frame_current;errors=[];samples={};limits=raw['limits']
    def evalmesh():
        bpy.context.view_layer.update();ev=ob.evaluated_get(bpy.context.evaluated_depsgraph_get());m=ev.to_mesh()
        try:return [list(v.co) for v in m.vertices],[tuple(e.vertices) for e in m.edges],[tuple(p.vertices) for p in m.polygons]
        finally:ev.to_mesh_clear()
    base=[list(v.co) for v in ob.data.vertices];edges=[tuple(e.vertices) for e in ob.data.edges];faces=[tuple(p.vertices) for p in ob.data.polygons];groups={g.index:g.name for g in ob.vertex_groups};deform={b.name for b in rig.data.bones if b.use_deform}
    for v in ob.data.vertices:
        w=[g.weight for g in v.groups if groups[g.group] in deform]
        if not w or abs(sum(w)-1)>.001:errors.append(f'{ob.name}: invalid weights vertex {v.index}')
        if 'explicit_weights' in raw:
            expected=raw['explicit_weights'][v.index];actual={groups[g.group]:g.weight for g in v.groups if g.weight>0};require(set(actual)==set(expected) and all(abs(actual[k]-expected[k])<1e-5 for k in expected),'Native transferred weights differ from foundation')
    if 'explicit_weights' in raw:
        shapes=ob.data.shape_keys
        wanted={s['id']:s for s in raw.get('shapes',[])}
        actual={k.name:k for k in shapes.key_blocks if k!=shapes.reference_key} if shapes else {}
        require(set(actual)==set(wanted),'Native retained shape keys differ')
        for n,s in wanted.items():
            offsets={d['vertex']:d['offset'] for d in s['deltas']}
            require(all(math.dist(v.co,[p[j]+offsets.get(i,[0,0,0])[j] for j in range(3)])<=1e-5 for i,(v,p) in enumerate(zip(actual[n].data,base))),'Native transferred shape deltas differ')
    try:
        scene.frame_set(raw['rest_frame']);rest,e,f=evalmesh();require(len(base)==len(rest) and e==edges and f==faces,'Stable rest topology required');drift=max(math.dist(a,b) for a,b in zip(base,rest));require(math.isfinite(drift),'Nonfinite rest');
        if drift>limits['rest_tolerance']:errors.append(f'{ob.name}: rest drift {drift}')
        def attachment_matrix(a):
            target=bpy.data.objects[objects[a['object']][0]];require(target.parent==rig and target.parent_type=='BONE' and target.parent_bone==a['bone'],'Attachment binding changed');return (rig.matrix_world@rig.pose.bones[a['bone']].matrix).inverted()@target.matrix_world
        attach={a['object']:attachment_matrix(a) for a in raw.get('attachments',[])};moved=False
        for frame_ in raw['samples']:
            scene.frame_set(frame_);p,e,f=evalmesh();require(e==edges and f==faces,'Pose topology changed');r=edge_audit(rest,p,edges,limits['min_ratio'],limits['max_ratio']);r['coordinates_sha256']=canonical([[round(x,6) for x in v] for v in p]);samples[str(frame_)]=r;moved=moved or any(math.dist(a,b)>1e-6 for a,b in zip(rest,p))
            r['attachment_drift']={}
            for a in raw.get('attachments',[]):
                before=attach[a['object']];after=attachment_matrix(a);drift_=max(abs(before[i][j]-after[i][j]) for i in range(4) for j in range(4));r['attachment_drift'][a['object']]=round(drift_,8)
                if drift_>max(limits['rest_tolerance'],1e-5):errors.append('Bone attachment drift '+a['object'])
            if r['violations']:errors.append(f'{ob.name}: edge violations at frame {frame_}')
        if not moved:errors.append(f'{ob.name}: no exercised deformation')
    finally:scene.frame_set(frame)
    return {'mesh':ob.name,'rig':rig.name,'rest_drift':drift,'samples':samples,'errors':errors,'limits':'Sampled local edges and normalized weights; not collision, continuous animation or likeness certification.'}
