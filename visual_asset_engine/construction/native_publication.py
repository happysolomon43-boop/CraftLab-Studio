"""Native collection extraction, append and evaluated verification (Blender only).

Preserve the editable hierarchy rather than exporting it to a lossy interchange
format. Supported animation is local keyframed data, remapped to the film clock.
Unsupported external data, drivers, constraints, simulations and node graphs fail
closed. Integer-frame geometry and surface state are evaluated, not guessed.
"""
import hashlib, math
from pathlib import Path
from production_engine import kernel as K
from reference_engine.common import digest, write, identifier
from . import publication as P
from visual_asset_engine.interoperability import native as I
from visual_asset_engine.interoperability.coordinates import validate as coordinates

GEOMETRY={'MESH','CURVE','FONT','SURFACE','META'}
MODIFIERS={'ARMATURE','BEVEL','SUBSURF','MIRROR','SOLIDIFY','TRIANGULATE','WEIGHTED_NORMAL','ARRAY','SCREW','DECIMATE','WELD','CAST','SIMPLE_DEFORM','EDGE_SPLIT'}
NODE_PROPS={**I.NODE_PROPS,'TEX_NOISE':('noise_dimensions','noise_type','normalize'), 'HUE_SAT':(), 'MAP_RANGE':('data_type','interpolation_type','clamp'), 'VALTORGB':(), 'TEX_WAVE':('wave_type','bands_direction','rings_direction','wave_profile'), 'TEX_VORONOI':('voronoi_dimensions','distance','feature','normalize'), 'TEX_GRADIENT':('gradient_type',), 'TEX_CHECKER':(), 'TEX_BRICK':('offset','offset_frequency','squash','squash_frequency'), 'TEX_WHITE_NOISE':('noise_dimensions',), 'TEX_MAGIC':('turbulence_depth',), 'BSDF_DIFFUSE':(), 'BSDF_GLASS':('distribution',), 'BSDF_REFRACTION':('distribution',), 'BSDF_GLOSSY':('distribution',), 'GROUP':(), 'GROUP_INPUT':(), 'GROUP_OUTPUT':('is_active_output',), 'ATTRIBUTE':('attribute_type','attribute_name'), 'VERTEX_COLOR':('layer_name',)}


def scalar(v):return I.scalar(v)
def packed_hash(data):return hashlib.sha256(bytes(data.data)).hexdigest()


def tree_signature(nt,stack=(),budget=None):
    """Local, bounded shader graphs; reject external or recursive dependencies."""
    if budget is None:budget=[0]
    K.need(nt is not None and not nt.library and nt.bl_idname=='ShaderNodeTree' and nt not in stack and len(stack)<16,'External, recursive or unsupported shader group')
    budget[0]+=len(nt.nodes);K.need(budget[0]<=4096,'Native shader graph budget exceeded');nodes=[]
    for n in sorted(nt.nodes,key=lambda n:n.name):
        K.need(n.type in NODE_PROPS,'Unsupported native shader node '+n.type)
        if n.type=='TEX_COORD':K.need(n.object is None,'External object texture coordinates unsupported')
        row={'name':n.name,'type':n.type,'mute':bool(n.mute),'properties':{k:scalar(getattr(n,k)) for k in NODE_PROPS[n.type] if hasattr(n,k)}}
        for k in ('inputs','outputs'):
            row[k]=[{'id':s.identifier,'name':s.name,'default':scalar(s.default_value) if hasattr(s,'default_value') else None} for s in getattr(n,k)]
        if n.type=='TEX_IMAGE':
            sig=I.image_signature(n.image);sig.pop('name');row['image']=sig
        if n.type=='VALTORGB':
            ramp=n.color_ramp;row['ramp']={'mode':ramp.color_mode,'hue':ramp.hue_interpolation,'interpolation':ramp.interpolation,'elements':[[scalar(e.position),scalar(e.color)] for e in ramp.elements]}
        if n.type=='GROUP':row['group']=tree_signature(n.node_tree,(*stack,nt),budget)
        nodes.append(row)
    interface=[]
    for item in nt.interface.items_tree:
        if item.item_type=='SOCKET':
            interface.append({'id':item.identifier,'name':item.name,'in_out':item.in_out,'type':item.socket_type,'default':scalar(item.default_value) if hasattr(item,'default_value') else None})
    return {'nodes':nodes,'interface':interface,'links':sorted([[l.from_node.name,l.from_socket.identifier,l.to_node.name,l.to_socket.identifier] for l in nt.links])}


