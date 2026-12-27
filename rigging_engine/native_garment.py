"""Native cloth or sampled corrective baking on an exact source scene.

Evaluates an explicitly selected garment and animated body meshes over a bounded
integer frame interval. The bake is a world-space, topology-stable shape-key
cache. It is a shot asset, not a reusable pose-space corrective rig. Source
geometry, collision parameters and sampling limitations remain reviewable.
"""
import math
from studio_core.types import token
from visual_asset_engine.modeling.sculpt_pipeline.foundation import fields, need, number


PATTERN_SCHEMA = 'studio-garment-pattern/v1'
MAX_GARMENT_FRAMES = 100_000
DEFAULT_CACHE_BUDGET_VFRAMES = 12_000_000
SEAM_KINDS = ('sewn', 'hem', 'zipper', 'button_placket')
PLEAT_FOLDS = ('box', 'knife')


def validate(spec):
    fields(
        spec,
        ('schema', 'source_sha256', 'garment', 'colliders', 'mode', 'first', 'last', 'clearance', 'maximum_correction'),
        (
            'pin_group', 'quality', 'mass', 'tension', 'compression', 'shear', 'bending',
            'self_collision', 'collision_quality', 'actor',
            'cache_budget_vframes', 'cache_format', 'preroll_frames', 'allow_moving_root',
            'fps_rational', 'pattern',
        ),
    )
    need(spec['schema'] == 'studio-native-garment-bake/v1', 'Invalid garment bake schema')
    h = spec['source_sha256']
    need(isinstance(h, str) and len(h) == 64 and all(c in '0123456789abcdef' for c in h), 'Exact source digest required')
    names = spec['colliders']
    need(
        isinstance(spec['garment'], str) and spec['garment']
        and isinstance(names, list) and 1 <= len(names) <= 8
        and all(isinstance(n, str) and n and n != spec['garment'] for n in names)
        and len(set(names)) == len(names),
        'Select garment and distinct collider objects',
    )
    a, b = spec['first'], spec['last']
    need(
        type(a) is int and type(b) is int and 1 <= a < b <= MAX_GARMENT_FRAMES and (b - a) < MAX_GARMENT_FRAMES,
        f'Garment bake requires 2–{MAX_GARMENT_FRAMES} consecutive frames',
    )
    number(spec['clearance'], .0001, .5)
    number(spec['maximum_correction'], 0, 2)
    need(spec['mode'] in ('cloth', 'corrective'), 'Unknown native garment bake mode')
    if 'cache_budget_vframes' in spec:
        budget = spec['cache_budget_vframes']
        need(type(budget) is int and budget > 0, 'cache_budget_vframes must be a positive integer')
    if 'cache_format' in spec:
        need(spec['cache_format'] == 'abc', 'Only Alembic (.abc) garment caches are permitted (MESH_SEQUENCE_CACHE)')
    if 'preroll_frames' in spec:
        pr = spec['preroll_frames']
        need(type(pr) is int and 0 <= pr <= 240, 'preroll_frames must be an integer 0..240')
    if 'allow_moving_root' in spec:
        need(type(spec['allow_moving_root']) is bool, 'allow_moving_root must be a boolean')
    if 'fps_rational' in spec:
        from production_engine.time_contracts import validate_rational_fps
        validate_rational_fps(spec['fps_rational'])
    if 'pattern' in spec:
        validate_pattern(spec['pattern'])
    controls = {'pin_group', 'quality', 'mass', 'tension', 'compression', 'shear', 'bending', 'self_collision', 'collision_quality'}
    if spec['mode'] == 'corrective':
        need(not controls.intersection(spec), 'Cloth-only parameters in corrective bake')
    else:
        if 'pin_group' in spec:
            need(isinstance(spec['pin_group'], str) and spec['pin_group'], 'Invalid cloth pin group')
        for key, lo, hi in [('quality', 1, 20), ('collision_quality', 1, 16)]:
            v = spec.get(key, 8)
            need(type(v) is int and lo <= v <= hi, 'Invalid cloth quality budget')
        for key, lo, hi, d in [('mass', .001, 10, .3), ('tension', .01, 10000, 15), ('compression', .01, 10000, 15), ('shear', .01, 10000, 5), ('bending', 0, 10000, .5)]:
            number(spec.get(key, d), lo, hi)
        need(type(spec.get('self_collision', True)) is bool, 'Invalid cloth self collision')
    if 'actor' in spec:
        fields(spec['actor'], ('rebind_receipt',))
        receipt = spec['actor']['rebind_receipt']
        need(
            isinstance(receipt, dict)
            and receipt.get('schema') == 'studio-native-rebind-receipt/v1'
            and receipt.get('output_sha256') == spec['source_sha256']
            and receipt.get('reopened') is True,
            'Wardrobe adoption requires an exact reopened native rebind receipt',
        )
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
    n=len(mesh.vertices);faces=[tuple(t.vertices) for t in mesh.loop_triangles];polys=[tuple(p.vertices) for p in mesh.polygons]
    budget_vframes=int(spec.get('cache_budget_vframes', DEFAULT_CACHE_BUDGET_VFRAMES))
    need(n*(last-first+1)<=budget_vframes,'Garment animation cache exceeds cache_budget_vframes')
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
    from production_engine.time_contracts import validate_rational_fps
    scene=bpy.context.scene;fps_num=scene.render.fps;fps_den=scene.render.fps_base
    fps_str=f'{int(fps_num)}/{int(round(fps_den))}' if abs(fps_den-round(fps_den))<1e-6 else str(fps_num/fps_den)
    fps_obj=validate_rational_fps(spec.get('fps_rational', fps_str if abs(fps_den-1.0)>1e-6 else int(round(fps_num))))
    fps=fps_obj.to_float();first,last=spec['first'],spec['last']
    for n,o in objects.items():
        p=parts[n];snap=capture(o);need(snap['geometry_sha256']==p['geometry_sha256'] and token(snap['weights'])==p['weights_sha256'],'Wardrobe source geometry or weights changed: '+n)
        frames=sorted(map(int,p['pose_geometry_sha256']));need(frames[0]==first and frames[-1]==last,'Wardrobe cache must cover the exact authored action interval');need({str(f):token(g) for f,g in evaluated(bpy,o,frames).items()}==p['pose_geometry_sha256'],'Wardrobe source pose geometry changed: '+n)
    need(abs(row['action']['frames'][-1]['time']-(last-first)/fps)<=1e-6,'Wardrobe cache and action clocks differ')
    scene.frame_set(first);bpy.context.view_layer.update();matrix=arm.matrix_world.copy()
    if not spec.get('allow_moving_root', True):
        for f in range(first,last+1):
            scene.frame_set(f);bpy.context.view_layer.update();need(all(abs(arm.matrix_world[i][j]-matrix[i][j])<1e-7 for i in range(4) for j in range(4)),'Actor-local cache requires stationary source rig root')
    scene.frame_set(first);bpy.context.view_layer.update()
    return row,coll,arm,garment,objects,collider_ids,matrix,fps_obj.as_str() if fps_obj.den!=1 else fps_obj.num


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
    from studio_core.types import parse_fps
    fps_f=parse_fps(fps).to_float()
    for frame in range(first+1,last+1):
        keys=[[0.,0.]]
        if frame>first+1:keys.append([(frame-first-1)/fps_f,0.])
        keys.append([(frame-first)/fps_f,1.])
        if frame<last:keys.append([(frame-first+1)/fps_f,0.])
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
    from studio_core.types import parse_fps
    fps=cache['fps'];first,last=cache['first'],cache['last'];frames=data.get('frames',[])
    need(parse_fps(data['fps'])==parse_fps(fps) and len(frames)==last-first+1,'Wardrobe cache requires its exact local frame clock')
    if cache['mode']=='cloth' and not cache.get('world_space_alembic', True):
        root=[(f['actors'][role].get('loc'),f['actors'][role].get('yaw')) for f in frames]
        need(all(a==root[0] for a in root),'Legacy local cloth cache requires stationary production root; bake moving actors in world space via Alembic (.abc)')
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


