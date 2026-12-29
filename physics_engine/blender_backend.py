"""Blender-side adapters. Import only in Blender. No dependency on system Python modules."""
import math
from . import secondary
from reference_engine.common import ROOT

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

def _anchor_to_actor(bpy,rigs,graph):
    """An emitter named after a cast role follows that actor's rig."""
    name=(graph['anchors'].get('emitter') or {}).get('object_id')
    if name in rigs and bpy.data.objects.get(name) is None:
        anchor=bpy.data.objects.new(name,None);bpy.context.scene.collection.objects.link(anchor);anchor.parent=rigs[name]['root']


def install_effects(bpy,rigs,data,entries):
    """Build each pinned effect onto the shot's frames; returns the record the render report carries."""
    from vfx_engine.builders import build_graph
    from vfx_engine.caches import resolve_scene_effect
    rows=[]
    for entry in entries:
        graph,caches,record=resolve_scene_effect(ROOT,entry,data['fps'],blender_version=bpy.app.version_string)
        _anchor_to_actor(bpy,rigs,graph)
        # Scene frame 1 is the segment's first film frame. This render path owns its own compositor.
        built=build_graph(bpy,graph,caches,frame_offset=1-record['segment_start_frame'],composite=False)
        rows.append({**record,'nodes':[n['id'] for n in built['nodes']],
                     'objects':sorted({name for n in built['nodes'] for name in n['objects']})})
    return rows


def install(bpy,scene,rigs,data,report):
    cfg=data.get('physics');shape_tracks=[];cloth_tracks=[]
    if not cfg:return lambda frame:None
    built=install_effects(bpy,rigs,data,cfg.get('vfx',[]))
    # Shape keys interpolate between baked signed displacements. 1 stud unit deltas, no cumulative geometry edits.
    for s in cfg['secondary']:
        ob=rigs[s['actor']]['components'][s['component']];key_secondary(ob,s);shape_tracks.append(ob.name)
    for c in cfg.get('cloth',[]):
        me=bpy.data.meshes.new(c['name']);me.from_pydata(c['vertices'][0],[],c['faces']);me.update();ob=bpy.data.objects.new(c['name'],me);scene.collection.objects.link(ob)
        mat=bpy.data.materials.new(c['name']+'_fabric');mat.diffuse_color=(*c['color'],1);me.materials.append(mat);cloth_tracks.append((ob,c['vertices']))
    from .mesh_cache import install as install_mesh_cache
    update_mesh_cache=install_mesh_cache(bpy,scene,cfg.get("mesh_caches",[]))
    scene.render.use_lock_interface=True
    report['physics']={'vfx':built,'secondary_objects':shape_tracks,'cloth_objects':[o.name for o,_ in cloth_tracks],'mesh_cache_objects':[c['name'] for c in cfg.get('mesh_caches',[])],'bake':data['physics_report']}
    def update(frame):
        update_mesh_cache(frame)
        for ob,vertices in cloth_tracks:
            v=vertices[max(0,min(len(vertices)-1,frame-1))];ob.data.vertices.foreach_set('co',[x for p in v for x in p]);ob.data.update()
    return update
