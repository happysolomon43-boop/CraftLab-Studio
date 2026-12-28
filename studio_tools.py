"""Integrated authoring tools; outputs are native plans, assets, and motion tracks."""
from studio_core import extensions
import argparse, json, shutil, sys, tempfile, math
from pathlib import Path
from reference_engine.common import ROOT, read, write, digest, project, run
from production_engine import workflow


def plan_path(d):return d/('reference_plan.json' if workflow.mode(d)=='reference' else 'plan.json')


def _project_fps(d, doc=None):
    from studio_core.types import parse_fps
    snap = d / 'project_snapshot.json'
    if snap.is_file():
        return parse_fps(read(snap)['active_fps'])
    if doc and doc.get('fps') is not None:
        return parse_fps(doc['fps'])
    ref = d / 'reference.json'
    if ref.is_file() and read(ref).get('fps') is not None:
        return parse_fps(read(ref)['fps'])
    if workflow.mode(d) == 'reference':
        return parse_fps(30)
    fps, _ = workflow.script_clock(d)
    return parse_fps(fps)


def apply_motion(d,index,actor,landmarks):
    native_track=extensions.attrs('native_track','native_track')
    with workflow.lock(d):
        p=plan_path(d);doc=read(p);b=doc['beats'][index]
        if actor not in b.get('place',{}):raise ValueError('Actor must be explicitly placed in beat')
        if workflow.mode(d)=='reference':dur=(b['end_frame']-b['start_frame'])/_project_fps(d,doc).to_float()
        else:
            fps,segs=workflow.script_clock(d);s=segs[index];dur=(s['end_frame']-s['start_frame'])/fps
        avatar=b.get('outfit_assets',{}).get(actor,doc['cast'][actor])
        if workflow.mode(d)=='reference' and actor in b.get('wardrobe',{}):avatar=doc['characters'][actor]['wardrobe'][b['wardrobe'][actor]]
        track=native_track(read(landmarks),actor,dur,avatar)
        # Preserve authored tracks for other actors; explicit replacement of same-actor tracks is not silent.
        motion=b.setdefault('motion',{});tracks=motion.setdefault('tracks',[])
        if any(x['actor']==actor for x in tracks):raise ValueError('Remove or review existing motion tracks for actor first')
        tracks.append(track);b['review']={'visual':False,'notes':''};write(p,doc)
        return {'plan':str(p),'beat':index,'actor':actor,'review_required':True,'keys':len(track['keys'])}


def apply_dialogue(d,report_path,audio_path=None):
    from audio_tools.performance import beat_dialogue
    validate_asset=extensions.attrs('character_library','validate_asset')
    with workflow.lock(d):
        p=plan_path(d);doc=read(p);report=read(report_path);mode=workflow.mode(d)
        if report.get('schema')!='dialogue-performance/v1':raise ValueError('Invalid dialogue report')
        if mode=='reference':
            fps=_project_fps(d,doc).to_float();segs=doc['beats']
            if audio_path:raise ValueError('Reference audio is immutable; attach facial timings only')
        else:fps,segs=workflow.script_clock(d)
        duration=segs[-1]['end_frame']/fps
        if abs(report['duration']-duration)>1/fps+1e-8:raise ValueError('Dialogue clock differs from production clock')
        if audio_path:
            if digest(audio_path)!=report['audio_sha256']:raise ValueError('Dialogue WAV does not match report')
            if (d/'audio/dialogue.wav').exists():raise ValueError('Existing dialogue audio must be explicitly removed first')
        changed=0
        for b,s in zip(doc['beats'],segs):
            tracks=beat_dialogue(report,s['start_frame']/fps,min(report['duration'],s['end_frame']/fps))
            if not tracks:continue
            for tr in tracks:
                role=tr['actor']
                if role not in b.get('place',{}):raise ValueError('Dialogue speaker not placed in beat: '+role)
                avatar=b.get('outfit_assets',{}).get(role,doc['cast'][role])
                if mode=='reference' and role in b.get('wardrobe',{}):avatar=doc['characters'][role]['wardrobe'][b['wardrobe'][role]]
                validate_asset(avatar);av=read(ROOT/'assets/avatars_classic'/avatar/'avatar.json')
                starter=b.get('articulated',{}).get(role,{})
                if 'starter' in starter:
                    get=extensions.attrs('starter_profile','get')
                    from motion_engine.dialogue import schedule
                    profile,_=get(starter['starter']);expressions=profile['review']['expressions']
                    local_duration=(s['end_frame']-s['start_frame'])/fps
                    keys=schedule(tr['phonemes'],local_duration)
                    if starter.get('face_keys') or not expressions or any('viseme:'+k['viseme'] not in expressions for k in keys if k['viseme']!='rest'):raise ValueError('Starter dialogue requires reviewed whole-face viseme mapping: '+role)
                elif av.get('face_design') is None:raise ValueError('Dialogue requires managed layered face: '+role)
            motion=b.setdefault('motion',{});current=motion.setdefault('dialogue',[])
            if set(x['actor'] for x in current)&set(x['actor'] for x in tracks):raise ValueError('Conflicting existing dialogue tracks')
            current.extend(tracks);b['review']={'visual':False,'notes':''};changed+=1
        if not changed:raise ValueError('No aligned phonemes were applicable')
        if audio_path:
            dest=d/'audio/dialogue.wav';dest.parent.mkdir(exist_ok=True);shutil.copyfile(audio_path,dest)
        write(p,doc);write(d/'dialogue_performance.json',report)
        return {'plan':str(p),'beats_changed':changed,'audio_layer_added':bool(audio_path),'review_required':True}


def apply_simulation(d,index,spec):
    """Attach an integrity-checked cache range without altering source clocks or approvals."""
    from physics_engine.runtime import validate
    from physics_engine.mesh_cache import compile_entry
    if type(index) is not int or index<0:raise ValueError('Invalid beat index')
    with workflow.lock(d):
        p=plan_path(d);doc=read(p)
        if index>=len(doc['beats']):raise ValueError('Beat index out of range')
        b=doc['beats'][index]
        if workflow.mode(d)=='reference':
            fps_v=_project_fps(d,doc);fps=fps_v.num if fps_v.den==1 else fps_v.as_str();fps_f=fps_v.to_float();seg=b
        else:
            fps,segs=workflow.script_clock(d);fps_f=float(fps);seg=segs[index]
        count=seg['end_frame']-seg['start_frame'];duration=count/fps_f
        raw=b.get('physics',{});current=raw.get('mesh_caches',[])
        candidate=validate({'mesh_caches':[spec]},duration)['mesh_caches'][0]
        # Validate the entire combined physics contract before publishing any changes.
        validate({**raw,'mesh_caches':[*current,candidate]},duration)
        names=set(b.get('place',{}))|{c['name'] for c in raw.get('cloth',[])}|{c['name'] for c in raw.get('assets',[])}|{c.get('name',c.get('prop')) for c in b.get('props',[])}
        if candidate['name'] in names:raise ValueError('Simulation name collides with an existing scene object')
        compiled=compile_entry(candidate,count,fps)
        b.setdefault('physics',{})['mesh_caches']=[*current,candidate];b['review']={'visual':False,'notes':''};write(p,doc)
        return {'plan':str(p),'beat':index,'name':candidate['name'],'asset':candidate['asset'],'fps':fps,'source_start_frame':candidate.get('start_frame',0),'frame_count':count,'manifest_sha256':compiled['manifest_sha256'],'review_required':True}


def apply_starter(d,index,actor,spec):
    return apply_starter_placements(d,[{'beat':index,'actor':actor,**spec}])