# ------------------------------------------------------------------
# P06.3 — Tailored multi-panel garments (studio-garment-pattern/v1)
# ------------------------------------------------------------------

def validate_pattern(pattern):
    """Validate a declarative ``studio-garment-pattern/v1`` specification."""
    fields(
        pattern,
        ('schema', 'garment_id', 'units', 'panels', 'seams', 'cache'),
        ('trims', 'uv_pattern_layer', 'fabric_thickness_m'),
    )
    need(pattern['schema'] == PATTERN_SCHEMA, f'Expected schema {PATTERN_SCHEMA}')
    need(isinstance(pattern['garment_id'], str) and pattern['garment_id'].strip(), 'garment_id required')
    need(pattern['units'] == 'metres', 'Garment pattern units must be metres')
    uv_layer = pattern.get('uv_pattern_layer', 'UVPattern')
    need(isinstance(uv_layer, str) and uv_layer.strip(), 'Invalid uv_pattern_layer name')
    number(pattern.get('fabric_thickness_m', 0.002), 0.0002, 0.05)

    panels = pattern['panels']
    need(isinstance(panels, list) and 1 <= len(panels) <= 128, 'Pattern requires 1..128 panels')
    panel_ids = {}
    for p in panels:
        fields(
            p,
            ('panel_id', 'fabric_id', 'grain_angle_deg', 'outline_2d_m', 'place_3d', 'grid_spacing_m'),
            ('darts', 'pleats'),
        )
        pid = p['panel_id']
        need(isinstance(pid, str) and pid and pid not in panel_ids, f'Duplicate or invalid panel_id: {pid!r}')
        need(isinstance(p['fabric_id'], str) and p['fabric_id'].strip(), 'fabric_id required')
        number(p['grain_angle_deg'], -360.0, 360.0)
        number(p['grid_spacing_m'], 0.002, 0.25)
        outline = p['outline_2d_m']
        need(isinstance(outline, list) and len(outline) >= 3, f'Panel {pid} outline_2d_m needs >=3 points')
        for pt in outline:
            need(isinstance(pt, (list, tuple)) and len(pt) == 2, 'outline_2d_m point must be [x, y]')
            number(pt[0], -10.0, 10.0); number(pt[1], -10.0, 10.0)
        for dart in p.get('darts', ()):
            fields(dart, ('apex', 'width_m', 'depth_m'))
            need(isinstance(dart['apex'], (list, tuple)) and len(dart['apex']) == 2, 'dart apex must be [x, y]')
            number(dart['apex'][0], -10.0, 10.0); number(dart['apex'][1], -10.0, 10.0)
            number(dart['width_m'], 0.001, 0.5); number(dart['depth_m'], 0.001, 1.0)
        for pleat in p.get('pleats', ()):
            fields(pleat, ('start', 'end', 'depth_m', 'fold'))
            need(pleat['fold'] in PLEAT_FOLDS, f'Unknown pleat fold: {pleat["fold"]!r}')
            number(pleat['depth_m'], 0.001, 0.5)
        place = p['place_3d']
        fields(place, ('position', 'rotation_euler', 'wrap_radius_m'))
        need(len(place['position']) == 3 and len(place['rotation_euler']) == 3, 'place_3d needs 3-element position/rotation')
        for v in place['position']:
            number(v, -100.0, 100.0)
        for v in place['rotation_euler']:
            number(v, -math.tau * 2, math.tau * 2)
        number(place['wrap_radius_m'], 0.02, 5.0)
        panel_ids[pid] = p

    seams = pattern['seams']
    need(isinstance(seams, list) and len(seams) <= 256, 'Invalid seams list')
    seen_seams = set()
    for s in seams:
        fields(s, ('seam_id', 'panel_a', 'edge_a', 'panel_b', 'edge_b', 'kind', 'ease_ratio'))
        sid = s['seam_id']
        need(isinstance(sid, str) and sid and sid not in seen_seams, f'Duplicate seam_id: {sid!r}')
        seen_seams.add(sid)
        need(s['kind'] in SEAM_KINDS, f'Unknown seam kind: {s["kind"]!r}')
        number(s['ease_ratio'], 0.5, 2.0)
        for pk, ek in (('panel_a', 'edge_a'), ('panel_b', 'edge_b')):
            pname = s[pk]
            need(pname in panel_ids, f'Seam {sid} references unknown panel {pname!r}')
            edge = s[ek]
            need(isinstance(edge, (list, tuple)) and len(edge) == 2 and all(type(i) is int for i in edge), f'Seam {sid} {ek} must be [i, j]')
            n_out = len(panel_ids[pname]['outline_2d_m'])
            need(0 <= edge[0] < n_out and 0 <= edge[1] < n_out and edge[0] != edge[1], f'Seam {sid} {ek} edge index out of range')

    for t in pattern.get('trims', ()):
        fields(t, ('trim_id', 'panel_id', 'path_2d_m', 'profile_mm', 'raised_height_mm', 'material_id'))
        need(t['panel_id'] in panel_ids, f'Trim references unknown panel {t["panel_id"]!r}')
        need(isinstance(t['path_2d_m'], list) and len(t['path_2d_m']) >= 2, 'Trim path_2d_m needs >=2 points')
        number(t['profile_mm'], 0.1, 50.0)
        number(t['raised_height_mm'], 0.0, 50.0)

    cache = pattern['cache']
    fields(cache, ('format', 'rel_path', 'fps_rational', 'preroll_frames'))
    need(cache['format'] == 'abc', 'Garment cache format must be Alembic ("abc") — .mdd is not whitelisted')
    need(isinstance(cache['rel_path'], str) and cache['rel_path'].endswith('.abc'), 'Garment cache rel_path must end in .abc')
    from production_engine.time_contracts import validate_rational_fps
    validate_rational_fps(cache['fps_rational'])
    pr = cache['preroll_frames']
    need(type(pr) is int and 0 <= pr <= 240, 'preroll_frames must be 0..240')
    return pattern


