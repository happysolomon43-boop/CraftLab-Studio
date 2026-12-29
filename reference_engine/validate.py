"""Reject incomplete, drifting, or unreviewed reference plans. Run native bake and QC."""
from studio_core import extensions
import math
import copy
from .common import *
from .runtime import load_clip
from .wardrobe import avatar_dir

CAM_OPTS={'at','on','size','height','az','move','amount','drift','roll','fov','side','el','face_y','backing','width','world_az','orbit','orbit_drift','pan','tilt','dolly','decay','follow','lead','start','pose_t','top_y','keys'}
CAM_CHANNELS={'tx','ty','tz','dist','az','el','roll','fov','sx','sy'}
TIMED_KEYS={'at','until','show','hide','appear','loop_at','leave','pose_at'}

def require(ok,msg):
    if not ok: raise ValueError(msg)

def validate(d, bake=True, verify_source=True):
    d=Path(d); m=read(d/'reference.json'); p=read(d/'reference_plan.json')
    require(p.get('schema')=='reference-plan/v1','Wrong plan schema')
    require(p.get('source_sha256')==m['sha256'],'Plan does not match reference')
    if verify_source: require(digest(d/m['reference'])==m['sha256'],'Reference file changed')
    from studio_core.types import parse_fps
    fps_obj = parse_fps(p.get('fps'))
    require(fps_obj == parse_fps(m.get('fps')) and p.get('total_frames')==m['total_frames'],'Timeline changed')
    fps_f = fps_obj.to_float()
    require(len(p['beats'])==len(m['shots']),'Every reference shot must have exactly one beat')
    require(p.get('timeline_review',{}).get('approved') is True and bool(p['timeline_review'].get('notes','').strip()),'Review the overview grid and confirm or correct shot boundaries first')
    validate_asset,consistent=extensions.attrs('character_library','validate_asset','consistent')
    from production_engine import inventory
    sets_fn=inventory.ADAPTER_REGISTRY.get_hook('sets_map')
    known_sets=sets_fn() if callable(sets_fn) else inventory.read_static_dict(B.parent/'roblox_adapter'/'stages'/'setinfo.py','SETS')
    cast=p['cast']; chars=p['characters']
    require(isinstance(cast,dict) and isinstance(chars,dict),'cast and characters must be mappings')
    require(set(cast)==set(chars),'Every cast role needs an appearance/identity record')
    for role,avatar in cast.items():
        identifier(role); avatar_dir(avatar); validate_asset(avatar); c=chars[role]
        require(isinstance(c.get('appearance'),str) and c['appearance'].strip(),f'{role}: describe clothing, hair, accessories and skin')
        require(isinstance(c.get('evidence'),list) and c['evidence'],f'{role}: include reference shot IDs')
        require(all(x in {s['id'] for s in m['shots']} for x in c['evidence']),f'{role}: invalid evidence ID')
        for variant,asset in c.get('wardrobe',{}).items(): identifier(variant); avatar_dir(asset); consistent(avatar,asset)
    from cinematic_engine import config as cine_config
    from cinematic_engine import camera as cine_camera
    cine_config.load_document(d/"cinematic.json", [r["id"] for r in m["shots"]])
    from director_engine.creative.edl import get_policy as editorial_policy
    recut=editorial_policy(d)['reference']=='visual_recut' and (d/'creative_direction.json').is_file()
    from fabrication_engine.displays import validate_plan
    validate_plan(p,{'total_frames':m['total_frames']})
    previous=0
    for b,r in zip(p['beats'],m['shots']):
        sid=r['id']; cine_config.load(Path(d)/'cinematic.json',sid); a,z=r['start_frame'],r['end_frame']; duration=(z-a)/fps_f
        require((b.get('shot_id'),b.get('start_frame'),b.get('end_frame'))==(sid,a,z) and a==previous and z>a,f'{sid}: altered/gapped shot timing')
        previous=z
        require(isinstance(b.get('description'),str) and b['description'].strip(),f'{sid}: no scene description')
        require(b.get('set') in known_sets,f'{sid}: missing or unknown set {b.get("set")}')
        require(b.get('review',{}).get('visual') is True and bool(b['review'].get('notes','').strip()),f'{sid}: visual evidence has not been reviewed')
        require('outfit_assets' not in b,'Reference plans use declared wardrobe variants, not script outfit_assets')
        place=b.get('place',{}); acts=b.get('do',[])
        for role,variant in b.get('wardrobe',{}).items():
            require(role in place and variant in chars[role].get('wardrobe',{}),f'{sid}: undeclared wardrobe variant {role}:{variant}')
        for role,coords in place.items():
            require(role in cast and isinstance(coords,list) and 3<=len(coords)<=4 and all(finite(x) for x in coords),f'{sid}: bad placement {role}')
        for action in acts:
            require(action.get('do')!='sfx',f'{sid}: original audio mode does not add standalone sound effects')
            require(action.get('who') in place,f'{sid}: action actor is not placed: {action.get("who")}')
        def times(obj):
            if isinstance(obj,dict):
                for key,val in obj.items():
                    if key in TIMED_KEYS and not (key=='at' and isinstance(val,list)):
                        # Creature placement uses actor name in its native `at` field.
                        if key=='at' and isinstance(val,str) and val in place: continue
                        require(finite(val) and 0<=val<=duration+1e-8,f'{sid}: {key} must be numeric seconds inside shot, got {val!r}')
                    elif key not in ('review','description','text','keys'): times(val)
            elif isinstance(obj,list):
                for v in obj: times(v)
        times(b)
        require(b.get('shots') and b['shots'][0].get('at')==0,f'{sid}: explicit camera at t=0 required')
        require(recut or len(b['shots'])==1,f'{sid}: one continuous camera per detected shot; preserve the reference cut clock')
        last_cut=-1
        for sh in b['shots']:
            require(finite(sh['at']) and last_cut<sh['at']<duration and abs(sh['at']*fps_f-round(sh['at']*fps_f))<1e-6 if recut else True,f'{sid}: invalid visual recut frame')
            last_cut=sh['at']
            require(set(sh)<=CAM_OPTS,f'{sid}: unknown camera keys {set(sh)-CAM_OPTS}')
            def target_ok(t):
                return (isinstance(t,str) and (t in place or t.startswith('prop:'))) or (isinstance(t,dict) and all(isinstance(t.get(k),list) and len(t[k])==3 and all(finite(x) for x in t[k]) for k in ('pos','size')) and all(x>0 for x in t['size']))
            on=sh.get('on'); require(all(target_ok(x) for x in on) if isinstance(on,list) and on else target_ok(on),f'{sid}: invalid camera target')
            if 'keys' in sh:
                k=sh['keys']; require(k and k[0].get('at')==0 and set(k[0]['values'])==CAM_CHANNELS,f'{sid}: first camera key needs all ten camera channels')
                last=-1
                for key in k:
                    require(finite(key['at']) and last<key['at']<=duration+1e-8,f'{sid}: invalid camera key time'); last=key['at']
                    require(set(key['values'])<=CAM_CHANNELS and all(finite(x) for x in key['values'].values()),f'{sid}: invalid camera key values')
                    if 'dist' in key['values']: require(key['values']['dist']>0,f'{sid}: camera distance must be positive')
                    if 'fov' in key['values']: require(5<=key['values']['fov']<=150,f'{sid}: invalid FOV')
        for key in b.get('actor_keys',[]):
            require(key['who'] in place and finite(key['at']) and 0<=key['at']<=duration+1e-8,f'{sid}: invalid actor key')
            ch_fn=inventory.ADAPTER_REGISTRY.get_hook('anim_channels')
            if callable(ch_fn):
                channels=ch_fn()
                require(set(key['values'])<=channels and all(finite(x) for x in key['values'].values()),f'{sid}: invalid actor channels')
            else:
                require(all(isinstance(k,str) and '.' in k for k in key['values']) and all(finite(x) for x in key['values'].values()),f'{sid}: invalid actor channels')
        for group_key in ('actors','props','creatures'):
            raw_group=b.get(group_key,[])
            if not isinstance(raw_group,list):
                continue
            for entity in raw_group:
                if isinstance(entity,dict) and entity.get('reference_path'):
                    last=-1
                    for key in entity['reference_path']:
                        require(isinstance(key,list) and len(key) in (6,7) and all(finite(x) for x in key) and last<key[0]<=duration+1e-8,f'{sid}: invalid reference path')
                        last=key[0]
                    require(entity['reference_path'][0][0]==0,f'{sid}: reference path needs t=0')
        # Transitions remain explicit rather than claiming inferred 3D data or fabricating a new cut.
        transition=r['source'].get('transition_in','cut')
        if transition not in ('start','cut','jump'):
            require(recut or b.get('transition_policy') in ('hard_cut_approximation','fade_black','fade_white'),f'{sid}: choose an explicit transition treatment for {transition}')
    require(previous==m['total_frames'],'Timeline does not cover reference')
    for c in p.get('captions',[]):
        require(isinstance(c,list) and len(c)==4 and finite(c[0]) and finite(c[1]) and 0<=c[0]<c[1]<=m['total_frames']/fps_f+1e-8 and isinstance(c[2],str) and c[3] in ('word','title'), 'Invalid caption timing/text/style')
    qc=[]
    if bake:
        fps,segs,frames_of,build=load_clip(d)
        import shot_check
        for i,(n,t0,t1,_,_) in enumerate(segs):
            s=build(i); expected=frames_of(t0,t1)[1]-frames_of(t0,t1)[0]
            data=s.bake(fps)
            require(len(data['frames'])==expected,f'{n}: native bake frame count mismatch')
            cfg=cine_config.load(d/'cinematic.json',p['beats'][i]['shot_id'])
            if not cine_config.legacy(cfg):
                rw,rh=map(int,cine_config.production_resolution(cfg,'final').split('x'))
                cf=cine_camera.prepare(data['frames'],cfg['camera']); cine_camera.framing(cf,cfg['camera'],rw/rh); cine_camera.focus(cf,cfg['camera'])
                from look_engine.lighting import sample_light_track
                for light in cfg['lighting']['lights']: sample_light_track(light,len(cf))
            require((recut or len(s.cuts)==1) and abs(s.cuts[0][0])<1e-8,f'{n}: native camera clock mismatch')
            qc_scene=copy.copy(s);qc_scene.props=data['props']
            messages=list(data.get('motion_report',{}).get('issues',[]))+list(data.get('physics_report',{}).get('issues',[]))+[f'COLLISION {a} + {b} at {t:.2f}s ({ov:.2f} studs)' for t,a,b,ov in s.collisions()]+shot_check.check(qc_scene)
            for message in messages:
                # Deliberate rear-view/collision composition requires evidence and an exact message acknowledgement.
                waiver=p['beats'][i].get('qc_waivers',{}).get(message,'')
                qc.append(dict(shot_id=p['beats'][i]['shot_id'],message=message,waiver=waiver))
    result=dict(plan_sha256=digest(d/'reference_plan.json'),baked=bake,shots=len(m['shots']),frames=m['total_frames'],issues=qc,
                passed=not any(not q['waiver'].strip() for q in qc))
    write(d/'validation.json',result)
    require(result['passed'],f'Native staging QC flagged {sum(not q["waiver"].strip() for q in qc)} issues; inspect validation.json, fix or explicitly justify deliberate framing.')
    return result