def mat_signature(m):
    K.need(m is not None and not m.library and m.use_nodes and m.node_tree,'Native material must have a local shader graph')
    nt=m.node_tree;graph=tree_signature(nt)
    K.need(any(n.type=='OUTPUT_MATERIAL' and n.is_active_output and n.inputs['Surface'].is_linked for n in nt.nodes),'Native material has no active surface')
    return {'settings':{k:scalar(getattr(m,k)) for k in ('diffuse_color','metallic','roughness','surface_render_method','use_backface_culling','use_backface_culling_shadow','use_backface_culling_lightprobe','use_transparency_overlap','displacement_method') if hasattr(m,k)},**graph}


def shader_trees(nt,seen=None):
    seen=set() if seen is None else seen
    if nt is None or nt in seen:return set()
    seen.add(nt);out={nt}
    for n in nt.nodes:
        if n.type=='GROUP':out.update(shader_trees(n.node_tree,seen))
    return out

def materials(objects):
    return {m for o in objects if o.type in GEOMETRY for m in o.data.materials if m is not None}


def owners(objects):
    """All directly supported animation owners, including image-state shader keys."""
    result=set(objects)
    for o in objects:
        if o.data is not None:
            result.add(o.data)
            if getattr(o.data,'shape_keys',None):result.add(o.data.shape_keys)
    for m in materials(objects):
        result.add(m)
        if m.node_tree is not None:result.update(shader_trees(m.node_tree))
    return result


def curves(action):
    # Legacy access is absent in current Blender. Layered actions use channel bags.
    try:return list(action.fcurves)
    except AttributeError:
        result=[]
        for layer in action.layers:
            for strip in layer.strips:
                K.need(strip.type=='KEYFRAME','Unsupported action strip')
                result.extend(fc for bag in strip.channelbags for fc in bag.fcurves)
        return result


def animation(objects):
    actions=set()
    for owner in owners(objects):
        ad=getattr(owner,'animation_data',None)
        if ad is None:continue
        K.need(not ad.drivers and not ad.nla_tracks,'Drivers and NLA require an explicit native adapter')
        if ad.action:actions.add(ad.action)
    for action in actions:
        K.need(not action.library,'Linked native action unsupported')
        fs=curves(action);K.need(bool(fs),'Empty native action')
        for fc in fs:
            K.need(not fc.modifiers and not fc.sampled_points and bool(fc.keyframe_points),'Only ordinary native keyed curves are supported')
            K.need(fc.data_path not in ('hide_render','hide_viewport'),'Visibility belongs to the production instance, not source animation')
    return actions


