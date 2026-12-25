"""Local, source-bound static mesh import and measured fitting.
No provider invocation, automatic mesh repair or implicit replacement of finishes.
"""
import json,math,struct
from visual_asset_engine.construction.contracts import require, fields, ident, text, vec, num, file, sha


def read_glb(path,static=False):
    """Check a self-contained GLB 2 container; not a substitute for native import."""
    size=path.stat().st_size
    require(24<=size<=2_000_000_000,'GLB file outside size budget')
    with path.open('rb') as f:
        h=f.read(12);require(len(h)==12 and h[:4]==b'glTF' and struct.unpack('<II',h[4:])==(2,size),'Invalid GLB container')
        chunk=f.read(8);require(len(chunk)==8,'Truncated GLB JSON header');length,kind=struct.unpack('<II',chunk)
        require(kind==0x4E4F534A and 0<length<=min(size-20,64*1024*1024) and length%4==0,'Invalid GLB JSON chunk')
        doc=json.loads(f.read(length).decode('utf8'),parse_constant=lambda x: (_ for _ in ()).throw(ValueError('Nonfinite GLB JSON')))
        require(isinstance(doc,dict) and doc.get('asset',{}).get('version')=='2.0' and doc.get('meshes') and doc.get('scenes'),'GLB has no declared scene geometry')
        chunk=f.read(8);require(len(chunk)==8,'Missing embedded GLB buffer');n,k=struct.unpack('<II',chunk)
        require(k==0x004E4942 and n%4==0 and f.tell()+n==size,'Invalid GLB binary chunk')
    buffers=doc.get('buffers',[]);require(len(buffers)==1 and type(buffers[0].get('byteLength'))is int and 0<buffers[0]['byteLength']<=n and 'uri' not in buffers[0],'GLB requires one embedded geometry buffer')
    require(all('uri' not in im and 'bufferView' in im for im in doc.get('images',[])),'GLB image resources must be embedded')
    if static:
        def no_uri(v):
            if isinstance(v,dict):return 'uri' not in v and all(no_uri(x) for x in v.values())
            if isinstance(v,list):return all(no_uri(x) for x in v)
            return True
        require(no_uri(doc),'External or URI-based donor resources are not supported')
        require(not doc.get('animations') and not doc.get('skins') and not doc.get('cameras') and not doc.get('extensionsRequired'),'Static donor route excludes animated, skinned, camera and required extension data; use reviewed custom adaptation')
        require(not any(m.get('weights') or any(p.get('targets') or p.get('mode',4)!=4 for p in m.get('primitives',[])) for m in doc['meshes']),'Static donor route needs ordinary triangle geometry without morph targets')
        require(not any(n.get('extensions') for n in doc.get('nodes',[])),'Static donor node extensions are not supported')
        mesh_nodes=[x for x in doc.get('nodes',[]) if 'mesh' in x]
        require(0<len(mesh_nodes)<=128,'Static donor needs 1–128 mesh nodes')
        names=[x.get('name') for x in mesh_nodes]
        require(all(isinstance(x,str) and x.strip() for x in names) and len(set(names))==len(names),'Static donor mesh nodes need unique explicit names')
    return doc


def validate(root,row,materials):
    require(not set(row)&{'parent','bevel','smooth'},'Donor uses measured group fitting; use reviewed custom adaptation for other transforms/modifiers')
    if 'native' in row:
        from .native_donors import validate as validate_native
        path=validate_native(root,row);fit=fields(row['fit'],('axis','dimension','tolerance'),label='donor fit')
        require(type(fit['axis'])is int and 0<=fit['axis']<=2,'Invalid donor fit axis');num(fit['dimension'],.0001,1000);num(fit['tolerance'],.000001,.1)
        return path
    path=file(root,row['path']);require(path.suffix.lower()=='.glb','Native donor needs a local GLB');doc=read_glb(path,True)
    names=row['parts'];require(isinstance(names,dict) and set(names)=={x['name'] for x in doc['nodes'] if 'mesh' in x},'Donor mapping must name every GLB mesh node exactly')
    for name in names: text(name,'source node name')
    for dest in names.values():ident(dest)
    require(len(set(names.values()))==len(names),'Donor output names must be distinct')
    fit=fields(row['fit'],('axis','dimension','tolerance'),label='donor fit');require(type(fit['axis'])is int and 0<=fit['axis']<=2,'Invalid donor fit axis');num(fit['dimension'],.0001,1000);num(fit['tolerance'],.000001,.1)
    require(row['finish'] in ('preserve','replace'),'Choose donor finish preservation or explicit replacement')
    if row['finish']=='replace':require(row.get('material') in materials and 'image' not in materials[row['material']],'Replacement requires named non-image finish')
    else:require('material' not in row,'Preserved donor may not specify replacement material')
    return path


