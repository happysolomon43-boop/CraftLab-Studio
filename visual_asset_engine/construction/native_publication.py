"""Native collection extraction, append and evaluated verification (Blender only).

Preserve the editable hierarchy rather than exporting it to a lossy interchange
format. Keyed actions, plain NLA strips and pinned Alembic/VDB caches are remapped
to the film clock. Math-only drivers and replayable geometry node groups are kept.
External data, constraints, live simulations and anything that depends on frame
visit order fail closed. Integer-frame state is evaluated, not guessed.
"""
import hashlib, math, re, shutil
from pathlib import Path
from production_engine import kernel as K
from reference_engine.common import digest, write, identifier
from . import publication as P
from visual_asset_engine.interoperability import native as I
from visual_asset_engine.interoperability import dependencies as D
from visual_asset_engine.interoperability import geometry_samples as G
from . import surface_cache
from .hidden_helpers import is_bound_helper
from visual_asset_engine.interoperability.coordinates import validate as coordinates

GEOMETRY=I.GEOMETRY
MODIFIERS=I.MODIFIERS
NODE_PROPS={**I.NODE_PROPS,'TEX_NOISE':('noise_dimensions','noise_type','normalize'), 'HUE_SAT':(), 'MAP_RANGE':('data_type','interpolation_type','clamp'), 'VALTORGB':(), 'TEX_WAVE':('wave_type','bands_direction','rings_direction','wave_profile'), 'TEX_VORONOI':('voronoi_dimensions','distance','feature','normalize'), 'TEX_GRADIENT':('gradient_type',), 'TEX_CHECKER':(), 'TEX_BRICK':('offset','offset_frequency','squash','squash_frequency'), 'TEX_WHITE_NOISE':('noise_dimensions',), 'TEX_MAGIC':('turbulence_depth',), 'BSDF_DIFFUSE':(), 'BSDF_GLASS':('distribution',), 'BSDF_REFRACTION':('distribution',), 'BSDF_GLOSSY':('distribution',), 'GROUP':(), 'GROUP_INPUT':(), 'GROUP_OUTPUT':('is_active_output',), 'ATTRIBUTE':('attribute_type','attribute_name'), 'VERTEX_COLOR':('layer_name',), 'CURVE_RGB':()}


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
        if n.type=='CURVE_RGB':
            cm=n.mapping;row['curves']={'clip':bool(cm.use_clip),'extend':cm.extend,'black':scalar(cm.black_level),'white':scalar(cm.white_level),'points':[[[scalar(p.location),p.handle_type] for p in cv.points] for cv in cm.curves]}
        if n.type=='GROUP':row['group']=tree_signature(n.node_tree,(*stack,nt),budget)
        nodes.append(row)
    interface=[]
    for item in nt.interface.items_tree:
        if item.item_type=='SOCKET':
            interface.append({'id':item.identifier,'name':item.name,'in_out':item.in_out,'type':item.socket_type,'default':scalar(item.default_value) if hasattr(item,'default_value') else None})
    return {'nodes':nodes,'interface':interface,'links':sorted([[l.from_node.name,l.from_socket.identifier,l.to_node.name,l.to_socket.identifier] for l in nt.links])}


def mat_signature(m):
    if m is not None and getattr(m,'is_grease_pencil',False):
        K.need(not m.library,'Linked Grease Pencil material unsupported');return G.grease_material_signature(m)
    K.need(m is not None and not m.library and m.use_nodes and m.node_tree,'Native material must have a local shader graph')
    nt=m.node_tree;graph=tree_signature(nt)
    K.need(I.material_output_linked(nt.nodes),'Native material has no active surface or volume')
    return {'settings':{k:scalar(getattr(m,k)) for k in ('diffuse_color','metallic','roughness','surface_render_method','use_backface_culling','use_backface_culling_shadow','use_backface_culling_lightprobe','use_transparency_overlap','displacement_method') if hasattr(m,k)},**graph}


def shader_trees(nt,seen=None):
    seen=set() if seen is None else seen
    if nt is None or nt in seen:return set()
    seen.add(nt);out={nt}
    for n in nt.nodes:
        if n.type=='GROUP':out.update(shader_trees(n.node_tree,seen))
    return out

