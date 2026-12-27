"""Native cloth or sampled corrective baking on an exact source scene.

Evaluates an explicitly selected garment and animated body meshes over a bounded
integer frame interval. The bake is a world-space, topology-stable shape-key
cache. It is a shot asset, not a reusable pose-space corrective rig. Source
geometry, collision parameters and sampling limitations remain reviewable.
"""
import math
from studio_core.types import token
from visual_asset_engine.modeling.sculpt_pipeline.foundation import fields, need, number


def validate(spec):
    fields(spec,('schema','source_sha256','garment','colliders','mode','first','last','clearance','maximum_correction'),('pin_group','quality','mass','tension','compression','shear','bending','self_collision','collision_quality','actor'))
    need(spec['schema']=='studio-native-garment-bake/v1','Invalid garment bake schema')
    h=spec['source_sha256'];need(isinstance(h,str) and len(h)==64 and all(c in '0123456789abcdef' for c in h),'Exact source digest required')
    names=spec['colliders'];need(isinstance(spec['garment'],str) and spec['garment'] and isinstance(names,list) and 1<=len(names)<=8 and all(isinstance(n,str) and n and n!=spec['garment'] for n in names) and len(set(names))==len(names),'Select garment and distinct collider objects')
    a,b=spec['first'],spec['last'];need(type(a)is int and type(b)is int and 1<=a<b<=100000 and b-a<120,'Garment bake requires 2–120 consecutive frames')
    number(spec['clearance'],.0001,.5);number(spec['maximum_correction'],0,2)
    need(spec['mode'] in ('cloth','corrective'),'Unknown native garment bake mode')
    controls={'pin_group','quality','mass','tension','compression','shear','bending','self_collision','collision_quality'}
    if spec['mode']=='corrective':need(not controls.intersection(spec),'Cloth-only parameters in corrective bake')
    else:
        if 'pin_group' in spec:need(isinstance(spec['pin_group'],str) and spec['pin_group'],'Invalid cloth pin group')
        for key,lo,hi in [('quality',1,20),('collision_quality',1,16)]:
            v=spec.get(key,8);need(type(v)is int and lo<=v<=hi,'Invalid cloth quality budget')
        for key,lo,hi,d in [('mass',.001,10,.3),('tension',.01,10000,15),('compression',.01,10000,15),('shear',.01,10000,5),('bending',0,10000,.5)]:number(spec.get(key,d),lo,hi)
        need(type(spec.get('self_collision',True))is bool,'Invalid cloth self collision')
    if 'actor' in spec:
        fields(spec['actor'],('rebind_receipt',));receipt=spec['actor']['rebind_receipt'];need(isinstance(receipt,dict) and receipt.get('schema')=='studio-native-rebind-receipt/v1' and receipt.get('output_sha256')==spec['source_sha256'] and receipt.get('reopened') is True,'Wardrobe adoption requires an exact reopened native rebind receipt')
    return spec


def sample(bpy,obj,*,polygons=False):
    e=obj.evaluated_get(bpy.context.evaluated_depsgraph_get());m=e.to_mesh()
    try:
        m.calc_loop_triangles();need(3<=len(m.vertices)<=200000 and 1<=len(m.loop_triangles)<=400000,'Evaluated garment or collider exceeds mesh budget')
        vs=[e.matrix_world@v.co for v in m.vertices];need(all(math.isfinite(x) for v in vs for x in v),'Nonfinite native garment surface')
        reverse=e.matrix_world.to_3x3().determinant()<0
        tris=[tuple(t.vertices)[::-1] if reverse else tuple(t.vertices) for t in m.loop_triangles]
        return (vs,tris,[tuple(p.vertices) for p in m.polygons]) if polygons else (vs,tris)
    finally:e.to_mesh_clear()


def closed_collider(vertices,faces):
    """Reject open, inconsistent or inward collision proxies before signed tests."""
    from collections import defaultdict
    edges=defaultdict(list);volume=0.
    origin=sum(vertices,vertices[0]*0)/len(vertices)
    for a,b,c in faces:
        for u,v in ((a,b),(b,c),(c,a)):edges[tuple(sorted((u,v)))].append((u,v))
        volume+=(vertices[a]-origin).dot((vertices[b]-origin).cross(vertices[c]-origin))/6
    need(all(len(e)==2 and e[0]==e[1][::-1] for e in edges.values()) and volume>1e-12,'Garment collider must be a closed outward-oriented triangle surface; author a suitable collision proxy')