def apply_starter_placements(d,placements=None,cast=None):
    """Publish all actor bindings atomically, using the existing native clock and scene builder."""
    placement=extensions.attrs('starter_profile','placement')
    import copy
    with workflow.lock(d):
        p=plan_path(d);doc=read(p);mode=workflow.mode(d)
        if cast is not None:
            if not isinstance(cast,dict) or not cast or not set(cast)<=set(doc['cast']):raise ValueError('Starter cast roles must exist in native cast')
            placements=[{'beat':i,'actor':role,'starter':rig} for i,b in enumerate(doc['beats']) for role,rig in cast.items() if role in b.get('place',{})]
            if set(cast)!={v['actor'] for v in placements}:raise ValueError('Every starter cast role must have a placed beat')
        if not placements:raise ValueError('No starter placements')
        if mode=='reference':
            fps_v=_project_fps(d,doc);fps=fps_v.num if fps_v.den==1 else fps_v.as_str();fps_f=fps_v.to_float();segs=doc['beats']
        else:fps,segs=workflow.script_clock(d);fps_f=float(fps)
        changed=set();results=[]
        for v in placements:
            index,actor=v['beat'],v['actor'];spec={k:x for k,x in v.items() if k not in ('beat','actor')}
            if type(index) is not int or not 0<=index<len(doc['beats']):raise ValueError('Invalid starter beat index')
            b=doc['beats'][index];seg=segs[index]
            if actor not in b.get('place',{}) or actor in b.get('articulated',{}):raise ValueError('Actor must be placed and not already articulated')
            checked=placement(spec,(seg['end_frame']-seg['start_frame'])/fps_f)
            b.setdefault('articulated',{})[actor]=spec;b['review']={'visual':False,'notes':''};changed.add(index)
            results.append({'beat':index,'actor':actor,'starter':checked['starter'],'frames':seg['end_frame']-seg['start_frame']})
        if mode=='reference':
            from reference_engine.runtime import load_clip
            _,_,_,build=load_clip(d,doc)
            for i in sorted(changed):build(i).bake(fps)
        else:
            from reference_engine.runtime import require_story_backend
            native=require_story_backend();plan=native.Plan(str(d),fps=fps,doc=copy.deepcopy(doc),time_beats=True)
            for i in sorted(changed):native.build_beat(plan,i).bake(fps)
        write(p,doc)
        return {'plan':str(p),'placements':results,'review_required':True,'private_only':True}


def _stud_sets():
    """The Roblox adapter's stud-set system; metric ``world-project/v1`` specs never need it."""
    from production_engine import world_library
    from production_engine.inventory import discover_adapters
    discover_adapters()
    return world_library.require_legacy_library('This stud-unit world')