def _euler_xyz_rotate(vec, euler):
    rx, ry, rz = euler
    x, y, z = vec
    cx, sx = math.cos(rx), math.sin(rx)
    y, z = y * cx - z * sx, y * sx + z * cx
    cy, sy = math.cos(ry), math.sin(ry)
    x, z = x * cy + z * sy, -x * sy + z * cy
    cz, sz = math.cos(rz), math.sin(rz)
    x, y = x * cz - y * sz, x * sz + y * cz
    return [x, y, z]


def _point_in_poly_2d(x, y, poly):
    inside = False
    n = len(poly)
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        if ((y1 > y) != (y2 > y)) and (x < (x2 - x1) * (y - y1) / ((y2 - y1) or 1e-12) + x1):
            inside = not inside
    return inside


def build_panel_mesh_data(pattern):
    """Build pure-Python 3D panel geometry, ``UVPattern`` coordinates, and zero-face sewing edges."""
    validate_pattern(pattern)
    verts = []
    uv_pattern = []
    faces = []
    sewing_edges = []
    panel_edge_verts = {}

    for p in pattern['panels']:
        pid = p['panel_id']
        outline = p['outline_2d_m']
        xs = [pt[0] for pt in outline]
        ys = [pt[1] for pt in outline]
        min_x, max_x = min(xs), max(xs)
        min_y, max_y = min(ys), max(ys)
        span_x = max(1e-6, max_x - min_x)
        span_y = max(1e-6, max_y - min_y)
        step = float(p['grid_spacing_m'])
        place = p['place_3d']
        pos = place['position']
        rot = place['rotation_euler']
        wrap_r = float(place['wrap_radius_m'])

        base_idx = len(verts)
        # Discretize outline into edge vertex rings so seam edges align cleanly.
        nx = max(2, min(64, int(math.ceil(span_x / step))))
        ny = max(2, min(64, int(math.ceil(span_y / step))))
        grid_idx = {}
        for j in range(ny + 1):
            v_norm = j / ny
            py = min_y + v_norm * span_y
            for i in range(nx + 1):
                u_norm = i / nx
                px = min_x + u_norm * span_x
                # Keep boundary corners and interior grid points inside or on panel polygon.
                cx = px - (min_x + span_x * 0.5)
                cy = py - (min_y + span_y * 0.5)
                # Apply dart pinch and pleat fold shaping offsets in local panel coordinates.
                z_fold = 0.0
                for dart in p.get('darts', ()):
                    ax, ay = dart['apex']
                    dx, dy = px - ax, py - ay
                    depth = float(dart['depth_m'])
                    if 0.0 <= dy <= depth or -depth <= dy <= 0.0:
                        t_d = abs(dy) / max(1e-6, depth)
                        half_w = max(1e-6, float(dart['width_m']) * 0.5)
                        if abs(dx) < half_w:
                            z_fold += (1.0 - abs(dx) / half_w) * t_d * float(dart['width_m']) * 0.35
                for pleat in p.get('pleats', ()):
                    x0, y0 = pleat['start']
                    x1, y1 = pleat['end']
                    sdx, sdy = x1 - x0, y1 - y0
                    slen2 = sdx * sdx + sdy * sdy
                    if slen2 > 1e-12:
                        proj = max(0.0, min(1.0, ((px - x0) * sdx + (py - y0) * sdy) / slen2))
                        qx, qy = x0 + proj * sdx, y0 + proj * sdy
                        dist_p = math.hypot(px - qx, py - qy)
                        width_p = max(1e-4, float(pleat['depth_m']))
                        if dist_p < width_p:
                            if pleat['fold'] == 'knife':
                                z_fold += (1.0 - dist_p / width_p) * width_p
                            else:
                                z_fold += (0.5 * (1.0 + math.cos(math.pi * dist_p / width_p))) * width_p
                theta = cx / max(1e-6, wrap_r)
                local_3d = [math.sin(theta) * wrap_r, (math.cos(theta) - 1.0) * wrap_r + z_fold, cy]
                world = _euler_xyz_rotate(local_3d, rot)
                world = [world[0] + pos[0], world[1] + pos[1], world[2] + pos[2]]
                idx = len(verts)
                verts.append(world)
                # Preserve normalized 2D UVPattern coordinates rotated by grain_angle_deg when authored.
                g_rad = math.radians(float(p.get('grain_angle_deg', 0.0)))
                du_g, dv_g = u_norm - 0.5, v_norm - 0.5
                gu = 0.5 + du_g * math.cos(g_rad) - dv_g * math.sin(g_rad)
                gv = 0.5 + du_g * math.sin(g_rad) + dv_g * math.cos(g_rad)
                uv_pattern.append([gu, gv])
                grid_idx[(i, j)] = idx

        for j in range(ny):
            for i in range(nx):
                mx = min_x + ((i + 0.5) / nx) * span_x
                my = min_y + ((j + 0.5) / ny) * span_y
                if _point_in_poly_2d(mx, my, outline) or (nx <= 2 and ny <= 2):
                    a = grid_idx[(i, j)]
                    b = grid_idx[(i + 1, j)]
                    c = grid_idx[(i + 1, j + 1)]
                    d = grid_idx[(i, j + 1)]
                    faces.append((a, b, c))
                    faces.append((a, c, d))

        # Map each outline edge to the closest sampled vertex indices along that segment.
        def _closest_vert(pt):
            u_t = max(0.0, min(1.0, (pt[0] - min_x) / span_x))
            v_t = max(0.0, min(1.0, (pt[1] - min_y) / span_y))
            ii = min(nx, max(0, round(u_t * nx)))
            jj = min(ny, max(0, round(v_t * ny)))
            return grid_idx[(ii, jj)]

        panel_edge_verts[pid] = {}
        n_out = len(outline)
        for ei in range(n_out):
            p0 = outline[ei]
            p1 = outline[(ei + 1) % n_out]
            samples = max(2, min(16, int(math.ceil(math.dist(p0, p1) / step))))
            chain = []
            for k in range(samples + 1):
                t = k / samples
                pt = (p0[0] + (p1[0] - p0[0]) * t, p0[1] + (p1[1] - p0[1]) * t)
                vi = _closest_vert(pt)
                if not chain or chain[-1] != vi:
                    chain.append(vi)
            panel_edge_verts[pid][ei] = chain
        # Always guarantee the panel has at least one pair of vertices even for tiny outlines.
        if not faces:
            a, b, c, d = grid_idx[(0, 0)], grid_idx[(nx, 0)], grid_idx[(nx, ny)], grid_idx[(0, ny)]
            faces.extend(((a, b, c), (a, c, d)))
        _ = base_idx

    # Build zero-face sewing-spring edges bridging seam pairs.
    for s in pattern['seams']:
        if s['kind'] not in ('sewn', 'zipper', 'button_placket'):
            continue
        pa, ea = s['panel_a'], s['edge_a'][0]
        pb, eb = s['panel_b'], s['edge_b'][0]
        chain_a = panel_edge_verts[pa].get(ea, [])
        chain_b = panel_edge_verts[pb].get(eb, [])
        if not chain_a or not chain_b:
            continue
        steps = max(len(chain_a), len(chain_b))
        for k in range(steps):
            ia = chain_a[min(len(chain_a) - 1, int(k * len(chain_a) / steps))]
            ib = chain_b[min(len(chain_b) - 1, int(k * len(chain_b) / steps))]
            if ia != ib:
                sewing_edges.append((ia, ib))

    return {
        'garment_id': pattern['garment_id'],
        'uv_pattern_layer': pattern.get('uv_pattern_layer', 'UVPattern'),
        'vertices': verts,
        'uv_pattern': uv_pattern,
        'faces': faces,
        'sewing_edges': sewing_edges,
        'trims': list(pattern.get('trims', ())),
        'cache': dict(pattern['cache']),
    }