def animation_record(by,offset=0):
    """Hash the actual local FCurves including interpolation and slot identity.
    Stable paths are based on component/material indices and group-node names.
    Frame remapping changes only time coordinates; the original hash must survive.
    """
    def action_owner(owner):
        ad=getattr(owner,'animation_data',None)
        if not ad or not ad.action:return None
        action=ad.action;slot=getattr(ad,'action_slot',None);rows=[]
        for fc in curves(action):
            keys=[]
            for k in fc.keyframe_points:
                keys.append({'co':[scalar(float(k.co.x)-offset),scalar(k.co.y)],'left':[scalar(float(k.handle_left.x)-offset),scalar(k.handle_left.y)],'right':[scalar(float(k.handle_right.x)-offset),scalar(k.handle_right.y)],'types':[k.handle_left_type,k.handle_right_type,k.interpolation,k.easing,k.type],'easing':[scalar(k.amplitude),scalar(k.back),scalar(k.period)]})
            rows.append({'path':fc.data_path,'index':fc.array_index,'extrapolation':fc.extrapolation,'mute':bool(fc.mute),'keys':keys})
        # Order distinguishes layered/channel-bag curves. Slot identifiers are
        # preserved by Blender append even if datablock display names acquire a suffix.
        return {'slot':getattr(slot,'identifier',None),'curves':rows}
    def group_owners(tree):
        return {'action':action_owner(tree),'groups':{n.name:group_owners(n.node_tree) for n in sorted(tree.nodes,key=lambda n:n.name) if n.type=='GROUP'}}
    out={}
    for name,o in sorted(by.items()):
        row={'object':action_owner(o),'data':action_owner(o.data) if o.data else None}
        if o.type in GEOMETRY:
            sk=getattr(o.data,'shape_keys',None);row['shapes']=action_owner(sk) if sk else None
            row['materials']=[{'action':action_owner(m),'tree':group_owners(m.node_tree)} for m in o.data.materials]
        out[name]=row
    return out


def animation_signature(by,offset=0):return K.canonical(animation_record(by,offset))


def compare_animation(before,after,offset):
    """Only time coordinates get a float32 round-trip allowance.

    Blender stores BezTriple times as floats; fractional handles may not round-
    trip exactly after a cut offset. All other action semantics must match.
    Evaluated integer-frame geometry and state are checked separately.
    """
    import copy
    a,b=copy.deepcopy(before),copy.deepcopy(after)
    def visit(x,y):
        if isinstance(x,dict):
            K.need(isinstance(y,dict) and set(x)==set(y),'Native action structure changed')
            if {'co','left','right','types','easing'}==set(x):
                for field in ('co','left','right'):
                    t,u=x[field][0],y[field][0]
                    # At most two float32 rounding units at the actual shifted magnitude.
                    tolerance=max(2e-7,2**-22*max(1,abs(t),abs(t+offset)))
                    K.need(abs(t-u)<=tolerance,'Native key/handle timing changed');y[field][0]=t
            for k in x:visit(x[k],y[k])
        elif isinstance(x,list):
            K.need(isinstance(y,list) and len(x)==len(y),'Native action sequence changed')
            for u,v in zip(x,y):visit(u,v)
        else:K.need(x==y,'Native action property changed')
    visit(a,b)
    return True


def shift_actions(actions,offset):
    for action in actions:
        for fc in curves(action):
            for p in fc.keyframe_points:
                # Translate all handles as well as key coordinates, preserving interpolation.
                x=float(p.co.x);left=float(p.handle_left.x);right=float(p.handle_right.x)
                p.co.x=x+offset;p.handle_left.x=left+offset;p.handle_right.x=right+offset
            fc.update()


