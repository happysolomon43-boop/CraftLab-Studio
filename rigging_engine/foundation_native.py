"""Edit the rest geometry of a native mesh without replacing its rig or UV loops.
All edits are in object-local coordinates. A sculpt is not a new rig calibration.
"""
import math
import re
from studio_core.types import token
from visual_asset_engine.modeling.sculpt_pipeline.foundation import evaluate, fields, need, TOOLS


def validate_edits(spec):
    fields(spec, ('source_sha256','meshes'))
    need(isinstance(spec['source_sha256'],str) and re.fullmatch(r'[0-9a-f]{64}',spec['source_sha256']) is not None,'Exact native foundation source hash required')
    meshes=spec['meshes'];need(isinstance(meshes,dict) and 1<=len(meshes)<=64,'Invalid native mesh selection')
    for name,row in meshes.items():
        need(isinstance(name,str) and 0<len(name)<=256,'Invalid mesh name')
        fields(row,('geometry_sha256','regions','operations'))
        need(isinstance(row['geometry_sha256'],str) and re.fullmatch(r'[0-9a-f]{64}',row['geometry_sha256']) is not None,'Exact source mesh hash required')
        need(isinstance(row['regions'],dict) and len(row['regions'])<=128,'Invalid native selection regions')
        need(isinstance(row['operations'],list) and 1<=len(row['operations'])<=64 and all(isinstance(op,dict) and op.get('tool') in TOOLS for op in row['operations']),'Rig-preserving edits require topology-preserving tools; transfer topology separately')
    return spec


def capture(obj):
    """Capture actual rest mesh, including corner UVs and all weight/shape channels."""
    need(obj.type=='MESH','Expected mesh object');m=obj.data;m.calc_loop_triangles()
    need(len(m.vertices)<=300000 and len(m.loop_triangles)<=600000 and len(m.loops)<=1800000,'Native mesh exceeds capture budget')
    g={'vertices':[[float(x) for x in v.co] for v in m.vertices],'faces':[list(t.vertices) for t in m.loop_triangles],'uvs':None}
    names={v.index:v.name for v in obj.vertex_groups}
    weights=[{names[w.group]:float(w.weight) for w in v.groups if w.weight>0} for v in m.vertices]
    layers={layer.name:[list(uv.uv) for uv in layer.data] for layer in m.uv_layers}
    keys=m.shape_keys;shapes={k.name:{'relative_key':k.relative_key.name if k.relative_key else None,'coordinates':[list(v.co) for v in k.data]} for k in keys.key_blocks} if keys else {}
    need(sum(len(v['coordinates']) for v in shapes.values())<=2000000,'Native shape budget exceeded')
    armatures=[]
    for mod in obj.modifiers:
        if mod.type=='ARMATURE' and mod.object:
            arm=mod.object;armatures.append({'object':arm.name,'matrix_world':[list(r) for r in arm.matrix_world],'bones':[{ 'name':b.name,'parent':b.parent.name if b.parent else None,'head':list(b.head_local),'tail':list(b.tail_local),'matrix':[list(r) for r in b.matrix_local],'deform':bool(b.use_deform)} for b in arm.data.bones]})
    return {'geometry':g,'geometry_sha256':token(g),'corner_uvs':layers,'corner_vertices':[l.vertex_index for l in m.loops],'triangle_loops':[list(t.loops) for t in m.loop_triangles],'triangle_polygons':[t.polygon_index for t in m.loop_triangles],'shape_reference':keys.reference_key.name if keys else None,'weights':weights,'shape_keys':shapes,'relative_shapes':bool(keys.use_relative) if keys else None,'materials':[s.material.name if s.material else None for s in obj.material_slots],'polygon_materials':[p.material_index for p in m.polygons],'polygon_loops':[list(p.loop_indices) for p in m.polygons],'matrix_world':[list(r) for r in obj.matrix_world],'armatures':armatures,'parent':obj.parent.name if obj.parent else None,'parent_bone':obj.parent_bone,'parent_type':obj.parent_type,'modifiers':[{'name':v.name,'type':v.type} for v in obj.modifiers]}


