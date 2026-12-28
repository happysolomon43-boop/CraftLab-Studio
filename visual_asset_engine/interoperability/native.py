"""Blender-only bounded adapter. No scene publication or artistic acceptance.
The editable .blend remains authoritative; snapshots are measured views of it.
"""
import hashlib, math
from pathlib import Path
from . import contracts as c
from . import dependencies as D
from . import geometry_samples as G
from .coordinates import require, matrix, CANONICAL, validate as coordinate, point, direction


def scalar(x):
    if isinstance(x,bool) or isinstance(x,str) or type(x) is int:return x
    if isinstance(x,float):
        require(math.isfinite(x),'Nonfinite native property');return round(x,7)
    try:return [scalar(v) for v in x]
    except TypeError:raise ValueError('Unsupported native property type: '+type(x).__name__) from None


def mat(m):return [scalar(row) for row in m]


# Single source of truth for both native adapters. Node groups, caches and
# solvers are admitted only under the replay rules in `dependencies`.
GEOMETRY=D.GEOMETRY
MODIFIERS=frozenset({
 'ARMATURE','BEVEL','SUBSURF','MIRROR','SOLIDIFY','TRIANGULATE','WEIGHTED_NORMAL','ARRAY','SCREW',
 'DECIMATE','WELD','CAST','SIMPLE_DEFORM','EDGE_SPLIT','BOOLEAN','SKIN','SHRINKWRAP','MULTIRES',
 'REMESH','DISPLACE','SURFACE_DEFORM','DATA_TRANSFER','LATTICE','CURVE','CORRECTIVE_SMOOTH',
 'NODES','FLUID','CLOTH','COLLISION','MESH_SEQUENCE_CACHE','VOLUME_TO_MESH','MESH_TO_VOLUME',
})


def require_local_modifiers(o,members):
    """Whitelisted type, and every datablock it points at belongs to the subject."""
    for m in o.modifiers:
        require(m.type in MODIFIERS,'Unsupported native modifier '+m.type)
        if D.require_replayable_modifier(m,members):continue
        for prop in m.bl_rna.properties:
            if prop.type=='POINTER' and prop.identifier!='rna_type':
                dep=getattr(m,prop.identifier,None)
                if dep is not None and hasattr(dep,'id_data') and dep.id_data==dep:
                    require(dep in members,'External native modifier dependency '+prop.identifier)


def material_output_linked(nodes):
    """An active output with a surface or a volume shader."""
    return any(n.type=='OUTPUT_MATERIAL' and n.is_active_output and
               (n.inputs['Surface'].is_linked or n.inputs['Volume'].is_linked) for n in nodes)


NODE_PROPS={
 'BSDF_PRINCIPLED':('distribution','subsurface_method'), 'OUTPUT_MATERIAL':('target','is_active_output'),
 'TEX_IMAGE':('interpolation','projection','projection_blend','extension'), 'RGB':(), 'VALUE':(),
 'UVMAP':('uv_map','from_instancer'), 'TEX_COORD':('from_instancer',), 'MAPPING':('vector_type',),
 'NORMAL_MAP':('space','uv_map'), 'BUMP':('invert',), 'MATH':('operation','use_clamp'),
 'VECTOR_MATH':('operation',), 'MIX_RGB':('blend_type','use_alpha','use_clamp'),
 'MIX':('data_type','factor_mode','blend_type','clamp_factor','clamp_result'),
 'SEPARATE_COLOR':('mode',),'COMBINE_COLOR':('mode',),'SEPRGB':(),'COMBRGB':(),
 'SEPARATE_XYZ':(),'COMBINE_XYZ':(),'SEPXYZ':(),'COMBXYZ':(),'EMISSION':(),'BSDF_TRANSPARENT':(),
 'MIX_SHADER':(),'ADD_SHADER':(),'REROUTE':(), 'GAMMA':(), 'INVERT':(),
 'PRINCIPLED_VOLUME':(), 'VOLUME_SCATTER':('phase',), 'VOLUME_ABSORPTION':(), 'VOLUME_INFO':(),
 'BLACKBODY':(), 'FRESNEL':(), 'LAYER_WEIGHT':(), 'AMBIENT_OCCLUSION':('samples','inside','only_local'),
 'DISPLACEMENT':('space',), 'VECTOR_DISPLACEMENT':('space',), 'SUBSURFACE_SCATTERING':('falloff',),
 'NEW_GEOMETRY':(), 'SHADERTORGB':(), 'BSDF_TOON':('component',), 'OBJECT_INFO':(), 'LIGHT_PATH':(),
 'CAMERA':(), 'VECT_TRANSFORM':('vector_type','convert_from','convert_to'), 'HAIR_INFO':(),
 'BSDF_HAIR_PRINCIPLED':('model','parametrization'),
}