def node_dependencies(o,members=None):
    """Node groups and datablocks reached through Geometry Nodes modifiers."""
    found={}
    for m in getattr(o,'modifiers',()):
        if m.type=='NODES':
            members=members if members is not None else set(__import__('bpy').data.objects)
            D.node_group_signature(m.node_group,members,found);D.modifier_inputs(m,members,found)
    return found


def material_list(o):
    """Materials an object renders with, including object-linked slot overrides."""
    if o.type not in GEOMETRY:return []
    slots=getattr(o,'material_slots',None)
    return [s.material for s in slots] if slots else list(o.data.materials)


def materials(objects):
    out={m for o in objects for m in material_list(o) if m is not None}
    for o in objects:out|=node_dependencies(o).get('materials',set())
    return out


def owners(objects):
    """All directly supported animation owners, including image-state shader keys."""
    result=set(objects)
    for o in objects:
        if o.data is not None:
            result.add(o.data)
            if getattr(o.data,'shape_keys',None):result.add(o.data.shape_keys)
        result|=node_dependencies(o).get('trees',set())
    for block in I.cache_blocks(objects):result.add(block)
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


def layered_actions(owner_set):
    """(active actions, NLA strip actions) with only remappable strips allowed."""
    active=set();layered=set()
    for owner in owner_set:
        ad=getattr(owner,'animation_data',None)
        if ad is None:continue
        if ad.action:active.add(ad.action)
        for track in ad.nla_tracks:
            for strip in track.strips:
                K.need(strip.type=='CLIP' and strip.action is not None and not strip.modifiers and not strip.use_animated_influence and not strip.use_animated_time,
                       'Only plain NLA action strips are supported')
                layered.add(strip.action)
    return active,layered


def animation(objects):
    owner_set=owners(objects);allowed=owner_set|I.driver_targets(set(objects))
    for owner in owner_set:
        ad=getattr(owner,'animation_data',None)
        for curve in (ad.drivers if ad else ()):D.require_safe_driver(curve,allowed)
    active,layered=layered_actions(owner_set)
    # An action moved as keys and again as a strip would be shifted twice.
    K.need(not active&layered,'An action cannot be both active and layered in NLA')
    for action in active|layered:
        K.need(not action.library,'Linked native action unsupported')
        fs=curves(action);K.need(bool(fs),'Empty native action')
        for fc in fs:
            K.need(not fc.modifiers and not fc.sampled_points and bool(fc.keyframe_points),'Only ordinary native keyed curves are supported')
            K.need(fc.data_path not in ('hide_render','hide_viewport'),'Visibility belongs to the production instance, not source animation')
    return active|layered


