"""Native construction of a locally authored static fabrication recipe.

The raster/geometry compiler runs in the configured Studio host Python; the
native builder creates welded physical geometry with per-corner UVs. No
registry entry is required and no production approval is issued here.
"""
import math,os,sys,subprocess,tempfile
from pathlib import Path
from .contracts import require,file,sha,read,num,canonical

def validate(root,row):
    from fabrication_engine.publication import _recipe
    from fabrication_engine.contracts import resource_spec
    path=file(root,row['recipe']);spec=_recipe(read(path),True)
    require(not any(spec.get(k) for k in ('programs','displays','mechanisms','mechanism_system','interaction','attachment')),
            'Animated, interactive or attached fabrication needs its dedicated consuming runtime; static construction cannot discard that behavior')
    num(row['metres_per_stud'],.000001,1000)
    inputs=[row['recipe']]
    for resource in spec['resources'].values():
        resource_spec(resource)
        require('photograph' not in resource,'Snapshot the licensed photograph as an explicit local image before native construction')
        if 'path' in resource:
            p=path.parent/resource['path']
            try: relative=p.relative_to(root).as_posix()
            except ValueError:raise ValueError('Fabrication resource escapes construction inputs')
            file(root,relative);inputs.append(relative)
    return spec,sorted(set(inputs))

def generate(recipe,out):
    from fabrication_engine.publication import _recipe,_build,_mesh_normalized
    from fabrication_engine.composition import resources
    from reference_engine.common import write
    recipe=Path(recipe);out=Path(out)
    s=_recipe(read(recipe),True)
    _build(s,resources(s['resources'],recipe.parent),out)
    write(out/'mesh.json',_mesh_normalized(out/'fabrication_source.obj'))

def prepare(root,row,out):
    """Generate from the immutable local recipe, with no external resource lookup."""
    from reference_engine.common import ROOT
    spec,_=validate(root,row)
    exe=os.environ.get('STUDIO_FABRICATION_PYTHON')
    require(exe and Path(exe).is_file(),'Native fabrication requires the Studio host Python')
    r=subprocess.run([exe,'-m','visual_asset_engine.construction.fabricated',str(file(root,row['recipe'])),str(out)],
                     cwd=ROOT,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,timeout=180)
    require(r.returncode==0,'Fabrication compiler failed: '+r.stdout[-3000:])
    e=read(out/'fabrication_evidence.json');mesh=read(out/'mesh.json')
    from fabrication_engine.publication import token
    require(token(mesh)==e['mesh_sha256'] and e['source_sha256']==sha(out/'fabrication_source.obj'),'Generated fabrication geometry differs from receipt')
    return mesh,e

def geometry(mesh,e,factor):
    """Weld each physical part independently, without welding across assemblies.
    UV seams remain corner attributes, not coincident disconnected mesh islands.
    """
    owners={}
    for mapping,row in e['mappings'].items():
        for f in row['triangles']:
            key=mapping.split(':',1)[0]
            require(f not in owners or owners[f]==key,'Conflicting fabrication component mapping');owners[f]=key
    require(set(owners)==set(range(len(mesh['faces']))),'Fabrication face ownership incomplete')
    verts=[];faces=[];uv=[];lookup={}
    for i,face in enumerate(mesh['faces']):
        poly=[]
        for index in face:
            x,z,ny=mesh['verts'][index];point=(x*factor,-ny*factor,z*factor)
            key=(owners[i],point)
            if key not in lookup:lookup[key]=len(verts);verts.append(list(point))
            poly.append(lookup[key]);u,v=mesh['uvs'][index];uv.append([u,1-v])
        require(len(set(poly))==3,'Fabrication triangle collapsed during welding');faces.append(poly)
    return verts,faces,uv