def image_signature(im):
    require(im and im.source in ('FILE','TILED') and im.packed_file is not None,'Texture must be embedded as packed files; sequences and external files are unsupported')
    tiles={}
    if im.source=='TILED':
        # UDIM: every declared tile must be packed, and every tile is hashed.
        packed={p.tile_number:p.packed_file for p in im.packed_files}
        require(sorted(packed)==sorted(t.number for t in im.tiles) and len(packed)==len(im.packed_files),'Every UDIM tile must be packed exactly once')
        tiles={str(n):hashlib.sha256(bytes(packed[n].data)).hexdigest() for n in sorted(packed)}
        sha=hashlib.sha256(''.join(n+':'+h+';' for n,h in tiles.items()).encode()).hexdigest()
    else:
        require(len(im.packed_files)==1,'Multiple packed image files unsupported')
        sha=hashlib.sha256(bytes(im.packed_file.data)).hexdigest()
    row={'name':im.name,'sha256':sha,'size':list(im.size),'colorspace':im.colorspace_settings.name,'alpha_mode':im.alpha_mode}
    if tiles:row['tiles']=tiles
    return row


def material_signature(m):
    if m is not None and getattr(m,'is_grease_pencil',False):
        require(m.library is None and not m.animation_data,'Only local static Grease Pencil materials are supported')
        return {'name':m.name,**G.grease_material_signature(m)}
    require(m is not None and m.library is None and m.use_nodes and m.node_tree,'Only local node-based materials are supported')
    require(not m.animation_data and not m.node_tree.animation_data,'Animated material graph requires a later specialized adapter')
    nodes=[];tree=m.node_tree
    for n in sorted(tree.nodes,key=lambda n:n.name):
        require(n.type in NODE_PROPS,'Unsupported shader node '+n.type)
        if n.type=='TEX_COORD':require(n.object is None,'External texture coordinate object unsupported')
        row={'name':n.name,'type':n.type,'mute':bool(n.mute),'properties':{k:scalar(getattr(n,k)) for k in NODE_PROPS[n.type] if hasattr(n,k)}}
        for name in ('inputs','outputs'):
            row[name]=[{'id':s.identifier,'name':s.name,'default':scalar(s.default_value) if hasattr(s,'default_value') else None} for s in getattr(n,name)]
        if n.type=='TEX_IMAGE':row['image']=image_signature(n.image)
        nodes.append(row)
    links=sorted([[l.from_node.name,l.from_socket.identifier,l.to_node.name,l.to_socket.identifier] for l in tree.links])
    require(material_output_linked(tree.nodes),'Missing linked active material output')
    fields=('diffuse_color','metallic','roughness','surface_render_method','use_backface_culling','use_backface_culling_shadow','use_backface_culling_lightprobe','use_transparency_overlap','displacement_method')
    return {'name':m.name,'settings':{k:scalar(getattr(m,k)) for k in fields if hasattr(m,k)},'nodes':nodes,'links':links}


