"""Reviewed local Blender collection donors with native finish and deformation preservation."""
import math
from visual_asset_engine.construction.contracts import require,fields,ident,text,vec,num,file,sha

def validate(root,row):
    path=file(root,row['path']);require(path.suffix.lower()=='.blend','Native collection donor needs a local Blender file')
    require(row['finish']=='preserve' and 'material' not in row,'Native collection donor retains its complete shader graph; edit a reviewed derivative for replacements')
    cfg=fields(row['native'],('collection','auxiliaries','anchor','frames','sha256'),label='native collection donor')
    text(cfg['collection'],'source collection');require(cfg['sha256']==sha(path),'Native donor source bytes changed')
    require(isinstance(row['parts'],dict) and 1<=len(row['parts'])<=128,'Declare every source geometry object')
    aux=cfg['auxiliaries'];require(isinstance(aux,dict) and len(aux)<=128,'Invalid native auxiliary mapping')
    require(not set(row['parts'])&set(aux),'Geometry and auxiliary names overlap')
    for src,dest in {**row['parts'],**aux}.items():text(src,'source object name');ident(dest)
    ident(cfg['anchor']);dest=[*row['parts'].values(),*aux.values(),cfg['anchor']]
    require(len(dest)==len(set(dest)),'Native donor target names must be unique')
    fs=cfg['frames'];require(isinstance(fs,list) and 1<=len(fs)<=600 and all(type(x) is int and 1<=x<=100000 for x in fs) and sorted(set(fs))==fs,'Native donor sample frames must be strictly ordered')
    return path

def _coords():
    return {'studs_per_unit':1,'rotation':[[1,0,0],[0,1,0],[0,0,1]],'translation':[0,0,0]}

def _snap(bpy,objects,frames):
    """Use the native publication sampler, including actual shader/rig attributes."""
    from visual_asset_engine.construction import native_publication as N
    by={o.name:o for o in objects};geometry={};rows=[];work=0
    for f in frames:
        surface,row=N.sample(bpy,by,_coords(),[0,0,0],None,(),f)
        work+=sum(len(m['vertices']) for m in surface['components'].values())
        require(work<=2_000_000,'Native donor evaluated geometry budget exceeded')
        geometry[f]=surface['components'];rows.append(row)
    return geometry,rows

def _rig_proofs(bpy,objects,frames):
    """Check actual weighted native meshes and non-rest evaluated deformation."""
    import hashlib,json
    from visual_asset_engine.construction.native_publication import scalar
    arms=[o for o in objects if o.type=='ARMATURE'];result={}
    scene=bpy.context.scene
    for arm in arms:
        meshes=[o for o in objects if o.type=='MESH' and any(m.type=='ARMATURE' and m.object==arm for m in o.modifiers)]
        if not meshes:continue
        require(all(sum(m.type=='ARMATURE' for m in o.modifiers)==1 for o in meshes),'Native donor supports one armature owner per skinned mesh')
        deform={b.name for b in arm.data.bones if b.use_deform}
        weights=0
        for o in meshes:
            groups={g.index for g in o.vertex_groups if g.name in deform}
            require(groups,'Native donor armature has no corresponding weight groups')
            for v in o.data.vertices:
                total=sum(w.weight for w in v.groups if w.group in groups)
                require(abs(total-1)<=.002,'Native donor requires normalized deform weights on every skinned vertex')
                weights+=1
        samples={};maximum=0.;first_pose=None;first_verts=None;pose_changed=False
        for f in frames:
            scene.frame_set(f);bpy.context.view_layer.update();dg=bpy.context.evaluated_depsgraph_get()
            ev_arm=arm.evaluated_get(dg)
            pose=[scalar(b.matrix) for b in ev_arm.pose.bones]
            positions=[]
            for o in meshes:
                ev=o.evaluated_get(dg);m=ev.to_mesh()
                try:positions.extend([list(v.co) for v in m.vertices])
                finally:ev.to_mesh_clear()
            if first_verts is None:first_verts=positions;first_pose=pose
            require(len(first_verts)==len(positions),'Native donor deformation changes topology')
            displacement=max((math.dist(a,b) for a,b in zip(first_verts,positions)),default=0.)
            maximum=max(maximum,displacement);pose_changed|=pose!=first_pose
            samples[str(f)]={'local_displacement':round(displacement,8),'pose_sha256':hashlib.sha256(json.dumps(pose,sort_keys=True,separators=(',',':')).encode()).hexdigest()}
        if pose_changed and maximum>1e-6:
            result[arm.name]={'errors':[],'samples':samples,'weighted_vertices':weights,'mesh_ids':sorted(o.name for o in meshes),'maximum_displacement':round(maximum,8),'evidence':'native weighted meshes, evaluated poses and local deformation'}
    return result

