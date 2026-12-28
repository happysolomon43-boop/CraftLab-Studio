"""Evidence-bound control calibration and native Starter Rig placement contracts."""
import math, re
from pathlib import Path
from reference_engine.common import read, write, digest, identifier, finite
from roblox_adapter.characters import starter_library as L
from character_engine.faces import MOODS, VISEMES
from production_engine.workspace import reservation


def require(ok,msg):
    if not ok:raise ValueError(msg)


def unit_quat(q):
    return isinstance(q,list) and len(q)==4 and all(finite(x) for x in q) and abs(sum(x*x for x in q)-1)<1e-4


def control_ok(response):
    return isinstance(response,list) and len(response)==3 and all(finite(x) and .025<=x<=.25 for x in response)


def mesh_ok(response):
    return isinstance(response,list) and len(response)==3 and all(finite(x) and 0<=x<=1 for x in response) and max(response)>1e-5


def extra_controls(report):
    return {k:n for k,n in L.EXTRA.items() if n in report['bones'] and control_ok(report['control_responses'].get(n)) and mesh_ok(report['mesh_responses'].get(n))}


def probe_contract(report,rig,library=None):
    _,r=L.asset('rigs',rig,library)
    require(report.get('schema')=='starter-blender-probe/v1' and report.get('rig')==rig and report.get('source_sha256')==r['sha256'] and report.get('collection')==r['collection'],'Probe is stale or for another rig')
    require(isinstance(report.get('blender'),str) and bool(report['blender']),'Missing Blender version')
    require(report.get('armature')==r['armature_candidate'] and isinstance(report.get('bones'),dict),'Missing armature evidence')
    require(set(L.PRIMARY.values())<=set(report['bones']),'Primary control candidates not found')
    require(isinstance(report.get('fk_switches'),list) and all(isinstance(x,dict) for x in report['fk_switches']),'Missing FK calibration evidence')
    expected=L.switch_controls(rig)
    require(len(report['fk_switches'])==len(expected),'Incomplete FK control evidence')
    for row,(settings,prop,target) in zip(report['fk_switches'],expected):
        require(set(row)=={'bone','property','value','target','tested_influences'} and (row['bone'],row['property'],row['target'])==(settings,prop,target) and settings in report['bones'] and target in report['bones'] and type(row['value']) is int and row['value'] in (0,1) and isinstance(row['tested_influences'],list) and len(row['tested_influences'])==2 and all(finite(x) and 0<=x<=1 for x in row['tested_influences']),'Invalid FK switch evidence')
        v=row['tested_influences'];i=row['value']
        require(v[i]<1e-4 and (v[1-i]>.9 or (prop=='ToeIK' and max(v)<1e-4 and i==0)),'Unverified FK switch')
    require(report.get('unresolved_ik')==[] and report.get('invalid_drivers')==[],'Unresolved IK or invalid drivers')
    b=report['bounds'];require(all(isinstance(b[k],list) and len(b[k])==3 and all(finite(x) for x in b[k]) for k in ('min','max')) and all(a<z for a,z in zip(b['min'],b['max'])),'Invalid evaluated neutral mesh bounds')
    require(isinstance(report.get('visible_meshes'),list) and len(report['visible_meshes'])>0 and len(set(report['visible_meshes']))==len(report['visible_meshes']),'No unique visible meshes')
    require(isinstance(report.get('image_nodes'),list),'Missing material evidence')
    for target in report['image_nodes']:
        require(isinstance(target,dict) and set(target)=={'object','slot','node'} and target['object'] in report['visible_meshes'] and type(target['slot']) is int and target['slot']>=0 and isinstance(target['node'],list) and bool(target['node']) and all(isinstance(x,str) and x for x in target['node']),'Invalid material node evidence')
    responses=report.get('control_responses',{})
    require(isinstance(responses,dict) and all(control_ok(responses.get(n)) for n in L.PRIMARY.values()),'Native primary control rotation response failed')
    mesh_responses=report.get('mesh_responses',{})
    require(isinstance(mesh_responses,dict) and all(mesh_ok(mesh_responses.get(n)) for n in L.PRIMARY.values()),'Primary controls did not visibly move evaluated geometry')
    for name,bone in report['bones'].items():
        require(isinstance(name,str) and unit_quat(bone['axis']) and unit_quat(bone['neutral']),'Invalid bone calibration')
        parent=bone.get('parent');require(parent is None or parent in report['bones'],'Unknown bone parent')
        chain={name}
        while parent is not None:
            require(parent not in chain,'Cyclic source hierarchy');chain.add(parent);parent=report['bones'][parent].get('parent')
        if name in L.PRIMARY.values() and name!=L.PRIMARY['Torso']:require(L.PRIMARY['Torso'] in chain,'Native primary bone does not descend from torso control')
    return report