def _ray_hits_triangle(orig, direction, a, b, c):
    eps = 1e-10
    e1 = (b[0] - a[0], b[1] - a[1], b[2] - a[2])
    e2 = (c[0] - a[0], c[1] - a[1], c[2] - a[2])
    h = (
        direction[1] * e2[2] - direction[2] * e2[1],
        direction[2] * e2[0] - direction[0] * e2[2],
        direction[0] * e2[1] - direction[1] * e2[0],
    )
    det = e1[0] * h[0] + e1[1] * h[1] + e1[2] * h[2]
    if -eps < det < eps:
        return False
    inv = 1.0 / det
    s = (orig[0] - a[0], orig[1] - a[1], orig[2] - a[2])
    u = inv * (s[0] * h[0] + s[1] * h[1] + s[2] * h[2])
    if u < 0.0 or u > 1.0:
        return False
    q = (
        s[1] * e1[2] - s[2] * e1[1],
        s[2] * e1[0] - s[0] * e1[2],
        s[0] * e1[1] - s[1] * e1[0],
    )
    v = inv * (direction[0] * q[0] + direction[1] * q[1] + direction[2] * q[2])
    if v < 0.0 or u + v > 1.0:
        return False
    t = inv * (e2[0] * q[0] + e2[1] * q[1] + e2[2] * q[2])
    return t > eps


