"""Blender-side adapters. Import only in Blender. No dependency on system Python modules."""
import math
from . import effects,secondary,assets
from reference_engine.common import read

COLORS={'rain':(.36,.57,.79),'snow':(.91,.95,1.),'dust':(.58,.44,.29),'leaves':(.45,.19,.055),'mist':(.66,.75,.8),'sparks':(1.,.34,.035),'splash':(.31,.65,.87),'debris':(.35,.27,.19),'fire':(1.,.16,.018)}
FACES=((0,3,2,1),(4,5,6,7),(0,1,5,4),(1,2,6,5),(2,3,7,6),(3,0,4,7))
CORNERS=((-1,-1,-1),(1,-1,-1),(1,1,-1),(-1,1,-1),(-1,-1,1),(1,-1,1),(1,1,1),(-1,1,1))

def particle_vertices(samples,count):
    # Fixed topology; unused particles collapse to degenerate geometry. Deterministic on random-access frame.
    out=[]
    for (x,y,z),(a,b,c),theta in samples:
        sn,cs=math.sin(theta),math.cos(theta)
        for u,v,w in CORNERS:out.extend((x+u*a*cs+w*c*sn,y+v*b,z-u*a*sn+w*c*cs))
    out.extend([0.]*(24*(count-len(samples))));return out

def premium_prop(p,fps=24):
    import sys,bpy
    try:
        import rbx_import
    except ImportError:
        from production_engine.inventory import ADAPTER_REGISTRY
        bdir_fn=ADAPTER_REGISTRY.get_hook('blender_dir')
        if callable(bdir_fn):
            bdir=str(bdir_fn())
            if bdir not in sys.path:sys.path.insert(0,bdir)
        import rbx_import
    d,m=assets.get(p['asset'])
    from reference_engine.common import digest
    manifest_revision=digest(d/'manifest.json')
    if m.get('schema')==3:
        from visual_asset_engine.construction.publication import verify_directory
        from visual_asset_engine.construction.native_publication import load
        if p.get('components') or p.get('display_timeline') or p.get('display_tracks'):raise ValueError('Native authored motion/content cannot be replaced by legacy component tracks')
        _,receipt=verify_directory(d,p['asset'])
        root,_,measured=load(bpy,d,m,receipt,p['name'],position=p['pos'],yaw=p['yaw'],scale=p['scale'])
        root['studio_native_receipt_sha256']=measured['native_receipt_sha256']
        root['studio_native_evaluated_frames']=measured['evaluated_frames']
        return root
    if 'native_evidence.json' in m['files']:
        from visual_asset_engine.modeling.native_blender import verify_source
        verify_source(bpy,d/'sculpt_source.blend',read(d/'native_edit.json')['after'])
    if m['schema']==2:
        ob=modeled_prop(p,d,m,fps)
        ob['studio_asset_id']=p['asset'];ob['studio_asset_revision']=manifest_revision;ob['studio_asset_instance']=p['name']
        return ob
    mesh=read(d/'mesh.json');texture=d/'texture.png';mat=rbx_import.accessory_material('premium_'+p['name'],str(texture) if texture.is_file() else None,[1,1,1] if texture.is_file() else p['color']);ob=rbx_import.make_mesh(p['name'],mesh,mat,bpy.context.scene.collection);ob.location=p['pos'];ob.scale=(p['scale'],)*3;ob.rotation_euler=(0,0,math.radians(p['yaw']))
    if len(ob.data.vertices)!=len(mesh['verts']) or [list(p.vertices) for p in ob.data.polygons]!=mesh['faces'] or any(math.dist(v.co,rbx_import.conv(p))>1e-5 for v,p in zip(ob.data.vertices,mesh['verts'])):raise ValueError('Loaded managed geometry differs from registry')
    if 'fabrication_evidence.json' in m['files']:
        from fabrication_engine.blender_backend import install_surfaces
        install_surfaces(bpy,rbx_import,ob,d,read(d/'fabrication_evidence.json'),mesh)
    ob['studio_asset_id']=p['asset'];ob['studio_asset_revision']=manifest_revision;ob['studio_asset_instance']=p['name']
    return ob


