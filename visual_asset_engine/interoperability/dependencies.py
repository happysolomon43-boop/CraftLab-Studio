"""Fail-closed checks for the dependencies a native subject may carry.

Both native adapters import this module, so geometry node groups, drivers,
simulations and file caches are judged by one set of rules. Nothing here imports
bpy: callers pass Blender structures in, and pure tests can pass stand-ins.
"""
import ast, hashlib, math, re
from pathlib import Path

from .coordinates import require

MESHABLE=frozenset({'MESH','CURVE','FONT','SURFACE','META'})
NONMESH=frozenset({'CURVES','VOLUME','POINTCLOUD','GREASEPENCIL'})
GEOMETRY=MESHABLE|NONMESH

CACHE_SUFFIXES=('.abc','.usd','.usda','.usdc','.vdb')
CACHE_NAME=re.compile(r'cache_[0-9a-f]{16}(_[0-9]{4})?\.(abc|usd|usda|usdc|vdb)\Z')
MAX_CACHE_FILES=10_000

# Nodes whose result depends on something other than the subject's own data, or
# on the order frames are visited. A published subject must replay identically.
_REJECTED_NODE_PREFIXES=('GeometryNodeImport','GeometryNodeSimulation','GeometryNodeTool','GeometryNodeGizmo')
_REJECTED_NODES=frozenset({
    'GeometryNodeBake','GeometryNodeInputSceneTime','GeometryNodeCameraInfo',
    'GeometryNodeViewportTransform','GeometryNodeIsViewport','GeometryNodeInputActiveCamera',
    'ShaderNodeScript',
})
_NODE_UI=frozenset({
    'rna_type','name','label','type','inputs','outputs','internal_links','parent','mute','hide',
    'select','location','location_absolute','width','height','dimensions','color','use_custom_color',
    'show_options','show_preview','show_texture','warning_propagation','active_item','active_index',
    'bl_idname','bl_label','bl_description','bl_icon','bl_static_type','bl_width_default',
    'bl_width_min','bl_width_max','bl_height_default','bl_height_min','bl_height_max',
})


def value_of(x):
    """JSON-safe, rounded view of an RNA value."""
    if x is None or isinstance(x,(bool,str)) or type(x) is int:return x
    if isinstance(x,float):
        require(math.isfinite(x),'Nonfinite native property');return round(x,7)
    if isinstance(x,(set,frozenset)):return sorted(x)
    try:return [value_of(v) for v in x]
    except TypeError:raise ValueError('Unsupported native property type: '+type(x).__name__) from None


def is_datablock(x):
    return x is not None and hasattr(x,'id_data') and x.id_data==x


def rna_values(struct,skip=()):
    """Every plain (non-pointer, non-collection) property of a Blender struct."""
    out={}
    for p in struct.bl_rna.properties:
        name=p.identifier
        if name=='rna_type' or name in skip or p.type in ('POINTER','COLLECTION'):continue
        out[name]=value_of(getattr(struct,name))
    return out


def _reference(value,members,label,found):
    """Allow a datablock reference only when it travels with the subject."""
    if value is None:return None
    kind=type(value).__name__
    require(getattr(value,'library',None) is None,'Linked datablock referenced by '+label)
    if kind=='Material':
        found.setdefault('materials',set()).add(value);return ['material',value.name]
    if kind=='Image':
        require(value.packed_file is not None,'Unpacked image referenced by '+label)
        found.setdefault('images',set()).add(value);return ['image',value.name]
    if kind=='Object':
        require(value in members,'External object referenced by '+label)
        return ['object',value.get('studio_component_id') or value.name]
    if kind=='Collection':
        require(all(o in members for o in value.all_objects),'External collection referenced by '+label)
        return ['collection',value.name]
    raise ValueError('Unsupported datablock reference in '+label+': '+kind)