def prepare_profile(rig,report,review,library=None):
    """Publish only an explicitly reviewed mapping; probe cannot approve itself."""
    probe_contract(report,rig,library)
    require(isinstance(review,dict) and set(review)=={'reviewed','notes','forward_yaw_degrees','face_target','expressions'} and review['reviewed'] is True and isinstance(review['notes'],str) and review['notes'].strip(),'Explicit rig/neutral pose review required')
    yaw=review['forward_yaw_degrees'];require(finite(yaw) and -180<=yaw<=180,'Invalid source-to-native yaw calibration')
    target=review['face_target'];expressions=review['expressions'];require(isinstance(expressions,dict),'Invalid expression map')
    if target is None:require(not expressions,'Face target required for texture swapping')
    else:
        require(isinstance(target,dict) and set(target)=={'object','slot','node'} and target in report['image_nodes'],'Face texture node not present in probe')
        require('neutral' in expressions,'Explicit neutral face required')
    for state,face in expressions.items():
        require(state in MOODS or state in {'viseme:'+v for v in VISEMES if v!='rest'},'Unknown semantic expression state');L.asset('faces',face,library)
    profile={'schema':'starter-control-profile/v1','rig':rig,'probe':report,'review':review,'primary':dict(L.PRIMARY),'extra':extra_controls(report)}
    lib,_=L.manifest(library);out=lib/'profiles'/f'{rig}.json';out.parent.mkdir(exist_ok=True)
    with reservation(out.parent/('.'+rig+'.lock')):
        require(not out.exists(),'Profile already installed; review a new private library version');write(out,profile)
    return profile


def get(rig,library=None):
    lib,_=L.manifest(library);identifier(rig);path=lib/'profiles'/f'{rig}.json'
    require(not path.is_symlink() and not path.parent.is_symlink() and path.is_file(),'Starter rig needs Blender calibration and explicit review: '+rig)
    p=read(path);require(p.get('schema')=='starter-control-profile/v1' and p.get('rig')==rig and p.get('review',{}).get('reviewed') is True and p.get('primary')==L.PRIMARY,'Invalid starter profile')
    probe_contract(p['probe'],rig,lib)
    review=p['review'];require(set(review)=={'reviewed','notes','forward_yaw_degrees','face_target','expressions'} and isinstance(review['notes'],str) and review['notes'].strip() and finite(review['forward_yaw_degrees']) and -180<=review['forward_yaw_degrees']<=180,'Invalid reviewed calibration')
    require(p.get('extra')==extra_controls(p['probe']),'Extra control map changed')
    target=review['face_target'];ex=review['expressions'];require(isinstance(ex,dict) and ((target is None and not ex) or (target in p['probe']['image_nodes'] and 'neutral' in ex)),'Invalid face mapping')
    hashes={'profile':digest(path),'rig':p['probe']['source_sha256']}
    for state,face in ex.items():
        require(state in MOODS or state in {'viseme:'+v for v in VISEMES if v!='rest'},'Invalid expression state');_,r=L.asset('faces',face,lib);hashes[face]=r['sha256']
    return p,hashes