def _point_inside_closed_mesh(pt, collider_verts, collider_faces):
    """3-ray parity majority vote inside test for a closed watertight triangle mesh."""
    rays = ((1.0, 0.00013, 0.00029), (0.00017, 1.0, 0.00031), (0.00023, 0.00011, 1.0))
    inside_votes = 0
    for d in rays:
        hits = 0
        for f in collider_faces:
            if _ray_hits_triangle(pt, d, collider_verts[f[0]], collider_verts[f[1]], collider_verts[f[2]]):
                hits += 1
        if hits % 2 == 1:
            inside_votes += 1
    return inside_votes >= 2


def verify_zero_penetration(garment_verts, collider_verts, collider_faces):
    """Return penetration report using BVHTree ray-parity when available, else pure-Python ray-parity."""
    penetrating = []
    try:
        from mathutils import Vector
        from mathutils.bvhtree import BVHTree
        tree = BVHTree.FromPolygons([Vector(v) for v in collider_verts], [tuple(f) for f in collider_faces], all_triangles=True)
        rays = (Vector((1.0, 0.00013, 0.00029)), Vector((0.00017, 1.0, 0.00031)), Vector((0.00023, 0.00011, 1.0)))
        for idx, gv in enumerate(garment_verts):
            pt = Vector(gv)
            votes = 0
            for d in rays:
                cur = pt.copy()
                hits = 0
                for _ in range(64):
                    loc, _n, fi, _dist = tree.ray_cast(cur, d)
                    if fi is None:
                        break
                    hits += 1
                    cur = loc + d * 1e-5
                if hits % 2 == 1:
                    votes += 1
            if votes >= 2:
                penetrating.append(idx)
        method = 'bvh_ray_parity'
    except ImportError:
        for idx, gv in enumerate(garment_verts):
            if _point_inside_closed_mesh(gv, collider_verts, collider_faces):
                penetrating.append(idx)
        method = 'python_ray_parity'
    return {
        'penetrating_count': len(penetrating),
        'penetrating_indices': penetrating,
        'passed': len(penetrating) == 0,
        'method': method,
    }