def modeled_prop(p,d,m,fps):
    """Import the original hierarchical geometry and materials under one native prop root."""
    import bpy
    from mathutils import Matrix,Vector
    scene=bpy.context.scene;before=set(bpy.data.objects);root=None
    try:
        status=bpy.ops.import_scene.gltf(filepath=str(d/'model.glb'))
        if 'FINISHED' not in status:raise ValueError('GLB import failed')
        imported=set(bpy.data.objects)-before
        meshes=[o for o in imported if o.type=='MESH']
        if not meshes or any(o.type not in ('MESH','EMPTY') for o in imported):raise ValueError('Expected static production mesh assembly')
        def empty(name,parent=None):
            ob=bpy.data.objects.new(name,None);scene.collection.objects.link(ob);ob.parent=parent;return ob
        root=empty(p['name']);space=empty(p['name']+'_geometry',root)
        for ob in imported:
            if ob.parent not in imported:
                matrix=ob.matrix_world.copy();ob.parent=space;ob.matrix_parent_inverse=Matrix.Identity(4);ob.matrix_basis=matrix
        from visual_asset_engine.interoperability.coordinates import managed_glb
        coordinate=managed_glb(m['model']);ratio=coordinate['studs_per_unit'];space.scale=(ratio,)*3;space.location=Vector(coordinate['translation'])
        bpy.context.view_layer.update()
        corners=[ob.matrix_world@Vector(v) for ob in meshes for v in ob.bound_box]
        lo=[min(v[i] for v in corners) for i in range(3)];hi=[max(v[i] for v in corners) for i in range(3)]
        expected_lo=[-m['size'][0]/2,-m['size'][1]/2,0.];expected_hi=[m['size'][0]/2,m['size'][1]/2,m['size'][2]]
        # Object AABBs can overestimate rotated geometry; measure actual vertices for precise normalization.
        if any(abs(a-b)>max(.002,abs(b)*1e-5) for a,b in zip(lo+hi,expected_lo+expected_hi)):
            vertices=[ob.matrix_world@v.co for ob in meshes for v in ob.data.vertices]
            lo=[min(v[i] for v in vertices) for i in range(3)];hi=[max(v[i] for v in vertices) for i in range(3)]
            if any(abs(a-b)>max(.002,abs(b)*1e-5) for a,b in zip(lo+hi,expected_lo+expected_hi)):raise ValueError('GLB geometry and registered normalization disagree')
        joints=m['behavior']['joints'];tracks=p.get('components',{})
        for name,j in joints.items():
            found=[ob for ob in meshes if ob.get('studio_component_id')==j['node']]
            if len(found)!=1 or found[0].children:raise ValueError('Missing or ambiguous articulated component '+name)
            ob=found[0];world=ob.matrix_world.copy();pivot=empty(p['name']+'_'+name,root);pivot.location=j['pivot'];bpy.context.view_layer.update()
            ob.parent=pivot;ob.matrix_parent_inverse=Matrix.Identity(4);ob.matrix_basis=pivot.matrix_world.inverted()@world
            pivot.rotation_mode='AXIS_ANGLE'
            for t,angle in tracks.get(name,[]):
                pivot.rotation_axis_angle=(math.radians(angle),*j['axis']);pivot.keyframe_insert('rotation_axis_angle',frame=int(round(t*fps))+1)
            if name in tracks:
                action=pivot.animation_data.action
                try:curves=action.fcurves
                except AttributeError:curves=[fc for layer in action.layers for strip in layer.strips for bag in strip.channelbags for fc in bag.fcurves]
                for fc in curves:
                    for key in fc.keyframe_points:key.interpolation='LINEAR'
        root.location=p['pos'];root.scale=(p['scale'],)*3;root.rotation_euler=(0,0,math.radians(p['yaw']))
        return root
    except BaseException:
        for ob in set(bpy.data.objects)-before:bpy.data.objects.remove(ob,do_unlink=True)
        raise

def particle_material(bpy,e):
    color=e['color'] or COLORS[e['kind']];m=bpy.data.materials.new('environment_'+e['kind']);m.use_nodes=True;bs=m.node_tree.nodes.get('Principled BSDF');bs.inputs['Base Color'].default_value=(*color,1);bs.inputs['Roughness'].default_value=.35 if e['kind'] in ('rain','splash') else .75
    if e['kind'] in ('fire','sparks'):
        bs.inputs['Emission Color'].default_value=(*color,1);bs.inputs['Emission Strength'].default_value=3.
    return m