def _close_equal(a, b, tol=1e-3):
    """Compare nested calibration structures with tol for finite numbers and exact match for strings/bools/keys."""
    if isinstance(a, bool) or isinstance(b, bool):
        return a is b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return finite(a) and finite(b) and abs(float(a) - float(b)) <= tol
    if type(a) is not type(b):
        return False
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(_close_equal(a[k], b[k], tol) for k in a)
    if isinstance(a, (list, tuple)):
        return len(a) == len(b) and all(_close_equal(x, y, tol) for x, y in zip(a, b))
    return a == b


def renderer_probe(profile, profile_sha256, blender_version, library=None):
    """Load version-specific evidence tied to the existing calibrated profile."""
    baseline=profile['probe']
    if blender_version==baseline['blender']:
        return baseline
    require(re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+',blender_version) is not None,
            'Unsupported Blender build for the Starter calibration')
    lib,_=L.manifest(library)
    rig=identifier(profile['rig'])
    folder=lib/'blender_profiles'/blender_version
    path=folder/(rig+'.json')
    if not path.is_file():
        import settings
        from blender_runtime import run_managed
        from studio_core.io import write_json_atomic
        exe=settings.blender_exe(required=False)
        probe_script=Path(__file__).resolve().parent/'starter_blender.py'
        if exe and probe_script.is_file() and not any(p.is_symlink() for p in (folder,folder.parent) if p.exists()):
            import tempfile
            folder.mkdir(parents=True,exist_ok=True)
            with tempfile.TemporaryDirectory(dir=folder) as td:
                tmp_out=Path(td)/(rig+'.probe.json')
                try:
                    run_managed(probe_script,[rig,tmp_out],project_dir=folder,job_id=f'starter_probe_{rig}_{blender_version}',executable=exe)
                    if tmp_out.is_file():
                        probed=read(tmp_out)
                        write_json_atomic(path,{'schema':'starter-blender-compatibility/v1','profile_sha256':profile_sha256,'probe':probed})
                except Exception:
                    pass
    require(path.is_file() and not any(p.is_symlink() for p in (path,folder,folder.parent)),
            'No verified Starter calibration for Blender '+blender_version)
    record=read(path)
    require(isinstance(record,dict) and set(record)=={'schema','profile_sha256','probe'}
            and record['schema']=='starter-blender-compatibility/v1'
            and record['profile_sha256']==profile_sha256,'Starter Blender compatibility record is stale')
    probe=probe_contract(record['probe'],rig,lib)
    require(probe['blender']==blender_version and extra_controls(probe)==profile['extra'],
            'Starter Blender control capabilities changed')
    for key in ('bounds','bones','anatomy_evidence','limb_landmarks'):
        require(_close_equal(probe.get(key),baseline.get(key),tol=1e-3),'Starter Blender calibration changed: '+key)
    for key in ('fk_switches','visible_meshes','image_nodes'):
        require(probe.get(key)==baseline.get(key),'Starter Blender calibration changed: '+key)
    for key in ('control_responses','mesh_responses'):
        original=baseline[key]
        measured=probe[key]
        require(measured.keys()==original.keys() and all(
            len(measured[name])==len(values) and all(
                finite(a) and finite(b) and abs(a-b)<=1e-3
                for a,b in zip(measured[name],values))
            for name,values in original.items()),'Starter Blender measured response changed: '+key)
    return probe