def mesh_signature(mesh,world=None):
    require(len(mesh.vertices)<=c.MAX_VERTICES and len(mesh.polygons)<=c.MAX_FACES and len(mesh.loops)<=1200000,'Native mesh exceeds budget')
    mesh.calc_loop_triangles()
    g={'vertices':[scalar(world@v.co if world is not None else v.co) for v in mesh.vertices],
       'faces':[list(p.vertices) for p in mesh.polygons],
       'uv_layers':{l.name:[scalar(l.data[i].uv) for p in mesh.polygons for i in p.loop_indices] for l in mesh.uv_layers},
       'material_slots':[m.name if m else '' for m in mesh.materials],
       'material_indices':[p.material_index for p in mesh.polygons],'smooth':[bool(p.use_smooth) for p in mesh.polygons]}
    c.geometry(g)
    attrs={}
    # Keep non-derived attribute data (including color layers) in the protection signature.
    for a in mesh.attributes:
        if a.name in ('position','.corner_vert','.corner_edge','.edge_verts') or a.name in g['uv_layers']:continue
        require(len(a.data)<=1200000,'Attribute budget exceeded')
        values=[]
        for item in a.data:
            key=next((k for k in ('value','vector','color','uv') if hasattr(item,k)),None)
            require(key is not None,'Unsupported mesh attribute '+a.name)
            values.append(scalar(getattr(item,key)))
        attrs[a.name]={'type':a.data_type,'domain':a.domain,'values':values}
    return g,{'edges':[list(e.vertices) for e in mesh.edges], 'attributes':attrs,
              'active_uv':mesh.uv_layers.active.name if mesh.uv_layers.active else None,
              'render_uv':[l.name for l in mesh.uv_layers if l.active_render],
              'custom_normals':bool(mesh.has_custom_normals)},[scalar(n.vector) for n in mesh.corner_normals]


def id_of(o):return o.get('studio_component_id') if o else None


def cache_blocks(objects):
    """{datablock: is_sequence} for every file cache the objects read."""
    out={}
    for o in objects:
        if o.type=='VOLUME' and o.data.filepath and o.data.packed_file is None:out[o.data]=bool(o.data.is_sequence)
        for m in getattr(o,'modifiers',()):
            if m.type=='MESH_SEQUENCE_CACHE' and m.cache_file is not None:out[m.cache_file]=bool(m.cache_file.is_sequence)
    return out


def require_mapped_caches(bpy,objects):
    used=cache_blocks(objects)
    for block in [*bpy.data.volumes,*bpy.data.cache_files]:
        if block.filepath and getattr(block,'packed_file',None) is None and block.users:
            require(block in used,'External media/cache is not read by a subject object: '+block.name)
    for block,sequence in used.items():D.cache_members(bpy.path.abspath(block.filepath),sequence)


def driver_targets(objects):
    ids=set(objects)
    for o in objects:
        if o.data is not None:
            ids.add(o.data)
            if getattr(o.data,'shape_keys',None):ids.add(o.data.shape_keys)
    return ids


def supported_scene(bpy):
    scene=bpy.context.scene
    require(len(bpy.data.scenes)==1 and not bpy.data.libraries,'Subject must be a single local scene, no linked libraries')
    require(not bpy.data.movieclips and not bpy.data.sounds,'External media dependencies unsupported')
    require((scene.sequence_editor is None or len(scene.sequence_editor.strips_all)==0),'Video sequence dependency unsupported')
    require(set(bpy.data.objects)==set(scene.objects),'Unmapped or unlinked native objects unsupported')
    members=set(scene.objects);allowed=driver_targets(members)
    require_mapped_caches(bpy,members)
    for o in scene.objects:
        require((o.type in GEOMETRY or o.type in ('ARMATURE','EMPTY')) and not o.library and (o.data is None or not o.data.library),'Unsupported or linked native object '+o.type)
        require(o.instance_type=='NONE' and not o.particle_systems,'Instances and particles require specialized adapter')
        require(o.parent is None or o.parent.name in scene.objects,'Parent is outside subject')
        owners=[o,o.data,getattr(o.data,'shape_keys',None) if o.data is not None else None]
        for owner in owners:
            data=getattr(owner,'animation_data',None) if owner is not None else None
            for curve in (data.drivers if data else ()):D.require_safe_driver(curve,allowed)
        if o.type in GEOMETRY:
            require_local_modifiers(o,members)
            require(all(s.link=='DATA' and s.material is not None for s in o.material_slots),'Object-overridden or empty material slot unsupported')
    return scene