def plan_edit(snapshot,row):
    """Resolve semantic regions using actual vertex groups or local bounds."""
    g=snapshot['geometry'];need(snapshot['geometry_sha256']==token(g)==row['geometry_sha256'],'Native rest geometry differs from inspected foundation')
    regions={};weights=snapshot['weights'];available=set().union(*(set(w) for w in weights))
    for name,selection in row['regions'].items():
        if isinstance(selection,dict) and 'groups' in selection:
            fields(selection,('groups',));groups=selection['groups'];need(isinstance(groups,list) and groups and all(isinstance(k,str) for k in groups) and len(set(groups))==len(groups) and set(groups)<=available,'Unknown or empty native bone/vertex group selection')
            regions[name]=[min(1.,sum(w.get(k,0.) for k in groups)) for w in weights]
        else:regions[name]=selection
    # Legacy calibrated bodies can contain zero-area source triangles. Preserve their
    # indices/UVs/weights, but never permit new degenerate faces. Do not waive this
    # guard for portable or newly authored geometry.
    import numpy as np
    p=np.asarray(g['vertices'],float)[np.asarray(g['faces'],int)]
    degenerate=frozenset(np.flatnonzero(np.sum(np.cross(p[:,1]-p[:,0],p[:,2]-p[:,0])**2,axis=1)<=1e-16).tolist())
    result=evaluate({'schema':'studio-foundation-edit/v1','base':g,'attributes':{'regions':regions},'operations':row['operations']},legacy_degenerate=degenerate)
    result['evidence']['preexisting_degenerate_triangles']=sorted(degenerate)
    need(result['geometry']['faces']==g['faces'] and len(result['geometry']['vertices'])==len(g['vertices']),'Native edit changed ordered topology')
    return result


def shifted_shapes(snapshot,edited):
    """Preserve existing relative shape displacement by moving all shape bases alike."""
    shapes=snapshot['shape_keys'];need(not shapes or snapshot['relative_shapes'] is True,'Absolute shape key animation needs explicit reconstruction')
    before=snapshot['geometry']['vertices'];after=edited['vertices']
    need(len(before)==len(after),'Native shape correspondence changed')
    return {name:[[float(x+a-b) for x,a,b in zip(v,p,q)] for v,p,q in zip(row['coordinates'],after,before)] for name,row in shapes.items()}


def apply(obj,row):
    before=capture(obj);result=plan_edit(before,row);after=result['geometry'];shapes=shifted_shapes(before,after)
    need(obj.data.users==1,'Shared native mesh must be copied before editing')
    # Preserve mesh datablock, material assignments, UV loops, vertex groups,
    # modifiers, drivers, skeleton and relative shape relationships.
    for v,co in zip(obj.data.vertices,after['vertices']):v.co=co
    if shapes:
        for key in obj.data.shape_keys.key_blocks:
            for v,co in zip(key.data,shapes[key.name]):v.co=co
    obj.data.update();actual=capture(obj)
    for key in ('corner_uvs','corner_vertices','polygon_loops','shape_reference','weights','relative_shapes','materials','polygon_materials','armatures','parent','parent_bone','parent_type','modifiers'):
        need(before[key]==actual[key],'Native foundation edit altered protected attribute: '+key)
    from visual_asset_engine.modeling.sculpt_pipeline.native_edit import geometry
    # Blender may re-tessellate quads/ngons after a geometric edit. Native polygon
    # loops (not generated render triangles) define the preserved topology.
    import numpy as np
    from collections import Counter
    p=np.asarray(actual['geometry']['vertices'],float)[np.asarray(actual['geometry']['faces'],int)]
    legacy=np.flatnonzero(np.sum(np.cross(p[:,1]-p[:,0],p[:,2]-p[:,0])**2,axis=1)<=1e-16).tolist()
    old=Counter(before['triangle_polygons'][i] for i in result['evidence']['preexisting_degenerate_triangles'])
    new=Counter(actual['triangle_polygons'][i] for i in legacy)
    need(not new-old,'Native edit introduced degenerate tessellation in a polygon: '+str(dict(new-old)))
    geometry(actual['geometry'],legacy_degenerate=legacy)
    need(len(actual['geometry']['vertices'])==len(after['vertices']) and all(math.dist(a,b)<=1e-5*max(1.,math.sqrt(sum(x*x for x in b))) for a,b in zip(actual['geometry']['vertices'],after['vertices'])),'Native mesh write differs from evaluated edit')
    need(set(actual['shape_keys'])==set(shapes),'Native shape set changed')
    for name,rows in shapes.items():
        need(actual['shape_keys'][name]['relative_key']==before['shape_keys'][name]['relative_key'] and all(math.dist(a,b)<=1e-5*max(1.,math.sqrt(sum(x*x for x in b))) for a,b in zip(actual['shape_keys'][name]['coordinates'],rows)),'Native corrective shapes changed unexpectedly')
    return {'operation':result['evidence'],'authored_edit_sha256':token(row),'before_sha256':token(before),'after_sha256':token(actual),'rest_geometry_sha256':actual['geometry_sha256'],'requires_pose_and_wardrobe_review':True}


def named(items,name):
    """Exact datablock name, else the single ``name.NNN`` collision copy; never guess."""
    exact=[o for o in items if o.name==name]
    if len(exact)==1:return exact[0]
    matches=[o for o in items if re.fullmatch(re.escape(name)+r'\.\d{3,}',o.name)]
    need(len(matches)==1,'Missing or ambiguous appended datablock: '+name)
    return matches[0]