def placement(spec,duration,library=None):
    if isinstance(spec,dict) and 'atelier_avatar' in spec:
        from roblox_adapter.characters.atelier import binding
        require({'starter','atelier_avatar'}<=set(spec)<={'starter','atelier_avatar','joint_tracks'},'Atelier identity does not accept separate rig overrides')
        b=binding(spec['atelier_avatar'],library=library);require(b is not None and b['starter']==spec['starter'],'Atelier body does not match identity')
        from roblox_adapter.rigging.anatomy import channels
        profile,_=get(b['starter'],library);available=channels(profile);tracks=spec.get('joint_tracks',{})
        require(isinstance(tracks,dict) and set(tracks)<=set(available),'Unsupported semantic articulation channel')
        controls={available[k]:v for k,v in tracks.items()}
        # Reuse the strict clock/quaternion contract for local rotations.
        placement({'starter':b['starter'],'controls':controls},duration,library)
        return {**b,**({'joint_tracks':tracks,'controls':controls} if 'joint_tracks' in spec else {}),'scale':1.,'bounds_source':'native_proxy_approximate','private_only':True}
    require(isinstance(spec,dict) and set(spec)<={'starter','scale','controls','face_keys'} and 'starter' in spec,'Invalid starter placement')
    p,hashes=get(spec['starter'],library);scale=spec.get('scale',1.)
    require(finite(scale) and .5<=scale<=2,'Starter scale must be .5..2 relative to proxy height')
    controls=spec.get('controls',{});require(isinstance(controls,dict) and set(controls)<=set(p['extra']),'Unknown additional articulated control')
    def key_times(keys):
        require(isinstance(keys,list) and 1<=len(keys)<=20000,'Invalid starter key count');last=-1
        for row in keys:
            require(isinstance(row,list) and len(row)==2 and finite(row[0]) and last<row[0]<=duration+1e-8 and row[0]>=0,'Invalid starter key clock');last=row[0]
        require(keys[0][0]==0,'Starter control/face track must begin at zero')
    for keys in controls.values():
        key_times(keys);require(all(unit_quat(row[1]) for row in keys),'Extra controls require unit quaternions')
    faces=spec.get('face_keys',[])
    if faces:
        key_times(faces);require(p['review']['face_target'] is not None,'Explicit face track requires reviewed texture node')
        for _,face in faces:
            _,r=L.asset('faces',face,library);hashes[face]=r['sha256']
    return {**spec,'scale':scale,'files':hashes,'bounds_source':'native_proxy_approximate','private_only':True}


def select_face(state,expressions,keys,t):
    if keys:
        return next(v for a,v in reversed(keys) if a<=t+1e-8)
    if not expressions:return None
    from character_engine.faces import mood
    facial=state.get('facial') or {};viseme=facial.get('viseme','rest');emotion=facial.get('emotion') or mood(state.get('face') or 'neutral')
    if viseme!='rest':
        # Whole-face swap is not a layered viseme/eye system; require explicit mapping.
        require('viseme:'+viseme in expressions,'Starter face map lacks dialogue viseme '+viseme)
        return expressions['viseme:'+viseme]
    require(emotion in expressions,'Starter face map lacks authored emotion '+emotion)
    return expressions[emotion]


def bind_actor(scene,actor,spec):
    result=placement(spec,scene.duration)
    require(not any(getattr(actor,k,None) for k in ('held','girth_keys','bug_keys')),'Starter proxy held/shape effects require verified rig-specific attachments')
    if 'atelier_avatar' in spec:
        require(spec['atelier_avatar']==actor.avatar and actor.facial_design is not None,'Atelier character identity/portrait mismatch')
    else:
        profile,_=get(spec['starter']);expressions=profile['review']['expressions'];keys=getattr(actor,'facial_keys',[])
        authored=getattr(actor,'face_keys',[])
        require(not ((keys or authored) and not expressions and not spec.get('face_keys')),'Starter facial performance requires a reviewed face mapping')
        if expressions and not spec.get('face_keys'):
            from character_engine.faces import mood
            require(all(k.get('emotion','neutral') in expressions for k in keys),'Missing reviewed authored emotion')
            require(all(mood(face or 'neutral') in expressions for _,face in authored),'Missing reviewed native emotion')
        require(not (spec.get('face_keys') and keys),'Explicit whole-face track conflicts with semantic facial tracks')
        require(all('viseme:'+k['viseme'] in expressions for k in keys if k.get('viseme','rest')!='rest'),'Missing reviewed dialogue viseme mapping')
        require(not (not spec.get('face_keys') and any(face=='talk' for _,face in authored) and 'viseme:a' not in expressions),'Native talk requires reviewed mouth A mapping')
    from roblox_adapter.rigging.contact_craft import tracks_for
    tracks_for(scene,actor,spec)
    from roblox_adapter.rigging.component_dynamics import validate_tracks
    validate_tracks(scene,actor,spec)
    return result