def validate_objects(objects):
    obs=list(objects);members=set(obs);by={}
    for o in obs:
        n=o.get('studio_component_id');K.need(isinstance(n,str) and identifier(n)==n and n not in by,'Missing or duplicate native component identity');by[n]=o
        K.need(o.type in GEOMETRY|{'ARMATURE','EMPTY'} and not o.library and (o.data is None or not o.data.library),'Unsupported or linked native object')
        K.need(o.parent is None or o.parent in members,'External native parent')
        K.need(o.instance_type=='NONE' and not o.particle_systems and not o.constraints and not o.hide_render,'Unsupported source instance, particle system, constraint or hidden object')
        if o.type=='ARMATURE':K.need(not any(b.constraints for b in o.pose.bones),'Source bone constraints require a specialized adapter')
        if o.type in GEOMETRY:
            for m in o.modifiers:
                K.need(m.type in MODIFIERS,'Unsupported native modifier '+m.type)
                for prop in m.bl_rna.properties:
                    if prop.type=='POINTER' and prop.identifier!='rna_type':
                        dep=getattr(m,prop.identifier,None)
                        # Only references to a managed object may enter a local modifier.
                        if dep is not None and hasattr(dep,'id_data') and dep.id_data==dep:
                            K.need(dep in members,'External native modifier dependency '+prop.identifier)
            K.need(all(s.link=='DATA' and s.material is not None for s in o.material_slots),'Empty or object-overridden native material slot')
            if o.type=='FONT':
                for font in (o.data.font,o.data.font_bold,o.data.font_italic,o.data.font_bold_italic):
                    K.need(font is not None and (font.filepath=='<builtin>' or getattr(font,'packed_file',None) is not None),'Pack external font dependencies')
    K.need(any(o.type in GEOMETRY for o in obs),'No native geometry');K.need(len(by)<=1024,'Native component budget exceeded')
    for m in materials(obs):mat_signature(m)
    return dict(sorted(by.items())),animation(obs)


def content_value(o):
    """Exact native text or selected packed panel image, not rendered legibility."""
    if o.get('studio_constructed_fabrication'):
        from .fabricated import content_value as fabricated_content
        return fabricated_content(o)
    if o.type=='FONT':return {'text':o.data.body}
    K.need(o.type=='MESH' and len(o.data.materials)==1,'Native content requires an authored panel')
    mat=o.data.materials[0];nt=mat.node_tree;bs=nt.nodes.get('Principled BSDF');K.need(bs is not None and bs.inputs['Base Color'].is_linked,'Native panel lost content shader');out=[n for n in nt.nodes if n.type=='OUTPUT_MATERIAL' and n.is_active_output];K.need(len(out)==1 and len(out[0].inputs['Surface'].links)==1 and out[0].inputs['Surface'].links[0].from_node==bs,'Native panel material output changed')
    def source(sock):
        K.need(len(sock.links)==1,'Ambiguous native panel shader link');return sock.links[0].from_node
    n=source(bs.inputs['Base Color']);seen=set()
    while n.type=='MIX_RGB':
        K.need(n.name not in seen and n.name.startswith('Select_') and not n.inputs[0].is_linked and (abs(n.inputs[0].default_value)<=1e-6 or abs(n.inputs[0].default_value-1)<=1e-6),'Native panel state is not discrete');seen.add(n.name);n=source(n.inputs[2 if n.inputs[0].default_value>.5 else 1])
    K.need(n.type=='TEX_IMAGE' and (n.name=='Artwork' or n.name.startswith('State_')),'Native panel lost exact image chain')
    return {'image_sha256':I.image_signature(n.image)['sha256']}


def transform(c,point,shift):
    # Use the same quantization before and after append. No implicit axis swap.
    return [round(round(c['studs_per_unit']*sum(r[i]*float(point[i]) for i in range(3))+t,6)+s,6) for r,t,s in zip(c['rotation'],c['translation'],shift)]