def bake_pattern_alembic(
    bpy,
    pattern,
    colliders,
    *,
    frame_start,
    frame_end,
    out_abc,
    fabric_thickness_m=None,
    preroll_frames=None,
    sewing_force_max=15.0,
    quality=8,
    self_distance_min=0.003,
    collider_thickness_outer=0.004,
):
    """Build a multi-panel garment in Blender 5.x, run sewing-spring cloth drape, export Alembic (.abc),
    and bind it back via a whitelisted ``MESH_SEQUENCE_CACHE`` modifier (never ``.mdd`` or shape keys).
    """
    from pathlib import Path
    from production_engine.time_contracts import validate_rational_fps

    validate_pattern(pattern)
    data = build_panel_mesh_data(pattern)
    fps_obj = validate_rational_fps(pattern['cache']['fps_rational'])
    thickness = float(pattern.get('fabric_thickness_m', 0.002) if fabric_thickness_m is None else fabric_thickness_m)
    preroll = int(pattern['cache']['preroll_frames'] if preroll_frames is None else preroll_frames)
    scene = bpy.context.scene
    scene.render.fps = fps_obj.num
    scene.render.fps_base = float(fps_obj.den)

    all_edges = list(data['sewing_edges'])
    me = bpy.data.meshes.new(pattern['garment_id'])
    me.from_pydata(data['vertices'], all_edges, data['faces'])
    me.update()
    uv_layer = me.uv_layers.new(name=data['uv_pattern_layer'])
    for poly in me.polygons:
        for li in poly.loop_indices:
            vi = me.loops[li].vertex_index
            uv_layer.data[li].uv = data['uv_pattern'][vi]

    obj = bpy.data.objects.new(pattern['garment_id'], me)
    scene.collection.objects.link(obj)

    for body in colliders:
        if not any(m.type == 'COLLISION' for m in body.modifiers):
            body.modifiers.new('StudioGarmentCollision', 'COLLISION')
        body.collision.thickness_outer = float(collider_thickness_outer)

    cloth = obj.modifiers.new('StudioGarmentCloth', 'CLOTH')
    s = cloth.settings
    s.use_sewing_springs = True
    s.sewing_force_max = float(sewing_force_max)
    s.quality = int(quality)
    c = cloth.collision_settings
    c.use_collision = True
    c.use_self_collision = True
    c.self_distance_min = float(self_distance_min)
    sim_start = max(1, int(frame_start) - preroll)
    cloth.point_cache.frame_start = sim_start
    cloth.point_cache.frame_end = int(frame_end)

    scene.frame_start = int(frame_start)
    scene.frame_end = int(frame_end)
    for f in range(sim_start, int(frame_end) + 1):
        scene.frame_set(f)
        bpy.context.view_layer.update()

    # Post-drape: weld sewn seam vertices (1e-4 m), then apply thickness and subdivision stack.
    try:
        import bmesh
        bm = bmesh.new()
        bm.from_mesh(obj.data)
        bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=1e-4)
        bm.to_mesh(obj.data)
        bm.free()
        obj.data.update()
    except ImportError:
        pass
    solid = obj.modifiers.new('StudioGarmentSolidify', 'SOLIDIFY')
    solid.thickness = thickness
    sub = obj.modifiers.new('StudioGarmentSubsurf', 'SUBSURF')
    sub.levels = 1
    sub.render_levels = 1

    penetration_reports = []
    deps = bpy.context.evaluated_depsgraph_get()
    g_eval = obj.evaluated_get(deps)
    g_me = g_eval.to_mesh()
    try:
        g_verts = [list(g_eval.matrix_world @ v.co) for v in g_me.vertices]
    finally:
        g_eval.to_mesh_clear()
    for body in colliders:
        b_vs, b_fs = sample(bpy, body)
        penetration_reports.append(
            verify_zero_penetration(g_verts, [list(v) for v in b_vs], [list(f) for f in b_fs])
        )
    all_clear = all(r['passed'] for r in penetration_reports)

    out_path = Path(out_abc)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.object.select_all(action='DESELECT')
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    bpy.ops.wm.alembic_export(
        filepath=str(out_path),
        start=int(frame_start),
        end=int(frame_end),
        selected=True,
    )

    cache_file = bpy.data.cache_files.load(str(out_path))
    reader_obj = bpy.data.objects.new(pattern['garment_id'] + '_Cache', me.copy())
    scene.collection.objects.link(reader_obj)
    seq_mod = reader_obj.modifiers.new('StudioGarmentCache', 'MESH_SEQUENCE_CACHE')
    seq_mod.cache_file = cache_file
    seq_mod.object_path = f'/{obj.name}'
    return {
        'garment_id': pattern['garment_id'],
        'object': reader_obj.name,
        'uv_pattern_layer': data['uv_pattern_layer'],
        'cache_format': 'abc',
        'cache_path': str(out_path),
        'modifier_type': 'MESH_SEQUENCE_CACHE',
        'fps_rational': fps_obj.as_str(),
        'preroll_frames': preroll,
        'frame_range': [int(frame_start), int(frame_end) + 1],
        'penetration_passed': all_clear,
        'penetration_reports': penetration_reports,
    }