def assign_ids(bpy,components):
    scene=supported_scene(bpy);c.component_map(components)
    require(set(components.values())=={o.name for o in scene.objects},'Explicit mapping must account for every scene object')
    for k,name in components.items():
        ob=scene.objects[name];old=id_of(ob)
        require(old is None or old==k,'Existing stable identity conflicts: '+name)
        ob['studio_component_id']=k


def extra_animation(o):
    """NLA strips and drivers on one object; empty for ordinary subjects."""
    data=o.animation_data;out={}
    if data is None:return out
    if data.nla_tracks:
        out['nla']=[{'name':t.name,'mute':bool(t.mute),'strips':[{'action':s.action.name if s.action else None,
            'range':[scalar(s.frame_start),scalar(s.frame_end),scalar(s.action_frame_start),scalar(s.action_frame_end)],
            'blend':s.blend_type,'extrapolation':s.extrapolation,'influence':scalar(s.influence),'repeat':scalar(s.repeat),'scale':scalar(s.scale),'mute':bool(s.mute)} for s in t.strips]} for t in data.nla_tracks]
    if data.drivers:out['drivers']=[D.driver_record(f,lambda i:i.get('studio_component_id') or i.name) for f in data.drivers]
    return out


def by_id(bpy):
    scene=supported_scene(bpy);out={}
    for o in scene.objects:
        k=id_of(o);require(isinstance(k,str) and k and k not in out,'Missing/duplicate stable component ID');out[k]=o
    require(any(o.type in GEOMETRY for o in out.values()),'No subject geometry')
    return dict(sorted(out.items()))


def interface_matrix(o, definition):
    if 'bone' not in definition:return o.matrix_world
    require(o.type=='ARMATURE' and definition['bone'] in o.pose.bones,'Bone interface target missing')
    return o.matrix_world@o.pose.bones[definition['bone']].matrix


def interface_locals(objects,interfaces):
    from mathutils import Vector
    result={}
    for name,v in interfaces.items():
        T=interface_matrix(objects[v['component']],v);inv=T.inverted()
        result[name]=(inv@Vector(v['point']), (inv.to_3x3()@Vector(v['direction'])).normalized())
    return result