def enable_faces(actors,raw):
    for role,spec in raw.items():
        if not isinstance(spec,dict) or 'starter' not in spec:continue
        require(role in actors,'Starter actor is not placed')
        if 'atelier_avatar' in spec:
            require(actors[role].avatar==spec['atelier_avatar'] and actors[role].facial_design is not None,'Atelier requires its managed layered face')
            continue
        p,_=get(spec['starter'])
        if p['review']['expressions'] and actors[role].facial_design is None:actors[role].facial_design={'auto_blink':False}


def render_report(data,report):
    from roblox_adapter.rigging.contact_craft import validate_report
    validate_report(data,report)
    from roblox_adapter.rigging.component_dynamics import validate_report as validate_dynamics
    validate_dynamics(data,report)
    expected={role:s for role,s in data.get('articulated',{}).items() if 'starter' in s}
    if not expected:return
    actual=report.get('starter_rigs',{});require(set(actual)==set(expected),'Starter renderer evidence missing')
    for role,s in expected.items():
        row=actual[role];require(row.get('rig')==s['starter'] and row.get('files')==s['files'] and row.get('frames')==len(data['frames']) and row.get('ground_samples')==len(data['frames']) and all(finite(row.get(k)) and row[k]>=0 for k in ('maximum_ground_adjustment','maximum_ground_step','maximum_ground_residual')) and row.get('grounding')=='evaluated_mesh_vertical' and row.get('private_only') is True,'Incomplete starter renderer evidence')
        if 'atelier_avatar' in s:
            evidence=data.get('atelier_portraits',{}).get(role)
            require(evidence is not None and row.get('atelier')==s['atelier_avatar'] and row.get('portrait_frames')==len(data['frames']) and row.get('portrait_images')=={k:v['sha256'] for k,v in evidence['images'].items()},'Missing Atelier facial composition evidence')
            require(row.get('appearance_surfaces')==len([k for k in s['files'] if k.startswith('atelier_surfaces/')]) and row.get('components')==s['component_count'] and row.get('geometry_samples')==len(data['frames']),'Missing Atelier appearance or evaluated geometry evidence')
            if 'foundation_edits' in s:
                from rigging_engine.foundation_native import verify_receipts
                verify_receipts(s['foundation_edits'],row.get('foundation_sculpt'))
            if 'starter_fits' in s:
                from rigging_engine.foundation_native import verify_garment_receipts
                verify_garment_receipts(s['starter_fits'],row.get('starter_surface_fits'))
            samples=row.get('geometry',[]);require(row.get('geometry_method')=='evaluated_mesh_world_aabb' and len(samples)==len(data['frames']),'Missing evaluated geometry samples')
            for i,g in enumerate(samples):
                b=g.get('bounds',{});rect=g.get('screen_aabb');require(g.get('frame')==i and type(g.get('visible')) is bool and g['visible']==bool(data['frames'][i]['actors'][role].get('vis',True)) and type(g.get('near_or_behind_camera')) is bool and all(isinstance(b.get(k),list) and len(b[k])==3 and all(finite(v) for v in b[k]) for k in ('min','max')) and all(a<z for a,z in zip(b['min'],b['max'])) and (rect is None or isinstance(rect,list) and len(rect)==4 and all(finite(v) for v in rect) and rect[0]<=rect[2] and rect[1]<=rect[3]),'Invalid evaluated geometry sample')
            require(row.get('screen_behind_camera')==[g['frame'] for g in samples if g['visible'] and g['near_or_behind_camera']] and row.get('screen_out_of_frame')==[g['frame'] for g in samples if g['visible'] and (g['screen_aabb'] is None or g['screen_aabb'][0]<0 or g['screen_aabb'][1]<0 or g['screen_aabb'][2]>1 or g['screen_aabb'][3]>1)],'Inconsistent evaluated framing diagnostics')

