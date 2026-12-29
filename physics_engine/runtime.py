"""Strict opt-in scene binding and deterministic physics bake, shared by both production paths."""
from studio_core import extensions
import copy,math
from reference_engine.common import ROOT,read
from vfx_engine.caches import resolve_scene_effect
from vfx_engine.recipe import scene_effect
from . import secondary,rigid,assets,collisions
from .metric import STANDARD_GRAVITY

def need(ok,msg):
    if not ok:raise ValueError('Physics: '+msg)
def number(v,a,b):return type(v) in (int,float) and math.isfinite(v) and a<=v<=b
def vec(v,n=3,a=-10000,b=10000):return isinstance(v,(list,tuple)) and len(v)==n and all(number(x,a,b) for x in v)
def fields(r,allowed,required=()):need(isinstance(r,dict) and set(r)<=set(allowed.split()) and set(required)<=set(r),'unknown/missing fields '+str(r))
def window(r,d):
    a,b=r.get('at',0.),r.get('until',d);need(number(a,0,d) and number(b,0,d+1e-8) and a<b,'invalid scene-local time interval');return a,b

KEYS=('vfx','wind','secondary','rigid','assets','collisions','cloth','rotating','mesh_caches')
MAX_EFFECTS=16

def validate(raw,d):
    need(not (isinstance(raw,dict) and 'effects' in raw),'physics.effects was removed: describe picture effects as physics.vfx entries (vfx-brief/v1) and air movement as physics.wind')
    fields(raw,' '.join(KEYS));out={k:[] for k in KEYS}
    for k in raw:need(isinstance(raw[k],list) and len(raw[k])<=64,k+' must be a bounded list')
    need(len(raw.get('vfx',[]))<=MAX_EFFECTS,f'at most {MAX_EFFECTS} effects in one beat')
    for r in raw.get('vfx',[]):
        entry=scene_effect(r);name=entry['brief']['id']
        need(all(x['brief']['id']!=name for x in out['vfx']),'duplicate effect instance '+name);out['vfx'].append(entry)
    for r in raw.get('wind',[]):
        fields(r,'at until wind fade_in fade_out intensity',('wind',));a,b=window(r,d);span=b-a
        w=dict(at=a,until=b,wind=r['wind'],fade_in=r.get('fade_in',0.),fade_out=r.get('fade_out',0.),intensity=r.get('intensity',1.))
        need(vec(w['wind'],a=-30,b=30),'wind is [x, y, z] within 30');need(number(w['intensity'],0,1),'wind intensity is 0..1')
        need(number(w['fade_in'],0,span) and number(w['fade_out'],0,span) and w['fade_in']+w['fade_out']<=span+1e-8,'invalid wind fade')
        out['wind'].append(w)
    need(not out['wind'] or bool(raw.get('secondary')),'wind moves secondary tracks only; add a track or remove the wind')
    seen=set()
    for r in raw.get('secondary',[]):
        fields(r,'actor component at until stiffness damping amplitude response wind anchor fade_in fade_out',('actor','component'));a,b=window(r,d);key=(r['actor'],r['component']);need(all(isinstance(x,str) and x for x in key) and key not in seen,'duplicate/invalid secondary component');seen.add(key)
        s=dict(actor=key[0],component=key[1],at=a,until=b,stiffness=r.get('stiffness',70.),damping=r.get('damping',12.),amplitude=r.get('amplitude',.22),response=r.get('response',1.),wind=r.get('wind',[0,0,0]),anchor=r.get('anchor',.2),fade_in=r.get('fade_in',min(.1,(b-a)/4)),fade_out=r.get('fade_out',min(.1,(b-a)/4)));need(number(s['fade_in'],0,b-a) and number(s['fade_out'],0,b-a) and s['fade_in']+s['fade_out']<=b-a+1e-8,'invalid secondary fade');need(number(s['stiffness'],1,400) and number(s['damping'],.1,80) and number(s['amplitude'],0,1.5) and number(s['response'],0,4) and number(s['anchor'],0,.95) and vec(s['wind'],a=-10,b=10),'invalid secondary dynamics');out['secondary'].append(s)
    seen=set()
    for r in raw.get('rigid',[]):
        fields(r,'prop at velocity gravity restitution friction floor bounds',('prop','at'));name=r['prop'];need(isinstance(name,str) and name and name not in seen,'duplicate rigid prop');seen.add(name)
        s=dict(prop=name,at=r['at'],velocity=r.get('velocity',[0,0,0]),gravity=r.get('gravity',STANDARD_GRAVITY),restitution=r.get('restitution',.25),friction=r.get('friction',.45),floor=r.get('floor',0.),bounds=r.get('bounds'));need(number(s['at'],0,d) and s['at']<d and vec(s['velocity'],a=-100,b=100) and number(s['gravity'],0,100) and number(s['restitution'],0,1) and number(s['friction'],0,1) and number(s['floor'],-1000,1000),'invalid rigid options');q=s['bounds'];need(q is None or (vec(q,4) and q[0]<q[2] and q[1]<q[3]),'invalid wall bounds');out['rigid'].append(s)
    seen=set()
    for r in raw.get('assets',[]):
        fields(r,'asset name pos yaw scale color',('asset','name','pos'));need(isinstance(r['name'],str) and r['name'] and r['name'] not in seen,'duplicate asset placement');seen.add(r['name']);dpath,m=assets.get(r['asset']);s=dict(asset=r['asset'],name=r['name'],pos=r['pos'],yaw=r.get('yaw',0.),scale=r.get('scale',1.),color=r.get('color',[.55,.55,.55]));need(vec(s['pos']) and number(s['yaw'],-3600,3600) and number(s['scale'],.001,100) and vec(s['color'],a=0,b=1),'invalid asset placement');out['assets'].append(s)
    occupied={x['prop'] for x in out['rigid']}
    for group in raw.get('collisions',[]):
        fields(group,'bodies gravity floor restitution friction',('bodies',))
        bodies=group['bodies'];need(isinstance(bodies,list) and 2<=len(bodies)<=32,'collision group needs 2..32 bodies')
        for body in bodies:
            fields(body,'prop radius mass velocity',('prop','radius','mass','velocity'))
            need(isinstance(body['prop'],str) and body['prop'] not in occupied and number(body['radius'],.05,20) and number(body['mass'],.001,10000) and vec(body['velocity'],a=-100,b=100),'invalid or conflicting collision body');occupied.add(body['prop'])
        for k,default,lo,hi in [('gravity',STANDARD_GRAVITY,0,100),('floor',0,-1000,1000),('restitution',.4,0,1),('friction',.2,0,1)]:need(number(group.get(k,default),lo,hi),'invalid collision '+k)
        out['collisions'].append(copy.deepcopy(group))
    for group in raw.get('rotating',[]):
        fields(group,'bodies gravity floor restitution friction static_meshes',('bodies',));bodies=group['bodies'];need(isinstance(bodies,list) and 1<=len(bodies)<=32,'rotating group needs 1..32 bodies')
        for body in bodies:
            fields(body,'prop radius mass velocity angular_velocity',('prop','radius','mass','velocity'))
            need(isinstance(body['prop'],str) and body['prop'] not in occupied and number(body['radius'],.05,20) and number(body['mass'],.001,10000) and vec(body['velocity'],a=-100,b=100) and vec(body.get('angular_velocity',[0,0,0]),a=-100,b=100),'invalid or conflicting rotating body');occupied.add(body['prop'])
        for k,default,lo,hi in [('gravity',STANDARD_GRAVITY,0,100),('floor',0,-1000,1000),('restitution',.3,0,1),('friction',.35,0,1)]:need(number(group.get(k,default),lo,hi),'invalid rotating '+k)
        out['rotating'].append(copy.deepcopy(group))
    cache_names=set()
    for c in raw.get('mesh_caches',[]):
        fields(c,'name asset pos scale yaw color roughness transmission ior smooth start_frame',('name','asset'))
        from reference_engine.common import identifier
        identifier(c['name']);identifier(c['asset']);need(c['name'] not in cache_names,'duplicate simulation cache name');cache_names.add(c['name'])
        entry={**c,'pos':c.get('pos',[0,0,0]),'scale':c.get('scale',1.),'yaw':c.get('yaw',0.),'color':c.get('color',[.55,.65,.8]),'roughness':c.get('roughness',.45)}
        need(vec(entry['pos']) and number(entry['scale'],.001,100) and number(entry['yaw'],-3600,3600) and vec(entry['color'],a=0,b=1) and number(entry['roughness'],0,1),'invalid simulation placement');need(number(entry.get('transmission',0),0,1) and number(entry.get('ior',1.45),1,3) and type(entry.get('smooth',False)) is bool,'invalid simulation material');need(type(entry.get('start_frame',0)) is int and 0<=entry.get('start_frame',0)<3600,'invalid simulation source frame');out['mesh_caches'].append(entry)
    cloth_names=set()
    for c in raw.get('cloth',[]):
        fields(c,'name origin size rows cols gravity damping floor wind stiffness pin spheres color self_collision_distance mesh_colliders root_keys cadence initial_state',('name','origin','size'))
        from reference_engine.common import identifier
        identifier(c['name']);need(c['name'] not in cloth_names,'duplicate cloth name');cloth_names.add(c['name'])
        need(vec(c.get('color',[.6,.2,.15]),a=0,b=1),'invalid cloth color');out['cloth'].append(copy.deepcopy(c))
    return out