def sample(bpy,by,coords,shift,head,content_ids,frame,*,capture_state=None):
    scene=bpy.context.scene;scene.frame_set(frame);bpy.context.view_layer.update();dg=bpy.context.evaluated_depsgraph_get();geom={};state={};content={}
    for n,o in by.items():
        row={'type':o.type,'parent':o.parent.get('studio_component_id') if o.parent else None,'parent_type':o.parent_type,'parent_bone':o.parent_bone,'matrix':scalar(o.matrix_world),'modifiers':[[m.name,m.type,getattr(m,'object',None).get('studio_component_id') if getattr(m,'object',None) else None] for m in o.modifiers]}
        if o.type in GEOMETRY:
            ev=o.evaluated_get(dg);me=ev.to_mesh(preserve_all_data_layers=True,depsgraph=dg)
            try:
                me.calc_loop_triangles();verts=[transform(coords,ev.matrix_world@v.co,shift) for v in me.vertices];tris=[list(t.vertices) for t in me.loop_triangles];K.need(bool(tris),'Native component has no evaluated triangles: '+n)
                geom[n]={'vertices':verts,'triangles':tris};row.update(polygons=[list(p.vertices) for p in me.polygons],material_indices=[p.material_index for p in me.polygons],smooth=[bool(p.use_smooth) for p in me.polygons],uv={l.name:[scalar(x.uv) for x in l.data] for l in me.uv_layers},normals=[scalar(x.vector) for x in me.corner_normals],materials=[mat_signature(m) for m in me.materials])
                if o.type=='MESH':
                    _,attribute_state,_=I.mesh_signature(me);row['attributes']=attribute_state
                if o.type=='MESH':row['groups']=[g.name for g in o.vertex_groups];row['weights']=[[[w.group,scalar(w.weight)] for w in v.groups] for v in o.data.vertices];row['shape_values']={k.name:scalar(k.value) for k in o.data.shape_keys.key_blocks} if o.data.shape_keys else {}
                if o.type=='FONT':row['text']=o.data.body
            finally:ev.to_mesh_clear()
        if o.type=='ARMATURE':
            row['bones']=[{'name':b.name,'parent':b.parent.name if b.parent else None,'rest':scalar(b.matrix_local),'pose':scalar(o.pose.bones[b.name].matrix)} for b in o.data.bones]
        if n in content_ids:content[n]=content_value(o)
        state[n]=row
    surface={'frame':frame,'components':geom};_,_,box=P.surface_frame(surface);h=None
    if head:
        arm=by[head['component']];K.need(head['bone'] in arm.pose.bones,'Missing explicit actor head bone');pb=arm.pose.bones[head['bone']];h=transform(coords,arm.matrix_world@getattr(pb,head['point']),shift)
    if capture_state is not None:capture_state.append(state)
    return surface,{'frame':frame,'surface_sha256':K.canonical(surface),'state_sha256':K.canonical(state),'bounds':box,'head':h,'content':content}


def sample_all(bpy,by,coords,shift,head,content_ids,frames):
    surfaces=[];rows=[];nv=nt=0
    for f in frames:
        surface,row=sample(bpy,by,coords,shift,head,content_ids,f);a,b,_=P.surface_frame(surface);nv+=a;nt+=b;K.need(nv<=P.MAX_VERTICES and nt<=P.MAX_TRIANGLES,'Native evaluated sequence exceeds publication budget');surfaces.append(surface);rows.append(row)
    return surfaces,rows


def append_collection(bpy,path):
    scene=bpy.context.scene;before=set(bpy.data.objects);before_ids=owners(before)|set(bpy.data.actions)|set(bpy.data.materials)|set(bpy.data.meshes)|set(bpy.data.armatures)|set(bpy.data.curves)
    with bpy.data.libraries.load(str(path),link=False) as (src,dst):
        K.need(P.COLLECTION in src.collections,'Native subject collection missing');dst.collections=[P.COLLECTION]
    coll=dst.collections[0];K.need(coll is not None,'Native collection append failed');scene.collection.children.link(coll);obs=list(coll.all_objects);K.need(set(bpy.data.objects)-before==set(obs),'Native append introduced undeclared objects');by,actions=validate_objects(obs)
    # No shared mutable geometry, materials or animation with existing instances.
    K.need(not ((owners(obs)|actions)&before_ids),'Native append reused mutable asset data')
    return coll,by,actions


