"""Bounded handoff from metre-space construction to canonical stud-space candidates.

Only rigid, unmodified mesh assemblies with supported materials. The native
construction artifact is never altered. No curve baking, rig conversion,
material simplification, or deletion of authored subject geometry is implied.
"""
from pathlib import Path
import tempfile, shutil
from reference_engine.common import digest, write, identifier
from production_engine import kernel
from .contracts import require, file, rel, STAGES, canonical
from . import service, specification


def eligibility(d,c):
    require(not d.get('host'),'Host-fit candidates cannot be extracted without a dedicated host adapter')
    require(not c['source'].get('rigs'),'Rigged metre-space conversion requires a dedicated verified adapter')
    require(c['timeline']['end']-c['timeline']['start']==1,'Animated construction is not supported by the rigid bridge')
    require(all(x['kind'] not in ('custom','text','tube') and not x.get('states') and not x.get('bevel') for x in c['source']['components']),'Rigid bridge does not flatten custom, curve, text, dynamic display, or bevel representations')
    require(all(not m.get('variation') and not m.get('bump') for m in c['source']['materials'].values()),'Procedural material conversion is not certified; preserve the metre-space native artifact')
    return True


def extract_static(job):
    import bpy
    from blender_runtime import require_version
    from visual_asset_engine.interoperability import native as interop
    from . import native
    from .recipe import compile_recipe
    require_version(bpy.app.version);root=Path(job['snapshot']);d=kernel.read(root/'specification.json');c=compile_recipe(root,kernel.read(file(root,d['scene'])));eligibility(d,c)
    src=Path(job['source']);expected=kernel.read(job['expected']);state=expected['state']
    require('FINISHED' in bpy.ops.wm.open_mainfile(filepath=str(src),load_ui=False,use_scripts=False),'Construction native open failed');native.verify_component_tags(state)
    audit=native.inspect(root,c,state,'final',{**d['geometry'],'print_required':d['purpose']=='print'},Path(job['output']).parent,'reinspected',d['requirements'])
    require(not audit['errors'] and audit['geometry']['geometry_sha256']==expected['geometry_sha256'],'Native construction geometry differs from prior receipt')
    original=kernel.read(job['reopened']);require(all(audit.get(k)==original.get(k) for k in ('content','rigs','motion','relations','boxes','donors','spans','dialogue','channels','verify')),'Native construction evidence differs from original reopened receipt')
    allowed={'cam_'+r['id'] for r in c['source']['cameras']}|{'light_'+r['id'] for r in c['source'].get('lights',[])}
    parts=set(state['component_ids'].values());require(set(bpy.data.objects.keys())==parts|allowed,'Cannot identify all native objects; refusing destructive extraction')
    require(all(bpy.data.objects[n].type in ('CAMERA','LIGHT') for n in allowed),'Diagnostic object type mismatch')
    for n in allowed:bpy.data.objects.remove(bpy.data.objects[n],do_unlink=True)
    require(set(bpy.data.objects.keys())==parts,'Extraction changed subject membership');interop.assign_ids(bpy,state['component_ids']);interop.supported_scene(bpy)
    require(all(o.type=='MESH' and not o.animation_data and not o.constraints and not o.modifiers and not o.vertex_groups and not o.data.shape_keys for o in bpy.context.scene.objects),'Unsupported rigid bridge geometry')
    # Native interoperability worker verifies materials and component snapshots again during canonical conversion.
    interop.snapshot(bpy,[c['timeline']['start']],{})
    require('FINISHED' in bpy.ops.wm.save_as_mainfile(filepath=job['output'],compress=False),'Cannot save extracted native candidate')
    write(Path(job['output']).parent/'native_receipt.json',{'runtime':list(bpy.app.version),'components':state['component_ids'],'removed_diagnostic_objects':sorted(allowed),'source_sha256':digest(src),'geometry_sha256':audit['geometry']['geometry_sha256']})


def capture(root,subject,run_id,revision,rights,timeout=1800):
    from visual_asset_engine.interoperability import host,contracts
    root=Path(root);identifier(revision);require(type(timeout) is int and 1<=timeout<=86400,'Invalid bridge timeout')
    with kernel.locked(root):
        v=service.verify(root,subject,run_id);require(v['current'] and v['status']=='construction_candidate','Only current successful construction candidates can enter the bridge');p=service.candidate_path(root,subject,run_id);m=kernel.read(p/'manifest.json');require(m['stage']=='final','Bridge requires final construction diagnostic stage');d=kernel.read(p/'inputs/specification.json');c,_,_,_=specification.validate(p/'inputs',d);eligibility(d,c)
        out=rel(root,f'{service.BRIDGE}/{subject}/{revision}');require(not out.exists(),'Bridge revision already exists')
        with tempfile.TemporaryDirectory(prefix='studio-construction-bridge-') as tmp:
            work=Path(tmp);original=kernel.read(p/'native_receipt.json');coords=m['coordinates_to_studs'];attachments=[p/'manifest.json',p/'inputs/specification.json',p/'inputs'/d['scene'],p/'native_receipt.json',p/'reopened.json'];request={'schema':'studio-native-capture/v1','subject':subject,'source':{'kind':'blend','path':str(work/'subject.blend'),'attachments':[str(x) for x in attachments]+[str(work/'bridge_receipt.json')]},'components':original['state']['component_ids'],'coordinates':coords,'frames':[c['timeline']['start']],'rights':rights,'interfaces':{}}
            contracts.capture_request(request)
            service.native_worker(work,{'operation':'bridge','source':str(p/'model.blend'),'snapshot':str(p/'inputs'),'expected':str(p/'native_receipt.json'),'reopened':str(p/'reopened.json'),'output':str(work/'subject.blend')},timeout)
            r=kernel.read(work/'native_receipt.json');require(r['source_sha256']==m['files']['model.blend'] and r['components']==request['components'],'Bridge source/component mismatch');shutil.copyfile(work/'native_receipt.json',work/'bridge_receipt.json');write(work/'capture.json',request)
            require(service.verify(root,subject,run_id)['manifest_sha256']==v['manifest_sha256'],'Construction candidate changed before conversion');result=host.capture(work/'capture.json',out)
        return {'path':out.relative_to(root).as_posix(),'interop':result,'construction_manifest_sha256':v['manifest_sha256'],'production_accepted':False}