def bind(scene,raw):
    need(not hasattr(scene,'physics_data'),'scene already has physics')
    cfg=validate(raw,scene.duration);names={p.get('name') for p in scene.props};new=[]
    for a in cfg['assets']:
        need(a['name'] not in names,'premium placement name collides with native prop');names.add(a['name']);new.append(assets.placement(a['asset'],a['name'],a['pos'],a['yaw'],a['scale'],a['color']))
    scene.props.extend(new);scene.physics_data=cfg

def bake(scene,frames,props,fps):
    cfg=scene.physics_data;props=copy.deepcopy(props);report={'vfx':[],'secondary':[],'rigid':[],'assets':[],'issues':[],'passed':True};out={'vfx':copy.deepcopy(cfg['vfx']),'wind':copy.deepcopy(cfg['wind']),'secondary':[],'assets':copy.deepcopy(cfg['assets'])};actors={a.name:a for a in scene.actors};names={p.get('name') for p in props if p.get('name')}
    for entry in out['vfx']:
        _,_,record=resolve_scene_effect(ROOT,entry,fps);first=record['segment_start_frame']
        need(record['start_frame']<first+len(frames) and record['end_frame']>first,'effect has no rendered frame: '+record['id'])
        report['vfx'].append(record)
    for w in out['wind']:need(any(w['at']<=i/fps<w['until'] for i in range(len(frames))),'wind has no rendered frame')
    for a in out['assets']:
        _,m=assets.get(a['asset']);report['assets'].append({'asset':a['asset'],'name':a['name'],'files':m['files']})
    for s in cfg['secondary']:
        if 'atelier_avatar' in getattr(scene,'articulated',{}).get(s['actor'],{}):
            validate_tracks=extensions.attrs('component_dynamics','validate_tracks')
            validate_tracks(scene,actors[s['actor']],scene.articulated[s['actor']])
            need(any(s['at']<=i/fps<s['until'] for i in range(len(frames))),'secondary track has no rendered frame')
            out.setdefault('atelier_secondary',[]).append(copy.deepcopy(s));report.setdefault('pending_evaluated_secondary',[]).append({'actor':s['actor'],'component':s['component']});continue
        need(s['actor'] in actors,'unknown secondary actor '+s['actor']);av=actors[s['actor']].avatar;f=ROOT/'assets'/'avatars_classic'/av/'avatar.json';need(f.is_file(),'secondary requires classic avatar geometry');data=read(f);matches=[x for x in data['accessories'] if str(x['id'])==s['component']];need(len(matches)==1,'unknown/ambiguous accessory ID '+s['component']);g=matches[0];need(g.get('category') in ('hair','clothing'),'secondary only supports managed hair/clothing components');part=g['part'];samples=secondary.spring_track(frames,s['actor'],part,fps,s,cfg['wind'])
        # All shape keys use the same pinned-weight field. Guard only newly introduced parent-part AABB penetrations.
        import numpy as np
        conv=lambda vs:np.asarray(vs,dtype=float)[:,[0,2,1]]*[1,-1,1]
        verts=conv(g['verts']);pv=conv(data['parts'][part]['verts']);lo,hi=pv.min(axis=0)+.025,pv.max(axis=0)-.025;rest_inside=((verts>lo)&(verts<hi)).all(axis=1);reduced=0;weights=np.asarray(secondary.guarded_weights(verts,(lo,hi),s['anchor'],s['amplitude']))
        for pair in samples:
            original=pair[:]
            for _ in range(10):
                moved=verts+weights[:,None]*[pair[0],pair[1],0.]
                if not np.any(((moved>lo)&(moved<hi)).all(axis=1)&~rest_inside):break
                pair[:]=[x*.5 for x in pair]
            else:pair[:]=[0.,0.]
            if original!=pair:reduced+=1
        need(any(s['at']<=i/fps<s['until'] for i in range(len(frames))),'secondary track has no rendered frame');out['secondary'].append({'actor':s['actor'],'component':s['component'],'anchor':s['anchor'],'weights':weights.tolist(),'samples':samples});report['secondary'].append({'actor':s['actor'],'component':s['component'],'frames':len(samples),'reduced_frames':reduced,'max_displacement':max((math.hypot(*x) for x in samples),default=0.)*float(weights.max()),'movable_vertices':int(np.count_nonzero(weights))})
    for s in cfg['rigid']:
        matching=[p for p in props if p.get('name')==s['prop']];need(len(matching)==1,'unknown or ambiguous rigid prop '+s['prop']);p=matching[0];need(assets.supports(p,'rigid_translation'),'rigid physics requires a compatible named prop');need(not p.get('orientation_path'),'rigid translation requires upright prop; hand-oriented release not supported');start=math.ceil(s['at']*fps-1e-8);need(start<len(frames),'rigid release has no rendered frame')
        from motion_engine.timeline import path_transform
        # An attachment can precede physics, never overlap; other authored paths must stop at release.
        md=getattr(scene,'motion_data',({}, {}, [], [], []));attachment=next((x for x in md[3] if x['prop']==s['prop']),None);
        need(not any(isinstance(c.get('target'),dict) and c['target'].get('prop')==s['prop'] and c['until']>s['at'] for c in md[2]+[g for a in scene.actors if getattr(a,'performance',None) for g in a.performance.gazes]), 'motion contact/gaze targets prop after physics release; author independent trajectory');need(attachment is None or attachment['until']<=s['at']+1e-8,'physics overlaps hand attachment');need(attachment is not None or not any(k[0]>s['at']+1e-8 for k in p.get('path',[])),'physics conflicts with later authored prop keys');keys=[]
        for i in range(start):
            pos,yaw,scale,pitch=path_transform(p,i/fps);keys.append([i/fps,*map(float,pos[:2]),float(yaw),float(pos[2]),float(pitch),float(scale)])
        pos,yaw,scale,pitch=path_transform(p,start/fps);need(abs(pitch)<1e-6,'rigid prop must be upright');points,hits=rigid.simulate(pos,s['velocity'],len(frames)-start,fps,s['gravity'],s['restitution'],s['friction'],s['floor'],s['bounds']);keys.extend([[(start+i)/fps,x,y,float(yaw),z,0.,float(scale)] for i,(x,y,z) in enumerate(points)]);p['path']=keys;report['rigid'].append({'prop':s['prop'],'start_frame':start,'frames':len(points),'impacts':hits,'final_position':points[-1]})
    if cfg['collisions']:
        report['collisions']=[]
        for group in cfg['collisions']:
            bodies=[];matched=[]
            md=getattr(scene,'motion_data',({}, {}, [], [], []))
            for b in group['bodies']:
                matches=[p for p in props if p.get('name')==b['prop']]
                need(len(matches)==1 and assets.supports(matches[0],'spherical_collision'),'collision requires compatible named prop')
                p=matches[0];need(not p.get('path') and not p.get('orientation_path') and not any(x['prop']==b['prop'] for x in md[3]),'collision conflicts with authored motion/attachment')
                need(not any(isinstance(c.get('target'),dict) and c['target'].get('prop')==b['prop'] for c in md[2]+[g for a in scene.actors if getattr(a,'performance',None) for g in a.performance.gazes]),'collision target requires independent contact trajectory')
                matched.append(p);bodies.append({**b,'pos':[p['pos'][0],p['pos'][1],p['pos'][2]+b['radius']]})
            samples,stats=collisions.simulate(bodies,len(frames),fps,**{k:v for k,v in group.items() if k!='bodies'})
            for j,(p,b) in enumerate(zip(matched,bodies)):
                p['path']=[[i/fps,xyz[j][0],xyz[j][1],p.get('yaw',0),xyz[j][2]-b['radius'],0,p.get('scale',1)] for i,xyz in enumerate(samples)]
            report['collisions'].append({**stats,'props':[b['prop'] for b in bodies]})
    if cfg.get('rotating'):
        from .rotating import simulate
        from scipy.spatial.transform import Rotation
        report['rotating']=[]
        for group in cfg['rotating']:
            bodies=[];matched=[];md=getattr(scene,'motion_data',({}, {}, [], [], []))
            for b in group['bodies']:
                matches=[p for p in props if p.get('name')==b['prop']];need(len(matches)==1 and assets.supports(matches[0],'spherical_rotation'),'rotation requires compatible named prop')
                p=matches[0];need(not p.get('path') and not p.get('orientation_path') and not any(x['prop']==b['prop'] for x in md[3]),'rotation conflicts with authored motion/attachment')
                need(not any(isinstance(c.get('target'),dict) and c['target'].get('prop')==b['prop'] for c in md[2]+[g for a in scene.actors if getattr(a,'performance',None) for g in a.performance.gazes]),'rotating target requires independent contact trajectory')
                matched.append(p);bodies.append({**b,'pos':[p['pos'][0],p['pos'][1],p['pos'][2]+b['radius']],'yaw':p.get('yaw',0)})
            samples,stats=simulate(bodies,len(frames),fps,**{k:v for k,v in group.items() if k!='bodies'})
            for j,(p,b) in enumerate(zip(matched,bodies)):
                p['path']=[];p['orientation_path']=[]
                for i,sample in enumerate(samples):
                    q=sample['quaternions'][j];offset=Rotation.from_quat(q[1:]+q[:1]).apply([0,0,-b['radius']]);pos=[float(x+y) for x,y in zip(sample['centers'][j],offset)];p['path'].append([i/fps,pos[0],pos[1],0,pos[2],0,p.get('scale',1)]);p['orientation_path'].append([i/fps,*q])
            report['rotating'].append({**stats,'props':[b['prop'] for b in bodies]})
    if cfg.get('cloth'):
        from .cloth import simulate
        out['cloth']=[];report['cloth']=[]
        for c in cfg['cloth']:
            baked=simulate(c,len(frames),fps);out['cloth'].append({'name':c['name'],'color':c.get('color',[.6,.2,.15]),'vertices':baked['vertices'],'faces':baked['faces']});report['cloth'].append({'name':c['name'],'max_relative_constraint_error':baked['max_relative_constraint_error'],'limits':baked['limits']})
    if cfg.get('mesh_caches'):
        need(not ({c['name'] for c in cfg['mesh_caches']} & (names | {a.name for a in scene.actors} | {c['name'] for c in cfg.get('cloth',[])})), 'simulation cache name collides with actor, prop or cloth')
        from .mesh_cache import compile_entry
        out['mesh_caches']=[compile_entry(c,len(frames),fps) for c in cfg['mesh_caches']];report['mesh_caches']=[{'name':c['name'],'asset':c['asset'],'frames':c['frame_count'],'manifest_sha256':c['manifest_sha256']} for c in out['mesh_caches']]
    return props,out,report