def build(root,row,coll,stage):
    import bpy
    from mathutils import Euler
    from .contracts import STAGES
    from visual_asset_engine.modeling import construction_modelkit as mk
    with tempfile.TemporaryDirectory(prefix='studio-construct-fabrication-') as temp:
        out=Path(temp);mesh,e=prepare(root,row,out)
        verts,faces,uv=geometry(mesh,e,row['metres_per_stud'])
        me=bpy.data.meshes.new(row['id']);me.from_pydata(verts,[],faces);me.update()
        require(not me.validate(),'Native validation changed fabricated mesh topology')
        ob=bpy.data.objects.new(row['id'],me);coll.objects.link(ob)
        ob.location=row.get('position',[0,0,0]);ob.rotation_euler=Euler([math.radians(a) for a in row.get('rotation',[0,0,0])])
        layer=me.uv_layers.new(name='FabricationUV')
        for loop,coords in zip(layer.data,uv):loop.uv=coords
        names=sorted(e['surfaces']);is_surface=STAGES.index(stage)>=STAGES.index('surface')
        image=None
        if is_surface:
            image=bpy.data.images.load(str(out/'texture.png'),check_existing=False);image.pack()
            require(image.packed_file is not None,'Fabricated texture packing failed')
        for name in names:
            s=e['surfaces'][name];mat=mk.material('fabricated_'+row['id']+'_'+name,[.48,.48,.48],roughness=s['roughness'] if is_surface else .65,metallic=s['metallic'] if is_surface else 0,variation=0,bump=0)
            mat['studio_surface_id']=name;me.materials.append(mat)
            if not is_surface:continue
            nt=mat.node_tree;bs=nt.nodes.get('Principled BSDF')
            tex=nt.nodes.new('ShaderNodeTexImage');tex.name='Artwork';tex.image=image;tex.extension='EXTEND'
            uvnode=nt.nodes.new('ShaderNodeUVMap');uvnode.uv_map=layer.name;nt.links.new(uvnode.outputs['UV'],tex.inputs['Vector']);nt.links.new(tex.outputs['Color'],bs.inputs['Base Color'])
            bs.inputs['Emission Strength'].default_value=s['emission']
            if s['emission']>0:nt.links.new(tex.outputs['Color'],bs.inputs['Emission Color'])
            alpha_mode=s.get('alpha_mode','OPAQUE')
            if alpha_mode!='OPAQUE' and 'Alpha' in bs.inputs:
                if alpha_mode=='MASK':
                    thresh=nt.nodes.new('ShaderNodeMath');thresh.operation='GREATER_THAN'
                    thresh.inputs[1].default_value=float(s.get('alpha_cutoff',0.5))
                    nt.links.new(tex.outputs['Alpha'],thresh.inputs[0]);nt.links.new(thresh.outputs['Value'],bs.inputs['Alpha'])
                else:
                    nt.links.new(tex.outputs['Alpha'],bs.inputs['Alpha'])
            for key,socket in [('ior','IOR'),('transmission','Transmission Weight'),('coat','Coat Weight'),('coat_roughness','Coat Roughness'),('anisotropy','Anisotropic')]:
                if key in s:bs.inputs[socket].default_value=s[key]
        smooth_flags=e.get('smooth_flags')
        for idx,(poly,name) in enumerate(zip(me.polygons,e['face_surfaces'])):
            poly.material_index=names.index(name)
            if smooth_flags is not None and idx<len(smooth_flags):
                poly.use_smooth=bool(smooth_flags[idx])
            else:
                poly.use_smooth=bool(e['surfaces'][name].get('smooth_shading',False))
        custom_normals=e.get('custom_normals') or mesh.get('custom_normals')
        if custom_normals is not None and hasattr(me,'normals_split_custom_set'):
            if len(custom_normals)==len(me.loops):
                me.normals_split_custom_set(custom_normals)
            elif len(custom_normals)==len(me.vertices) and hasattr(me,'normals_split_custom_set_from_vertices'):
                me.normals_split_custom_set_from_vertices(custom_normals)
        ob['studio_constructed_fabrication']=True
        return ob

def content_value(o):
    """Read the actually connected packed image from each native material."""
    from .native_publication import I
    hashes=set()
    require(o.type=='MESH' and len(o.data.materials)>0,'Fabricated content requires native material slots')
    for m in o.data.materials:
        nt=m.node_tree;bs=nt.nodes.get('Principled BSDF')
        require(bs is not None and len(bs.inputs['Base Color'].links)==1,'Fabricated base color is not connected')
        tex=bs.inputs['Base Color'].links[0].from_node
        require(tex.type=='TEX_IMAGE' and tex.image and tex.image.packed_file,'Fabricated packed image missing')
        require(len(tex.inputs['Vector'].links)==1 and tex.inputs['Vector'].links[0].from_node.type=='UVMAP' and tex.inputs['Vector'].links[0].from_node.uv_map=='FabricationUV','Fabricated UV routing changed')
        outs=[n for n in nt.nodes if n.type=='OUTPUT_MATERIAL' and n.is_active_output]
        require(len(outs)==1 and len(outs[0].inputs['Surface'].links)==1 and outs[0].inputs['Surface'].links[0].from_node==bs,'Fabricated shader output changed')
        hashes.add(I.image_signature(tex.image)['sha256'])
    require(len(hashes)==1,'Static fabricated surfaces must share the protected atlas')
    return {'image_sha256':hashes.pop()}

