"""Versioned actual-load receipts and bounded camera observations.
Camera projections are advisory measurements, not picture approval.
"""
from studio_core.types import need, token


def sample_frames(bindings, start, end):
    result={}
    for r in bindings:
        for span in r['spans']:
            a=max(start,span['local_start_frame']);z=min(end,span['local_end_frame'])
            if a<z:
                for f in (a,(a+z-1)//2,z-1):result.setdefault(f,set()).add(r['id'])
    return {f:sorted(ids) for f,ids in sorted(result.items())}


def camera_observations(bpy,scene,cam,bindings,subjects,start,end,requested=None):
    from bpy_extras.object_utils import world_to_camera_view
    from mathutils import Vector
    by_frame=sample_frames(bindings,start,end)
    if requested is not None:by_frame={f:ids for f,ids in by_frame.items() if f in requested}
    by_id={r['id']:r for r in bindings};results=[]
    for f,ids in by_frame.items():
        scene.frame_set(f+1);bpy.context.view_layer.update();depsgraph=bpy.context.evaluated_depsgraph_get()
        for rid in ids:
            r=by_id[rid];meshes=sorted({o for o in subjects(r) if o.type in ('MESH','CURVE','FONT','SURFACE','META') and not o.hide_render},key=lambda o:o.name);world=[]
            # Bounded samples of actual evaluated vertices, not an assertion of pixel coverage.
            for o in meshes[:128]:
                obj=o.evaluated_get(depsgraph);me=obj.to_mesh()
                try:
                    vs=me.vertices;stride=max(1,(len(vs)+63)//64)
                    for i in range(0,len(vs),stride):world.append(obj.matrix_world@vs[i].co)
                finally:obj.to_mesh_clear()
            projected=[world_to_camera_view(scene,cam,v) for v in world];inside=[(v,p) for v,p in zip(world,projected) if cam.data.clip_start<=p.z<=cam.data.clip_end and 0<=p.x<=1 and 0<=p.y<=1]
            # Surface point occlusion is approximate: ray cast may count the target surface itself.
            clear=0;origin=cam.matrix_world.translation
            for v,_ in inside[:64]:
                direction=v-origin;distance=direction.length
                if distance<1e-6:continue
                hit,loc,*_=scene.ray_cast(depsgraph,origin,direction.normalized(),distance=max(0.,distance-0.005))
                if not hit:clear+=1
            results.append({'id':rid,'local_frame':f,'mesh_count':len(meshes),'sampled_vertices':len(world),'projected_inside':len(inside),'ray_tested':min(64,len(inside)),'unobstructed_samples':clear,'bounds':[[min(v[i] for v in world) for i in range(3)],[max(v[i] for v in world) for i in range(3)]] if world else None})
    scene.frame_set(start+1)
    return results


def verify_receipts(plan, reports):
    """Bind report records to the exact plan dependencies per native beat."""
    required=plan.get('requirement_bindings',[])
    if not required:return None
    need(isinstance(reports,list) and len(reports)==len(plan['beats']),'Missing native render receipts')
    checked=[]
    for i,report in enumerate(reports):
        expected=[{'id':r['id'],'kind':r['kind'],'instance':r['instance'],'asset_id':r['asset_id'],'revision':r['dependency']['revision']} for r in required if any(s['beat']==i for s in r['spans'])]
        need(report.get('required_features_loaded',[])==expected,'Native rendered feature receipts differ from plan')
        if expected:
            samples=report.get('required_camera_observations',[])
            need(isinstance(samples,list) and {s['id'] for s in samples}=={r['id'] for r in expected},'Missing required camera observations')
            for r in required:
                spans=[s for s in r['spans'] if s['beat']==i]
                if not spans:continue
                a=spans[0]['start_frame'];z=spans[-1]['end_frame'];needed={a,(a+z-1)//2,z-1}
                observed={s['global_frame'] for s in samples if s['id']==r['id']}
                need(needed<=observed,'Required camera frame observations incomplete')
        content_rows=[]
        for row in required:
            spans=[dict(s,local_start_frame=s['start_frame']-s['segment_start_frame'],local_end_frame=s['end_frame']-s['segment_start_frame']) for s in row['spans'] if s['beat']==i and 'content' in s]
            if spans:content_rows.append({**row,'spans':spans})
        if content_rows:
            from fabrication_engine.content import expected_samples
            start,end=report.get('rendered_frame_range',[0,0]);need(start==0 and type(end) is int and end>0 and report.get('still_frames') is None,'Missing complete content render range')
            need(all(s['local_end_frame']<=end for r in content_rows for s in r['spans']),'Incomplete required content render range')
            need(report.get('required_content_loaded')==expected_samples(content_rows,start,end),'Invalid content receipt in manifest')
        checked.append({'beat':i,'loaded':expected,'report_sha256':token(report)})
    return token(checked)


def manifest_digest(plan,manifest):
    value=verify_receipts(plan,manifest.get('cinematic_reports'))
    if value is not None:need(manifest.get('feature_receipt_sha256')==value,'Native render receipt digest changed')
    return value