def correct(points,faces,solids,gap,maximum,pinned=()):
    """Native BVH nearest normal corrections with vertex/edge/face sampling.

    Requires outward oriented colliders. No continuous collision guarantee.
    """
    from mathutils import Vector
    p=[v.copy() for v in points];pinned=set(pinned)
    def query(v,tree):
        q,n,i,d=tree.find_nearest(v);need(i is not None and math.isfinite(d),'Missing collider surface');return q,n,(v-q).dot(n)
    for _ in range(8):
        count=0
        for i,v in enumerate(p):
            for tree in solids:
                q,n,d=query(v,tree)
                if d<gap-1e-6:
                    need(i not in pinned,'Pinned garment vertex penetrates required clearance')
                    v=q+n*(gap+2e-6);p[i]=v;count+=1
        if not count:break
        need(max((a-b).length for a,b in zip(p,points))<=maximum+1e-6,'Garment correction exceeds authorized displacement')
    checks=list(p)
    for a,b,c in faces:checks.extend(((p[a]+p[b])/2,(p[b]+p[c])/2,(p[c]+p[a])/2,(p[a]+p[b]+p[c])/3))
    minimum=min(query(v,tree)[2] for v in checks for tree in solids)
    need(minimum>=gap-1e-5,'Unresolved sampled garment clearance; refine garment topology or simulation')
    return p,minimum,max((a-b).length for a,b in zip(p,points))