def animation_record(by,offset=0):
    """Hash the actual local FCurves including interpolation and slot identity.
    Stable paths are based on component/material indices and group-node names.
    Frame remapping changes only time coordinates; the original hash must survive.
    NLA, driver, node-group and cache entries appear only when a subject has them.
    """
    labels={}
    for name,o in by.items():
        labels[o]=name
        if o.data is not None:
            labels[o.data]=name+'/data'
            if getattr(o.data,'shape_keys',None):labels[o.data.shape_keys]=name+'/shapes'
    def keyed(action,slot):
        rows=[]
        for fc in curves(action):
            keys=[]
            for k in fc.keyframe_points:
                keys.append({'co':[scalar(float(k.co.x)-offset),scalar(k.co.y)],'left':[scalar(float(k.handle_left.x)-offset),scalar(k.handle_left.y)],'right':[scalar(float(k.handle_right.x)-offset),scalar(k.handle_right.y)],'types':[k.handle_left_type,k.handle_right_type,k.interpolation,k.easing,k.type],'easing':[scalar(k.amplitude),scalar(k.back),scalar(k.period)]})
            rows.append({'path':fc.data_path,'index':fc.array_index,'extrapolation':fc.extrapolation,'mute':bool(fc.mute),'keys':keys})
        # Order distinguishes layered/channel-bag curves. Slot identifiers are
        # preserved by Blender append even if datablock display names acquire a suffix.
        return {'slot':getattr(slot,'identifier',None),'curves':rows}
    def strip_record(s):
        # Strip-local keys never move; only the strip's placement on the clock does.
        frames=[scalar(float(s.frame_start)-offset),scalar(float(s.frame_end)-offset),scalar(s.action_frame_start),scalar(s.action_frame_end)]
        shifted=keyed(s.action,s.action_slot)
        for row in shifted['curves']:
            for k in row['keys']:
                for field in ('co','left','right'):k[field][0]=scalar(k[field][0]+offset)
        return {'frames':frames,'action':shifted,'blend':s.blend_type,'extrapolation':s.extrapolation,'influence':scalar(s.influence),'repeat':scalar(s.repeat),'scale':scalar(s.scale),'blend_in':scalar(s.blend_in),'blend_out':scalar(s.blend_out),'mute':bool(s.mute),'reverse':bool(s.use_reverse)}
    def action_owner(owner):
        ad=getattr(owner,'animation_data',None)
        if not ad:return None
        result=keyed(ad.action,getattr(ad,'action_slot',None)) if ad.action else None
        extra={}
        if ad.nla_tracks:extra['nla']=[{'mute':bool(t.mute),'strips':[strip_record(s) for s in t.strips]} for t in ad.nla_tracks]
        if ad.drivers:extra['drivers']=[D.driver_record(f,lambda i:labels.get(i,i.name)) for f in ad.drivers]
        return {'action':result,**extra} if extra else result
    def group_owners(tree):
        return {'action':action_owner(tree),'groups':{n.name:group_owners(n.node_tree) for n in sorted(tree.nodes,key=lambda n:n.name) if n.type=='GROUP'}}
    out={}
    for name,o in sorted(by.items()):
        row={'object':action_owner(o),'data':action_owner(o.data) if o.data else None}
        if o.type in GEOMETRY:
            sk=getattr(o.data,'shape_keys',None);row['shapes']=action_owner(sk) if sk else None
            row['materials']=[{'action':action_owner(m),'tree':group_owners(m.node_tree) if m.node_tree else None} for m in material_list(o)]
        trees=node_dependencies(o).get('trees',set())
        if trees:row['geometry_nodes']={t.name:action_owner(t) for t in sorted(trees,key=lambda t:t.name)}
        blocks=I.cache_blocks([o])
        if blocks:
            row['caches']=[[scalar(float(b.frame_start)-offset) if hasattr(b,'frame_start') else scalar(float(b.frame_offset)-offset),action_owner(b)] for b in blocks]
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


def shift_clock(objects,offset):
    """Move every time source of the subject by `offset` frames."""
    owner_set=owners(objects);active,_=layered_actions(owner_set)
    shift_actions(active,offset)
    for owner in owner_set:
        ad=getattr(owner,'animation_data',None)
        for track in (ad.nla_tracks if ad else ()):
            # Move the leading strip first so strips never collide in transit.
            for strip in sorted(track.strips,key=lambda s:s.frame_start,reverse=offset>0):
                strip.frame_start_ui=strip.frame_start_ui+offset
    for block_ in I.cache_blocks(objects):
        if hasattr(block_,'frame_start'):block_.frame_start+=offset          # Volume sequence
        elif not block_.override_frame:block_.frame_offset+=offset           # CacheFile reads frame - offset


def pin_caches(bpy,objects,out):
    """Copy every file cache beside the publication under content-addressed names."""
    table={}
    for block_,sequence in I.cache_blocks(objects).items():
        source=Path(bpy.path.abspath(block_.filepath));members=D.cache_members(source,sequence);named=D.pinned_names(members)
        for name,path,sha in named:
            target=out/name
            if not target.exists():shutil.copyfile(path,target)
            K.need(D.sha256_file(target)==sha,'Cache changed while being pinned: '+path.name);table[name]=sha
        chosen=named[0][0]
        if sequence:
            number=int(re.search(r'([0-9]+)$',source.stem).group(1))
            chosen=next((n for (f,_),(n,_,_) in zip(members,named) if f==number),None);K.need(chosen is not None,'Cache sequence lost its current frame')
        block_.filepath='//'+chosen
    return table