def fit_bounds(bounds,axis,dimension,position):
    """Uniform scale, then XY-centre/bottom-Z anchor of already oriented bounds."""
    lo,hi=map(vec,bounds);require(all(a<=b for a,b in zip(lo,hi)),'Invalid donor bounds');position=vec(position);require(type(axis)is int and 0<=axis<=2,'Invalid fit axis');extent=hi[axis]-lo[axis];require(extent>1e-9,'Donor has zero extent on requested fit axis');scale=num(dimension,.0001,1000)/extent;require(1e-6<=scale<=1e6,'Donor fit scale outside bounds')
    anchor=[(lo[0]+hi[0])/2,(lo[1]+hi[1])/2,lo[2]];shift=[p-scale*q for p,q in zip(position,anchor)]
    fitted=[[a*scale+b for a,b in zip(bound,shift)] for bound in (lo,hi)];require(all(math.isfinite(x) and abs(x)<=1e6 for b in fitted for x in b),'Fitted donor exceeds world envelope')
    return scale,shift,fitted


def finish_signature(obj):
    """Actual material slots, polygon use, connected output and image receipts."""
    import bpy,hashlib
    slots=list(obj.data.materials);require(slots and all(x is not None for x in slots),'Donor missing material slots: '+obj.name);used=sorted({p.material_index for p in obj.data.polygons});require(used and all(i<len(slots) for i in used),'Invalid donor material index')
    result=[]
    for i in used:
        m=slots[i];require(m.use_nodes and m.node_tree,'Donor material needs node-based surface: '+m.name);nodes=m.node_tree.nodes;out=next((n for n in nodes if n.type=='OUTPUT_MATERIAL' and n.is_active_output),None);require(out is not None and out.inputs['Surface'].is_linked,'Donor surface shader disconnected: '+m.name)
        images=[];colors=[]
        for n in nodes:
            if n.type=='TEX_IMAGE':
                im=n.image;require(im is not None,'Donor image node missing image');require(im.packed_file is not None,'Donor image must be packed');images.append(hashlib.sha256(bytes(im.packed_file.data)).hexdigest())
            if n.type=='BSDF_PRINCIPLED':colors.append([round(float(x),8) for x in n.inputs['Base Color'].default_value])
        result.append({'slot':i,'name':m.name,'images':sorted(images),'base_colors':colors})
    return result