def main(argv=None):
    a=argparse.ArgumentParser(description=__doc__);s=a.add_subparsers(dest='command',required=True)
    p=s.add_parser('workspace',help='Create isolated studio runtime');p.add_argument('destination');p.add_argument('--project',action='append',default=[])
    p=s.add_parser('direct',help='Draft native scene direction');p.add_argument('name');p.add_argument('--cast',help='JSON role-to-avatar mapping file');p.add_argument('--endpoint');p.add_argument('--model');p.add_argument('--key-env');p.add_argument('--allow-external',action='store_true');p.add_argument('--images',action='store_true');p.add_argument('--apply',action='store_true',help=argparse.SUPPRESS)
    p=s.add_parser('editorial-media',help='Register authorized local visual handles or supplementary audio stems');p.add_argument('name');p.add_argument('asset');p.add_argument('file');p.add_argument('--kind',choices=('video','audio'),required=True);p.add_argument('--authorization',required=True)
    p=s.add_parser('editorial-policy',help='Record explicit user authorization for reference visual recutting');p.add_argument('name');p.add_argument('--authorization',required=True)
    p=s.add_parser('creative-group',help='Group contiguous source sentences before narration or timing');p.add_argument('name');p.add_argument('groups',nargs='+',type=int)
    p=s.add_parser('breakdown-build',help='Compile the sealed production breakdown, measuring screen weight when views are given');p.add_argument('name');p.add_argument('--views',help='screen-views/v1 JSON: cameras, placements and SubjectGraphs')
    p=s.add_parser('creative-context',help='Prepare source-bound creative direction context');p.add_argument('name');p.add_argument('output');p.add_argument('--brief',default='')
    p=s.add_parser('creative-direct',help='Compile one Cinematic Atelier score through native direction');p.add_argument('name');p.add_argument('--score');p.add_argument('--brief',default='');p.add_argument('--endpoint');p.add_argument('--model');p.add_argument('--key-env');p.add_argument('--allow-external',action='store_true');p.add_argument('--images',action='store_true');p.add_argument('--revise',nargs='+',type=int)
    p=s.add_parser('creative-inspect',help='Verify source-bound creative direction');p.add_argument('name')
    p=s.add_parser('creative-review',help='Extract actual rendered creative review evidence');p.add_argument('name');p.add_argument('quality',choices=('preview','final'));p.add_argument('output')
    p=s.add_parser('creative-critique',help='Optional authorized model critique of actual rendered stills');p.add_argument('name');p.add_argument('quality',choices=('preview','final'));p.add_argument('output');p.add_argument('--endpoint',required=True);p.add_argument('--model',required=True);p.add_argument('--key-env');p.add_argument('--allow-external',action='store_true')
    p=s.add_parser('creative-knowledge',help='Retrieve relevant creative craft from integrated knowledge');p.add_argument('query');p.add_argument('--limit',type=int,default=12)
    p=s.add_parser('world',help='Publish authored native world');p.add_argument('recipe');p.add_argument('--output')
    p=s.add_parser('world-inspect',help='Compile or inspect an architectural set without rendering');g=p.add_mutually_exclusive_group(required=True);g.add_argument('--recipe');g.add_argument('--set');p.add_argument('--output')
    p=s.add_parser('world-reconstruct',help='Estimate architectural geometry from a static source shot and write review evidence');p.add_argument('video');p.add_argument('output');p.add_argument('--start',type=int,required=True);p.add_argument('--end',type=int,required=True);p.add_argument('--step',type=int,required=True);p.add_argument('--focal-px',type=float);p.add_argument('--span-m',type=float,required=True,help='Authored metric size of the reconstructed region');p.add_argument('--thickness',type=float,default=.03,help='Closure thickness in metres');p.add_argument('--material',default='measured_finish');p.add_argument('--roi',type=float,nargs=4)
    p=s.add_parser('place-reconstruct',help='Path B: rebuild a metric place from an ObservationSet and verify it');p.add_argument('job');p.add_argument('observations');p.add_argument('--project',required=True,help='Folder holding the ObservationSet files');p.add_argument('--output')
    p=s.add_parser('world-fit',help='Fit reviewed reconstruction surfaces into a world-shell/v2 recipe');p.add_argument('recipe');p.add_argument('evidence');p.add_argument('output');p.add_argument('--patch',action='append',required=True);p.add_argument('--rotation',type=float,nargs=3,required=True);p.add_argument('--translation',type=float,nargs=3,required=True);p.add_argument('--scale',type=float,required=True);p.add_argument('--review',required=True);p.add_argument('--source')
    p=s.add_parser('pose',help='Extract 2D landmarks using explicitly supplied ONNX model');p.add_argument('video');p.add_argument('model');p.add_argument('output');p.add_argument('--size',type=int,default=192);p.add_argument('--stride',type=int,default=1);p.add_argument('--max-frames',type=int,default=1800);p.add_argument('--layout',choices=('nchw','nhwc'),default='nchw');p.add_argument('--normalization',choices=('unit','raw'),default='unit')
    p=s.add_parser('triangulate');p.add_argument('recipe');p.add_argument('output')
    p=s.add_parser('retarget');p.add_argument('landmarks');p.add_argument('rig');p.add_argument('output')
    p=s.add_parser('rig-action');p.add_argument('blend');p.add_argument('armature');p.add_argument('action');p.add_argument('output');p.add_argument('--fps',type=str,default=None,help='Rational FPS (e.g. 24, 24000/1001) or project_snapshot active_fps')
    p=s.add_parser('apply-motion');p.add_argument('name');p.add_argument('beat',type=int);p.add_argument('actor');p.add_argument('landmarks')
    p=s.add_parser('foreground');p.add_argument('image');p.add_argument('output');p.add_argument('--tolerance',type=float,default=30)
    p=s.add_parser('hull');p.add_argument('recipe');p.add_argument('output');p.add_argument('--report');p.add_argument('--register');p.add_argument('--license');p.add_argument('--author');p.add_argument('--source')
    p=s.add_parser('dialogue');p.add_argument('recipe');p.add_argument('output');p.add_argument('report')
    p=s.add_parser('align');p.add_argument('audio');p.add_argument('transcript');p.add_argument('output')
    p=s.add_parser('apply-dialogue');p.add_argument('name');p.add_argument('report');p.add_argument('--audio')
    p=s.add_parser('monocular',help='Constrained depth estimation from calibrated single-view landmarks');p.add_argument('recipe');p.add_argument('output')
    p=s.add_parser('register-rig',help='Register trusted mapped Blender rig and skeletal action');p.add_argument('id');p.add_argument('blend');p.add_argument('action');p.add_argument('--collection',required=True);p.add_argument('--armature',required=True);p.add_argument('--license',required=True);p.add_argument('--author',required=True);p.add_argument('--source',required=True);p.add_argument('--native-receipt')
    p=s.add_parser('apply-rig',help='Attach registered articulated rig to native actor');p.add_argument('name');p.add_argument('beat',type=int);p.add_argument('actor');p.add_argument('asset');p.add_argument('--scale',type=float,default=1.);p.add_argument('--bounds',help='Measured articulated bounds JSON');p.add_argument('--ground-mesh',action='store_true',help='Use measured mesh minimum for native root grounding');p.add_argument('--attachments',help='JSON whole-beat measured anchor prop attachments')
    p=s.add_parser('route',help='Obstacle-aware ground route in a declarative set');p.add_argument('recipe');p.add_argument('output');p.add_argument('--start',nargs=2,type=float,required=True);p.add_argument('--goal',nargs=2,type=float,required=True);p.add_argument('--clearance',type=float,default=.6);p.add_argument('--step',type=float,default=.5)
    p=s.add_parser('texture-atlas',help='Generate UV charts and project calibrated visible surface textures');p.add_argument('recipe');p.add_argument('output');p.add_argument('--register');p.add_argument('--license');p.add_argument('--author');p.add_argument('--source')
    p=s.add_parser('speaker-match',help='Rank enrolled voice candidates on isolated stems');p.add_argument('recipe');p.add_argument('output')
    p=s.add_parser('separate-stereo',help='Blind separate two instantaneous stereo sources');p.add_argument('audio');p.add_argument('output')
    p=s.add_parser('continuity',help='Flag native plan staging and continuity risks');p.add_argument('name');p.add_argument('output')
    p=s.add_parser('tracked-pose',help='Pose inference in explicit multi-role crop tracks');p.add_argument('video');p.add_argument('model');p.add_argument('tracks');p.add_argument('output');p.add_argument('--size',type=int,default=192);p.add_argument('--layout',choices=('nchw','nhwc'),default='nchw');p.add_argument('--normalization',choices=('unit','raw'),default='unit')
    p=s.add_parser('refine-motion',help='Correct explicit planted foot intervals');p.add_argument('landmarks');p.add_argument('contacts');p.add_argument('output');p.add_argument('--maximum',type=float,default=.6)
    p=s.add_parser('motion-evidence',help='Measure reconstructed movement and gestures');p.add_argument('landmarks');p.add_argument('output')
    p=s.add_parser('image-mesh',help='Run supplied local image-to-occupancy ONNX model');p.add_argument('image');p.add_argument('model');p.add_argument('bounds');p.add_argument('output');p.add_argument('--size',type=int,default=224);p.add_argument('--threshold',type=float,default=.5);p.add_argument('--logits',action='store_true');p.add_argument('--report')
    p=s.add_parser('export-simulation',help='Export evaluated Blender simulation meshes on an exact frame clock');p.add_argument('blend');p.add_argument('recipe');p.add_argument('output')
    p=s.add_parser('register-simulation',help='Register an evaluated mesh sequence');p.add_argument('id');p.add_argument('directory');p.add_argument('--license',required=True);p.add_argument('--author',required=True);p.add_argument('--source',required=True)
    p=s.add_parser('apply-route',help='Compile a reviewed route into native walking/root tracks');p.add_argument('name');p.add_argument('beat',type=int);p.add_argument('actor');p.add_argument('route');p.add_argument('--gait',choices=('walk','run'),default='walk')
    p=s.add_parser('auto-contact',help='Detect and correct likely planted feet');p.add_argument('landmarks');p.add_argument('output');p.add_argument('--floor',type=float,default=0);p.add_argument('--height',type=float,default=.15);p.add_argument('--speed',type=float,default=.3);p.add_argument('--minimum',type=float,default=.18);p.add_argument('--maximum',type=float,default=.6)
    p=s.add_parser('repair-landmarks',help='Interpolate short missing landmark intervals');p.add_argument('landmarks');p.add_argument('output');p.add_argument('--max-gap',type=float,default=.2)
    p=s.add_parser('detect-tracks',help='Build candidate multi-person tracks from local post-NMS ONNX detector');p.add_argument('video');p.add_argument('model');p.add_argument('output');p.add_argument('--size',type=int,default=640);p.add_argument('--stride',type=int,default=1);p.add_argument('--max-frames',type=int,default=1800);p.add_argument('--threshold',type=float,default=.5);p.add_argument('--person-class',type=int,default=0)
    p=s.add_parser('semantic-mask',help='Extract selected classes using supplied ONNX semantic model');p.add_argument('image');p.add_argument('model');p.add_argument('labels');p.add_argument('output');p.add_argument('--class',dest='selected',action='append',required=True);p.add_argument('--size',type=int,default=512);p.add_argument('--minimum',type=float,default=.6)
    p=s.add_parser('repair-texture',help='Repair bounded enclosed transparent texture gaps');p.add_argument('image');p.add_argument('output');p.add_argument('mask');p.add_argument('--maximum-fraction',type=float,default=.05)
    p=s.add_parser('material-evidence',help='Measure observed color without fabricating material properties');p.add_argument('image');p.add_argument('output')
    p=s.add_parser('skin-weights',help='Compute normalized skin weights from authored joint segments');p.add_argument('recipe');p.add_argument('output');p.add_argument('--influences',type=int,default=4)
    p=s.add_parser('diarize',help='Cluster active audio windows into candidate speaker groups');p.add_argument('audio');p.add_argument('output');p.add_argument('--speakers',type=int,required=True);p.add_argument('--window',type=float,default=1);p.add_argument('--hop',type=float,default=.5)
    p=s.add_parser('build-rig',help='Build Blender skeleton and normalized skin from authored landmark graph');p.add_argument('recipe');p.add_argument('blend');p.add_argument('rig')
    p=s.add_parser('separate-mono',help='Run explicit local ONNX waveform separation model');p.add_argument('audio');p.add_argument('model');p.add_argument('output');p.add_argument('--rate',type=int,default=16000);p.add_argument('--window',type=int,default=32000);p.add_argument('--sources',type=int,default=2)
    p=s.add_parser('semantic-evidence',help='Analyze reference evidence with authorized multimodal provider');p.add_argument('name');p.add_argument('--endpoint',required=True);p.add_argument('--model',required=True);p.add_argument('--key-env');p.add_argument('--allow-external',action='store_true')
    p=s.add_parser('fit-garment',help='Fit static garment mesh to authored anatomical capsule proxies');p.add_argument('recipe');p.add_argument('output');p.add_argument('report');p.add_argument('--clearance',type=float,default=.025);p.add_argument('--maximum',type=float,default=.5)
    p=s.add_parser('crowd-route',help='Schedule planar actor routes with swept-distance checks');p.add_argument('world');p.add_argument('spec');p.add_argument('output');p.add_argument('--duration',type=float,required=True)
    p=s.add_parser('apply-crowd',help='Apply reviewed crowd schedule to native beat');p.add_argument('name');p.add_argument('beat',type=int);p.add_argument('schedule')
    p=s.add_parser('rig-phonemes',help='Generate articulated facial shape tracks from reviewed phonemes');p.add_argument('action');p.add_argument('phonemes');p.add_argument('mapping');p.add_argument('output');p.add_argument('--object',required=True);p.add_argument('--transition',type=float,default=.045)
    p=s.add_parser('rig-face',help='Bake a face-performance/v1 (visemes, expressions, gaze, blinks, vocals) into a skeletal action');p.add_argument('action');p.add_argument('performance');p.add_argument('mesh',help='JSON: {"object": name, "shapes": [...], "bone_channels": [...]}');p.add_argument('output')
    p=s.add_parser('rig-face-base',help='Bake a face-performance/v1 onto the reusable female base (Face+Head ARKit shapes, head_joint)');p.add_argument('action');p.add_argument('performance');p.add_argument('output');p.add_argument('--no-head-turn',action='store_true')
    p=s.add_parser('face-build',help='Build, groom and audit an anatomical face in managed Blender');p.add_argument('job');p.add_argument('output')
    p=s.add_parser('soft-body',help='Simulate tetrahedral soft body and publish native mesh sequence');p.add_argument('recipe');p.add_argument('output')
    p=s.add_parser('infer-rig',help='Infer fifteen-part rigid T-pose skeleton from disconnected mesh components');p.add_argument('mesh');p.add_argument('output');p.add_argument('report')
    p=s.add_parser('convex-bodies',help='Simulate convex mesh contact and publish native mesh sequence');p.add_argument('recipe');p.add_argument('output')
    p=s.add_parser('break-block',help='Construct and simulate prepartitioned block breakup');p.add_argument('recipe');p.add_argument('output')
    p=s.add_parser('liquid',help='Simulate particle liquid and publish changing-topology mesh sequence');p.add_argument('recipe');p.add_argument('output')
    p=s.add_parser('impact-break',help='Trigger prepartitioned block breakup at a qualifying floor impact');p.add_argument('recipe');p.add_argument('output')
    p=s.add_parser('apply-simulation',help='Attach registered simulation cache range to a native beat');p.add_argument('name');p.add_argument('beat',type=int);p.add_argument('spec',help='JSON cache placement including optional source start_frame and material')
    p=s.add_parser('measure-rig',help='Measure registered articulated mesh bounds with Blender');p.add_argument('asset');p.add_argument('output');p.add_argument('--head-bone');p.add_argument('--primary-root',help='Framing bone for headless rigs');p.add_argument('--extremity',action='append',default=[],help='Extremity bone to sample');p.add_argument('--fps',type=str,default=None,help='Rational FPS (e.g. 24, 24000/1001) or project_snapshot active_fps');p.add_argument('--anchor',action='append',default=[],help='NAME:BONE:head|tail or NAME:BONE:socket[:16 numbers]')
    p=s.add_parser('fit-garment-sequence',help='Fit sampled garment poses against closed animated body meshes and publish native cache');p.add_argument('recipe');p.add_argument('output')
    p=s.add_parser('articulated-contact',help='Solve authored timed world-space hand and foot targets and retarget skeletal action');p.add_argument('landmarks');p.add_argument('contacts');p.add_argument('rig');p.add_argument('output');p.add_argument('report')
    p=s.add_parser('expressive-stem',help='Apply explicit expressive prosody while retaining speech sample clock');p.add_argument('audio');p.add_argument('recipe');p.add_argument('output');p.add_argument('report')
    p=s.add_parser('speak',help='Synthesize a reviewed expressive speech stem with an explicitly selected provider');p.add_argument('recipe');p.add_argument('output');p.add_argument('report')
    p=s.add_parser('reference-brief',help='Measure shot appearance and apparent image motion for reference direction');p.add_argument('name');p.add_argument('output')
    p=s.add_parser('align-words',help='Measure final WAV word timings with an installed local Faster Whisper model');p.add_argument('audio');p.add_argument('transcript');p.add_argument('model');p.add_argument('output');p.add_argument('--language');p.add_argument('--minimum',type=float,default=.65)
    p=s.add_parser('reconcile-words',help='Check supplied word observations against exact final audio and transcript');p.add_argument('audio');p.add_argument('transcript');p.add_argument('observations');p.add_argument('output');p.add_argument('--minimum',type=float,default=.65)
    p=s.add_parser('inspect-character-pack',help='Inventory local external rigs and face textures without executing scripts');p.add_argument('archive');p.add_argument('output')
    p=s.add_parser('extract-character-asset',help='Extract one inspected local external rig or face');p.add_argument('archive');p.add_argument('report');p.add_argument('member');p.add_argument('output')
    p=s.add_parser('starter-install',help='Install the seven user-supplied starter rigs and face library privately');p.add_argument('rigs');p.add_argument('faces');p.add_argument('--private-use',action='store_true')
    p=s.add_parser('starter-catalog',help='List private rigs and registered HD face capabilities');p.add_argument('--query',default='');p.add_argument('--output')
    p=s.add_parser('starter-face-sheets',help='Generate private review sheets for all installed face textures');p.add_argument('output')
    p=s.add_parser('starter-audit',help='Verify every installed starter source asset')
    p=s.add_parser('starter-probe',help='Inspect actual Blender constraints, FK polarity, control response and texture nodes');p.add_argument('rig');p.add_argument('output')
    p=s.add_parser('starter-profile',help='Register explicitly reviewed source-bound calibration');p.add_argument('rig');p.add_argument('probe');p.add_argument('review')
    p=s.add_parser('rig-anatomy',help='Register reviewed material/UV and attachment correspondence for a calibrated foundation');p.add_argument('rig');p.add_argument('review')
    p=s.add_parser('atelier-inspect',help='Inspect the resolved components and capabilities of a managed character');p.add_argument('asset')
    p=s.add_parser('starter-cast',help='Bind persistent starter choices across every placed beat');p.add_argument('name');p.add_argument('cast')
    p=s.add_parser('starter-apply',help='Bind a calibrated private starter rig to a native beat actor');p.add_argument('name');p.add_argument('beat',type=int);p.add_argument('actor');p.add_argument('placement')
    p=s.add_parser('preflight-stills',help='Render native cut/event inspection stills separate from delivery renders');p.add_argument('name');p.add_argument('output');p.add_argument('--quality',choices=('preview','final'),default='preview');p.add_argument('--budget',type=int,default=12)
    p=s.add_parser('match-tools',help='Select a studio workflow from available evidence and prerequisites')
    p.add_argument('requirement');p.add_argument('--fact',action='append',default=[]);p.add_argument('--tool');p.add_argument('--capability')
    p=s.add_parser('tool-catalog',help='Show tool choices and prerequisites by production requirement')
    p.add_argument('--requirement')
    p=s.add_parser('selection-inspect',help='Inspect native cast and motion evidence before full rendering')
    p.add_argument('name');p.add_argument('output');p.add_argument('--motion-frames',type=int,default=0);p.add_argument('--still-frames',type=int,default=0)
    x=a.parse_args(argv);c=x.command
    # Standalone authoring outputs are new artifacts. Never overwrite a source,
    # an existing asset, or another output; project edits use explicit commands.
    output_keys=['output']+(['report'] if c in ('hull','dialogue','image-mesh','fit-garment','infer-rig','articulated-contact','expressive-stem','speak') else [])+(['mask'] if c=='repair-texture' else [])
    outputs=[Path(getattr(x,k)).resolve() for k in output_keys if getattr(x,k,None)]
    if len(set(outputs))!=len(outputs) or any(p.exists() for p in outputs):raise ValueError('Choose distinct unused authoring output paths')
    if any(a.is_relative_to(b) or b.is_relative_to(a) for i,a in enumerate(outputs) for b in outputs[i+1:]):raise ValueError('Authoring output paths must not contain each other')
    if c=='workspace':
        from production_engine.workspace import create
        result=create(x.destination,x.project)
    elif c=='editorial-media':
        from director_engine.creative.media import register
        result=register(project(x.name),x.asset,x.file,x.kind,x.authorization)
    elif c=='editorial-policy':
        from director_engine.creative.policy import authorize
        result=authorize(project(x.name),x.authorization)
    elif c=='creative-group':
        from director_engine.creative.atelier import group_beats
        result=group_beats(project(x.name),x.groups)
    elif c=='breakdown-build':
        from director_engine.creative import binding
        from director_engine.creative.screen_weight import measure
        from production_engine import workflow
        from production_engine.time_contracts import clock as production_clock
        from studio_core.io import write_json_atomic
        d=project(x.name);mode=workflow.mode(d)
        with workflow.lock(d):
            if x.views:
                write_json_atomic(d/binding.STATS_NAME,measure(read(x.views),d),sort_keys=True)
            record=binding.compiled(d,mode,production_clock(d,mode));binding.write(d,record)
        result={'breakdown':str(d/binding.BREAKDOWN_NAME),**binding.references(record),'sw_source':record.sw_source,'screen_weights':dict(record.screen_weights),'hero_tiers':dict(record.hero_tiers)}
    elif c=='creative-context':
        from director_engine.creative.atelier import source_context
        ctx=source_context(project(x.name),brief=x.brief);write(x.output,ctx);result={'output':x.output,'source_token':ctx['source_token'],'clock':ctx['clock']}
    elif c=='creative-direct':
        from production_engine import kernel
        from director_engine.creative.atelier import apply as atelier_apply
        d=project(x.name);kernel.require_production(d)
        if bool(x.score)==bool(x.endpoint):raise ValueError('Choose one authored score or authorized model endpoint')
        # apply() asks the model itself, so the authoritative breakdown references are attached by the system.
        result=atelier_apply(d,score=read(x.score) if x.score else None,brief=x.brief,endpoint=x.endpoint,model=x.model,key_env=x.key_env,allow_external=x.allow_external,images=x.images,revise=x.revise)
    elif c=='creative-inspect':
        from director_engine.creative.atelier import verify
        result=verify(project(x.name))
        if result is None:raise ValueError('No creative direction in project')
    elif c=='creative-review':
        from director_engine.creative.review import capture
        result=capture(project(x.name),x.quality,x.output)
    elif c=='creative-critique':
        from director_engine.creative.review import critique
        result=critique(project(x.name),x.quality,x.output,x.endpoint,x.model,x.key_env,x.allow_external)
    elif c=='creative-knowledge':
        from director_engine.creative.knowledge import retrieve
        result=retrieve(x.query,x.limit)
    elif c=='direct':
        raise ValueError('Legacy director_engine.planner is retired in P04; use director_engine.creative.atelier via production_studio.py plan')
    elif c=='world':
        spec=read(x.recipe)
        if isinstance(spec,dict) and spec.get('schema')=='world-project/v1':
            from world_engine.world_project import publish_project
            result=publish_project(x.recipe,x.output)
        else:
            result={'set':str(_stud_sets().recipes.publish(spec,x.output))}
    elif c=='place-reconstruct':
        from reference_engine.observations import validate_observation_set
        from world_engine.place_pipeline import reconstruct
        report=reconstruct(read(x.job),read(x.observations),x.project,x.output,validator=validate_observation_set)
        result={k:report[k] for k in ('place_id','passed','mode','counts','verification','notes','warnings')}
        if not report['passed']:
            print(json.dumps(result,indent=2,ensure_ascii=False))
            raise ValueError('Place verification failed: observed vertices lack calibrated support')
    elif c=='world-reconstruct':
        from world_engine.video_reconstruction import reconstruct_video,write_review
        report,images=reconstruct_video(x.video,x.start,x.end,x.step,focal_px=x.focal_px,span_m=x.span_m,thickness=x.thickness,material=x.material,roi=x.roi);result=write_review(report,images,x.output)
    elif c=='world-fit':
        from world_engine.video_reconstruction import fit
        if Path(x.output).exists():raise ValueError('Choose a new fitted recipe path')
        doc=fit(read(x.recipe),x.evidence,x.patch,rotation=x.rotation,translation=x.translation,scale=x.scale,review=x.review,source_path=x.source);write(x.output,doc);result={'output':x.output,'forms':len(doc['forms']),'review_required':True}
    elif c=='world-inspect':
        from production_engine import world_library
        world=None if x.recipe else world_library.resolve_world(x.set)
        if world is not None:result={'world':world.asset_id,'revision':world.revision,'capabilities':world.capabilities(),'manifest':world.manifest}
        else:result=_stud_sets().studs.recipe(read(x.recipe)) if x.recipe else _stud_sets().studs.inspect(x.set)
        if x.output:write(x.output,result)
    elif c=='pose':
        from rigging_engine.detection import video
        doc=video(x.video,x.model,x.size,x.stride,x.max_frames,x.layout,x.normalization);write(x.output,doc);result={'output':x.output,'frames':len(doc['frames'])}
    elif c=='triangulate':
        from rigging_engine.solve import frames_from_views
        doc=frames_from_views(read(x.recipe));write(x.output,doc);result={'output':x.output,'frames':len(doc['frames']),'rejected':sum(len(f['rejected']) for f in doc['frames'])}
    elif c=='retarget':
        from rigging_engine.solve import retarget
        doc=retarget(read(x.landmarks),read(x.rig));write(x.output,doc);result={'output':x.output,'frames':len(doc['frames']),'missing':sum(len(f['missing_bones']) for f in doc['frames'])}
    elif c=='rig-action':
        import settings
        from studio_core.types import parse_fps
        out=Path(x.output).resolve()
        if out.exists() or out.suffix.lower()!='.blend':raise ValueError('Choose unused BLEND output')
        fps_raw=x.fps
        if fps_raw is None:
            snap=Path.cwd()/'project_snapshot.json'
            if snap.is_file(): fps_raw=read(snap).get('active_fps')
        if fps_raw is None: raise ValueError('Specify --fps explicitly (or run inside a project with project_snapshot.json)')
        fps_val=parse_fps(fps_raw)
        out.parent.mkdir(parents=True,exist_ok=True)
        from blender_runtime import run_managed
        run_managed(ROOT/'rigging_engine/blender_action.py', [Path(x.blend).resolve(), x.armature, Path(x.action).resolve(strict=True), out, fps_val.to_float()], project_dir=out.parent, job_id='rig_action', executable=settings.blender_exe(), blend_file=Path(x.blend).resolve(strict=True), cwd=ROOT)
        if not out.is_file() or out.stat().st_size==0:raise ValueError('Blender did not publish the action file')
        result={'output':str(out),'fps':fps_val.as_str(),'review_required':True}
    elif c=='apply-motion':
        if x.beat<0:raise ValueError('Beat index must be nonnegative')
        result=apply_motion(project(x.name),x.beat,x.actor,x.landmarks)
    elif c=='foreground':
        from visual_asset_engine.reconstruct import foreground
        result=foreground(x.image,x.output,x.tolerance)
    elif c=='hull':
        from visual_asset_engine.reconstruct import hull
        if x.register and not all((x.license,x.author,x.source)):raise ValueError('Registration requires license, author and source')
        result=hull(read(x.recipe),Path(x.recipe).resolve().parent,x.output)
        if x.register:
            from physics_engine.assets import register
            result['registered_asset']=register(x.output,x.register,x.license,x.source,x.author)
        if x.report:write(x.report,result)
    elif c=='dialogue':
        from audio_tools.performance import render
        result=render(read(x.recipe),Path(x.recipe).resolve().parent,x.output);write(x.report,result)
    elif c in ('inspect-character-pack','extract-character-asset'):
        external_pack=extensions.lazy('external_pack')
        if c=='inspect-character-pack':
            if Path(x.output).resolve()==Path(x.archive).resolve():raise ValueError('Report cannot overwrite source archive')
            result=external_pack.inspect(x.archive);write(x.output,result)
        else:result=external_pack.extract(x.archive,read(x.report),x.member,x.output)
    elif c in ('tool-catalog','match-tools'):
        from studio_registry.catalog import CAPABILITIES, WORKFLOWS, match
        if c=='match-tools':
            result=match(x.requirement,x.fact,exact_tool=x.tool,capability=x.capability)
        else:
            if x.requirement and x.requirement not in WORKFLOWS:raise ValueError('Unknown production requirement')
            result={key:[{'tool':tool,'prerequisites':facts,'capabilities':sorted(k for k,v in CAPABILITIES.items() if tool in v)} for tool,facts in candidates]
                    for key,candidates in WORKFLOWS.items() if not x.requirement or x.requirement==key}
    elif c=='selection-inspect':
        raise ValueError('Legacy production_engine.tool_selection is retired in P04; use production_studio.py verify preflight')
    elif c=='preflight-stills':
        from production_engine.verify.still_preflight import render
        result=render(project(x.name),x.output,x.quality,x.budget)
    elif c in ('align-words','reconcile-words'):
        from audio_tools import word_alignment as wa
        inputs=[x.audio,x.transcript]+([x.observations] if c=='reconcile-words' else [])
        if Path(x.output).resolve() in [Path(v).resolve() for v in inputs]:raise ValueError('Report cannot overwrite source evidence')
        if c=='align-words' and Path(x.output).resolve().is_relative_to(Path(x.model).resolve()):raise ValueError('Report cannot overwrite model files')
        text=Path(x.transcript).read_text(encoding='utf-8-sig')
        result=wa.align(x.audio,text,x.model,x.language,x.minimum) if c=='align-words' else wa.reconcile(text,read(x.observations),wa.audio_contract(x.audio),x.minimum)
        write(x.output,result)
    elif c=='align':
        from audio_tools.performance import align
        result=align(x.audio,Path(x.transcript).read_text(encoding='utf8'));write(x.output,result)
    elif c=='apply-dialogue':result=apply_dialogue(project(x.name),x.report,x.audio)
    elif c=='monocular':
        from rigging_engine.monocular import reconstruct
        result=reconstruct(read(x.recipe));write(x.output,result);result={'output':x.output,'frames':len(result['frames']),'review_required':True}
    elif c=='register-rig':
        from rigging_engine.native_armature import register
        result=register(x.id,x.blend,x.action,x.collection,x.armature,x.license,x.author,x.source,rebind_receipt=x.native_receipt)
    elif c=='apply-rig':
        from rigging_engine.native_armature import get
        d=project(x.name)
        if x.beat<0 or not math.isfinite(x.scale) or not .01<=x.scale<=100:raise ValueError('Invalid beat or scale')
        with workflow.lock(d):
            p=plan_path(d);doc=read(p);b=doc['beats'][x.beat];_,manifest,act=get(x.asset)
            if x.actor not in b.get('place',{}) or x.actor in b.get('articulated',{}):raise ValueError('Actor must be placed and not already articulated')
            if workflow.mode(d)=='reference':dur=(b['end_frame']-b['start_frame'])/30
            else:
                fps,segs=workflow.script_clock(d);seg=segs[x.beat];dur=(seg['end_frame']-seg['start_frame'])/fps
            if act['frames'][-1]['time']+1e-8<dur:raise ValueError('Rig action shorter than beat')
            spec={'asset':x.asset,'scale':x.scale}
            if x.ground_mesh and not x.bounds:raise ValueError('Measured grounding requires --bounds')
            if x.ground_mesh:spec['ground_mesh']=True
            if x.bounds:
                from rigging_engine.bounds import validate
                report=read(x.bounds);validate(report,x.asset,manifest['files'],dur);spec['bounds']=report
            if x.attachments:
                from rigging_engine.anchors import validate as validate_anchors,attachments
                if not x.bounds:raise ValueError('Measured attachment requires --bounds')
                spec['attachments']=attachments(read(x.attachments),validate_anchors(spec['bounds']))
            b.setdefault('articulated',{})[x.actor]=spec;b['review']={'visual':False,'notes':''}
            write(p,doc);result={'plan':str(p),'review_required':True}
    elif c=='route':
        r=read(x.recipe)
        if 'objects' not in r:r=_stud_sets().recipes.recipe(r)
        result=_stud_sets().studs_layout.route(r,x.start,x.goal,x.clearance,x.step);write(x.output,result)
    elif c=='texture-atlas':
        from visual_asset_engine.surface import atlas
        r=read(x.recipe);base=Path(x.recipe).resolve().parent;mesh=(base/r['mesh']).resolve()
        if not mesh.is_relative_to(base):raise ValueError('Mesh escapes recipe directory')
        if x.register and not all((x.license,x.author,x.source)):raise ValueError('Registration requires rights metadata')
        result=atlas(mesh,r['views'],base,x.output,r.get('resolution',1024))
        if x.register:
            from physics_engine.assets import register
            result['registered_asset']=register(Path(x.output)/'mesh.obj',x.register,x.license,x.source,x.author,texture=Path(x.output)/'texture.png')
    elif c=='speaker-match':
        from audio_tools.spatial import match
        result=match(read(x.recipe),Path(x.recipe).resolve().parent);write(x.output,result)
    elif c=='separate-stereo':
        from audio_tools.spatial import separate
        import soundfile as sf
        with sf.SoundFile(x.audio) as f:
            if f.frames/f.samplerate>120:raise ValueError('Stereo source exceeds two minutes')
            data=f.read(always_2d=True);rate=f.samplerate
        y,result=separate(data);out=Path(x.output);out.mkdir(parents=True,exist_ok=False)
        for i in range(2):sf.write(out/f'source_{i+1}.wav',y[:,i],rate,subtype='PCM_24')
        result.update(source_sha256=digest(x.audio),requires_review=True);write(out/'report.json',result)
    elif c=='continuity':
        from director_engine.continuity import review
        from reference_engine.runtime import require_story_backend
        result=review(read(plan_path(project(x.name))),require_story_backend().setinfo.SETS);write(x.output,result)
    elif c=='tracked-pose':
        from rigging_engine.detection import tracked_video
        result=tracked_video(x.video,x.model,read(x.tracks),x.size,x.layout,x.normalization);write(x.output,result);result={'output':x.output,'roles':len(result['roles'])}
    elif c=='refine-motion':
        from rigging_engine.refine import refine
        result=refine(read(x.landmarks),read(x.contacts),x.maximum);write(x.output,result);result=result['contact_refinement']
    elif c=='motion-evidence':
        from rigging_engine.refine import evidence
        result=evidence(read(x.landmarks));write(x.output,result)
    elif c=='image-mesh':
        from visual_asset_engine.neural import infer
        result=infer(x.image,x.model,x.output,read(x.bounds),x.size,x.threshold,x.logits)
        if x.report:write(x.report,result)
    elif c=='export-simulation':
        import settings
        out=Path(x.output).resolve()
        if out.exists():raise ValueError('Choose unused simulation output directory')
        from blender_runtime import run_managed
        run_managed(ROOT/'physics_engine/blender_sequence.py', [out, Path(x.recipe).resolve(strict=True)], project_dir=out.parent, job_id='export_simulation', executable=settings.blender_exe(), blend_file=Path(x.blend).resolve(strict=True), cwd=ROOT)
        result=read(out/'sequence.json')
    elif c=='register-simulation':
        from physics_engine.mesh_cache import register
        result=register(x.id,x.directory,x.license,x.author,x.source)
    elif c=='apply-route':
        layout=_stud_sets().studs_layout;motion_tracks,route=layout.motion_tracks,layout.route
        from reference_engine.runtime import require_story_backend
        d=project(x.name)
        if x.beat<0:raise ValueError('Invalid beat')
        with workflow.lock(d):
            p=plan_path(d);doc=read(p);b=doc['beats'][x.beat];r=read(x.route)
            if x.actor not in b.get('place',{}) or x.actor in b.get('articulated',{}) or any(a.get('who')==x.actor for a in b.get('do',[])) or any(t['actor']==x.actor for t in b.get('motion',{}).get('tracks',[])):raise ValueError('Route conflicts with existing actor direction')
            meta=require_story_backend().setinfo.SETS.get(b['set'],{});geometry=meta.get('reference_geometry')
            if not geometry:raise ValueError('Route application requires a registered declarative world')
            rebuilt=route({'metadata':meta,'objects':geometry},r['points'][0],r['points'][-1],r['clearance'],r['step'])
            if rebuilt['points']!=r['points']:raise ValueError('Route differs from registered world; regenerate it')
            if math.dist(b['place'][x.actor][:2],r['points'][0][:2])>.001:raise ValueError('Route start must match actor placement')
            if workflow.mode(d)=='reference':dur=(b['end_frame']-b['start_frame'])/_project_fps(d,doc).to_float()
            else:
                fps,segs=workflow.script_clock(d);seg=segs[x.beat];dur=(seg['end_frame']-seg['start_frame'])/fps
            tracks=motion_tracks(rebuilt,x.actor,dur,x.gait);b.setdefault('motion',{}).setdefault('tracks',[]).extend(tracks);b['review']={'visual':False,'notes':''};write(p,doc);result={'plan':str(p),'review_required':True,'distance':rebuilt['distance']}
    elif c=='rig-face':
        from rigging_engine import facial
        out=Path(x.output).resolve()
        if out.exists():raise ValueError('Choose unused action output')
        mesh=read(x.mesh)
        if not isinstance(mesh,dict) or set(mesh)-{'object','shapes','bone_channels'} or not isinstance(mesh.get('shapes'),list):raise ValueError('mesh JSON is {"object", "shapes", "bone_channels"}')
        curves=facial.perform(read(x.performance));doc=facial.bake(read(x.action),curves,mesh.get('object'),mesh['shapes'],mesh.get('bone_channels',()));write(out,doc);result={'output':str(out),'shape_tracks':len(doc.get('shape_tracks',[])),'frames':len(doc['frames']),'review_required':True}
    elif c=='rig-face-base':
        from rigging_engine.p05_base import perform_on_base
        out=Path(x.output).resolve()
        if out.exists():raise ValueError('Choose unused action output')
        doc,report=perform_on_base(read(x.action),read(x.performance),turn_head=not x.no_head_turn);write(out,doc);result={'output':str(out),**report}
    elif c=='face-build':
        from blender_runtime import run_managed
        from visual_asset_engine.modeling.face_job import validate_job
        validate_job(read(x.job));out=Path(x.output).resolve()
        if out.exists():raise ValueError('Choose unused output directory')
        out.mkdir(parents=True)
        run_managed(Path(__file__).resolve().parent/'blender/studio_face_worker.py',[Path(x.job).resolve(),out],log_path=out/'blender.log',est_bytes=2*1024**3)
        result={'output':str(out/'face.blend'),'report':str(out/'face_report.json'),'review_required':True}
    elif c=='rig-phonemes':
        from rigging_engine.facial import apply
        out=Path(x.output).resolve()
        if out.exists():raise ValueError('Choose unused action output')
        doc=apply(read(x.action),read(x.phonemes),x.object,read(x.mapping),x.transition);write(out,doc);result={'output':str(out),'shape_tracks':len(doc['shape_tracks']),'review_required':True}
    elif c=='crowd-route':
        sets=_stud_sets()
        result=sets.studs_layout.schedule_crowd(sets.recipes.recipe(read(x.world)),read(x.spec),x.duration);write(x.output,result)
    elif c=='apply-crowd':
        layout=_stud_sets().studs_layout;schedule,tracks=layout.schedule_crowd,layout.crowd_tracks
        from reference_engine.runtime import require_story_backend
        d=project(x.name)
        if x.beat<0:raise ValueError('Invalid beat')
        with workflow.lock(d):
            p=plan_path(d);doc=read(p);b=doc['beats'][x.beat];r=read(x.schedule);meta=require_story_backend().setinfo.SETS.get(b['set'],{});geometry=meta.get('reference_geometry')
            if not geometry:raise ValueError('Crowd schedule requires registered declarative world')
            if workflow.mode(d)=='reference':dur=(b['end_frame']-b['start_frame'])/_project_fps(d,doc).to_float()
            else:
                fps,segs=workflow.script_clock(d);seg=segs[x.beat];dur=(seg['end_frame']-seg['start_frame'])/fps
            rebuilt=schedule({'metadata':meta,'objects':geometry},r['spec'],dur)
            if rebuilt!=r:raise ValueError('Schedule differs from registered geometry or native beat clock')
            if {a['actor'] for a in rebuilt['actors']}!=set(b.get('place',{})):raise ValueError('Crowd schedule must include every placed actor to check all center paths')
            for a in rebuilt['actors']:
                role=a['actor']
                if role not in b.get('place',{}) or role in b.get('articulated',{}) or math.dist(b['place'][role][:2],a['route']['points'][0])>.001 or any(v.get('who')==role for v in b.get('do',[])) or any(v['actor']==role for v in b.get('motion',{}).get('tracks',[])):raise ValueError('Crowd role conflicts with existing actor direction')
            b.setdefault('motion',{}).setdefault('tracks',[]).extend(tracks(rebuilt));b['review']={'visual':False,'notes':''};write(p,doc);result={'plan':str(p),'min_center_separation':rebuilt['min_center_separation'],'review_required':True}
    elif c=='fit-garment':
        from rigging_engine.fitting import fit
        out=Path(x.output).resolve();report=Path(x.report).resolve()
        if out==report or out.exists() or report.exists():raise ValueError('Choose distinct unused output paths')
        doc,result=fit(read(x.recipe),x.clearance,x.maximum);write(out,doc);write(report,result)
    elif c=='separate-mono':
        from audio_tools.neural import infer
        result=infer(x.audio,x.model,x.output,x.rate,x.window,x.sources)
    elif c=='semantic-evidence':
        from director_engine.semantic import analyze
        result=analyze(project(x.name),x.endpoint,x.model,x.key_env,x.allow_external)
    elif c=='build-rig':
        import settings
        from rigging_engine.weights import recipe
        recipe(read(x.recipe));out=Path(x.blend).resolve();rig=Path(x.rig).resolve()
        if out==rig or out.exists() or rig.exists() or out.suffix.lower()!='.blend':raise ValueError('Choose unused BLEND and rig JSON outputs')
        out.parent.mkdir(parents=True,exist_ok=True);rig.parent.mkdir(parents=True,exist_ok=True)
        from blender_runtime import run_managed
        run_managed(ROOT/'rigging_engine/blender_build.py', [Path(x.recipe).resolve(strict=True), out, rig], project_dir=out.parent, job_id='build_rig', executable=settings.blender_exe(), cwd=ROOT);result={'blend':str(out),'rig':str(rig),'review_required':True}
        if not out.is_file() or not rig.is_file():raise ValueError('Blender did not publish rig outputs')
    elif c=='auto-contact':
        from rigging_engine.automatic import auto_refine
        doc=auto_refine(read(x.landmarks),x.floor,x.height,x.speed,x.minimum,x.maximum);write(x.output,doc);result=doc['contact_refinement']
    elif c=='repair-landmarks':
        from rigging_engine.automatic import repair_gaps
        doc=repair_gaps(read(x.landmarks),x.max_gap);write(x.output,doc);result=doc['gap_repair']
    elif c=='detect-tracks':
        from rigging_engine.association import video
        doc=video(x.video,x.model,x.size,x.stride,x.max_frames,x.threshold,x.person_class);write(x.output,doc);result={'output':x.output,'tracks':len(doc),'review_required':True}
    elif c=='semantic-mask':
        from visual_asset_engine.semantic import segment
        result=segment(x.image,x.model,x.output,read(x.labels),x.selected,x.size,x.minimum)
    elif c=='repair-texture':
        from visual_asset_engine.semantic import repair
        result=repair(x.image,x.output,x.mask,x.maximum_fraction)
    elif c=='material-evidence':
        from visual_asset_engine.semantic import color_evidence
        result=color_evidence(x.image);write(x.output,result)
    elif c=='skin-weights':
        from rigging_engine.weights import generate
        recipe=read(x.recipe);doc=generate(recipe['vertices'],recipe['bones'],x.influences);write(x.output,doc);result={'output':x.output,'vertices':len(doc['weights']),'review_required':True}
    elif c=='diarize':
        from audio_tools.diarization import file
        result=file(x.audio,x.speakers,x.window,x.hop);write(x.output,result)
    elif c=='apply-simulation':
        result=apply_simulation(project(x.name),x.beat,read(x.spec))
    elif c=='liquid':
        from physics_engine.liquid import publish
        result=publish(read(x.recipe),x.output)
    elif c=='impact-break':
        from physics_engine.fracture import publish
        result=publish(read(x.recipe),x.output)
    elif c=='soft-body':
        from physics_engine.softbody import publish
        result=publish(read(x.recipe),x.output)
    elif c in ('convex-bodies','break-block'):
        from physics_engine.convex import publish,block_fragments
        doc=read(x.recipe);result=publish(block_fragments(doc) if c=='break-block' else doc,x.output)
    elif c=='infer-rig':
        infer=extensions.attrs('rig_inference','infer')
        doc,result=infer(read(x.mesh));write(x.output,doc);write(x.report,result)
    elif c=='fit-garment-sequence':
        from physics_engine.mesh_contact import publish
        result=publish(read(x.recipe),x.output)
    elif c=='articulated-contact':
        from rigging_engine.contact import action
        doc,result=action(read(x.landmarks),read(x.contacts),read(x.rig));write(x.output,doc);write(x.report,result)
    elif c=='expressive-stem':
        from audio_tools.expression import file
        result=file(x.audio,x.output,read(x.recipe));write(x.report,result)
    elif c=='speak':
        from audio_tools.expression import synthesize
        result=synthesize(read(x.recipe),x.output);write(x.report,result)
    elif c=='reference-brief':
        from director_engine.semantic import _build_brief
        d=project(x.name);mode=workflow.mode(d)
        if mode not in ('reference','hybrid'):raise ValueError('Reference brief requires reference or hybrid project')
        ref=d if mode=='reference' else workflow.project(read(d/'production.json')['visual_project'])
        result=_build_brief(ref);write(x.output,result)
    elif c=='starter-install':
        install_packs=extensions.attrs('starter_library','install_packs')
        result=install_packs(x.rigs,x.faces,private=x.private_use)
    elif c=='starter-catalog':
        catalog=extensions.attrs('starter_library','catalog')
        result=catalog(query=x.query)
        if x.output:write(x.output,result)
    elif c=='starter-face-sheets':
        face_sheets=extensions.attrs('starter_library','face_sheets')
        result=face_sheets(x.output)
    elif c=='starter-audit':
        audit=extensions.attrs('starter_library','audit')
        result=audit()
    elif c=='starter-probe':
        import settings
        RIGS,asset=extensions.attrs('starter_library','RIGS','asset')
        probe_contract=extensions.attrs('starter_profile','probe_contract')
        if x.rig not in RIGS:raise ValueError('Unknown starter rig; see starter-catalog')
        asset('rigs',x.rig);out=Path(x.output).resolve();out.parent.mkdir(parents=True,exist_ok=True)
        exe=settings.blender_exe(required=False)
        if not exe:raise ValueError('Blender unavailable; no starter calibration has been performed')
        # Keep the probe report even if it identifies an unsupported control; never register it as approved.
        from blender_runtime import run_managed
        run_managed(ROOT/'roblox_adapter/rigging/starter_blender.py', [x.rig, out], project_dir=out.parent, job_id=f'starter_probe_{x.rig}', executable=exe, cwd=ROOT);r=read(out)
        try:probe_contract(r,x.rig);ready=True;reason=None
        except ValueError as e:ready=False;reason=str(e)
        result={'probe':str(out),'eligible_for_review':ready,'reason':reason,'requires_review':True}
    elif c=='starter-profile':
        prepare_profile=extensions.attrs('starter_profile','prepare_profile')
        result=prepare_profile(x.rig,read(x.probe),read(x.review))
    elif c=='rig-anatomy':
        register=extensions.attrs('anatomy','register')
        result={'profile':str(register(x.rig,read(x.review))),'review_required':True}
    elif c=='atelier-inspect':
        get_avatar,binding=extensions.attrs('atelier','get_avatar','binding')
        validate_asset=extensions.attrs('character_library','validate_asset')
        validate_asset(x.asset);_,doc,info=get_avatar(x.asset);result={'asset':x.asset,'atelier':info,'binding':binding(x.asset) if info else None,'components':[{'id':str(a['id']),'part':a['part'],'category':a.get('category','identity')} for a in doc['accessories']]}
    elif c=='starter-cast':
        result=apply_starter_placements(project(x.name),cast=read(x.cast))
    elif c=='starter-apply':
        result=apply_starter(project(x.name),x.beat,x.actor,read(x.placement))
    elif c=='measure-rig':
        import settings
        from studio_core.types import parse_fps
        from blender_runtime import run_managed
        fps_raw=x.fps
        if fps_raw is None:
            snap=Path.cwd()/'project_snapshot.json'
            if snap.is_file(): fps_raw=read(snap).get('active_fps')
        if fps_raw is None: raise ValueError('Specify --fps explicitly (or run inside a project with project_snapshot.json)')
        fps_val=parse_fps(fps_raw)
        out=Path(x.output).resolve();out.parent.mkdir(parents=True,exist_ok=True)
        run_managed(ROOT/'rigging_engine/blender_bounds.py', [x.asset, x.head_bone or '-', fps_val.as_str(), out, *x.anchor, *(['--primary-root', x.primary_root] if x.primary_root else []), *(v for n in x.extremity for v in ('--extremity', n))], project_dir=out.parent, job_id='measure_rig', executable=settings.blender_exe(), cwd=ROOT);result=read(out)
    print(json.dumps(result,indent=2,ensure_ascii=False));return 0


if __name__=='__main__':
    print('DEPRECATED: Use `python3 production_studio.py world/motion/physics/asset ...` (legacy shim retained until P12).',file=sys.stderr)
    raise SystemExit(main())