def repoint_caches(bpy,objects,directory,table):
    """Point appended cache datablocks at the verified files of one publication."""
    for block_ in I.cache_blocks(objects):
        name=block_.filepath.replace('\\','/').rsplit('/',1)[-1]
        K.need(name in table,'Native cache is not pinned by the publication: '+name)
        path=Path(directory)/name;K.need(path.is_file() and not path.is_symlink() and D.sha256_file(path)==table[name],'Pinned native cache changed: '+name)
        block_.filepath=str(path)


def declared_objects(collection):
    """Collection members plus the prototypes its instancers draw."""
    obs=set(collection.all_objects)
    for o in list(obs):
        if o.instance_type=='COLLECTION' and o.instance_collection is not None:obs|=set(o.instance_collection.all_objects)
    return sorted(obs,key=lambda o:o.name)


def component_kinds(by,collection):
    inside=set(collection.all_objects)
    return {n:'PROTOTYPE' if o not in inside else 'INSTANCER' if o.instance_type=='COLLECTION' else o.type for n,o in by.items()}


def time_dependent(objects,actions):
    return bool(actions) or any(sequence or not hasattr(b,'frame_start') for b,sequence in I.cache_blocks(objects).items())


def validate_objects(objects,kind=None):
    obs=list(objects);members=set(obs);by={};world=kind=='world_master'
    for o in obs:
        n=o.get('studio_component_id');K.need(isinstance(n,str) and identifier(n)==n and n not in by,'Missing or duplicate native component identity');by[n]=o
        K.need((o.type in GEOMETRY or o.type in ('ARMATURE','EMPTY')) and not o.library and (o.data is None or not o.data.library),'Unsupported or linked native object')
        K.need(o.parent is None or o.parent in members,'External native parent')
        if o.instance_type!='NONE':
            source=o.instance_collection
            K.need(world and o.type=='EMPTY' and o.instance_type=='COLLECTION' and source is not None and not source.library,'Instancing is only published from a world master, as collection instances')
            K.need(all(p in members and p.instance_type=='NONE' for p in source.all_objects),'Instanced prototypes must travel with the world and cannot nest instancers')
        K.need(not o.particle_systems and not o.constraints and (not o.hide_render or (world and bool(o.get('studio_nav_collider'))) or is_bound_helper(o,members,kind)),'Unsupported particle system, constraint or hidden object')
        if o.type=='ARMATURE':K.need(not any(b.constraints for b in o.pose.bones),'Source bone constraints require a specialized adapter')
        if o.type in GEOMETRY:
            I.require_local_modifiers(o,members)
            K.need(all((world or s.link=='DATA') and s.material is not None for s in o.material_slots),'Empty or object-overridden native material slot')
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
    # Legacy MixRGB sockets are (factor, A, B) = 0,1,2; ShaderNodeMix in RGBA mode uses 0,6,7.
    while n.type=='MIX_RGB' or (n.type=='MIX' and n.data_type=='RGBA'):
        K.need(n.name not in seen and n.name.startswith('Select_') and not n.inputs[0].is_linked and (abs(n.inputs[0].default_value)<=1e-6 or abs(n.inputs[0].default_value-1)<=1e-6),'Native panel state is not discrete');seen.add(n.name)
        a,b=(1,2) if n.type=='MIX_RGB' else (6,7);n=source(n.inputs[b if n.inputs[0].default_value>.5 else a])
    K.need(n.type=='TEX_IMAGE' and (n.name=='Artwork' or n.name.startswith('State_')),'Native panel lost exact image chain')
    return {'image_sha256':I.image_signature(n.image)['sha256']}


def transform(c,point,shift):
    # Use the same quantization before and after append. No implicit axis swap.
    return [round(round(c['studs_per_unit']*sum(r[i]*float(point[i]) for i in range(3))+t,6)+s,6) for r,t,s in zip(c['rotation'],c['translation'],shift)]