def create(job):
    import bpy
    from blender_runtime import require_version
    from . import native, specification
    from .recipe import compile_recipe
    require_version(bpy.app.version);snapshot=Path(job['snapshot']);src=Path(job['source']);out=Path(job['output']);d=K.read(snapshot/'specification.json');c=compile_recipe(snapshot,K.read(K.safe_file(snapshot,d['scene'])));K.need(not d.get('host'),'Host-fit extraction needs an explicit host publication contract')
    expected=K.read(job['expected']);state=expected['state'];original=K.read(job['reopened']);kind=job['kind'];coords=coordinates(job['coordinates']);head=job.get('head')
    K.need('FINISHED' in bpy.ops.wm.open_mainfile(filepath=str(src),load_ui=False,use_scripts=False),'Native source open failed');native.verify_component_tags(state);audit=native.inspect(snapshot,c,state,'final',{**d['geometry'],'print_required':d['purpose']=='print'},out,'publication_reinspect',d['requirements']);K.need(not audit['errors'] and audit['geometry']['geometry_sha256']==expected['geometry_sha256'],'Native construction geometry changed')
    K.need(all(audit.get(k)==original.get(k) for k in ('content','rigs','motion','relations','boxes','donors','spans','dialogue','channels','verify','fabrication')),'Native construction evidence changed')
    scene=bpy.context.scene;K.need(len(bpy.data.scenes)==1 and not bpy.data.libraries and not bpy.data.movieclips and not bpy.data.sounds and not bpy.data.volumes and not bpy.data.cache_files and (scene.sequence_editor is None or len(scene.sequence_editor.strips_all)==0),'External media, linked library or simulation dependency unsupported')
    K.need(set(scene.objects)==set(bpy.data.objects),'Unmapped source objects');allowed={'cam_'+r['id'] for r in c['source']['cameras']}|{'light_'+r['id'] for r in c['source'].get('lights',[])};parts=set(state['component_ids'].values());extra=set(bpy.data.objects.keys())-parts-allowed
    K.need(all(bpy.data.objects[n].type=='EMPTY' for n in extra),'Unregistered native geometry or auxiliary');K.need(all(bpy.data.objects[n].type in ('CAMERA','LIGHT') for n in allowed),'Diagnostic object type mismatch')
    for n in allowed:bpy.data.objects.remove(bpy.data.objects[n],do_unlink=True)
    for n in extra:identifier(n);bpy.data.objects[n]['studio_component_id']=n
    coll=bpy.data.collections.new(P.COLLECTION);K.need(coll.name==P.COLLECTION,'Native collection name conflict');scene.collection.children.link(coll)
    for o in list(scene.objects):
        coll.objects.link(o)
        for other in list(o.users_collection):
            if other!=coll:other.objects.unlink(o)
    by,actions=validate_objects(list(coll.all_objects));timing=P.clock_info(job['clock'],bool(actions));K.need(all(timing[k]==c['timeline'][k] for k in ('start','end','fps')),'Native construction clock changed')
    if kind=='articulated_rig':
        K.need(head is not None and by.get(head['component']) is not None and by[head['component']].type=='ARMATURE' and audit['rigs'],'Custom actor requires a verified rig and explicit head landmark');arm=by[head['component']];K.need(any(o.type=='MESH' and any(m.type=='ARMATURE' and m.object==arm for m in o.modifiers) for o in by.values()),'Native actor head armature has no skinned mesh')
    else:K.need(head is None,'Head landmark is only for native actors')
    frames=P.local_frames(timing);content_ids=set(audit['content']);raw,raw_rows=sample_all(bpy,by,coords,[0,0,0],head,content_ids,frames);shift=P.normalize_origin(kind,P.union([r['bounds'] for r in raw_rows]));del raw,raw_rows
    samples,rows=sample_all(bpy,by,coords,shift,head,content_ids,frames);overall=P.union([r['bounds'] for r in rows]);caps={'native_collection','native_materials','native_evaluated_geometry'}
    if actions:caps.add('native_authored_motion')
    if content_ids:caps.add('native_content')
    if audit['rigs']:caps.add('native_bone_deformation')
    if kind=='articulated_rig':caps.add('bone_articulation')
    if kind=='set':caps.add('native_set')
    comp={n:o.type for n,o in by.items()};motion_sha=animation_signature(by);scene.frame_set(frames[0]);bpy.ops.file.pack_all();model=out/'model.blend';K.need(not model.exists(),'Native publication model already exists');K.need('FINISHED' in bpy.ops.wm.save_as_mainfile(filepath=str(model),compress=False),'Native publication save failed')
    # Reopen exact native artifact and verify a real append into a separate scene.
    K.need('FINISHED' in bpy.ops.wm.open_mainfile(filepath=str(model),load_ui=False,use_scripts=False),'Native publication reopen failed');by,_=validate_objects(list(bpy.data.collections[P.COLLECTION].all_objects));again,rr=sample_all(bpy,by,coords,shift,head,content_ids,frames);K.need(again==samples and rr==rows and animation_signature(by)==motion_sha,'Native save/reopen changed evaluated subject or authored animation');del again,rr
    bpy.ops.wm.read_factory_settings(use_empty=True);_,by,actions=append_collection(bpy,model);again,rr=sample_all(bpy,by,coords,shift,head,content_ids,frames);K.need(again==samples and rr==rows and animation_signature(by)==motion_sha,'Native collection append changed evaluated subject or authored animation');del again,rr
    receipt={'schema':P.SCHEMA,'runtime':list(bpy.app.version),'collection':P.COLLECTION,'kind':kind,'source_sha256':digest(src),'model_sha256':digest(model),'coordinates':coords,'origin_shift':shift,'timing':timing,'components':comp,'frames':rows,'bounds':overall,'size':[b-a for a,b in zip(*overall)],'capabilities':sorted(caps),'head':head,'source_content':audit['content'],'source_rigs':audit['rigs'],'animation_sha256':motion_sha};surfaces={'schema':'studio-native-surfaces/v1','frames':samples};P.verify_receipt(receipt,surfaces,digest(model));write(out/'surfaces.json',surfaces);write(out/'native_receipt.json',receipt)