def node_group_signature(tree,members,found=None,stack=(),budget=None):
    """Signature of a local geometry node group; rejects anything non-replayable."""
    found={} if found is None else found
    budget=[0] if budget is None else budget
    require(tree is not None and tree.library is None and tree.bl_idname=='GeometryNodeTree',
            'Missing, linked or unsupported geometry node group')
    require(tree not in stack and len(stack)<16,'Recursive geometry node group')
    budget[0]+=len(tree.nodes);require(budget[0]<=4096,'Geometry node graph budget exceeded')
    found.setdefault('trees',set()).add(tree)
    nodes=[]
    for n in sorted(tree.nodes,key=lambda n:n.name):
        ident=n.bl_idname
        require(ident not in _REJECTED_NODES and not ident.startswith(_REJECTED_NODE_PREFIXES),
                'Geometry node cannot be replayed deterministically: '+ident)
        row={'name':n.name,'type':ident,'mute':bool(n.mute),'properties':rna_values(n,_NODE_UI)}
        for p in n.bl_rna.properties:
            if p.type!='POINTER' or p.identifier in _NODE_UI:continue
            target=getattr(n,p.identifier,None)
            if target is None:continue
            if p.identifier=='node_tree':
                row['group']=node_group_signature(target,members,found,(*stack,tree),budget)
            elif p.identifier=='paired_output':
                row['paired_output']=target.name
            elif is_datablock(target):
                row[p.identifier]=_reference(target,members,ident,found)
            elif p.identifier=='color_ramp':
                row['ramp']={'mode':target.color_mode,'interpolation':target.interpolation,
                             'elements':[[value_of(e.position),value_of(e.color)] for e in target.elements]}
            elif p.identifier=='mapping':
                row['curves']=[[[value_of(q.location),q.handle_type] for q in c.points] for c in target.curves]
        for side in ('inputs','outputs'):
            sockets=[]
            for s in getattr(n,side):
                item={'id':s.identifier}
                if hasattr(s,'default_value'):
                    d=s.default_value
                    item['default']=_reference(d,members,ident,found) if is_datablock(d) else value_of(d)
                sockets.append(item)
            row[side]=sockets
        nodes.append(row)
    interface=[{'id':i.identifier,'in_out':i.in_out,'type':i.socket_type}
               for i in tree.interface.items_tree if i.item_type=='SOCKET']
    links=sorted([[l.from_node.name,l.from_socket.identifier,l.to_node.name,l.to_socket.identifier] for l in tree.links])
    return {'nodes':nodes,'interface':interface,'links':links}


def modifier_inputs(modifier,members,found=None):
    """Values a Geometry Nodes modifier feeds into its group."""
    found={} if found is None else found
    holder=getattr(getattr(modifier,'properties',None),'inputs',None)
    if holder is None:return {}
    out={}
    for p in holder.bl_rna.properties:
        if p.identifier=='rna_type' or p.type!='POINTER':continue
        item=getattr(holder,p.identifier,None)
        if item is None:continue
        row={}
        for q in item.bl_rna.properties:
            name=q.identifier
            if name in ('rna_type','name'):continue
            v=getattr(item,name)
            if q.type=='POINTER':row[name]=_reference(v,members,'modifier input '+p.identifier,found)
            elif q.type!='COLLECTION':row[name]=value_of(v)
        out[p.identifier]=row
    return out


def require_replayable_modifier(m,members):
    """Extra rules for modifiers whose result can live outside the subject.

    Returns True when the generic datablock-pointer check must be skipped.
    """
    if m.type=='NODES':
        found={}
        node_group_signature(m.node_group,members,found)
        modifier_inputs(m,members,found)
        return True
    if m.type=='MESH_SEQUENCE_CACHE':
        require(m.cache_file is not None,'Mesh sequence cache modifier has no cache file')
        return True
    live_sim=m.type=='CLOTH' or (m.type=='FLUID' and m.fluid_type=='DOMAIN')
    if live_sim:
        # A live solver depends on frame visit order. Authoring settings may be kept,
        # but the published motion must come from a pinned Alembic or VDB cache.
        require(not m.show_viewport and not m.show_render,
                'Live '+m.type+' simulation: export it to an Alembic/VDB cache and disable the solver')
        return True
    return False