def bake(bpy,spec):
    from mathutils import Matrix
    from rigging_engine.native_reconstruction import surface
    validate(spec);scene=bpy.context.scene;garment=scene.objects.get(spec['garment']);bodies=[scene.objects.get(n) for n in spec['colliders']]
    need(garment is not None and garment.type=='MESH' and all(o is not None and o.type=='MESH' for o in bodies),'Native garment or collider missing')
    need(garment.library is None and garment.data.library is None and all(o.library is None for o in bodies),'Linked meshes require local copies')
    need(not any(m.type in ('CLOTH','SOFT_BODY','FLUID','DYNAMIC_PAINT') for o in [garment,*bodies] for m in o.modifiers),'Existing temporal simulation requires explicit source bake')
    need(garment.matrix_world.to_3x3().determinant()>0,'Apply negative garment scale before baking')
    first,last=spec['first'],spec['last'];scene.frame_set(first);scene.frame_start=first;scene.frame_end=last;bpy.context.view_layer.update();gap=spec['clearance'];maximum=spec['maximum_correction']
    # Capture the actual evaluated pre-simulation surface, including UV loops/materials.
    e=garment.evaluated_get(bpy.context.evaluated_depsgraph_get());mesh=bpy.data.meshes.new_from_object(e,preserve_all_data_layers=True,depsgraph=bpy.context.evaluated_depsgraph_get());mesh.calc_loop_triangles()
    n=len(mesh.vertices);faces=[tuple(t.vertices) for t in mesh.loop_triangles];polys=[tuple(p.vertices) for p in mesh.polygons];need(n*(last-first+1)<=500000 and len(faces)*(last-first+1)<=1000000,'Garment animation cache exceeds budget')
    # Measure actual simulation against the unsimulated garment at the same poses;
    # skeletal movement alone is not evidence of a cloth simulation effect.
    baseline={};baseline_hashes={}
    if spec['mode']=='cloth':
        for f in range(first,last+1):
            scene.frame_set(f);bpy.context.view_layer.update();points,_,actual=sample(bpy,garment,polygons=True);need(len(points)==n and actual==polys,'Pre-simulation garment topology changed');baseline[f]=points;baseline_hashes[str(f)]=token([list(v) for v in points])
        scene.frame_set(first);bpy.context.view_layer.update()
    pinned=set();temporary=[];collision_settings=[]
    if spec['mode']=='cloth':
        need(n==len(garment.data.vertices) and len(mesh.polygons)==len(garment.data.polygons) and polys==[tuple(p.vertices) for p in garment.data.polygons],'Cloth requires stable pre-simulation vertex topology')
        # Blender cloth uses native time integration, pinning, collision and self collision.
        for body in bodies:
            existing=any(m.type=='COLLISION' for m in body.modifiers)
            if not existing:temporary.append((body,body.modifiers.new('StudioGarmentCollision','COLLISION')))
            else:collision_settings.append((body,body.collision.thickness_outer))
            body.collision.thickness_outer=gap
        cloth=garment.modifiers.new('StudioGarmentSimulation','CLOTH');temporary.append((garment,cloth));s=cloth.settings;c=cloth.collision_settings
        s.quality=spec.get('quality',8);s.mass=spec.get('mass',.3);s.tension_stiffness=spec.get('tension',15);s.compression_stiffness=spec.get('compression',15);s.shear_stiffness=spec.get('shear',5);s.bending_stiffness=spec.get('bending',.5)
        if 'pin_group' in spec:
            group=garment.vertex_groups.get(spec['pin_group']);need(group is not None,'Cloth pin group missing');pinned={v.index for v in garment.data.vertices if any(w.group==group.index and w.weight>=.999 for w in v.groups)};need(pinned,'Cloth pin group has no fully pinned vertices');s.vertex_group_mass=group.name
        c.use_collision=True;c.distance_min=gap;c.collision_quality=spec.get('collision_quality',8);c.use_self_collision=spec.get('self_collision',True);c.self_distance_min=gap
        cloth.point_cache.frame_start=first;cloth.point_cache.frame_end=last
    frames={};raw_hashes={};review={};first_raw=None;movement=0.;simulation=0.
    for frame in range(first,last+1):
        scene.frame_set(frame);bpy.context.view_layer.update();points,tri,actual_polys=sample(bpy,garment,polygons=True);need(len(points)==n and actual_polys==polys,'Garment evaluated polygon topology changed across frame interval')
        solids=[];body_tokens=[]
        for body in bodies:
            vs,fs=sample(bpy,body);closed_collider(vs,fs);ss=surface(vs,fs);solids.append(ss[-1]);body_tokens.append(token({'vertices':[list(v) for v in vs],'faces':[list(f) for f in fs]}))
        raw=[list(v) for v in points];raw_hashes[str(frame)]=token(raw)
        if first_raw is None:first_raw=[v.copy() for v in points]
        movement=max(movement,max((v-w).length for v,w in zip(points,first_raw)))
        delta=max((v-w).length for v,w in zip(points,baseline[frame])) if baseline else 0.;simulation=max(simulation,delta)
        adjusted,minimum,max_correction=correct(points,tri,solids,gap,maximum,pinned)
        frames[frame]=[list(v) for v in adjusted];review[str(frame)]={'minimum_sampled_normal_clearance':minimum,'maximum_correction':max_correction,'simulation_displacement':delta,'body_geometry_sha256':body_tokens,'geometry_sha256':token(frames[frame])}
    if spec['mode']=='cloth':need(simulation>1e-6,'Native cloth did not change the garment relative to the unsimulated poses')
    for body,old in collision_settings:body.collision.thickness_outer=old
    for obj,mod in reversed(temporary):obj.modifiers.remove(mod)
    # Bake full evaluated world-space frames on a standalone editable mesh. No
    # double deformation from the original rig/modifier stack is possible.
    name=garment.name+'__StudioBake';need(scene.objects.get(name) is None,'Choose source without a previous garment bake')
    out=bpy.data.objects.new(name,mesh);scene.collection.objects.link(out);out.matrix_world=Matrix.Identity(4)
    for v,co in zip(mesh.vertices,frames[first]):v.co=co
    mesh.update();out.shape_key_add(name='Basis',from_mix=False)
    preference=bpy.context.preferences.edit;previous_interpolation=preference.keyframe_new_interpolation_type;preference.keyframe_new_interpolation_type='LINEAR'
    for frame in range(first+1,last+1):
        k=out.shape_key_add(name='Frame_%06d'%frame,from_mix=False)
        for v,co in zip(k.data,frames[frame]):v.co=co
        for f,val in ((frame-1,0.),(frame,1.),(frame+1,0.)):
            k.value=val;k.keyframe_insert(data_path='value',frame=f)
    preference.keyframe_new_interpolation_type=previous_interpolation
    # Original remains editable in the new scene but is not rendered.
    garment.hide_render=True;garment.hide_set(True)
    # Verify actual integer-frame animation, not just authored key values.
    for frame,expected in frames.items():
        scene.frame_set(frame);bpy.context.view_layer.update();actual,tri,actual_polys=sample(bpy,out,polygons=True)
        need(actual_polys==polys and max(math.dist(v,p) for v,p in zip(actual,expected))<=1e-5,'Baked garment failed native frame replay')
    scene.frame_set(first);bpy.context.view_layer.update()
    return out,{'schema':'studio-native-garment-result/v1','recipe_sha256':token(spec),'mode':spec['mode'],'object':out.name,'source_garment':garment.name,'first':first,'last':last,'vertices':n,'triangles':len(faces),'native_simulation_displacement':simulation,'evaluated_motion_displacement':movement,'unsimulated_geometry_sha256':baseline_hashes,'raw_geometry_sha256':raw_hashes,'frames':review,'baked_polygon_sha256':token([list(p) for p in polys]),'baked_frames_sha256':token(frames),'replayed':True,'limits':'Integer-frame world-space shape cache with sampled normal clearance; not continuous triangle collision or a reusable pose-space corrective rig.'},frames,faces