def snapshot(bpy,frames,interfaces):
    scene=supported_scene(bpy);objects=by_id(bpy);c.frames(frames);c.interfaces(interfaces,objects)
    scene.frame_set(frames[0]);bpy.context.view_layer.update()
    data={};materials={};samples=[];total=0;local_interfaces=interface_locals(objects,interfaces)
    for k,o in objects.items():
        row={'type':o.type,'parent':id_of(o.parent),'parent_type':o.parent_type,'parent_bone':o.parent_bone,'world':mat(o.matrix_world),'basis':mat(o.matrix_basis),'parent_inverse':mat(o.matrix_parent_inverse), 'mesh':None,
             'modifiers':[[m.name,m.type,id_of(getattr(m,'object',None))] for m in o.modifiers],
             'constraints':[[q.name,q.type,id_of(getattr(q,'target',None))] for q in o.constraints],
             'animation':o.animation_data.action.name if o.animation_data and o.animation_data.action else None}
        row.update(extra_animation(o))
        if o.type in D.NONMESH:
            for m in o.data.materials:
                if m is not None:materials[m.name]=material_signature(m)
        if o.type=='MESH':
            row['mesh'],row['mesh_properties'],row['normals']=mesh_signature(o.data)
            total+=len(row['mesh']['vertices']);require(total<=c.MAX_VERTICES,'Aggregate source mesh exceeds budget')
            for m in o.data.materials:materials[m.name]=material_signature(m)
            row['groups']=[g.name for g in o.vertex_groups];row['weights']=[[[g.group,scalar(g.weight)] for g in v.groups] for v in o.data.vertices]
            row['shape_keys']=[] if not o.data.shape_keys else [{'name':s.name,'relative':s.relative_key.name if s.relative_key else None,'positions':[scalar(v.co) for v in s.data],'slider':[scalar(s.slider_min),scalar(s.slider_max)]} for s in o.data.shape_keys.key_blocks]
            require(sum(len(s['positions']) for s in row['shape_keys'])<=c.MAX_VERTICES*4,'Shape-key budget exceeded')
        if o.type=='ARMATURE':
            row['bones']={b.name:{'parent':b.parent.name if b.parent else None,'head':scalar(b.head_local),'tail':scalar(b.tail_local),'matrix':mat(b.matrix_local),'deform':bool(b.use_deform),'connect':bool(b.use_connect)} for b in o.data.bones}
            require(len(row['bones'])<=256,'Bone budget exceeded')
        data[k]=row
    for f in frames:
        scene.frame_set(f);bpy.context.view_layer.update();dg=bpy.context.evaluated_depsgraph_get();sample={};total=0
        for k,o in objects.items():
            e=o.evaluated_get(dg);row={'world':mat(e.matrix_world),'mesh':None}
            if o.type in D.NONMESH:row['evaluated']=G.nonmesh(e,lambda p:list(p),1.0)
            if o.type=='MESH':
                G.require_mesh_only_output(o,e)
                m=e.to_mesh(preserve_all_data_layers=True,depsgraph=dg)
                try:
                    row['mesh'],row['mesh_properties'],row['normals']=mesh_signature(m,e.matrix_world)
                    total+=len(m.vertices);require(total<=c.MAX_VERTICES,'Aggregate evaluated mesh exceeds budget')
                    for material in m.materials:materials[material.name]=material_signature(material)
                finally:e.to_mesh_clear()
            if o.type=='ARMATURE':row['pose']={b.name:mat(e.matrix_world@b.matrix) for b in e.pose.bones}
            sample[k]=row
        observed={}
        for name,v in interfaces.items():
            T=interface_matrix(objects[v['component']].evaluated_get(dg),v);p,d=local_interfaces[name]
            observed[name]={'point':scalar(T@p),'direction':scalar((T.to_3x3()@d).normalized())}
        samples.append({'frame':f,'components':sample,'interfaces':observed})
    scene.frame_set(frames[0]);bpy.context.view_layer.update()
    return {'schema':'studio-native-snapshot/v1','frames':frames,'clock':{'fps':scene.render.fps,'fps_base':scalar(scene.render.fps_base)},'components':data,'materials':materials,'samples':samples,'interfaces':interfaces}


def close_value(a,b,tolerance=2e-6):
    if type(a) is bool or type(b) is bool:return a==b
    if isinstance(a,(int,float)) and isinstance(b,(int,float)):return abs(a-b)<=max(tolerance,abs(b)*1e-6)
    if isinstance(a,list) and isinstance(b,list):return len(a)==len(b) and all(close_value(x,y,tolerance) for x,y in zip(a,b))
    if isinstance(a,dict) and isinstance(b,dict):return a.keys()==b.keys() and all(close_value(a[k],b[k],tolerance) for k in a)
    return a==b