_DRIVER_TYPES=frozenset({'AVERAGE','SUM','MIN','MAX','SCRIPTED'})


def require_safe_driver(curve,allowed_ids):
    """Math-only driver reading the subject's own values, independent of the clock."""
    d=curve.driver
    require(d.type in _DRIVER_TYPES,'Unsupported driver type '+d.type)
    require(not curve.modifiers,'Driver curve modifiers unsupported')
    if d.type=='SCRIPTED':
        # is_simple_expression is Blender's own non-Python evaluator: no attribute
        # access, no calls outside its math table. `frame` is simple but would
        # change when the clip is moved onto the film clock.
        require(d.is_simple_expression and not d.use_self,'Driver expression needs Python: '+d.expression)
        names={n.id for n in ast.walk(ast.parse(d.expression,mode='eval')) if isinstance(n,ast.Name)}
        require('frame' not in names,'Frame-dependent driver cannot be remapped to the film clock')
    for v in d.variables:
        require(v.type in ('SINGLE_PROP','TRANSFORMS'),'Unsupported driver variable '+v.type)
        for t in v.targets:
            require(t.id is not None and t.id in allowed_ids,'Driver reads a datablock outside the subject')


def driver_record(curve,label_of):
    d=curve.driver
    return {
        'path':curve.data_path,'index':curve.array_index,'mute':bool(curve.mute),
        'extrapolation':curve.extrapolation,'type':d.type,
        'expression':d.expression if d.type=='SCRIPTED' else '',
        'points':[[value_of(k.co),k.interpolation] for k in curve.keyframe_points],
        'variables':[{'name':v.name,'type':v.type,'targets':[
            {'id':label_of(t.id),'path':t.data_path if v.type=='SINGLE_PROP' else '',
             'channel':t.transform_type if v.type=='TRANSFORMS' else '',
             'space':t.transform_space if v.type=='TRANSFORMS' else '','bone':t.bone_target}
            for t in v.targets]} for v in d.variables],
    }


def sha256_file(path):
    digest=hashlib.sha256()
    with open(path,'rb') as f:
        for chunk in iter(lambda:f.read(1<<20),b''):digest.update(chunk)
    return digest.hexdigest()


def cache_members(path,is_sequence):
    """The source files behind one cache datablock as [(frame_number|None, path)]."""
    path=Path(path)
    require(path.suffix.lower() in CACHE_SUFFIXES,'Unsupported cache format: '+path.name)
    require(path.is_file() and not path.is_symlink(),'Missing or linked cache file: '+path.name)
    if not is_sequence:return [(None,path)]
    match=re.match(r'^(.*?)([0-9]+)$',path.stem)
    require(match is not None,'Cache sequence needs a trailing frame number: '+path.name)
    pattern=re.compile(re.escape(match.group(1))+r'([0-9]+)'+re.escape(path.suffix)+r'\Z')
    rows=[]
    for p in path.parent.iterdir():
        m=pattern.match(p.name)
        if m:
            require(p.is_file() and not p.is_symlink(),'Linked cache sequence member: '+p.name)
            number=int(m.group(1));require(number<=9999,'Cache frame numbers must be 0-9999');rows.append((number,p))
    require(len(rows)<=MAX_CACHE_FILES,'Cache sequence exceeds file budget')
    require(len({n for n,_ in rows})==len(rows),'Cache sequence repeats a frame number')
    return sorted(rows)


def pinned_names(members):
    """Content-addressed publication names for [(frame, path)] -> [(name, path, sha)]."""
    hashed=[(n,p,sha256_file(p)) for n,p in members]
    if len(hashed)==1 and hashed[0][0] is None:
        _,p,h=hashed[0];return [('cache_'+h[:16]+p.suffix.lower(),p,h)]
    group=hashlib.sha256(''.join('%d:%s;'%(n,h) for n,_,h in hashed).encode()).hexdigest()[:16]
    return [('cache_%s_%04d%s'%(group,n,p.suffix.lower()),p,h) for n,p,h in hashed]
