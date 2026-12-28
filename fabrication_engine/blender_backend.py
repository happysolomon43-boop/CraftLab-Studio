"""Apply named fabricated surfaces on the native managed mesh, inside Blender."""
from pathlib import Path

MAP_SOCKETS={'metallic_map':'Metallic','roughness_map':'Roughness','normal_map':'Normal'}


def surface_maps(d,surfaces,packaged_maps=None):
    """Resolve every referenced map file, or fail before any material is touched."""
    paths={};problems=[]
    for name,s in sorted(surfaces.items()):
        for key in MAP_SOCKETS:
            if key not in s:continue
            entry=(packaged_maps or {}).get(name,{}).get(key)
            ref=str(entry['file'] if isinstance(entry,dict) and 'file' in entry else s[key]);path=Path(d)/ref
            if ref in ('','.','..') or '/' in ref or '\\' in ref or ':' in ref:problems.append(f'{name}.{key}: {ref!r} is not a plain file name')
            elif path.is_symlink() or not path.is_file():problems.append(f'{name}.{key}: {ref!r} is missing')
            else:paths[name,key]=path
    if problems:raise ValueError('Fabricated surface maps cannot be installed: '+'; '.join(problems))
    return paths


def install_surfaces(bpy,rbx_import,ob,d,e,mesh):
    if len(ob.data.polygons)!=len(e['face_surfaces']):raise ValueError('Fabricated triangle assignment differs from registered geometry')
    # The ordinary importer has already installed the exact atlas UVs. Confirm
    # they survived mesh validation, before assigning authored material slots.
    uv=ob.data.uv_layers.active
    if uv is None:raise ValueError('Fabricated prop lost its UV map')
    for loop in ob.data.loops:
        u,v=mesh['uvs'][loop.vertex_index];actual=uv.data[loop.index].uv
        if abs(actual[0]-u)>1e-5 or abs(actual[1]-(1-v))>1e-5:raise ValueError('Loaded fabricated UV differs from registry')
    maps=surface_maps(d,e['surfaces'],e.get('surface_maps'))
    ob.data.materials.clear();indices={}
    for name,s in sorted(e['surfaces'].items()):
        mat=rbx_import.accessory_material('fabricated_'+ob.name+'_'+name,str(d/'texture.png'),[1,1,1]);bs=mat.node_tree.nodes.get('Principled BSDF')
        if bs is None:raise ValueError('Fabricated surface lacks Principled material')
        bs.inputs['Roughness'].default_value=s['roughness'];bs.inputs['Metallic'].default_value=s['metallic'];bs.inputs['Emission Strength'].default_value=s['emission']
        for key,socket in [('ior','IOR'),('transmission','Transmission Weight'),('coat','Coat Weight'),('coat_roughness','Coat Roughness'),('anisotropy','Anisotropic')]:
            if key in s:
                if socket not in bs.inputs:raise ValueError('Native shader lacks authored property: '+socket)
                bs.inputs[socket].default_value=s[key]
        if s['emission']>0 or s.get('emission_track'):
            base=bs.inputs['Base Color'];links=list(base.links)
            if len(links)!=1:raise ValueError('Fabricated emissive surface lost its atlas link')
            mat.node_tree.links.new(links[0].from_socket,bs.inputs['Emission Color'])
        for frame_num,strength in sorted(s.get('emission_track',())):
            bs.inputs['Emission Strength'].default_value=float(strength)
            bs.inputs['Emission Strength'].keyframe_insert(data_path='default_value',frame=int(frame_num)+1)
        alpha_mode=s.get('alpha_mode','OPAQUE')
        if alpha_mode!='OPAQUE':
            base_links=list(bs.inputs['Base Color'].links)
            if base_links and 'Alpha' in bs.inputs:
                tex_node=base_links[0].from_node
                if alpha_mode=='MASK':
                    thresh=mat.node_tree.nodes.new('ShaderNodeMath')
                    thresh.operation='GREATER_THAN'
                    thresh.inputs[1].default_value=float(s.get('alpha_cutoff',0.5))
                    mat.node_tree.links.new(tex_node.outputs['Alpha'],thresh.inputs[0])
                    mat.node_tree.links.new(thresh.outputs['Value'],bs.inputs['Alpha'])
                else:
                    mat.node_tree.links.new(tex_node.outputs['Alpha'],bs.inputs['Alpha'])
        for mkey,socket in MAP_SOCKETS.items():
            if mkey not in s:continue
            if socket not in bs.inputs:raise ValueError('Native shader lacks a socket for authored '+mkey)
            node=mat.node_tree.nodes.new('ShaderNodeTexImage')
            node.image=bpy.data.images.load(str(maps[name,mkey]),check_existing=True)
            node.image.colorspace_settings.name='Non-Color'
            out=node.outputs['Color']
            if mkey=='normal_map':
                convert=mat.node_tree.nodes.new('ShaderNodeNormalMap')
                mat.node_tree.links.new(out,convert.inputs['Color'])
                out=convert.outputs['Normal']
            mat.node_tree.links.new(out,bs.inputs[socket])
        mat['studio_fabricated_surface']=True;mat['studio_fabricated_artwork']='artwork' in s;mat['studio_surface_id']=name;mat['studio_alpha_mode']=alpha_mode
        indices[name]=len(ob.data.materials);ob.data.materials.append(mat)
    smooth_flags=e.get('smooth_flags')
    for idx,(poly,s) in enumerate(zip(ob.data.polygons,e['face_surfaces'])):
        poly.material_index=indices[s]
        if smooth_flags is not None and idx<len(smooth_flags):
            poly.use_smooth=bool(smooth_flags[idx])
        else:
            poly.use_smooth=bool(e['surfaces'][s].get('smooth_shading',False))
    custom_normals=e.get('custom_normals') or mesh.get('custom_normals')
    if custom_normals is not None and hasattr(ob.data,'normals_split_custom_set'):
        if len(custom_normals)==len(ob.data.loops):
            ob.data.normals_split_custom_set(custom_normals)
        elif len(custom_normals)==len(ob.data.vertices) and hasattr(ob.data,'normals_split_custom_set_from_vertices'):
            ob.data.normals_split_custom_set_from_vertices(custom_normals)
    if e.get('streams'):
        original=ob.data.uv_layers.active
        local=ob.data.uv_layers.new(name='FabricationSurfaceUV',do_init=False)
        w,h=e['atlas_size']
        for poly,surface in zip(ob.data.polygons,e['face_surfaces']):
            if surface not in e['streams']:continue
            x,y,a,b=e['tiles'][surface]
            for li in poly.loop_indices:
                u,v=original.data[li].uv
                # Reproduce the exact half-texel atlas sampling on the independent image.
                local.data[li].uv=((u*w-x)/a,1-((1-v)*h-y)/b)
        ob.data.uv_layers.active=original
        for surface in e['streams']:
            mat=ob.data.materials[indices[surface]];tree=mat.node_tree
            bs=tree.nodes.get('Principled BSDF');node=bs.inputs['Base Color'].links[0].from_node
            uvnode=tree.nodes.new('ShaderNodeUVMap');uvnode.uv_map=local.name
            tree.links.new(uvnode.outputs['UV'],node.inputs['Vector']);node.extension='EXTEND'
    ob['studio_fabrication_content_sha256']=e['content_sha256']