def compare_evaluated(before,after,path='native'):
    """Compare exact structure and discrete state; allow only small float32 evaluation drift.

    A translated Blender Bezier curve can produce tiny numerical differences even
    when its keyed values and interpolation are unchanged. This is not an asset
    identity tolerance: the unshifted source is still checked against its exact
    registered hashes before any clock remapping.
    """
    if isinstance(before,dict):
        K.need(isinstance(after,dict) and set(before)==set(after),'Remapped state keys changed: '+path)
        for k in before:compare_evaluated(before[k],after[k],path+'.'+str(k))
    elif isinstance(before,list):
        K.need(isinstance(after,list) and len(before)==len(after),'Remapped sequence changed: '+path)
        for i,(a,b) in enumerate(zip(before,after)):compare_evaluated(a,b,path+'['+str(i)+']')
    elif type(before) is float:
        K.need(type(after) is float and math.isfinite(before) and math.isfinite(after) and abs(before-after)<=max(3e-6,2e-6*max(abs(before),abs(after))),'Remapped numeric state changed: '+path+' '+str(before)+' != '+str(after))
    else:K.need(type(before) is type(after) and before==after,'Remapped discrete state changed: '+path)


def verify_remapped(bpy,by,actions,receipt,mapping,offset,original_animation,rows):
    """Exact source replay followed by bounded numerical replay after clock shift.

    Store transient per-frame baseline records on disk instead of retaining a
    second full animation in RAM. No persistent receipt or proof is rewritten.
    """
    import tempfile,json
    coords=receipt['coordinates'];shift=receipt['origin_shift'];head=receipt['head'];content=set(receipt['source_content'])
    if not offset:
        for source,local in mapping:
            surface,row=sample(bpy,by,coords,shift,head,content,local);surface['frame']=source;row['frame']=source;row['surface_sha256']=K.canonical(surface)
            K.need(row==rows[source],'Native append changed evaluated state at '+str(source))
        return
    with tempfile.TemporaryDirectory(prefix='studio-native-clock-') as temp:
        total=0
        for source,local in mapping:
            state=[];surface,row=sample(bpy,by,coords,shift,head,content,source,capture_state=state)
            K.need(row==rows[source],'Native append changed unshifted evaluated state at '+str(source))
            path=Path(temp)/str(source)
            with path.open('w',encoding='utf8') as f:json.dump([surface,state[0],row['head'],row['content']],f,separators=(',',':'),allow_nan=False)
            total+=path.stat().st_size;K.need(total<=2*1024**3,'Native remap verification exceeds bounded temporary storage')
        shift_actions(actions,offset);compare_animation(original_animation,animation_record(by,offset),offset)
        for source,local in mapping:
            state=[];surface,row=sample(bpy,by,coords,shift,head,content,local,capture_state=state);surface['frame']=source;row['frame']=source
            old=K.read(Path(temp)/str(source))
            compare_evaluated(old,[surface,state[0],row['head'],row['content']],path='frame '+str(source))


