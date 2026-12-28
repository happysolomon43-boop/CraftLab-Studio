"""Blender execution of the Character Atelier correspondence profile.
Reviewed UV/attachment mappings and explicit source-bound foundation edits.
"""
from pathlib import Path
from reference_engine.common import digest, finite


def require(ok,msg):
    if not ok:raise ValueError(msg)


def material_node(objects,target,cache):
    from roblox_adapter.rigging.starter_blender import named
    obj=named([o for o in objects if o.type=='MESH'],target['object']);i=target['slot']
    require(i<len(obj.material_slots),'Reviewed material slot missing')
    slot=obj.material_slots[i];key=(obj,i)
    if key not in cache:
        require(slot.material is not None and slot.material.use_nodes,'Reviewed material missing')
        material=slot.material.copy();slot.link='OBJECT';slot.material=material;cache[key]=material.node_tree
    nt=cache[key];prefix=()
    for n in target['node'][:-1]:
        group=nt.nodes.get(n);require(group is not None and group.type=='GROUP' and group.node_tree is not None,'Reviewed material group missing')
        prefix+=(n,);gkey=(obj,i,prefix)
        if gkey not in cache:group.node_tree=group.node_tree.copy();cache[gkey]=group.node_tree
        nt=cache[gkey]
    node=nt.nodes.get(target['node'][-1]);require(node is not None,'Reviewed material node missing')
    return node


def apply_appearance(bpy,scene,coll,objects,arm,rig,spec,profile,bake_path,data,role):
    import sys
    try:
        import rbx_import
    except ImportError:
        from production_engine.inventory import ADAPTER_REGISTRY
        bdir_fn=ADAPTER_REGISTRY.get_hook('blender_dir')
        if callable(bdir_fn):
            bdir=str(bdir_fn())
            if bdir not in sys.path:sys.path.insert(0,bdir)
        import rbx_import
    from mathutils import Matrix
    from roblox_adapter.characters.atelier import binding,get_avatar,validate_portrait_timeline
    from roblox_adapter.rigging import anatomy
    avatar=spec['atelier_avatar'];folder,doc,info=get_avatar(avatar)
    require(Path(rig['avatar_dir']).resolve()==folder.resolve(),'Rendered avatar differs from Atelier identity')
    bound=binding(avatar);require(bound is not None and bound['files']==spec['files'],'Atelier appearance changed after scene bake')
    review,_=anatomy.get(spec['starter']);cache={}
    sculpt={}
    if 'foundation_edits' in info:
        from rigging_engine.foundation_native import apply_selection
        from roblox_adapter.characters.starter_library import asset
        _,source=asset('rigs',spec['starter']);sculpt=apply_selection(objects,info['foundation_edits'],source['sha256']);bpy.context.view_layer.update()
    for row in doc['atelier_surfaces']:
        node=material_node(objects,row['target'],cache);require(node.type=='TEX_IMAGE','Wardrobe target no longer an image')
        node.image=bpy.data.images.load(str(folder/row['file']),check_existing=True)
    # Skin sockets are explicitly reviewed and must not be driven by another node.
    color=rbx_import.lin(doc['parts']['Head']['color'])
    for row in review['skin_targets']:
        node=material_node(objects,row,cache);socket=node.inputs.get(row['socket'])
        require(socket is not None and socket.type=='RGBA' and not socket.is_linked,'Reviewed skin socket is unavailable or linked')
        socket.default_value=(*color,1.)
    face=material_node(objects,review.get('portrait_target',profile['review']['face_target']),cache);require(face.type=='TEX_IMAGE','Portrait target changed')
    portrait,paths=validate_portrait_timeline(data,role,spec,bake_path);images={key:bpy.data.images.load(str(p),check_existing=True) for key,p in paths.items()}
    face.image=images[portrait['frames'][0]]
    components=[];helpers=[];fits={}
    for a in doc['accessories']:
        row=review['attachments'][a['part']];bone=row['bone'];matrix=Matrix(row['matrix']);ident=str(a['id'])
        # Native component geometry already carries identity height. Normalize once; the anchor supplies final height.
        native_height=doc.get('proportions',{}).get('height',1.)
        matrix=matrix@Matrix.Diagonal((1/native_height,1/native_height,1/native_height,1.))
        require(bone in arm.pose.bones,'Mapped component bone missing')
        # Use native component geometry/material construction; follow the measured pose-bone matrix.
        # A COPY_TRANSFORMS empty avoids Blender bone-parent tail-offset conventions.
        holder=bpy.data.objects.new(role+'_attachment_'+ident,None);coll.objects.link(holder)
        follow=holder.constraints.new('COPY_TRANSFORMS');follow.target=arm;follow.subtarget=bone;follow.target_space='WORLD';follow.owner_space='WORLD';follow.mix_mode='REPLACE'
        texture=str(folder/a['texture']) if a.get('texture') else None
        mat=rbx_import.accessory_material(role+'_atelier_'+ident,texture,a['tint'])
        ob=rbx_import.make_mesh(role+'_atelier_'+ident,a,mat,coll);ob['atelier_component_id']=ident;ob.parent=holder;ob.matrix_parent_inverse=Matrix.Identity(4);ob.matrix_basis=matrix
        if a.get('category')=='hair':
            bs=next(n for n in mat.node_tree.nodes if n.type=='BSDF_PRINCIPLED');bs.inputs['Roughness'].default_value=.48
        bpy.context.view_layer.update();dg=bpy.context.evaluated_depsgraph_get();evaluated=arm.evaluated_get(dg);expected=evaluated.matrix_world@evaluated.pose.bones[bone].matrix@matrix;actual=ob.evaluated_get(dg).matrix_world
        require(max(abs(expected[i][j]-actual[i][j]) for i in range(4) for j in range(4))<=1e-4*max(1.,max(abs(x) for row in expected for x in row)),'Component attachment did not evaluate to reviewed transform: '+ident)
        if 'starter_fit' in a:
            from rigging_engine.foundation_native import fit_native_garment
            from roblox_adapter.rigging.starter_blender import named
            cfg=a['starter_fit'];bodies=[named([o for o in objects if o.type=='MESH' and not o.hide_render],n) for n in cfg['body_meshes']];fits[ident]=fit_native_garment(bpy,ob,bodies,cfg)
        helpers.append(holder);components.append(ob)
    return face,images,portrait['frames'],components,helpers,{'atelier':avatar,'appearance_surfaces':len(doc['atelier_surfaces']),'components':len(components),'portrait_frames':len(portrait['frames']),'portrait_images':{k:v['sha256'] for k,v in portrait['images'].items()},**({'foundation_sculpt':sculpt} if sculpt else {}),**({'starter_surface_fits':fits} if fits else {})}