def sample(bpy,by,coords,shift,head,content_ids,frame,*,capture_state=None):
    scene=bpy.context.scene;scene.frame_set(frame);bpy.context.view_layer.update();dg=bpy.context.evaluated_depsgraph_get();geom={};state={};content={};aux={}
    members=set(by.values());place=lambda p:transform(coords,p,shift)
    for n,o in by.items():
        row={'type':o.type,'parent':o.parent.get('studio_component_id') if o.parent else None,'parent_type':o.parent_type,'parent_bone':o.parent_bone,'matrix':scalar(o.matrix_world),'modifiers':[[m.name,m.type,getattr(m,'object',None).get('studio_component_id') if getattr(m,'object',None) else None] for m in o.modifiers]}
        if any(m.type=='NODES' for m in o.modifiers):row['node_inputs']={m.name:D.modifier_inputs(m,members) for m in o.modifiers if m.type=='NODES'}
        if scene.objects.get(o.name)!=o:
            # An instanced prototype: it renders only through its instancers.
            row['prototype']=True
            if o.type=='MESH':
                g,extra,_=I.mesh_signature(o.data);row.update(mesh=K.canonical([g,extra]),materials=[mat_signature(m) for m in material_list(o)])
        elif o.instance_type=='COLLECTION':
            geom[n],row['instances']=G.instances(dg,o,place)
        elif o.type in D.NONMESH:
            ev=o.evaluated_get(dg);aux[n]=G.nonmesh(ev,place,coords['studs_per_unit'])
            row.update(evaluated=aux[n],materials=[mat_signature(m) for m in material_list(o)])
            if o.type=='VOLUME' and o.data.filepath and o.data.packed_file is None:
                row['cache_frame']=ev.data.grids.frame_filepath.replace('\\','/').rsplit('/',1)[-1]
        elif o.type in GEOMETRY:
            ev=o.evaluated_get(dg);G.require_mesh_only_output(o,ev);me=ev.to_mesh(preserve_all_data_layers=True,depsgraph=dg)
            try:
                me.calc_loop_triangles();verts=[place(ev.matrix_world@v.co) for v in me.vertices];tris=[list(t.vertices) for t in me.loop_triangles];K.need(bool(tris),'Native component has no evaluated triangles: '+n)
                used=[s.material for s in ev.material_slots] if any(s.link=='OBJECT' for s in ev.material_slots) else me.materials
                geom[n]={'vertices':verts,'triangles':tris};row.update(polygons=[list(p.vertices) for p in me.polygons],material_indices=[p.material_index for p in me.polygons],smooth=[bool(p.use_smooth) for p in me.polygons],uv={l.name:[scalar(x.uv) for x in l.data] for l in me.uv_layers},normals=[scalar(x.vector) for x in me.corner_normals],materials=[mat_signature(m) for m in used])
                if o.type=='MESH':
                    _,attribute_state,_=I.mesh_signature(me);row['attributes']=attribute_state
                if o.type=='MESH':row['groups']=[g.name for g in o.vertex_groups];row['weights']=[[[w.group,scalar(w.weight)] for w in v.groups] for v in o.data.vertices];row['shape_values']={k.name:scalar(k.value) for k in o.data.shape_keys.key_blocks} if o.data.shape_keys else {}
                if o.type=='FONT':row['text']=o.data.body
            finally:ev.to_mesh_clear()
        if o.type=='ARMATURE':
            row['bones']=[{'name':b.name,'parent':b.parent.name if b.parent else None,'rest':scalar(b.matrix_local),'pose':scalar(o.pose.bones[b.name].matrix)} for b in o.data.bones]
        if n in content_ids:content[n]=content_value(o)
        state[n]=row
    surface={'frame':frame,'components':geom};_,_,box=P.surface_frame(surface,True);h=None
    boxes=([box] if box else [])+[v['bounds'] for v in aux.values()];K.need(bool(boxes),'Native subject evaluates to no geometry');box=P.union(boxes)
    if head:
        arm=by[head['component']];K.need(head['bone'] in arm.pose.bones,'Missing explicit actor head bone');pb=arm.pose.bones[head['bone']];h=transform(coords,arm.matrix_world@getattr(pb,head['point']),shift)
    if capture_state is not None:capture_state.append(state)
    record={'frame':frame,'surface_sha256':K.canonical(surface),'state_sha256':K.canonical(state),'bounds':box,'head':h,'content':content}
    if aux:record['nonmesh']=aux
    return surface,record


