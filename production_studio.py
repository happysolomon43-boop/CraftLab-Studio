#!/usr/bin/env python3
"""Unified production controller: reference, script, hybrid, evidence, review, render and release."""
import argparse,json,sys,subprocess,shutil,importlib.util
from pathlib import Path
from reference_engine.common import project,ROOT,read,run
from production_engine import workflow,evidence,inventory
from production_engine.verify import audit


def main():
    stages=('source','template','init','revise','art-direction-template','migrate-art-direction','understanding','previsualize','review-previs','design-selection','enroll-craft','verify-task','advance','bindings','apply','review-direction','rehearse','preview','review-preview','publish','candidate','restore-candidate','critique','review-attempt','resolve','refinement-status','final','review-final','release')
    if len(sys.argv)>1 and sys.argv[1] in stages:
        print('ERROR: Legacy progressive CLI retired in P01; unified 12-verb CLI lands in MI-4.',file=sys.stderr)
        return 2
    if len(sys.argv)>1 and sys.argv[1] in ('recover','block','unblock'):
        from production_engine.kernel import main as state_main
        return state_main(sys.argv[1:])
    if len(sys.argv)>1 and sys.argv[1]=='regression':
        from tests.regression_runner import main as regression_main
        return regression_main(sys.argv[2:])
    if len(sys.argv)>1 and sys.argv[1]=='fabrication-benchmark':
        from fabrication_engine import benchmark
        parser=argparse.ArgumentParser(description='Native fabrication diagnostic, never production acceptance')
        parser.add_argument('operation',choices=('run','verify'));parser.add_argument('output')
        a=parser.parse_args(sys.argv[2:]);print(json.dumps(getattr(benchmark,a.operation)(a.output),indent=2));return 0
    if len(sys.argv)>1 and sys.argv[1]=='capabilities':
        from production_engine.capability_utilization import main as capabilities_main
        return capabilities_main(sys.argv[2:])
    if len(sys.argv)>1 and sys.argv[1]=='craftsmanship':
        print('ERROR: craftsmanship module retired in P01.',file=sys.stderr)
        return 2
    if len(sys.argv)>1 and sys.argv[1]=='construction':
        from visual_asset_engine.construction.service import main as construction_main
        return construction_main(sys.argv[2:])
    if len(sys.argv)>1 and sys.argv[1]=='interop':
        from visual_asset_engine.interoperability.host import main as interop_main
        return interop_main(sys.argv[2:])
    if len(sys.argv)>1 and sys.argv[1]=='tools':
        from studio_tools import main as tools_main
        return tools_main(sys.argv[2:])
    if len(sys.argv)>1 and sys.argv[1]=='visual':
        from visual_asset_studio import main as visual_main
        return visual_main(sys.argv[2:])
    if len(sys.argv)>1 and sys.argv[1]=='blender-app':
        from visual_asset_engine.modeling.native_host import launch
        parser=argparse.ArgumentParser(description='Launch the configured Blender runtime with Studio viewport controls')
        parser.add_argument('--blend');args=parser.parse_args(sys.argv[2:]);return launch(args.blend)
    if len(sys.argv)>1 and sys.argv[1]=='blender-source':
        from blender_runtime import source_info, extract_source, build_plan, install_distribution
        parser=argparse.ArgumentParser(description='Pinned Blender application source')
        group=parser.add_mutually_exclusive_group();group.add_argument('--extract');group.add_argument('--build-plan');group.add_argument('--install-runtime');args=parser.parse_args(sys.argv[2:])
        result=source_info()
        if args.extract:result['extracted']=extract_source(args.extract)
        if args.build_plan:result['build_plan']=build_plan(args.build_plan)
        if args.install_runtime:result['installed_runtime']=install_distribution(args.install_runtime)
        print(json.dumps(result,indent=2));return 0
    ap=argparse.ArgumentParser(description=__doc__);sub=ap.add_subparsers(dest='command',required=True)
    p=sub.add_parser('prepare');p.add_argument('mode',choices=('reference','script','hybrid'));p.add_argument('name');p.add_argument('source');p.add_argument('--reference');p.add_argument('--full',action='store_true');p.add_argument('--vlm',action='store_true',help='Explicit opt-in to external VLM');p.add_argument('--cuts')
    p=sub.add_parser('inventory');p.add_argument('--query',default='')
    p=sub.add_parser('batch');p.add_argument('quality',choices=('preview','final'));p.add_argument('names',nargs='+');p.add_argument('--jobs',type=int,default=None);p.add_argument('--resume',action='store_true')
    p=sub.add_parser('track');p.add_argument('name');p.add_argument('shot');p.add_argument('role');p.add_argument('--box',nargs=4,type=float,required=True);p.add_argument('--start',type=int);p.add_argument('--end',type=int)
    for cmd in ('evidence','validate','status','voice','verify','budget'):
        p=sub.add_parser(cmd);p.add_argument('name')
        if cmd in ('preview','final'):p.add_argument('--jobs',type=int,default=None);p.add_argument('--resume',action='store_true')
        if cmd in ('approve','release'):p.add_argument('review')
        if cmd=='verify':p.add_argument('--quality',choices=('preview','final'),default='final')
        if cmd=='voice':p.add_argument('--target',type=float,required=True)
        if cmd=='budget':p.add_argument('--frames',type=int,required=True);p.add_argument('--width',type=int,default=1080);p.add_argument('--height',type=int,default=1920)
    p=sub.add_parser('propose-grade',help='Generate a bounded, evidence-bound reference grade candidate');p.add_argument('name');p.add_argument('--shot',action='append')
    p=sub.add_parser('apply-grade',help='Apply an inspected current grade candidate; a new preview is required');p.add_argument('name')
    sub.add_parser('capabilities',help='Discover, plan, audit and report production-wide capability utilization')
    sub.add_parser('craftsmanship',help='Compile and verify specialist craftsmanship obligations')
    for stage in stages+('recover','block','unblock'):sub.add_parser(stage,help='Production stage or evidence operation (see command --help)')
    sub.add_parser('construction',help='Integrated construction candidates (construction --help)')
    sub.add_parser('interop',help='Native construction candidates (interop --help)')
    sub.add_parser('tools',help='Workspace, director, motion reconstruction, world, assets and audio tools (tools --help)');sub.add_parser('visual',help='Visual reference intake, image outfits and 3D character adaptation (visual --help)');sub.add_parser('blender-source');sub.add_parser('blender-app');sub.add_parser('doctor');sub.add_parser('smoke');sub.add_parser('fabrication-benchmark',help='Run or verify native fabrication diagnostics');sub.add_parser('regression',help='Run isolated suites against a frozen Studio archive');a=ap.parse_args();c=a.command
    if hasattr(a,'jobs') and a.jobs is None:
        import settings
        a.jobs=settings.load()['render_jobs']
    if c=='doctor':
        import settings
        b=settings.blender_exe(required=False);result={'blender':b,'ffmpeg':shutil.which('ffmpeg'),'ffprobe':shutil.which('ffprobe'),'python':sys.version.split()[0],'modules':{n:importlib.util.find_spec(n) is not None for n in ('numpy','scipy','cv2','PIL','yaml','skimage','shapely')}}
        from visual_asset_engine.modeling.backend import LIBRARY
        result['geometry']={'cargo':shutil.which('cargo'),'rustc':shutil.which('rustc'),'native_library':str(LIBRARY) if LIBRARY.is_file() else None}
        from blender_runtime import source_info, executable_identity
        result['blender_source']=source_info() if (ROOT/'vendor/blender_source/blender-5.2.5.zip').is_file() else None
        if b:result['blender_version']=executable_identity(b)
        print(json.dumps(result,indent=2));return 0 if b and result['ffmpeg'] and result['ffprobe'] and all(result['modules'].values()) else 1
    if c=='smoke':
        import settings
        if not settings.blender_exe(required=False):raise ValueError('Blender unavailable; no actual acceptance renders run')
        for cli in ('cinematic.py','character_studio.py','motion_studio.py','physics_studio.py','visual_asset_studio.py'):run([sys.executable,ROOT/cli,'smoke'],cwd=ROOT)
        print('Smoke harnesses finished. Inspect actual renders; this is not final visual acceptance.');return 0
    if c=='prepare': result=str(workflow.initialize(a.name,a.mode,a.source,a.reference,a.full,a.vlm,a.cuts))
    elif c=='inventory':result=inventory.catalog(a.query)
    elif c=='batch':result=workflow.batch(a.names,a.quality,a.jobs,a.resume)
    else:
        d=project(a.name)
        if not d.is_dir():raise ValueError('Project does not exist')
        if c=='evidence':
            with workflow.lock(d):
                e=evidence.build(d);result={'shots':len(e['shots']),'candidate_cuts':len(e['candidate_cuts']),'path':str(d/'production_evidence/evidence.json')}
        elif c=='track':
            from reference_engine.tracking import build
            with workflow.lock(d):result=str(build(d,a.shot,a.role,a.box,a.start,a.end))
        elif c in ('propose-grade','apply-grade'):
            from cinematic_engine import match
            with workflow.lock(d):
                if workflow.mode(d)!='reference':raise ValueError('Grade matching requires a reference production')
                if c=='propose-grade':
                    workflow.verify(d,'preview');result=str(match.propose(d,a.shot))
                else:result=match.apply(d)
        elif c=='validate':result=workflow.validate(d)
        elif c=='status':result=workflow.status(d)
        elif c=='voice':
            if workflow.mode(d)=='reference':raise ValueError('Do not retime source audio in reference mode')
            from production_engine import kernel
            if kernel.enrolled(d):raise ValueError('Narration is protected after design enrollment')
            if not 0<a.target<3600:raise ValueError('Target duration must be positive and under one hour')
            with workflow.lock(d):run([sys.executable,ROOT/'make_video.py','voice',a.name,'--target',a.target],cwd=ROOT)
            result='Narration prepared; inspect timings.'
        elif c=='verify':result=workflow.verify(d,a.quality)
        elif c=='budget':result=workflow.disk_budget(d,a.frames,a.width,a.height)
    print(json.dumps(result,indent=2,ensure_ascii=False));return 0
if __name__=='__main__':
    try:sys.exit(main())
    except (ValueError,OSError,KeyError,RuntimeError,TypeError,ImportError,IndexError,subprocess.CalledProcessError) as e:sys.exit(f'ERROR: {e}')
