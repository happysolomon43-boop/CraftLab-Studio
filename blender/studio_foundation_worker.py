"""Headless source-bound native extraction/editing; never overwrite the input."""
import sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:sys.path.insert(0,str(ROOT))
from studio_core import extensions
import bpy
from reference_engine.common import digest,read,write
from rigging_engine.foundation_native import capture,apply_selection,named,need
from studio_core.io import canonical_sha256 as token


def main():
    from blender_runtime import require_version
    require_version(bpy.app.version)
    req_path,out_path=sys.argv[sys.argv.index('--')+1:];req=read(req_path);out=Path(out_path)
    extensions.discover(req.get('adapters',[]))
    source=Path(req['source']).resolve(strict=True);need(digest(source)==req['source_sha256'],'Native source changed')
    if req.get('starter'):
        append,visible_meshes,calibrate_fk,driver_errors=extensions.attrs('starter_blender','append','visible_meshes','calibrate_fk','driver_errors')
        asset=extensions.attrs('starter_library','asset')
        p,_=asset('rigs',req['starter']);need(p.resolve()==source,'Starter source mismatch')
        bpy.ops.wm.read_factory_settings(use_empty=True);coll,objects,arm=append(bpy,bpy.context.scene,req['starter']);switches,unresolved,repairs=calibrate_fk(bpy,bpy.context.scene,arm,objects,req['starter']);need(not unresolved and not driver_errors(bpy,objects),'Starter rig needs compatible runtime calibration');objects=visible_meshes(coll,arm)
    else:
        bpy.ops.wm.open_mainfile(filepath=str(source),load_ui=False,use_scripts=False);objects=[o for o in bpy.context.scene.objects if o.type=='MESH']
    need(1<=len(objects)<=256 and sum(len(o.data.vertices) for o in objects)<=1000000,'Native mesh inventory outside budget')
    if req['action']=='inspect':
        names=req.get('meshes');selected=objects if names is None else [o for o in objects if o.name in names];need(selected and (names is None or len(selected)==len(names)),'Requested native mesh not found');snapshots={o.name:capture(o) for o in selected}
        write(out,{'schema':'studio-native-foundation-inspection/v1','source_sha256':req['source_sha256'],'blender':bpy.app.version_string,'meshes':snapshots,'requires_artistic_review':True});return
    action=req['action'];spec=req['edits'];need(spec['source_sha256']==req['source_sha256'],'Source-bound recipe differs')
    if action=='retopo':
        from rigging_engine.native_reconstruction import reconstruct,evaluated
        obj=named(objects,spec['mesh']);report=reconstruct(bpy,obj,spec);receipts={obj.name:report}
    elif action=='rebind':
        from rigging_engine.native_rebind import bind
        from rigging_engine.native_reconstruction import evaluated
        obj=named(objects,spec['mesh']);report=bind(bpy,obj,spec);receipts={obj.name:report}
    elif action=='garment-bake':
        from rigging_engine.native_garment import bake,sample,actor_source,adopt_cache
        context=actor_source(bpy,source,spec) if 'actor' in spec else None
        obj,report,baked,faces=bake(bpy,spec)
        if context is not None:
            adopt_cache(bpy,context,spec,obj,report,baked);objects=[o for o in context[1].all_objects if o.type=='MESH']
        else:objects=[obj]
        receipts={obj.name:report}
    else:receipts=apply_selection(objects,spec,req['source_sha256'])
    bpy.context.view_layer.update()
    dest=Path(req['output']);need(not dest.exists() and dest.resolve()!=source,'Choose a new native output file')
    edited_name=obj.name if action in ('retopo','garment-bake','rebind') else None
    expected={o.name:token(capture(o)) for o in objects}
    bpy.ops.file.make_paths_relative()
    if req.get('self_contained_export', False):
        bpy.ops.file.pack_all()
    bpy.ops.wm.save_as_mainfile(filepath=str(dest),compress=False,relative_remap=True)
    bpy.ops.wm.open_mainfile(filepath=str(dest),load_ui=False,use_scripts=False);bpy.context.view_layer.update()
    need(all(bpy.data.objects.get(n) is not None and token(capture(bpy.data.objects[n]))==h for n,h in expected.items()),'Native save/reopen changed mesh state')
    if action in ('retopo','rebind'):
        frames=spec['pose_frames'] if action=='retopo' else [p['frame'] for p in spec['poses']]
        parts=report['parts'] if action=='rebind' else {edited_name:report}
        for name,part in parts.items():
            actual=evaluated(bpy,bpy.data.objects[name],frames);need({str(f):token(g) for f,g in actual.items()}==part['pose_geometry_sha256'],'Reopened rig pose differs: '+name)
    elif action=='garment-bake':
        import math
        scene=bpy.context.scene;target=bpy.data.objects[report['object']]
        for f,expected in baked.items():
            scene.frame_set(f);bpy.context.view_layer.update();actual,tri,polys=sample(bpy,target,polygons=True);need(token([list(p) for p in polys])==report['baked_polygon_sha256'] and len(actual)==len(expected) and max(math.dist(v,p) for v,p in zip(actual,expected))<=1e-5,'Reopened garment cache differs')
            if 'rig_adoption' in report:
                from rigging_engine.native_garment import local_geometry
                need(local_geometry(bpy,target)==report['rig_adoption']['cache']['local_geometry_sha256'][str(f)],'Reopened actor-local wardrobe cache differs')
    need(digest(source)==req['source_sha256'],'Source changed during authoring')
    write(out,{'schema':{'edit':'studio-native-foundation-edit/v1','retopo':'studio-native-retopology-receipt/v1','garment-bake':'studio-native-garment-receipt/v1','rebind':'studio-native-rebind-receipt/v1'}[action],'source_sha256':req['source_sha256'],'output_sha256':digest(dest),'blender':bpy.app.version_string,'meshes':receipts,'reopened':True,'production_approved':False,'requires_pose_and_wardrobe_review':True})

if __name__=='__main__':main()