def sample_all(bpy,by,coords,shift,head,content_ids,frames,sink=None):
    """Rows for every frame. Surfaces stream to `sink` and are not retained."""
    rows=[];nv=nt=0
    for f in frames:
        surface,row=sample(bpy,by,coords,shift,head,content_ids,f);a,b,_=P.surface_frame(surface,True);nv+=a;nt+=b;K.need(nv<=P.MAX_SEQUENCE_VERTICES and nt<=P.MAX_SEQUENCE_TRIANGLES,'Native evaluated sequence exceeds publication budget');rows.append(row)
        if sink is not None:sink.add(surface)
    return rows


def append_collection(bpy,path,*,kind=None,caches=None):
    scene=bpy.context.scene;before=set(bpy.data.objects)
    kinds=('actions','materials','meshes','armatures','curves','node_groups','hair_curves','pointclouds','volumes','grease_pencils','cache_files','collections')
    before_ids=set().union(before,*(set(getattr(bpy.data,k)) for k in kinds))
    with bpy.data.libraries.load(str(path),link=False) as (src,dst):
        K.need(P.COLLECTION in src.collections,'Native subject collection missing');dst.collections=[P.COLLECTION]
    coll=dst.collections[0];K.need(coll is not None,'Native collection append failed');scene.collection.children.link(coll);obs=declared_objects(coll);K.need(set(bpy.data.objects)-before==set(obs),'Native append introduced undeclared objects')
    repoint_caches(bpy,obs,Path(path).parent,caches or {});bpy.context.view_layer.update()
    by,actions=validate_objects(obs,kind)
    # No shared mutable geometry, materials or animation with existing instances.
    K.need(not ((owners(obs)|actions)&before_ids),'Native append reused mutable asset data')
    return coll,by,actions


def package(bpy,coll,out,*,kind,coords,timing_for,head,audit,source_sha):
    """Publish one prepared StudioNativeSubject collection into `out`.

    Writes model.blend, pinned caches, the surface cache and native_receipt.json,
    and proves that both a reopen and an append into an empty file replay it.
    """
    scene=bpy.context.scene;by,actions=validate_objects(declared_objects(coll),kind);objects=list(by.values())
    animated=time_dependent(objects,actions);timing=timing_for(animated)
    if kind=='articulated_rig':
        K.need(head is not None and by.get(head['component']) is not None and by[head['component']].type=='ARMATURE' and audit['rigs'],'Custom actor requires a verified rig and explicit head landmark');arm=by[head['component']];K.need(any(o.type=='MESH' and any(m.type=='ARMATURE' and m.object==arm for m in o.modifiers) for o in by.values()),'Native actor head armature has no skinned mesh')
    else:K.need(head is None,'Head landmark is only for native actors')
    comp=component_kinds(by,coll)
    frames=P.local_frames(timing);content_ids=set(audit['content'])
    scene.frame_set(frames[0]);bpy.ops.file.pack_all()
    # Sample the source first: it fixes the origin shift and the geometry that the
    # saved artifact, reading only its pinned caches, has to reproduce.
    raw=sample_all(bpy,by,coords,[0,0,0],head,content_ids,frames);shift=P.normalize_origin(kind,P.union([r['bounds'] for r in raw]));del raw
    source_rows=sample_all(bpy,by,coords,shift,head,content_ids,frames);motion_sha=animation_signature(by)
    caches=pin_caches(bpy,objects,out);model=out/'model.blend';K.need(not model.exists(),'Native publication model already exists')
    K.need('FINISHED' in bpy.ops.wm.save_as_mainfile(filepath=str(model),compress=False,relative_remap=False),'Native publication save failed')
    # A cache reader does not recover from a path that did not resolve before the
    # save, so evidence is only ever sampled from the reopened file.
    K.need('FINISHED' in bpy.ops.wm.open_mainfile(filepath=str(model),load_ui=False,use_scripts=False),'Native publication reopen failed');by,_=validate_objects(declared_objects(bpy.data.collections[P.COLLECTION]),kind)
    with surface_cache.Writer(out) as sink:rows=sample_all(bpy,by,coords,shift,head,content_ids,frames,sink)
    geometry=lambda sampled:[(r['surface_sha256'],r['bounds'],r['head']) for r in sampled]
    K.need(geometry(rows)==geometry(source_rows) and animation_signature(by)==motion_sha,'Native save/reopen changed evaluated subject or authored animation')
    overall=P.union([r['bounds'] for r in rows]);caps={'native_collection','native_materials','native_evaluated_geometry'}
    if animated:caps.add('native_authored_motion')
    if content_ids:caps.add('native_content')
    if audit['rigs']:caps.add('native_bone_deformation')
    if kind=='articulated_rig':caps.add('bone_articulation')
    if kind=='set':caps.add('native_set')
    # Verify a real append into a separate, empty scene.
    bpy.ops.wm.read_factory_settings(use_empty=True);_,by,actions=append_collection(bpy,model,kind=kind,caches=caches);K.need(sample_all(bpy,by,coords,shift,head,content_ids,frames)==rows and animation_signature(by)==motion_sha,'Native collection append changed evaluated subject or authored animation')
    receipt={'schema':P.SCHEMA,'runtime':list(bpy.app.version),'collection':P.COLLECTION,'kind':kind,'source_sha256':source_sha,'model_sha256':digest(model),'coordinates':coords,'origin_shift':shift,'timing':timing,'components':comp,'frames':rows,'bounds':overall,'size':[b-a for a,b in zip(*overall)],'capabilities':sorted(caps),'head':head,'source_content':audit['content'],'source_rigs':audit['rigs'],'animation_sha256':motion_sha}
    if caches:receipt['caches']=caches
    P.verify_receipt(receipt,surface_cache.load(out),digest(model));write(out/'native_receipt.json',receipt)
    return receipt