def display_updater(bpy,loaded,props,length,cache_dir=None):
    """Select exact immutable textures by canonical frame without preloading a film."""
    from physics_engine import assets
    from reference_engine.common import read,digest
    from .displays import validate_baked,state_at
    from .streaming import ImageCache,host_image
    import os
    tracks=[];receipts={};cache=None
    # Count only decoded image pixels owned by these dynamic material nodes.
    max_pixels=int(os.environ.get('STUDIO_FABRICATION_TEXTURE_PIXELS','16777216'))
    if not 65536<=max_pixels<=134217728:raise ValueError('Invalid dynamic texture pixel budget')
    required_pixels=0
    for p in props:
        if 'display_timeline' not in p:continue
        validate_baked(p,length);name=p['name'];d,m=assets.get(p['asset']);e=read(d/'fabrication_evidence.json');timeline=p['display_timeline']
        if name not in loaded or loaded[name][0]!=p['asset']:raise ValueError('Display instance not loaded')
        ob=loaded[name][1];rows={}
        if e.get('mechanisms'):
            from .mechanisms import install
            install(bpy,ob,d,e,read(d/'mesh.json'),timeline)
        for surface,keys in timeline['tracks'].items():
            mats=[x for x in ob.data.materials if x and x.get('studio_surface_id')==surface]
            if len(mats)!=1:raise ValueError('Display surface missing or ambiguous')
            mat=mats[0];bs=mat.node_tree.nodes.get('Principled BSDF');links=list(bs.inputs['Base Color'].links)
            if len(links)!=1 or links[0].from_node.type!='TEX_IMAGE':raise ValueError('Display material has no direct authored image')
            node=links[0].from_node
            stream=surface in e.get('streams',{});definition=(e['streams'] if stream else e['displays'])[surface]
            states=definition['states'];dimensions=definition['size'] if stream else e['atlas_size']
            required_pixels+=dimensions[0]*dimensions[1]
            if required_pixels>max_pixels:raise ValueError('Decoded dynamic texture budget exceeded')
            if stream and cache is None:cache=ImageCache(cache_dir)
            samples={};rows[surface]={'frames':samples,'atlas_sha256':{s:states[s]['sha256'] for s in sorted({k[1] for k in keys})}}
            tracks.append({'node':node,'keys':keys,'states':states,'first':timeline['first_frame'],'samples':samples,'directory':d,'surface':surface,'stream':stream,'size':dimensions,'loaded_hash':None})
        receipts[name]={'asset':p['asset'],'revision':digest(d/'manifest.json'),'surfaces':rows}
    def update(frame,record=True):
        for row in tracks:
            state=state_at(row['keys'],frame);expected=row['states'][state];node=row['node']
            if row['loaded_hash']!=expected['sha256']:
                if row['stream']:
                    path=cache.get(expected,lambda out:host_image(row['directory'],row['surface'],expected['frame'],out),protected={r['current_path'] for r in tracks if r is not row and r.get('current_path')})
                else:
                    path=row['directory']/expected['file']
                    if digest(path)!=expected['sha256']:raise ValueError('Display atlas changed')
                old=node.image
                im=bpy.data.images.load(str(path),check_existing=True)
                if list(im.size)!=row['size']:raise ValueError('Display image dimensions changed')
                node.image=im;row['loaded_hash']=expected['sha256'];row['current_path']=path
                if old and old!=im and getattr(old,'users',1)==0 and not getattr(old,'use_fake_user',False) and getattr(old,'source',None)=='FILE':bpy.data.images.remove(old)
            if record:row['samples'][str(row['first']+frame)]=state
    update(0,record=False)
    # Keep the private cache alive as long as the frame updater is alive.
    return update,receipts