def apply_selection(objects,spec,source_sha256):
    validate_edits(spec);need(spec['source_sha256']==source_sha256,'Native foundation source changed')
    selected={name:named([o for o in objects if o.type=='MESH'],name) for name in spec['meshes']}
    need(len(set(selected.values()))==len(selected),'Duplicate native mesh selection')
    # Preflight every edit before touching scene data.
    for name,obj in selected.items():
        snap=capture(obj);r=plan_edit(snap,spec['meshes'][name]);shifted_shapes(snap,r['geometry'])
    receipts={}
    for name,obj in selected.items():
        if obj.data.users>1:obj.data=obj.data.copy()
        receipts[name]=apply(obj,spec['meshes'][name])
    return receipts


def verify_receipts(spec, receipts):
    validate_edits(spec)
    need(isinstance(receipts,dict) and set(receipts)==set(spec['meshes']),'Missing evaluated Starter sculpt evidence')
    for name,row in spec['meshes'].items():
        r=receipts[name];e=r.get('operation',{});ops=e.get('operations',[])
        need(r.get('authored_edit_sha256')==token(row) and e.get('base_geometry_sha256')==row['geometry_sha256'] and len(ops)==len(row['operations']) and [x.get('tool') for x in ops]==[x['tool'] for x in row['operations']] and e.get('base_topology')==e.get('ordered_topology') and e.get('geometry_sha256')!=e.get('base_geometry_sha256'),'Starter sculpt evidence does not match authored mesh or operations')
        need(ops[0].get('input_sha256')==row['geometry_sha256'] and all(a.get('output_sha256')==b.get('input_sha256') for a,b in zip(ops,ops[1:])) and ops[-1].get('output_sha256')==e.get('geometry_sha256'),'Starter sculpt operation lineage differs')
        need(r.get('before_sha256')!=r.get('after_sha256') and r.get('requires_pose_and_wardrobe_review') is True,'Starter sculpt review evidence missing')
        need(all(isinstance(r.get(k),str) and re.fullmatch(r'[0-9a-f]{64}',r[k]) for k in ('before_sha256','after_sha256','rest_geometry_sha256')),'Invalid native sculpt digest')
    return True


def validate_garment_fit(cfg):
    from visual_asset_engine.modeling.sculpt_pipeline.foundation import number
    fields(cfg,('body_meshes','clearance','maximum'),('iterations',))
    names=cfg['body_meshes'];need(isinstance(names,list) and 1<=len(names)<=16 and all(isinstance(n,str) and n for n in names) and len(set(names))==len(names),'Select explicit native garment body surfaces')
    number(cfg['clearance'],0,1);number(cfg['maximum'],1e-6,10);n=cfg.get('iterations',4);need(type(n)is int and 1<=n<=16,'Invalid garment fitting budget')
    return cfg


def evaluated_surface(bpy,objects,coordinate_matrix):
    """Triangulated evaluated surface in the caller's chosen local coordinate frame."""
    from visual_asset_engine.modeling.sculpt_pipeline.native_edit import geometry
    dg=bpy.context.evaluated_depsgraph_get();vertices=[];faces=[]
    for obj in objects:
        e=obj.evaluated_get(dg);mesh=e.to_mesh()
        try:
            mesh.calc_loop_triangles();transform=coordinate_matrix@e.matrix_world;offset=len(vertices);need(len(vertices)+len(mesh.vertices)<=200000 and len(faces)+len(mesh.loop_triangles)<=400000,'Evaluated surface exceeds geometry budget')
            vertices.extend([list(transform@v.co) for v in mesh.vertices]);reverse=transform.to_3x3().determinant()<0
            for t in mesh.loop_triangles:
                f=[offset+i for i in t.vertices];faces.append(f[::-1] if reverse else f)
        finally:e.to_mesh_clear()
    return geometry({'vertices':vertices,'faces':faces,'uvs':None})


def fit_native_garment(bpy,garment,bodies,cfg):
    from rigging_engine.surface_fit import fit
    validate_garment_fit(cfg);need(not garment.modifiers and not garment.data.shape_keys and garment.data.users==1,'Native rigid garment fitting requires a unique unmodified component')
    bpy.context.view_layer.update();basis=garment.evaluated_get(bpy.context.evaluated_depsgraph_get()).matrix_world.inverted();body=evaluated_surface(bpy,bodies,basis);g=capture(garment)['geometry'];r=fit({'schema':'studio-surface-fit/v1','body':body,'garment':g,**{k:v for k,v in cfg.items() if k!='body_meshes'}})
    for v,co in zip(garment.data.vertices,r['geometry']['vertices']):v.co=co
    garment.data.update()
    from visual_asset_engine.modeling.sculpt_pipeline.foundation import normals
    import numpy as np
    garment.data.normals_split_custom_set_from_vertices(normals(np.asarray(r['geometry']['vertices'],float),r['geometry']['faces']).tolist())
    bpy.context.view_layer.update();actual=capture(garment)['geometry'];need(actual['faces']==r['geometry']['faces'] and all(math.dist(a,b)<=1e-5*max(1.,math.sqrt(sum(x*x for x in b))) for a,b in zip(actual['vertices'],r['geometry']['vertices'])),'Native garment surface write differs from computed fit')
    return {**r['evidence'],'authored_fit_sha256':token(cfg)}