def create(job):
    import bpy
    from blender_runtime import require_version
    from . import native, specification
    from .recipe import compile_recipe
    require_version(bpy.app.version);snapshot=Path(job['snapshot']);src=Path(job['source']);out=Path(job['output']);d=K.read(snapshot/'specification.json');c=compile_recipe(snapshot,K.read(K.safe_file(snapshot,d['scene'])));K.need(not d.get('host'),'Host-fit extraction needs an explicit host publication contract')
    expected=K.read(job['expected']);state=expected['state'];original=K.read(job['reopened']);kind=job['kind'];coords=coordinates(job['coordinates']);head=job.get('head')
    K.need('FINISHED' in bpy.ops.wm.open_mainfile(filepath=str(src),load_ui=False,use_scripts=False),'Native source open failed');native.verify_component_tags(state);audit=native.inspect(snapshot,c,state,'final',{**d['geometry'],'print_required':d['purpose']=='print'},out,'publication_reinspect',d['requirements']);K.need(not audit['errors'] and audit['geometry']['geometry_sha256']==expected['geometry_sha256'],'Native construction geometry changed')
    K.need(all(audit.get(k)==original.get(k) for k in ('content','rigs','motion','relations','boxes','donors','spans','dialogue','channels','verify','fabrication')),'Native construction evidence changed')
    scene=bpy.context.scene;K.need(len(bpy.data.scenes)==1 and not bpy.data.libraries and not bpy.data.movieclips and not bpy.data.sounds and (scene.sequence_editor is None or len(scene.sequence_editor.strips_all)==0),'External media or linked library dependency unsupported')
    I.require_mapped_caches(bpy,set(bpy.data.objects))
    prototypes={p for o in scene.objects if o.instance_type=='COLLECTION' and o.instance_collection for p in o.instance_collection.all_objects}-set(scene.objects) if kind=='world_master' else set()
    K.need(set(bpy.data.objects)-set(scene.objects)==prototypes,'Unmapped source objects');allowed={'cam_'+r['id'] for r in c['source']['cameras']}|{'light_'+r['id'] for r in c['source'].get('lights',[])};parts=set(state['component_ids'].values());extra={o.name for o in scene.objects}-parts-allowed
    K.need(all(bpy.data.objects[n].type=='EMPTY' for n in extra),'Unregistered native geometry or auxiliary');K.need(all(bpy.data.objects[n].type in ('CAMERA','LIGHT') for n in allowed),'Diagnostic object type mismatch')
    for n in allowed:bpy.data.objects.remove(bpy.data.objects[n],do_unlink=True)
    for n in extra:identifier(n);bpy.data.objects[n]['studio_component_id']=n
    for p in prototypes:
        if not p.get('studio_component_id'):identifier(p.name);p['studio_component_id']=p.name
    coll=bpy.data.collections.new(P.COLLECTION);K.need(coll.name==P.COLLECTION,'Native collection name conflict');scene.collection.children.link(coll)
    for o in list(scene.objects):
        coll.objects.link(o)
        for other in list(o.users_collection):
            if other!=coll:other.objects.unlink(o)
    def timing_for(animated):
        timing=P.clock_info(job['clock'],animated);K.need(all(timing[k]==c['timeline'][k] for k in ('start','end','fps')),'Native construction clock changed');return timing
    package(bpy,coll,out,kind=kind,coords=coords,timing_for=timing_for,head=head,audit=audit,source_sha=digest(src))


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
        shift_clock(list(by.values()),offset);compare_animation(original_animation,animation_record(by,offset),offset)
        for source,local in mapping:
            state=[];surface,row=sample(bpy,by,coords,shift,head,content,local,capture_state=state);surface['frame']=source;row['frame']=source
            old=K.read(Path(temp)/str(source))
            compare_evaluated(old,[surface,state[0],row['head'],row['content']],path='frame '+str(source))