def mesh_import(bpy,raw,components):
    c.mesh_source(raw,components)
    mats={}
    for name,s in raw['materials'].items():
        m=bpy.data.materials.new(name);m.use_nodes=True;n=m.node_tree.nodes.get('Principled BSDF');n.inputs['Base Color'].default_value=s['base_color'];n.inputs['Metallic'].default_value=s['metallic'];n.inputs['Roughness'].default_value=s['roughness'];mats[name]=m
    for name,g in raw['meshes'].items():
        m=bpy.data.meshes.new(name);m.from_pydata(g['vertices'],[],g['faces']);m.update();o=bpy.data.objects.new(name,m);bpy.context.scene.collection.objects.link(o)
        for n in g['material_slots']:m.materials.append(mats[n])
        for p,i,s in zip(m.polygons,g['material_indices'],g['smooth']):p.material_index=i;p.use_smooth=s
        for name,values in g['uv_layers'].items():
            layer=m.uv_layers.new(name=name);j=0
            for p in m.polygons:
                for i in p.loop_indices:layer.data[i].uv=values[j];j+=1
        actual,_,_=mesh_signature(m);require(close_value(actual,g),'Native mesh import altered topology, UVs, materials or geometry')
    for name,m in mats.items():
        n=m.node_tree.nodes.get('Principled BSDF');expected=raw['materials'][name]
        require(close_value(scalar(n.inputs['Base Color'].default_value),expected['base_color']) and close_value(n.inputs['Metallic'].default_value,expected['metallic']) and close_value(n.inputs['Roughness'].default_value,expected['roughness']),'Native simple material differs from request')


def transform_static(bpy,raw):
    from mathutils import Matrix
    r=coordinate(raw)
    if matrix(r)==matrix(CANONICAL):return
    objects=by_id(bpy);T=Matrix(matrix(r));bpy.context.view_layer.update();old={k:o.matrix_world.copy() for k,o in objects.items()}
    for o in objects.values():
        require(o.type in ('MESH','EMPTY') and not o.animation_data and not o.constraints and not o.modifiers and (o.type!='MESH' or (not o.data.shape_keys and not o.vertex_groups)),'Noncanonical rigged/animated/modifier source requires dedicated conversion; no silent transform')
        if o.parent is None:o.matrix_world=T@o.matrix_world
    bpy.context.view_layer.update()
    for k,o in objects.items():
        expected=T@old[k];require(all(abs(a-b)<=max(1e-5,abs(b)*1e-6) for ar,br in zip(o.matrix_world,expected) for a,b in zip(ar,br)),'Transform failed to preserve component hierarchy')


def refine(bpy,target,strokes,normal_policy="preserve"):
    from mathutils import Vector
    from visual_asset_engine.modeling.sculpt_pipeline.recipe import brush
    objects=by_id(bpy);require(target in objects,'Unknown refinement component');o=objects[target]
    require(o.type=='MESH' and o.data.users==1 and not o.modifiers and not o.constraints and not o.animation_data and not o.vertex_groups and not o.data.shape_keys and not o.children,'Brush supports only a local single-user rigid leaf without dependent native controls')
    parent=o.parent
    while parent:
        require(not parent.animation_data and not parent.constraints and parent.type=='EMPTY','Brush parent must be a static empty');parent=parent.parent
    if o.data.has_custom_normals:
        require(normal_policy=='recompute','Custom normals require explicit recompute authorization')
        bpy.context.view_layer.objects.active=o;o.select_set(True)
        require(bpy.ops.mesh.customdata_custom_splitnormals_clear.poll() and 'FINISHED' in bpy.ops.mesh.customdata_custom_splitnormals_clear(),'Native custom normal clearing failed')
        require(not o.data.has_custom_normals,'Custom normal layer remained after explicit clearing')
    T=o.matrix_world.copy();inv=T.inverted();points=[list(T@v.co) for v in o.data.vertices]
    for s in strokes:points=brush(points,**s)
    for v,p in zip(o.data.vertices,points):v.co=inv@Vector(p)
    o.data.update();bpy.context.view_layer.update()