def volume(bpy,scene,e):
    # Bounded static noise volume, animated density. Not fluid/smoke simulation.
    me=bpy.data.meshes.new('environment_volume');me.from_pydata(CORNERS,[],FACES);me.update();ob=bpy.data.objects.new('environment_'+e['kind'],me);scene.collection.objects.link(ob);ob.location=e['pos'];ob.scale=[v/2 for v in e['size']];m=bpy.data.materials.new('environment_'+e['kind']);m.use_nodes=True;nt=m.node_tree;nt.nodes.clear();o=nt.nodes.new('ShaderNodeOutputMaterial');v=nt.nodes.new('ShaderNodeVolumePrincipled');v.inputs['Color'].default_value=(*(e['color'] or ((.72,.78,.84) if e['kind'] in ('fog','mist') else (.27,.26,.25))),1);noise=nt.nodes.new('ShaderNodeTexNoise');noise.noise_dimensions='4D';noise.inputs['Scale'].default_value=3.;mul=nt.nodes.new('ShaderNodeMath');mul.operation='MULTIPLY';nt.links.new(noise.outputs['Fac'],mul.inputs[0]);nt.links.new(mul.outputs[0],v.inputs['Density']);nt.links.new(v.outputs['Volume'],o.inputs['Volume']);me.materials.append(m);return ob,mul.inputs[1],noise.inputs['W']

def key_secondary(ob,s):
    verts=[tuple(v.co) for v in ob.data.vertices];
    if len(verts)!=len(s['weights']):raise ValueError('Secondary mesh vertex count changed during import')
    ob.shape_key_add(name='Basis');keys=[]
    for axis in (0,1):
        for sign in (1,-1):
            key=ob.shape_key_add(name=f'environment_bend_{axis}_{sign}');key.slider_min=0.;key.slider_max=2.
            for v,q in zip(key.data,secondary.deform(verts,axis,sign,s['anchor'],s['weights'])):v.co=q
            keys.append((key,axis,sign))
    for key,axis,sign in keys:
        for i,pair in enumerate(s['samples'],1):key.value=max(0.,pair[axis]*sign);key.keyframe_insert('value',frame=i)
    # Force linear interpolation on shape key action for stable subframe motion.
    action=ob.data.shape_keys.animation_data.action
    try:curves=action.fcurves
    except AttributeError:curves=[fc for layer in action.layers for strip in layer.strips for bag in strip.channelbags for fc in bag.fcurves]
    for fc in curves:
        for k in fc.keyframe_points:k.interpolation='LINEAR'