def load(bpy,d,m,receipt,instance,*,position=None,yaw=0,scale=1,parent=None):
    """Append a verified registry subject; actual geometry and materials are remeasured."""
    from mathutils import Matrix
    scene=bpy.context.scene;fps=scene.render.fps;timing=receipt['timing'];animated=timing['animated'];start=scene.get('studio_production_frame_start');count=scene.get('studio_production_frame_count')
    K.need(not animated or type(start) is int and type(count) is int,'Native animation requires explicit canonical beat clock');mapping=P.beat_mapping(timing,start if animated else 0,count if animated else 1,fps)
    old_frame=scene.frame_current;coll,by,actions=append_collection(bpy,d/'model.blend',kind=receipt['kind'],caches=receipt.get('caches'));K.need(component_kinds(by,coll)==receipt['components'] and time_dependent(list(by.values()),actions)==animated,'Native component/animation membership changed')
    original_animation=animation_record(by);K.need(K.canonical(original_animation)==receipt['animation_sha256'],'Native authored animation changed before adoption');offset=P.frame_offset(timing,start) if animated else 0;rows={r['frame']:r for r in receipt['frames']}
    verify_remapped(bpy,by,actions,receipt,mapping,offset,original_animation,rows)
    scene.frame_set(1);bpy.context.view_layer.update();root=bpy.data.objects.new(instance,None);scene.collection.objects.link(root);root.parent=parent
    space=bpy.data.objects.new(instance+'_native_space',None);scene.collection.objects.link(space);space.parent=root
    c=receipt['coordinates'];matrix=[[c['studs_per_unit']*x for x in r]+[t+s] for r,t,s in zip(c['rotation'],c['translation'],receipt['origin_shift'])]+[[0,0,0,1]];space.matrix_basis=Matrix(matrix)
    # Parent only top-level objects; source local transforms and animation remain unchanged.
    for o in by.values():
        if o.parent is None and scene.objects.get(o.name)==o:o.parent=space;o.matrix_parent_inverse=Matrix.Identity(4)
    root.location=position or (0,0,0);root.rotation_euler=(0,0,math.radians(yaw));root.scale=(scale,)*3
    rev=digest(d/'manifest.json');root['studio_asset_id']=m['asset'];root['studio_asset_revision']=rev;root['studio_asset_instance']=instance
    root['studio_native_collection']=True
    for n,o in by.items():
        o['studio_native_component_id']=n;o['studio_native_instance']=instance;o['studio_native_asset_id']=m['asset'];o['studio_native_revision']=rev;o['studio_native_preserve_animation']=True
    for mat in materials(list(by.values())):mat['studio_native_preserve_material']=True;mat['no_haze']=True
    scene.frame_set(old_frame);bpy.context.view_layer.update();return root,[o for o in by.values() if scene.objects.get(o.name)==o],{'component_count':len(by),'mesh_count':sum(o.type in GEOMETRY for o in by.values()),'evaluated_frames':len(mapping),'native_receipt_sha256':m['files']['native_receipt.json']}
