#!/usr/bin/env python3
"""Local visual reference intake, UV reconstruction, component recipes and rigid model import."""
from studio_core import extensions
import argparse,json,sys,subprocess
from visual_asset_engine import images,projection,components,models
from reference_engine.common import ROOT

def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__);s=p.add_subparsers(dest='cmd',required=True)
    for cmd,args in [('register-images',['recipe']),('image-sheet',['name','output']),('capture',['video','frame','output']),('mask',['image','output']),('project-outfit',['recipe','output']),('build-component',['recipe','output']),('compare',['reference','candidate','output']),('inspect-model',['model']),('blender-inspect',['model','output']),('extract-model',['model','mapping','output']),('split-obj',['model','mapping','output']),('import-character',['recipe']),('publish-outfit',['recipe']),('turnaround',['asset','output'])]:
        q=s.add_parser(cmd)
        for a in args:q.add_argument(a,type=int if a=='frame' else str)
        if cmd=='mask':q.add_argument('--rect',nargs=4,type=int,required=True)
        if cmd=='split-obj':q.add_argument('--selector',choices=['object','group'],default='object');q.add_argument('--axes',choices=['blender','roblox'],default='blender')
        if cmd=='turnaround':q.add_argument('--cpu',action='store_true')
    q=s.add_parser('external-register',help='Register a Google Drive folder without downloading assets');q.add_argument('source');q.add_argument('url')
    q=s.add_parser('external-index',help='Index remote file metadata only');q.add_argument('source');q.add_argument('--allow-external',action='store_true');q.add_argument('--max-entries',type=int,default=100000)
    q=s.add_parser('external-search',help='Search indexed remote asset candidates locally');q.add_argument('source');q.add_argument('query',nargs='?',default='');q.add_argument('--kind',choices=('model','archive','dependency','other'));q.add_argument('--limit',type=int,default=30)
    q=s.add_parser('external-fetch',help='Cache one selected remote asset under an explicit byte budget');q.add_argument('source');q.add_argument('file_id');q.add_argument('--max-bytes',required=True,type=int);q.add_argument('--allow-external',action='store_true')
    q=s.add_parser('external-publish-prop',help='Publish a reviewed cached OBJ through the managed prop registry');q.add_argument('source');q.add_argument('file_id');q.add_argument('asset');q.add_argument('--license',required=True);q.add_argument('--author',required=True);q.add_argument('--scale',type=float,default=1.);q.add_argument('--texture-id')
    s.add_parser('external-sources',help='List registered external asset sources without network access')
    q=s.add_parser('donor-intake',help='Freeze a reviewed local .glb or .blend donor with its rights and SHA-256');q.add_argument('file');q.add_argument('asset');q.add_argument('--license',required=True);q.add_argument('--author',required=True);q.add_argument('--source',required=True);q.add_argument('--sha256',required=True,help='Hash of the exact file you reviewed')
    q=s.add_parser('donor-verify',help='Confirm a frozen donor is unchanged and print its provenance');q.add_argument('asset')
    q=s.add_parser('fabricate-art',help='Compose layered original artwork into a new output directory');q.add_argument('recipe');q.add_argument('output')
    q=s.add_parser('fabricate-prop',help='Publish a rigid prop with named authored graphic surfaces');q.add_argument('recipe')
    q=s.add_parser('photograph',help='Render and publish a cast-consistent in-world photograph');q.add_argument('recipe');q.add_argument('--validate-only',action='store_true')
    q=s.add_parser('photograph-inspect',help='Inspect a registered photograph and its source dependencies');q.add_argument('asset')
    q=s.add_parser('fabrication-inspect',help='Inspect a published fabricated prop and optionally replay its artwork');q.add_argument('asset');q.add_argument('--replay',action='store_true')
    q=s.add_parser('fabrication-frame',help='Evaluate and compose a carrier at a canonical frame');q.add_argument('recipe');q.add_argument('surface');q.add_argument('frame',type=int);q.add_argument('output')
    q=s.add_parser('fabrication-tracks',help='Read exact published functional display schedules');q.add_argument('asset')
    q=s.add_parser('fabrication-migrate',help='Derive a new streamed carrier revision with exact frame equivalence');q.add_argument('asset');q.add_argument('revision',type=int)
    q=s.add_parser('retarget-action',help='Transfer a skeletal action through explicit rest-aware bone and shape correspondence');q.add_argument('source');q.add_argument('target');q.add_argument('mapping');q.add_argument('output')
    q=s.add_parser('foundation-extract');q.add_argument('source');q.add_argument('part');q.add_argument('output');q.add_argument('--metres-per-stud',type=float,required=True)
    s.add_parser('foundation-catalog')
    q=s.add_parser('native-foundation-portable');q.add_argument('inspection');q.add_argument('mesh');q.add_argument('output');q.add_argument('--uv-layer')
    for cmd in ('native-foundation-inspect','native-foundation-edit','native-foundation-retopo','native-garment-bake','native-foundation-rig'):
        q=s.add_parser(cmd);q.add_argument('source');q.add_argument('output');q.add_argument('--starter',action='store_true')
        if cmd!='native-foundation-inspect':q.add_argument('recipe')
        else:q.add_argument('--mesh',action='append')
    for cmd in ('foundation-edit','surface-fit','foundation-transfer','surface-fit-poses'):
        q=s.add_parser(cmd);q.add_argument('recipe');q.add_argument('output')
    q=s.add_parser('sculpt-assembly');q.add_argument('recipe')
    q=s.add_parser('sculpt-rig');q.add_argument('recipe');q.add_argument('--validate-only',action='store_true')
    q=s.add_parser('donor-repair',help='repair a donor mesh from a reviewed recipe into a new .blend');q.add_argument('asset');q.add_argument('recipe');q.add_argument('output')
    q=s.add_parser('base-fit',help='fit the approved base mesh to target proportions');q.add_argument('blend');q.add_argument('spec');q.add_argument('output')
    q=s.add_parser('asset-scaffold',help='copy a .blend into the canonical MASTER_<id> collections');q.add_argument('blend');q.add_argument('asset_id');q.add_argument('output')
    q=s.add_parser('sculpt-brush',help='apply grab/inflate/crease/smooth strokes into a new .blend');q.add_argument('blend');q.add_argument('strokes');q.add_argument('output')
    q=s.add_parser('asset-rung',help='produce and record S0-S5 gate evidence');q.add_argument('directory');q.add_argument('asset_id');q.add_argument('rung');q.add_argument('--subject-graph',required=True);q.add_argument('--brief',help='S0 brief with metric height');q.add_argument('--bake-from',action='append',default=[],metavar='LOW=HIGH');q.add_argument('--bake-resolution',type=int,default=1024);q.add_argument('--blend');q.add_argument('--poses');q.add_argument('--detail',action='append',default=[]);q.add_argument('--resolution',type=int,default=768);q.add_argument('--samples',type=int,default=32,help='shaded render samples')
    q=s.add_parser('garment-drape',help='sew, drape, verify and cache a pattern garment');q.add_argument('job')
    q=s.add_parser('stylized-build',help='build voxels, bricks or grease-pencil lines into a new .blend');q.add_argument('spec');q.add_argument('output')
    q=s.add_parser('native-sculpt');q.add_argument('blend');q.add_argument('recipe')
    q=s.add_parser('sculpt');q.add_argument('recipe');q.add_argument('--editable-blend',action='store_true')
    q=s.add_parser('smoke');q.add_argument('--out',default='verification/visual_assets_render');q.add_argument('--cpu',action='store_true')
    a=p.parse_args(argv);c=a.cmd
    if c.startswith('external-'):
        from visual_asset_engine import external_library as external
        if c=='external-register':r=external.register(a.source,a.url)
        elif c=='external-index':r=external.index(a.source,allow_external=a.allow_external,max_entries=a.max_entries)
        elif c=='external-search':r=external.search(a.source,a.query,asset_kind=a.kind,limit=a.limit)
        elif c=='external-fetch':r=external.fetch(a.source,a.file_id,max_bytes=a.max_bytes,allow_external=a.allow_external)
        elif c=='external-publish-prop':r=external.publish_prop(a.source,a.file_id,a.asset,license=a.license,author=a.author,scale=a.scale,texture_id=a.texture_id)
        elif c=='external-sources':r={'sources':external.summaries()}
    elif c in ('donor-intake','donor-verify'):
        from visual_asset_engine import external_library as external
        if c=='donor-intake':external.intake_donor(a.file,a.asset,license=a.license,author=a.author,source=a.source,expected_sha256=a.sha256)
        path,record=external.verify_donor(a.asset);r={**record,'path':str(path)}
    elif c in ('photograph','photograph-inspect'):
        from fabrication_engine import photography
        if c=='photograph':r=photography.inspect_recipe(a.recipe) if a.validate_only else photography.publish(a.recipe)
        else:r=photography.inspect(a.asset)
    elif c in ('fabricate-art','fabricate-prop','fabrication-inspect'):
        from fabrication_engine import publication
        if c=='fabricate-art':r=publication.compose_files(a.recipe,a.output)
        elif c=='fabricate-prop':r=publication.publish(a.recipe)
        else:r=publication.inspect(a.asset,a.replay)
    elif c=='fabrication-frame':
        from fabrication_engine.publication import compose_frame
        r=compose_frame(a.recipe,a.surface,a.frame,a.output)
    elif c=='retarget-action':
        from rigging_engine.action_retarget import run
        r=run(a.source,a.target,a.mapping,a.output)
    elif c=='fabrication-migrate':
        from fabrication_engine.migration import stream_revision
        r=stream_revision(a.asset,a.revision)
    elif c=='fabrication-tracks':
        from fabrication_engine.publication import inspect
        e=inspect(a.asset)['evidence'];r={'asset':a.asset,'programs':e.get('functional_tracks',{}),'display_tracks':{k:v['keys'] for k,v in e.get('functional_tracks',{}).items()}}
    elif c=='foundation-extract':
        from pathlib import Path
        from reference_engine.common import read,write,digest
        from visual_asset_engine.modeling.sculpt_pipeline.foundation import avatar_geometry
        out=Path(a.output);source=Path(a.source);before=digest(source);g=avatar_geometry(read(source),a.part,a.metres_per_stud)
        if before!=digest(source):raise ValueError('Foundation source changed while reading')
        if out.exists() or out.is_symlink():raise ValueError('Choose a new output file')
        write(out,g);r={'status':'extracted_rigid_geometry_only','output':str(out),'source_sha256':before,'native_verified':False}
    elif c=='native-foundation-portable':
        from pathlib import Path
        from reference_engine.common import read,write,digest
        from rigging_engine.foundation_native import portable
        inspection=read(a.inspection);out=Path(a.output)
        if inspection.get('schema')!='studio-native-foundation-inspection/v1' or a.mesh not in inspection['meshes'] or out.exists():raise ValueError('Expected inspected native mesh and unused output')
        result=portable(inspection['meshes'][a.mesh],a.uv_layer);result['evidence'].update(source_sha256=inspection['source_sha256'],inspection_sha256=digest(a.inspection),mesh=a.mesh);write(out,result);r={'output':str(out),'evidence':result['evidence'],'native_certified':False}
    elif c=='foundation-catalog':
        catalog=extensions.attrs('foundation_catalog','catalog')
        r=catalog()
    elif c in ('native-foundation-inspect','native-foundation-edit','native-foundation-retopo','native-garment-bake','native-foundation-rig'):
        from visual_asset_engine.modeling.native_host import foundation_native
        from reference_engine.common import read
        action={'native-foundation-inspect':'inspect','native-foundation-edit':'edit','native-foundation-retopo':'retopo','native-garment-bake':'garment-bake','native-foundation-rig':'rebind'}[c];r=foundation_native(action,a.source,a.output,starter=a.source if a.starter else None,edits=read(a.recipe) if action!='inspect' else None,meshes=a.mesh if action=='inspect' else None)
    elif c in ('foundation-edit','surface-fit','foundation-transfer','surface-fit-poses'):
        from pathlib import Path
        from reference_engine.common import read,write
        if c=='foundation-edit':
            from visual_asset_engine.modeling.sculpt_pipeline.foundation import evaluate as operation
        elif c=='foundation-transfer':
            from visual_asset_engine.modeling.topology_transfer import transfer as operation
        elif c=='surface-fit-poses':
            from rigging_engine.surface_fit import fit_poses as operation
        else:
            from rigging_engine.surface_fit import fit as operation
        out=Path(a.output);result=operation(read(a.recipe))
        if out.exists() or out.is_symlink():raise ValueError('Choose a new output file')
        write(out,result);r={'status':'evaluated_geometry_only','output':str(out),'evidence':result['evidence'],'native_verified':False}
    elif c=='sculpt-assembly':
        from visual_asset_engine.modeling.sculpt_pipeline.assembly import publish
        r=publish(a.recipe)
    elif c=='sculpt-rig':
        if a.validate_only:
            from visual_asset_engine.modeling.sculpt_pipeline.rig_contract import evaluate_recipe, validate_base
            from reference_engine.common import read
            spec=read(a.recipe);_,evidence=evaluate_recipe(spec);validate_base(spec)
            r={'status':'recipe_validated_only','evidence':evidence,'blender_executed':False,'published':False}
        else:
            from visual_asset_engine.modeling.native_host import author_rig
            r=author_rig(a.recipe)
    elif c=='donor-repair':
        from visual_asset_engine.modeling.donor_repair_host import repair_donor
        r=repair_donor(a.asset,a.recipe,a.output)
    elif c in ('asset-scaffold','sculpt-brush','asset-rung'):
        from visual_asset_engine.modeling.sculpt_pipeline import rung_host
        if c=='asset-scaffold':r=rung_host.scaffold(a.blend,a.asset_id,a.output)
        elif c=='sculpt-brush':r=rung_host.sculpt_brush(a.blend,a.strokes,a.output)
        else:r=rung_host.submit(a.directory,a.asset_id,a.rung,subject_graph=a.subject_graph,brief=a.brief,bake_from=a.bake_from,bake_resolution=a.bake_resolution,blend=a.blend,poses=a.poses,detail=a.detail,resolution=a.resolution,samples=a.samples)
    elif c=='base-fit':
        from visual_asset_engine.modeling.sculpt_pipeline import base_fit_host
        r=base_fit_host.fit_base(a.blend,a.spec,a.output)
    elif c in ('garment-drape','stylized-build'):
        from visual_asset_engine.modeling import stylized_host
        r=stylized_host.drape(a.job) if c=='garment-drape' else stylized_host.stylized(a.spec,a.output)
    elif c=='native-sculpt':
        from visual_asset_engine.modeling.native_host import author
        r=author(a.blend,a.recipe)
    elif c=='sculpt':
        from visual_asset_engine.modeling.sculpt_pipeline.recipe import publish
        r=publish(a.recipe,a.editable_blend)
    elif c=='register-images':r=images.register(a.recipe)
    elif c=='image-sheet':r=images.sheet(a.name,a.output)
    elif c=='capture':r=images.capture(a.video,a.frame,a.output)
    elif c=='mask':r=components.segment(a.image,a.rect,a.output)
    elif c=='project-outfit':r=projection.build(a.recipe,a.output)
    elif c=='build-component':r=components.build(a.recipe,a.output)
    elif c=='compare':r=components.compare(a.reference,a.candidate,a.output)
    elif c=='inspect-model':r=models.inspect_file(a.model)
    elif c=='blender-inspect':r=models.blender_bridge('inspect',a.model,a.output)
    elif c=='extract-model':r=models.blender_bridge('extract',a.model,a.output,a.mapping)
    elif c=='split-obj':r=models.split_obj(a.model,a.mapping,a.output,a.selector,a.axes)
    elif c=='import-character':r=models.build(a.recipe)
    elif c=='publish-outfit':
        r=projection.publish(a.recipe)
    elif c=='smoke':
        from visual_asset_engine.smoke import run_smoke
        r=run_smoke(a.out,a.cpu)
    else:
        from visual_asset_engine.turnaround import render
        r=render(a.asset,a.output,a.cpu)
    print(json.dumps(r if isinstance(r,dict) else {'path':str(r)},indent=2))
    return 3 if c=='asset-rung' and not r['passed'] else 0
if __name__=='__main__':
    print('DEPRECATED: Use `python3 production_studio.py asset ...` (legacy shim retained until P12).',file=sys.stderr)
    try:sys.exit(main())
    except (ValueError,OSError,RuntimeError,KeyError,TypeError,subprocess.CalledProcessError) as e:sys.exit(f'ERROR: {e}')