def build(root,row,materials,coll):
    if 'native' in row:
        from .native_donors import build as build_native
        return build_native(root,row,coll)
    import bpy
    from mathutils import Euler,Matrix,Vector
    import numpy as np
    import visual_asset_engine.construction.check_geometry as cg
    p=file(root,row['path']);read_glb(p,True);before={o.name:o.as_pointer() for o in bpy.data.objects};require(not set(row['parts'])&set(before),'Source donor node name collides with existing object; rename in a reviewed derivative first');require(not set(row['parts'].values())&set(before),'Donor target name collides with existing object')
    for obj in bpy.context.selected_objects:obj.select_set(False)
    result=bpy.ops.import_scene.gltf(filepath=str(p));require('FINISHED' in result,'GLB import failed')
    require(all(bpy.data.objects.get(n) and bpy.data.objects[n].as_pointer()==ptr for n,ptr in before.items()),'Import changed existing object ownership')
    new=[o for o in bpy.data.objects if o.name not in before];meshes=[o for o in new if o.type=='MESH'];require(set(o.name for o in meshes)==set(row['parts']) and len(meshes)==len(row['parts']),'Imported mesh names differ from declared donor mapping; inspect importer result');require(all(o.type in ('MESH','EMPTY') and not o.animation_data and not o.constraints for o in new),'Unexpected donor object/animation/constraint')
    bpy.context.view_layer.update();dg=bpy.context.evaluated_depsgraph_get();R=Euler([math.radians(x) for x in row.get('rotation',[0,0,0])]).to_matrix();r=np.asarray(R);lo=np.full(3,np.inf);hi=-lo;total=0;matrices={}
    for o in meshes:
        require(not o.modifiers and not o.data.shape_keys,'Static donor has unexpected deforming geometry');a=cg._world_arrays(o,dg)['co'];total+=len(a);require(0<len(a) and total<=2_000_000 and np.isfinite(a).all(),'Empty/nonfinite or oversized donor');b=a@r.T;lo=np.minimum(lo,b.min(0));hi=np.maximum(hi,b.max(0));matrices[o.name]=o.matrix_world.copy()
    raw=[lo.tolist(),hi.tolist()];fit=row['fit'];scale,shift,expected=fit_bounds(raw,fit['axis'],fit['dimension'],row.get('position',[0,0,0]));T=Matrix.Translation(Vector(shift))@Matrix.Scale(scale,4)@R.to_4x4();objects={}
    # Detach hierarchy with full evaluated world transform; transform whole assembly once.
    for o in meshes:
        old=o.name;o.parent=None;o.matrix_world=T@matrices[old];objects[old]=o
        if coll not in o.users_collection:coll.objects.link(o)
        for other in list(o.users_collection):
            if other!=coll:other.objects.unlink(o)
        if row['finish']=='replace':
            # Shared imported meshes may have different intended finishes in another use.
            if o.data.users>1:o.data=o.data.copy()
            o.data.materials.clear();o.data.materials.append(materials[row['material']]);
            for poly in o.data.polygons:poly.material_index=0
    for o in new:
        if o.type=='EMPTY':bpy.data.objects.remove(o,do_unlink=True)
    # Use collision-free temporary names so swapped source/target names are safe.
    for i,o in enumerate(objects.values()):
        name=f'_craft_donor_temporary_{i}';require(bpy.data.objects.get(name) is None,'Temporary donor name collision');o.name=name
    for old,o in objects.items():o.name=row['parts'][old];require(o.name==row['parts'][old],'Donor destination name not available')
    # Imported GLB resources are local/embedded; pack them before inspecting receipts.
    for o in objects.values():
        for m in o.data.materials:
            if m and m.use_nodes:
                for node in m.node_tree.nodes:
                    if node.type=='TEX_IMAGE' and node.image and not node.image.packed_file:node.image.pack()
    bpy.context.view_layer.update();ordered=[objects[k] for k in sorted(objects)]
    if row['finish']=='replace':require(all(len(o.data.materials)==1 and o.data.materials[0]==materials[row['material']] and all(p.material_index==0 for p in o.data.polygons) for o in ordered),'Donor replacement material was not assigned to all faces')
    record={'source_sha256':sha(p),'source_bounds_oriented':raw,'scale':scale,'translation':shift,'expected_bounds':expected,'finish':row['finish'],'materials':{o.name:finish_signature(o) for o in ordered}}
    return ordered,record


def audit(row,record,actual,objects,root):
    if 'native' in row:
        from .native_donors import audit as audit_native
        return audit_native(row,record,actual,objects,root)
    fit=row['fit'];tol=fit['tolerance'];expected=record['expected_bounds'];materials={o.name:finish_signature(o) for o in objects};ok=sha(file(root,row['path']))==record['source_sha256'] and all(abs(x-y)<=tol for a,b in zip(actual,expected) for x,y in zip(a,b)) and materials==record['materials'] and all(not o.hide_render for o in objects)
    return {**record,'actual_bounds':actual,'materials':materials,'pass':ok}