def load(bpy,d,m,receipt,instance,*,position=None,yaw=0,scale=1,parent=None):
    """Append a verified registry subject; actual geometry and materials are remeasured."""
    from mathutils import Matrix
    scene=bpy.context.scene;fps=scene.render.fps;timing=receipt['timing'];animated=timing['animated'];start=scene.get('studio_production_frame_start');count=scene.get('studio_production_frame_count')
    K.need(not animated or type(start) is int and type(count) is int,'Native animation requires explicit canonical beat clock');mapping=P.beat_mapping(timing,start if animated else 0,count if animated else 1,fps)
    old_frame=scene.frame_current;coll,by,actions=append_collection(bpy,d/'model.blend');K.need({n:o.type for n,o in by.items()}==receipt['components'] and bool(actions)==animated,'Native component/animation membership changed')
    original_animation=animation_record(by);K.need(K.canonical(original_animation)==receipt['animation_sha256'],'Native authored animation changed before adoption');offset=P.frame_offset(timing,start) if animated else 0;rows={r['frame']:r for r in receipt['frames']}
    verify_remapped(bpy,by,actions,receipt,mapping,offset,original_animation,rows)
    scene.frame_set(1);bpy.context.view_layer.update();root=bpy.data.objects.new(instance,None);scene.collection.objects.link(root);root.parent=parent
    space=bpy.data.objects.new(instance+'_native_space',None);scene.collection.objects.link(space);space.parent=root
    c=receipt['coordinates'];matrix=[[c['studs_per_unit']*x for x in r]+[t+s] for r,t,s in zip(c['rotation'],c['translation'],receipt['origin_shift'])]+[[0,0,0,1]];space.matrix_basis=Matrix(matrix)
    # Parent only top-level objects; source local transforms and animation remain unchanged.
    for o in by.values():
        if o.parent is None:o.parent=space;o.matrix_parent_inverse=Matrix.Identity(4)
    root.location=position or (0,0,0);root.rotation_euler=(0,0,math.radians(yaw));root.scale=(scale,)*3
    rev=digest(d/'manifest.json');root['studio_asset_id']=m['asset'];root['studio_asset_revision']=rev;root['studio_asset_instance']=instance
    root['studio_native_collection']=True
    for n,o in by.items():
        o['studio_native_component_id']=n;o['studio_native_instance']=instance;o['studio_native_asset_id']=m['asset'];o['studio_native_revision']=rev;o['studio_native_preserve_animation']=True
    for mat in materials(list(by.values())):mat['studio_native_preserve_material']=True;mat['no_haze']=True
    scene.frame_set(old_frame);bpy.context.view_layer.update();return root,list(by.values()),{'component_count':len(by),'mesh_count':sum(o.type in GEOMETRY for o in by.values()),'evaluated_frames':len(mapping),'native_receipt_sha256':m['files']['native_receipt.json']}