def audit(root,row,ob,stage,timeline):
    from .contracts import STAGES
    with tempfile.TemporaryDirectory(prefix='studio-audit-fabrication-') as temp:
        out=Path(temp);mesh,e=prepare(root,row,out);verts,faces,uv=geometry(mesh,e,row['metres_per_stud']);me=ob.data
        require(ob.get('studio_constructed_fabrication') and ob.type=='MESH','Native fabricated component identity changed')
        require(not ob.modifiers and me.shape_keys is None and ob.animation_data is None and ob.parent is None,'Static fabricated component has unexpected deformation or transform ownership')
        require(math.dist(ob.location,row.get('position',[0,0,0]))<=1e-6 and math.dist(ob.scale,[1,1,1])<=1e-6 and math.dist(ob.rotation_euler,[math.radians(a) for a in row.get('rotation',[0,0,0])])<=1e-6,'Fabricated placement changed')
        require([m.get('studio_surface_id') for m in me.materials]==sorted(e['surfaces']),'Native fabrication material slots changed')
        require(len(me.vertices)==len(verts) and all(math.dist(v.co,p)<=max(1e-7,row['metres_per_stud']*1e-5) for v,p in zip(me.vertices,verts)),'Native fabrication vertices changed')
        require([list(p.vertices) for p in me.polygons]==faces,'Native fabrication face identity changed')
        layer=me.uv_layers.get('FabricationUV')
        require(layer is not None and len(layer.data)==len(uv) and all(math.dist(x.uv,v)<=1e-6 for x,v in zip(layer.data,uv)),'Native fabrication corner UVs changed')
        require([me.materials[p.material_index].get('studio_surface_id') for p in me.polygons]==e['face_surfaces'],'Native fabrication surface mapping changed')
        is_surface=STAGES.index(stage)>=STAGES.index('surface')
        result={'recipe_sha256':sha(file(root,row['recipe'])),'geometry_sha256':canonical({'vertices':verts,'faces':faces,'uv':uv}),'components':len(set(k.split(':',1)[0] for k in e['mappings'])),'faces':len(faces),'pass':True}
        if is_surface:
            wanted=sha(out/'texture.png');actual=content_value(ob)['image_sha256'];require(wanted==actual,'Native fabrication atlas differs from actual compiled pixels')
            for m in me.materials:
                s=e['surfaces'][m['studio_surface_id']];bs=m.node_tree.nodes['Principled BSDF']
                for key,socket in [('roughness','Roughness'),('metallic','Metallic'),('emission','Emission Strength'),('ior','IOR'),('transmission','Transmission Weight'),('coat','Coat Weight'),('coat_roughness','Coat Roughness'),('anisotropy','Anisotropic')]:
                    if key in s:require(not bs.inputs[socket].is_linked and abs(bs.inputs[socket].default_value-s[key])<=1e-6,'Fabricated material property changed: '+key)
                if s['emission']>0:require(len(bs.inputs['Emission Color'].links)==1 and bs.inputs['Emission Color'].links[0].from_node==bs.inputs['Base Color'].links[0].from_node,'Fabricated emission image changed')
            result['content_sha256']=e['content_sha256'];result['text']={n:{v['id']:v['text'] for v in r['layers'] if v['kind'] in ('text','rich_text')} for n,r in e['artworks'].items()}
            result['content']={'pass':True,'samples':[{'frame':f,'sha256':actual,'pass':True} for f in sorted({timeline['start'],timeline['end']-1})]}
        return result

if __name__=='__main__':
    if len(sys.argv)!=3:raise SystemExit('Expected local recipe and fresh output directory')
    generate(sys.argv[1],sys.argv[2])