def install(bpy,scene,rigs,data,report):
    cfg=data.get('physics');layers=[];volumes=[];flashes=[];shape_tracks=[];cloth_tracks=[];clouds=[]
    if not cfg:return lambda frame:None
    for e in cfg['effects']:
        if e['kind']=='raincloud':
            spec=e['raincloud'];name=spec['id'];cloud=[]
            mat=bpy.data.materials.new(name+'_cloud');mat.diffuse_color=(.32,.36,.43,1);mat.use_nodes=True;mat.node_tree.nodes.get('Principled BSDF').inputs['Base Color'].default_value=(.32,.36,.43,1)
            # Rounded lobes, independently allocated for every stable effect instance.
            for i,(x,y,z,r) in enumerate(((-.55,0,0,.75),(.45,0,0,.8),(0,0,.35,.85),(0,.4,-.05,.65),(0,-.4,-.05,.65))):
                bpy.ops.mesh.primitive_uv_sphere_add(segments=16,ring_count=8,radius=1.)
                ob=bpy.context.object;ob.name=f'{name}_cloud_{i}';ob['studio_effect_instance']=name;ob.data.materials.append(mat)
                for poly in ob.data.polygons:poly.use_smooth=True
                cloud.append((ob,(x,y,z),r))
            me=bpy.data.meshes.new(name+'_rain');count=spec['count'];me.from_pydata([(0,0,0)]*(8*count),[],[tuple(i*8+k for k in f) for i in range(count) for f in FACES]);me.update();ob=bpy.data.objects.new(name+'_rain',me);scene.collection.objects.link(ob);me.materials.append(particle_material(bpy,{'kind':'rain','color':None}));ob['studio_effect_instance']=name;clouds.append((cloud,ob,e,effects.seeds(e)));continue
        if e['kind'] in effects.VOLUMES:
            ob,sock,clock=volume(bpy,scene,e);volumes.append((ob,sock,clock,e));continue
        if e['kind']=='lightning':
            light=bpy.data.lights.new('environment_lightning','POINT');ob=bpy.data.objects.new('environment_lightning',light);scene.collection.objects.link(ob);ob.location=e['pos'];light.color=e['color'] or (.66,.78,1.);light.shadow_soft_size=1.;flashes.append((light,e));continue
        if e['kind']=='wind':continue
        me=bpy.data.meshes.new('environment_'+e['kind']);count=e['count'];me.from_pydata([(0,0,0)]*(8*count),[],[tuple(i*8+k for k in f) for i in range(count) for f in FACES]);me.update();ob=bpy.data.objects.new('environment_'+e['kind'],me);scene.collection.objects.link(ob);me.materials.append(particle_material(bpy,e));layers.append((ob,e,effects.seeds(e)))
    # Shape keys interpolate between baked signed displacements. 1 stud unit deltas, no cumulative geometry edits.
    for s in cfg['secondary']:
        ob=rigs[s['actor']]['components'][s['component']];key_secondary(ob,s);shape_tracks.append(ob.name)
    for c in cfg.get('cloth',[]):
        me=bpy.data.meshes.new(c['name']);me.from_pydata(c['vertices'][0],[],c['faces']);me.update();ob=bpy.data.objects.new(c['name'],me);scene.collection.objects.link(ob)
        mat=bpy.data.materials.new(c['name']+'_fabric');mat.diffuse_color=(*c['color'],1);me.materials.append(mat);cloth_tracks.append((ob,c['vertices']))
    from .mesh_cache import install as install_mesh_cache
    update_mesh_cache=install_mesh_cache(bpy,scene,cfg.get("mesh_caches",[]))
    scene.render.use_lock_interface=True
    report['physics']={'effects':len(cfg['effects']),'particle_layers':len(layers)+len(clouds),'raincloud_instances':[e['raincloud']['id'] for _,_,e,_ in clouds],'volume_layers':len(volumes),'flash_lights':len(flashes),'secondary_objects':shape_tracks,'cloth_objects':[o.name for o,_ in cloth_tracks],'mesh_cache_objects':[c['name'] for c in cfg.get('mesh_caches',[])],'bake':data['physics_report']}
    def update(frame):
        update_mesh_cache(frame)
        for ob,vertices in cloth_tracks:
            v=vertices[max(0,min(len(vertices)-1,frame-1))];ob.data.vertices.foreach_set('co',[x for p in v for x in p]);ob.data.update()
        t=(frame-1)/data['fps']
        from .raincloud import cloud_state,rain_samples
        for cloud,ob,e,r in clouds:
            idx=max(0,min(len(data['frames'])-1,frame-1));spec=e['raincloud'];anchor=spec['anchor'];base=data['frames'][idx]['actors'][anchor['actor']]['loc'] if anchor['space']=='actor' else None
            state=cloud_state(e,idx,base)
            for lobe,offset,radius in cloud:
                lobe.hide_render=state is None
                if state:
                    scale=state['scale'];lobe.location=[p+q*scale for p,q in zip(state['position'],offset)];lobe.scale=(radius*scale,radius*scale,radius*scale*.65)
            samples=rain_samples(e,idx,base,r);ob.hide_render=not samples
            if samples:ob.data.vertices.foreach_set('co',particle_vertices(samples,spec['count']));ob.data.update()
        for ob,e,r in layers:
            samples=effects.sample(e,t,r);ob.hide_render=not samples
            if samples:ob.data.vertices.foreach_set('co',particle_vertices(samples,e['count']));ob.data.update()
        for ob,sock,clock,e in volumes:
            w=effects.envelope(e,t);ob.hide_render=w<=0;sock.default_value=w*e['density'];clock.default_value=(t-e['at'])*.16*e['speed']
        for light,e in flashes:light.energy=e['energy']*effects.flash(e,t)
    return update