def verify_garment_receipts(configs, fits):
    need(isinstance(fits,dict) and set(fits)==set(configs),'Missing actual Starter garment fit evidence')
    for ident,cfg in configs.items():
        validate_garment_fit(cfg);f=fits[ident]
        need(isinstance(f,dict) and f.get('schema')=='studio-surface-fit-result/v1' and f.get('minimum_sampled_normal_clearance',-1)>=cfg['clearance']-1e-5 and f.get('max_displacement',1e9)<=cfg['maximum']+1e-8 and f.get('requires_pose_review') is True and f.get('authored_fit_sha256')==token(cfg),'Starter garment fit did not satisfy required sampled clearance')
    return True


def portable(snapshot, uv_layer):
    """Create a reviewed seam-split portable surface for transfer/authoring.
    Rig controls, non-deform groups, material graphs and corner attributes remain
    in the native inspection/source; this is not a full native rig migration.
    """
    from visual_asset_engine.modeling.sculpt_pipeline.native_edit import geometry
    from visual_asset_engine.modeling.sculpt_pipeline.foundation import validate_attributes
    g=geometry(snapshot['geometry']);need(token(g)==snapshot['geometry_sha256'],'Native inspection geometry fingerprint differs')
    layers=snapshot['corner_uvs'];need((uv_layer is None and not layers) or uv_layer in layers,'Select an actual source UV layer')
    uvs=layers.get(uv_layer);corners=snapshot['corner_vertices'];triangles=snapshot['triangle_loops'];need(len(triangles)==len(g['faces']) and (uvs is None or len(uvs)==len(corners)),'Invalid native corner correspondence')
    keys={};lineage=[];faces=[];vertices=[];uv=[]
    for face,loops in zip(g['faces'],triangles):
        need(len(loops)==3 and all(type(i)is int and 0<=i<len(corners) for i in loops) and [corners[i] for i in loops]==face,'Native corner-to-vertex correspondence differs')
        row=[]
        for i,j in zip(face,loops):
            tex=tuple(uvs[j]) if uvs is not None else None;k=(i,tex)
            if k not in keys:
                keys[k]=len(vertices);vertices.append(g['vertices'][i]);lineage.append(i)
                if tex is not None:uv.append(list(tex))
            row.append(keys[k])
        faces.append(row)
    out=geometry({'vertices':vertices,'faces':faces,'uvs':uv if uvs is not None else None});attrs={};arms=snapshot['armatures']
    need(len(arms)<=1,'Portable skin reconstruction requires a single armature')
    if arms:
        names={b['name'] for b in arms[0]['bones'] if b['deform']};rows=[];need(len(snapshot['weights'])==len(g['vertices']),'Native weight count differs')
        for i in lineage:
            w={k:v for k,v in snapshot['weights'][i].items() if k in names and v>0};total=sum(w.values());need(total>0,'Unweighted source vertex requires explicit reconstruction');rows.append({k:v/total for k,v in sorted(w.items())})
        attrs['weights']=rows
    elif snapshot.get('parent_type')=='BONE':
        name=snapshot['parent_bone'];need(isinstance(name,str) and name,'Rigid bone attachment lacks bone identity');attrs['weights']=[{name:1.} for i in lineage]
    shapes=snapshot['shape_keys']
    if shapes:
        reference=snapshot['shape_reference'];need(snapshot['relative_shapes'] is True and reference in shapes,'Portable transfer requires relative shape keys');base=shapes[reference]['coordinates'];need(base==g['vertices'],'Shape basis differs from mesh rest geometry')
        attrs['shapes']={}
        for name,row in shapes.items():
            if name==reference:continue
            need(row['relative_key']==reference and len(row['coordinates'])==len(base),'Non-basis relative shape requires explicit reconstruction');attrs['shapes'][name]=[[a-b for a,b in zip(row['coordinates'][i],base[i])] for i in lineage]
    attrs=validate_attributes(attrs,len(vertices));return {'geometry':out,'attributes':attrs,'source_vertex_lineage':lineage,'evidence':{'schema':'studio-native-portable-foundation/v1','inspection_mesh_sha256':token(snapshot),'geometry_sha256':token(out),'attributes_sha256':token(attrs),'uv_layer':uv_layer,'requires_native_reconstruction_and_review':True}}