def build(root,row,coll):
    import bpy
    from mathutils import Matrix,Euler,Vector
    from visual_asset_engine.construction import native_publication as N
    from .construction_donors import fit_bounds
    path=validate(root,row);cfg=row['native'];mapping={**row['parts'],**cfg['auxiliaries']}
    before=set(bpy.data.objects);before_col=set(bpy.data.collections)
    before_ids=N.owners(before)|set(bpy.data.actions)|set(bpy.data.materials)|set(bpy.data.meshes)|set(bpy.data.armatures)|set(bpy.data.curves)
    require(not (set(mapping)|set(mapping.values())|{cfg['anchor']})&{o.name for o in before},'Native donor source or target object name conflicts with an existing component')
    with bpy.data.libraries.load(str(path),link=False) as (src,dst):
        require(cfg['collection'] in src.collections,'Declared native donor collection missing')
        dst.collections=[cfg['collection']]
    imported=dst.collections[0];require(imported is not None,'Native donor append failed')
    bpy.context.scene.collection.children.link(imported)
    obs=list(imported.all_objects);require(set(obs)==set(bpy.data.objects)-before and set(o.name for o in obs)==set(mapping),'Native donor imported unexpected or missing objects')
    require(not ((N.owners(obs)|N.animation(obs))&before_ids),'Native donor reused mutable data from another scene object')
    for o in obs:
        require((o.name in row['parts'] and o.type in N.GEOMETRY) or (o.name in cfg['auxiliaries'] and o.type in ('ARMATURE','EMPTY')),'Native donor object role differs from declaration')
    original={o.name:o for o in obs}
    for i,o in enumerate(obs):
        temporary=f'_NativeDonorTemp_{i}'
        require(bpy.data.objects.get(temporary) is None,'Temporary native donor identity conflict');o.name=temporary
    for source,o in original.items():
        o.name=mapping[source];require(o.name==mapping[source],'Native donor destination name unavailable')
        o['studio_component_id']=o.name
        if coll not in o.users_collection:coll.objects.link(o)
        for owner in list(o.users_collection):
            if owner!=coll:owner.objects.unlink(o)
    for c in list(set(bpy.data.collections)-before_col):
        if c!=coll:bpy.data.collections.remove(c)
    by,actions=N.validate_objects(obs);fs=cfg['frames'];scene=bpy.context.scene
    # Keyframed donors must have full local clock evidence, including motion.
    if actions:require(fs==list(range(scene.frame_start,scene.frame_end+1)),'Animated native donor requires every local frame')
    else:require(fs==[scene.frame_start] or fs==list(range(scene.frame_start,scene.frame_end+1)),'Static native donor must include the local start frame')
    animation=N.animation_signature(by);geometry,source_rows=_snap(bpy,obs,fs)
    R=Euler([math.radians(v) for v in row.get('rotation',[0,0,0])]).to_matrix()
    points=[list(R@Vector(p)) for m in geometry[fs[0]].values() for p in m['vertices']]
    bounds=[[min(v[i] for v in points) for i in range(3)],[max(v[i] for v in points) for i in range(3)]]
    fit=row['fit'];amount,shift,expected=fit_bounds(bounds,fit['axis'],fit['dimension'],row.get('position',[0,0,0]))
    T=Matrix.Translation(Vector(shift))@Matrix.Scale(amount,4)@R.to_4x4()
    anchor=bpy.data.objects.new(cfg['anchor'],None);coll.objects.link(anchor);anchor.matrix_world=T;anchor['studio_component_id']=anchor.name
    for o in obs:
        if o.parent is None:
            # Root local channels are not rewritten: the fit becomes a parent
            # transform, so animation, weights and shape keys survive.
            basis=o.matrix_basis.copy();o.parent=anchor;o.matrix_parent_inverse=Matrix.Identity(4);o.matrix_basis=basis
    bpy.context.view_layer.update()
    require(N.animation_signature({o.name:o for o in obs})==animation,'Native donor action curves changed during fitting')
    fitted,fitted_rows=_snap(bpy,[*obs,anchor],fs)
    residual=0.
    for f in fs:
        require(set(geometry[f])==set(fitted[f]),'Native donor geometry ownership changed')
        for n,m in geometry[f].items():
            a=fitted[f][n];require(a['triangles']==m['triangles'] and len(a['vertices'])==len(m['vertices']),'Native donor evaluated topology changed')
            residual=max(residual,max(math.dist(T@Vector(p),q) for p,q in zip(m['vertices'],a['vertices'])))
    require(residual<=fit['tolerance'],'Native donor evaluated fit exceeds tolerance')
    proofs=_rig_proofs(bpy,obs,fs)
    scene.frame_set(fs[0]);bpy.context.view_layer.update()
    record={'source_sha256':sha(path),'source_bounds_oriented':bounds,'scale':amount,'translation':shift,'expected_bounds':expected,'finish':'preserve','native':True,
            'source_samples':source_rows,'fitted_samples':fitted_rows,'maximum_fit_residual':round(residual,9),
            'animation_sha256':animation,'auxiliaries':sorted(cfg['auxiliaries'].values()),'anchor':anchor.name,'rig_proofs':proofs}
    return [original[n] for n in sorted(row['parts'])],record

def audit(row,record,actual,objects,root):
    import bpy
    from visual_asset_engine.construction import native_publication as N
    path=validate(root,row);cfg=row['native'];others=[bpy.data.objects[n] for n in record['auxiliaries']];anchor=bpy.data.objects[record['anchor']]
    obs=[*objects,*others];by,_=N.validate_objects([*obs,anchor])
    _,samples=_snap(bpy,[*obs,anchor],cfg['frames']);proofs=_rig_proofs(bpy,obs,cfg['frames'])
    bpy.context.scene.frame_set(cfg['frames'][0]);bpy.context.view_layer.update()
    expected=record['expected_bounds'];tol=row['fit']['tolerance']
    ok=sha(path)==record['source_sha256'] and all(abs(a-b)<=tol for a,b in zip(sum(actual,[]),sum(expected,[]))) and samples==record['fitted_samples'] and proofs==record['rig_proofs'] and N.animation_signature({o.name:o for o in obs})==record['animation_sha256']
    return {**record,'actual_bounds':actual,'pass':ok}
