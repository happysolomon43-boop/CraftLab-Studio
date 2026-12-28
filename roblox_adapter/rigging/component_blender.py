"""Evaluate assembled meshes, adapt native secondary shape keys, verify actual deformation."""
from roblox_adapter.rigging.component_dynamics import require,plan


def boxes_for(bpy,meshes):
    import numpy as np
    dg=bpy.context.evaluated_depsgraph_get();out=[]
    require(1<=len(meshes)<=64,'evaluated body mesh budget exceeded')
    for o in meshes:
        e=o.evaluated_get(dg);m=e.to_mesh()
        try:
            pts=np.asarray([tuple(e.matrix_world@v.co) for v in m.vertices],float);require(pts.ndim==2 and pts.shape[1]==3 and np.isfinite(pts).all(),'invalid evaluated body geometry')
            out.append({'min':pts.min(axis=0).tolist(),'max':pts.max(axis=0).tolist()})
        finally:e.to_mesh_clear()
    return out


def install(bpy,scene,meshes,components,data,role,specs):
    import numpy as np
    from physics_engine.blender_backend import key_secondary
    mapping={str(o['atelier_component_id']):o for o in components};require(len(mapping)==len(components),'ambiguous assembled components')
    from roblox_adapter.characters.atelier import get_avatar
    _,doc,_=get_avatar(data['articulated'][role]['atelier_avatar']);canonical={str(a['id']):a for a in doc['accessories']}
    from roblox_adapter.rigging.anatomy import get
    review,_=get(data['articulated'][role]['starter']);require(all(s['component'] in canonical and canonical[s['component']].get('category') in ('hair','clothing') and canonical[s['component']]['part'] in review.get('secondary_parts',[]) for s in specs),'secondary geometry differs from reviewed regions')
    require(len(data['frames'])<=1200 and sum(len(canonical[s['component']]['verts']) for s in specs)*len(data['frames'])*len(meshes)<=20_000_000,'evaluated secondary geometry budget exceeded (split beat or simplify components)')
    boxes=[];matrices={s['component']:[] for s in specs}
    for i in range(len(data['frames'])):
        scene.frame_set(i+1);bpy.context.view_layer.update();boxes.append(boxes_for(bpy,meshes));dg=bpy.context.evaluated_depsgraph_get()
        for n in matrices:
            require(n in mapping,'missing evaluated component '+n);m=mapping[n].evaluated_get(dg).matrix_world;matrices[n].append([[float(v) for v in row] for row in m])
    results=[]
    for s in specs:
        n=s['component'];ob=mapping[n];verts=np.asarray(canonical[n]['verts'],float)[:,[0,2,1]]*[1,-1,1];actual=np.asarray([tuple(v.co) for v in ob.data.vertices],float);require(verts.shape==actual.shape and np.allclose(verts,actual,atol=1e-6,rtol=0) and ob.data.shape_keys is None,'component topology or vertex data differs, or shape keys already owned')
        pin,rows=plan(verts,matrices[n],boxes,data['frames'],role,data['fps'],s,[e for e in data['physics']['effects'] if e['kind']=='wind'])
        key_secondary(ob,{'anchor':s['anchor'],'weights':pin,'samples':[r['local'] for r in rows]})
        for i,r in enumerate(rows):
            scene.frame_set(i+1);bpy.context.view_layer.update();dg=bpy.context.evaluated_depsgraph_get();e=ob.evaluated_get(dg);me=e.to_mesh()
            try:
                actual=np.asarray([tuple(v.co) for v in me.vertices],float);require(actual.shape==verts.shape,'component topology changed');pred=verts.copy();pred[:,:2]+=np.asarray(pin)[:,None]*np.asarray(r['local']);err=float(np.max(np.linalg.norm(actual-pred,axis=1)));require(err<=1e-4,'evaluated secondary mesh differs from guarded deformation');r['evaluated_vertex_error']=err
            finally:e.to_mesh_clear()
        results.append({'component':n,'method':'evaluated_attachment_spring_aabb_guard','frames':len(rows),'matrices':matrices[n],'body_boxes':boxes,'samples':rows})
    return results