def actor_source(bpy,source,spec):
    """Verify a reconstructed actor before making a portable shot-local cache."""
    from rigging_engine.native_armature import verify_rebind_receipt
    from rigging_engine.foundation_native import capture
    from rigging_engine.native_reconstruction import evaluated
    receipt=spec['actor']['rebind_receipt'];row=next(iter(receipt['meshes'].values()))
    verify_rebind_receipt(receipt,source,row['action'],row['collection'],row['armature'])
    parts=row.get('parts');need(isinstance(parts,dict) and parts,'Wardrobe adoption needs per-mesh native rig reconstruction evidence')
    coll=bpy.data.collections.get(row['collection']);arm=bpy.data.objects.get(row['armature']);need(coll is not None and arm is not None and arm.type=='ARMATURE' and coll.all_objects.get(arm.name)==arm and arm.parent is None,'Reconstructed rig collection or root absent')
    objects={o.get('studio_rebind_part'):o for o in coll.all_objects if o.type=='MESH'}
    need(set(objects)==set(parts) and len(objects)==sum(o.type=='MESH' for o in coll.all_objects),'Reconstructed rig mesh set changed')
    garment=bpy.context.scene.objects.get(spec['garment']);need(garment is not None and garment.get('studio_rebind_part') in objects and objects[garment['studio_rebind_part']]==garment,'Select a garment inside the verified rig assembly')
    collider_ids=[]
    for name in spec['colliders']:
        o=bpy.context.scene.objects.get(name);need(o is not None and o.get('studio_rebind_part') in objects and objects[o['studio_rebind_part']]==o,'Portable wardrobe cache requires colliders inside the same rig');collider_ids.append(o['studio_rebind_part'])
    scene=bpy.context.scene;fps=scene.render.fps/scene.render.fps_base;first,last=spec['first'],spec['last'];need(fps in (24,30),'Wardrobe cache requires the canonical 24 or 30 FPS clock')
    for n,o in objects.items():
        p=parts[n];snap=capture(o);need(snap['geometry_sha256']==p['geometry_sha256'] and token(snap['weights'])==p['weights_sha256'],'Wardrobe source geometry or weights changed: '+n)
        frames=sorted(map(int,p['pose_geometry_sha256']));need(frames[0]==first and frames[-1]==last,'Wardrobe cache must cover the exact authored action interval');need({str(f):token(g) for f,g in evaluated(bpy,o,frames).items()}==p['pose_geometry_sha256'],'Wardrobe source pose geometry changed: '+n)
    need(abs(row['action']['frames'][-1]['time']-(last-first)/fps)<=1e-7,'Wardrobe cache and action clocks differ')
    scene.frame_set(first);bpy.context.view_layer.update();matrix=arm.matrix_world.copy()
    for f in range(first,last+1):
        scene.frame_set(f);bpy.context.view_layer.update();need(all(abs(arm.matrix_world[i][j]-matrix[i][j])<1e-7 for i in range(4) for j in range(4)),'Actor-local cache requires stationary source rig root')
    scene.frame_set(first);bpy.context.view_layer.update()
    return row,coll,arm,garment,objects,collider_ids,matrix,int(fps)


def local_geometry(bpy,obj):
    e=obj.evaluated_get(bpy.context.evaluated_depsgraph_get());m=e.to_mesh()
    try:return token({'vertices':[list(v.co) for v in m.vertices],'polygons':[list(p.vertices) for p in m.polygons]})
    finally:e.to_mesh_clear()