def evaluated_geometry(bpy,scene,meshes,data,role):
    """Actual evaluated world AABBs and conservative projected bounds; not mesh contact/occlusion."""
    from mathutils import Vector
    from bpy_extras.object_utils import world_to_camera_view
    from roblox_adapter.rigging.starter_blender import bounds
    from itertools import product
    samples=[];out_of_frame=[];behind=[]
    require(scene.camera is not None,'Evaluated Atelier geometry requires camera')
    for i,fr in enumerate(data['frames']):
        scene.frame_set(i+1);bpy.context.view_layer.update();b=bounds(bpy,meshes)
        pts=[world_to_camera_view(scene,scene.camera,Vector(c)) for c in product(*zip(b['min'],b['max']))]
        require(all(finite(float(x)) for p in pts for x in p),'Nonfinite evaluated screen projection')
        xy=[(float(p.x),float(p.y)) for p in pts if p.z>0];visible=bool(fr['actors'][role].get('vis',True));is_behind=len(xy)!=len(pts)
        rect=[min(p[0] for p in xy),min(p[1] for p in xy),max(p[0] for p in xy),max(p[1] for p in xy)] if xy else None
        if visible and is_behind:behind.append(i)
        if visible and (rect is None or rect[0]<0 or rect[1]<0 or rect[2]>1 or rect[3]>1):out_of_frame.append(i)
        samples.append({'frame':i,'bounds':b,'screen_aabb':rect,'visible':visible,'near_or_behind_camera':is_behind})
    return {'geometry_samples':len(samples),'geometry':samples,'geometry_method':'evaluated_mesh_world_aabb','screen_out_of_frame':out_of_frame,'screen_behind_camera':behind,'geometry_limits':'AABB projection is conservative; not exact pixel visibility, self-collision, contact or occlusion.'}