def adopt_cache(bpy,context,spec,out,report,frames):
    """Convert baked world surfaces to the verified actor root and action tracks.

    The original editable garment remains outside the adopted actor collection.
    The cache is valid only for this exact local action, clock and body geometry.
    """
    from copy import deepcopy
    from mathutils import Matrix
    from rigging_engine.foundation_native import capture
    from rigging_engine.native_armature import validate_action
    row,coll,arm,garment,objects,collider_ids,matrix,fps=context;scene=bpy.context.scene;first,last=spec['first'],spec['last'];logical=garment['studio_rebind_part'];inverse=matrix.inverted()
    for v in out.data.vertices:v.co=inverse@v.co
    for key in out.data.shape_keys.key_blocks:
        for v in key.data:v.co=inverse@v.co
    out.data.update();out.parent=arm;out.matrix_parent_inverse=Matrix.Identity(4);out.matrix_basis=Matrix.Identity(4)
    out['studio_rebind_part']=logical;out['studio_wardrobe_cache']=True
    scene.collection.objects.link(garment);coll.objects.unlink(garment);coll.objects.link(out);scene.collection.objects.unlink(out)
    action=deepcopy(row['action']);tracks=[t for t in action.get('shape_tracks',[]) if t['object']!=logical]
    for frame in range(first+1,last+1):
        keys=[[0.,0.]]
        if frame>first+1:keys.append([(frame-first-1)/fps,0.])
        keys.append([(frame-first)/fps,1.])
        if frame<last:keys.append([(frame-first+1)/fps,0.])
        tracks.append({'object':logical,'shape':'Frame_%06d'%frame,'keys':keys})
    action['shape_tracks']=tracks;validate_action(action)
    # The existing native consumer reconstructs these tracks. Verify the actor-local
    # cache now and after reopening; store actual local evaluated mesh fingerprints.
    local_hashes={}
    for f,expected in frames.items():
        scene.frame_set(f);bpy.context.view_layer.update();actual,_=sample(bpy,out);need(len(actual)==len(expected) and max(math.dist(v,p) for v,p in zip(actual,expected))<=1e-5,'Actor-local wardrobe conversion changed world-space bake');local_hashes[str(f)]=local_geometry(bpy,out)
    scene.frame_set(first);bpy.context.view_layer.update();parts=deepcopy(row['parts']);snap=capture(out)
    parts[logical]={'geometry_sha256':snap['geometry_sha256'],'weights_sha256':token(snap['weights']),'vertices':len(out.data.vertices),'weight_method':'baked_cache','before_sha256':row['parts'][logical]['after_sha256'],'after_sha256':token(snap),'pose_geometry_sha256':{}}
    report['rig_adoption']={'schema':'studio-native-wardrobe-adoption/v1','recipe_sha256':token(spec),'source_rebind_receipt_sha256':token(spec['actor']['rebind_receipt']),'collection':row['collection'],'armature':row['armature'],'action':action,'action_sha256':token(action),'parts':parts,'cache':{'garment':logical,'colliders':collider_ids,'mode':spec['mode'],'fps':fps,'first':first,'last':last,'clearance':spec['clearance'],'local_geometry_sha256':local_hashes,'simulation_displacement':report['native_simulation_displacement']}}
    return report


def verify_actor_cache(bpy,scene,objects,cache,data,role,scale):
    """Replay exact shot cache using the real renderer's adopted actor geometry."""
    from rigging_engine.native_reconstruction import surface
    fps=cache['fps'];first,last=cache['first'],cache['last'];frames=data.get('frames',[])
    need(data['fps']==fps and len(frames)==last-first+1,'Wardrobe cache requires its exact local frame clock')
    if cache['mode']=='cloth':
        # No unmodelled inertial movement of the root or external colliders.
        root=[(f['actors'][role].get('loc'),f['actors'][role].get('yaw')) for f in frames]
        need(all(a==root[0] for a in root),'Cloth cache requires stationary production root; bake moving actors in the actual scene')
    by={o.get('studio_rebind_part'):o for o in objects if o.type=='MESH'};garment=by[cache['garment']];colliders=[by[n] for n in cache['colliders']];need(garment.get('studio_wardrobe_cache')==True,'Missing verified wardrobe cache mesh')
    old=scene.frame_current;minimum=float('inf')
    try:
        for f in range(first,last+1):
            scene.frame_set(f-first+1);bpy.context.view_layer.update();need(local_geometry(bpy,garment)==cache['local_geometry_sha256'][str(f)],'Adopted wardrobe cache geometry differs at frame '+str(f))
            points,faces=sample(bpy,garment);trees=[]
            for body in colliders:
                vs,fs=sample(bpy,body);closed_collider(vs,fs);trees.append(surface(vs,fs)[-1])
            checks=list(points)
            for a,b,c in faces:checks.extend(((points[a]+points[b])/2,(points[b]+points[c])/2,(points[c]+points[a])/2,(points[a]+points[b]+points[c])/3))
            for v in checks:
                for tree in trees:
                    q,n,i,d=tree.find_nearest(v);need(i is not None and math.isfinite(d),'Missing adopted garment collider');minimum=min(minimum,(v-q).dot(n))
        need(minimum>=cache['clearance']*scale-1e-5*max(1.,scale),'Adopted wardrobe cache lost sampled body clearance')
    finally:scene.frame_set(old);bpy.context.view_layer.update()
    return {'frames':len(frames),'minimum_sampled_normal_clearance':minimum,'mode':cache['mode'],'local_geometry_sha256':token(cache['local_geometry_sha256'])}
