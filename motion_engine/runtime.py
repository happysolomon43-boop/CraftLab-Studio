"""Strict opt-in performance schema and native scene binding."""
import math,copy
import numpy as np
from . import clips,kinematics as kin,dog,dialogue


def check(ok,msg):
    if not ok:raise ValueError('Motion: '+msg)
def num(x,lo=-1e6,hi=1e6):return type(x) in (int,float) and math.isfinite(x) and lo<=x<=hi
def vec(x):return isinstance(x,(list,tuple)) and len(x)==3 and all(num(v) for v in x)
def fields(obj,allowed,required=()):
    check(isinstance(obj,dict) and set(obj)<=set(allowed.split()) and set(required)<=set(obj),'unknown/missing fields: '+str(obj))
def time(v,at,duration):
    check(num(v,0,duration+1/30+1e-8) or (isinstance(v,str) and v.startswith('w')),'bad time '+str(v))
    t=at(v);check(num(t,0,duration+1e-8),'time outside beat: '+str(v));return t

def window(raw,at,duration):
    a,b=time(raw['at'],at,duration),time(raw['until'],at,duration);check(a<b,'empty interval')
    span=b-a;fi,fo=raw.get('fade_in',min(.12,span/4)),raw.get('fade_out',min(.12,span/4));w=raw.get('weight',1.)
    check(num(fi,0,span) and num(fo,0,span) and fi+fo<=span+1e-8 and num(w,0,1),'invalid blend envelope')
    return dict(at=a,until=b,fade_in=fi,fade_out=fo,weight=w)

def expanded(p):
    a=kin.api();check(isinstance(p,dict) and p,'empty pose');r={}
    for k,v in p.items():
        check(isinstance(k,str) and '.' in k,'invalid channel')
        try:e=a._expand({k:v})
        except Exception as ex:raise ValueError('Motion: invalid pose '+str(p)) from ex
        for kk,vv in e.items():
            check(kk in a.ALL and num(vv,-720,720) and kk not in r,'bad/duplicate channel '+kk)
            if kk=='root.ground':check(0<=vv<=1,'root.ground outside 0..1')
            r[kk]=float(vv)
    return r

def prepare_clip(raw,at,dur):
    fields(raw,'actor clip keys at until weight fade_in fade_out cycles loop mode interpolation priority',('actor','at','until'))
    check(('clip' in raw)!=('keys' in raw),'choose named clip or custom keys')
    t=window(raw,at,dur);mode=raw.get('mode','override');cycles=raw.get('cycles',1);loop=raw.get('loop',False);interp=raw.get('interpolation','smooth');priority=raw.get('priority',0)
    check(mode in ('override','additive') and num(cycles,.01,100) and type(loop) is bool and interp in ('smooth','linear') and type(priority) is int and -100<=priority<=100,'bad clip options')
    check(loop or cycles==1,'cycles != 1 requires loop')
    if 'clip' in raw:
        check(raw['clip'] in clips.LIBRARY,'unknown clip');keys=clips.LIBRARY[raw['clip']]
    else:
        check(isinstance(raw['keys'],list) and len(raw['keys'])>=2,'custom clip needs two keys');keys=[]
        for k in raw['keys']:fields(k,'u pose',('u','pose'));keys.append((k['u'],k['pose']))
    out=[];last=-1;channels=None
    for u,p in keys:
        check(num(u,0,1) and u>last,'clip key times not increasing');last=u;p=expanded(p)
        check(channels is None or set(p)==channels,'all clip poses must have the same channels');channels=set(p)
        check(mode!='additive' or 'root.ground' not in p,'ground cannot be additive');out.append((u,p))
    check(out[0][0]==0 and out[-1][0]==1,'clip requires normalized endpoints 0 and 1')
    if loop:check(out[0][1]==out[-1][1],'loop needs matching endpoints')
    return {**t,'keys':out,'mode':mode,'cycles':cycles,'loop':loop,'interpolation':interp,'priority':priority,'actor':raw['actor']}

def target_ok(v,actors,props,at=lambda t:t,dur=0.):
    if vec(v):return list(v)
    if isinstance(v,dict) and 'keys' in v:
        fields(v,'keys interpolation',('keys',));interp=v.get('interpolation','linear');check(interp in ('linear','smooth'),'unknown target interpolation')
        check(isinstance(v['keys'],list) and v['keys'],'empty target trajectory');keys=[];last=-1
        for k in v['keys']:
            fields(k,'at pos',('at','pos'));tt=time(k['at'],at,dur);check(tt>last and vec(k['pos']),'invalid target trajectory');last=tt;keys.append({'at':tt,'pos':list(k['pos'])})
        return {'keys':keys,'interpolation':interp}
    fields(v,'actor prop point offset local_offset anchor',())
    check(('actor' in v)!=('prop' in v) and vec(v.get('offset',[0,0,0])),'target needs one actor or prop and optional world offset')
    if 'actor' in v:check(v['actor'] in actors and v.get('point','head') in ('head','root',*kin.LIMBS) and 'local_offset' not in v and 'anchor' not in v,'unknown actor target or landmark')
    else:check(v['prop'] in props and 'point' not in v and vec(v.get('local_offset',[0,0,0])),'unknown prop target or invalid local offset')
    result=copy.deepcopy(v)
    if 'anchor' in result:
        from physics_engine.assets import anchor
        check('local_offset' not in result,'choose named anchor or local offset')
        check(isinstance(result['anchor'],str),'invalid asset anchor')
        result['local_offset']=anchor(props[result['prop']],result.pop('anchor'))
    return result

def path_transform(prop,t):
    ks=prop.get('path') or []
    if not ks:return np.asarray(prop['pos'],dtype=float),prop.get('yaw',0.),prop.get('scale',1.),0.
    def point(k):return np.array([k[1],k[2],k[4] if len(k)>4 else prop['pos'][2],k[3],k[6] if len(k)>6 else prop.get('scale',1.),k[5] if len(k)>5 else 0.])
    if t<=ks[0][0]:q=point(ks[0])
    elif t>=ks[-1][0]:q=point(ks[-1])
    else:
        for a,b in zip(ks,ks[1:]):
            if t<=b[0]:q=point(a)+(point(b)-point(a))*(t-a[0])/max(1e-9,b[0]-a[0]);break
    return q[:3],q[3],q[4],q[5]

def path_position(prop,t):return path_transform(prop,t)[0]

def target_pos(v,t,actors,props):
    if vec(v):return np.array(v,dtype=float)
    if 'keys' in v:
        ks=v['keys']
        if t<=ks[0]['at']:return np.array(ks[0]['pos'],dtype=float)
        for a,b in zip(ks,ks[1:]):
            if t<=b['at']:
                f=(t-a['at'])/(b['at']-a['at']);f=clips.smooth(f) if v['interpolation']=='smooth' else f
                return np.array(a['pos'],dtype=float)*(1-f)+np.array(b['pos'],dtype=float)*f
        return np.array(ks[-1]['pos'],dtype=float)
    if 'actor' in v:
        a=actors[v['actor']];p=a.base_sample(t);p=a.performance.motion(a,t,p) if a.performance else p;w=a.world_from_pose(p);pt=v.get('point','head')
        if pt in kin.LIMBS:r=kin.endpoint(a,p,pt)
        elif pt=='root':r=np.array(w['loc'])
        else:
            _,h=kin.api().body_points(w['eul'],a.body_model);r=np.asarray(w['loc'])+np.asarray(kin.api()._rz(w['yaw']))@h
    else:
        r,yaw,scale,pitch=path_transform(props[v['prop']],t)
        M=kin.api().euler_matrix((math.radians(pitch),0.,math.radians(yaw)))
        r=r+np.asarray(M)@np.asarray(v.get('local_offset',[0,0,0]))*scale
    return r+np.asarray(v.get('offset',[0,0,0]))

class Performance:
    def __init__(self,tracks,contacts,gazes,actors,props):
        self.tracks=tracks;self.contacts=contacts;self.gazes=gazes;self.actors=actors;self.props=props
    def motion(self,a,t,p):
        p=dict(p)
        for tr in self.tracks:
            v,w=clips.clip_sample(tr,t)
            for k,q in v.items():
                if tr['mode']=='additive':p[k]+=q*w
                elif k.split('.')[0]!='root' or k=='root.yaw':p[k]=kin.blend_angle(p[k],q,w)
                else:p[k]+=(q-p[k])*w
        p['root.ground']=max(0.,min(1.,p['root.ground']))
        return p
    def apply(self,a,t,p):
        p=self.motion(a,t,p)
        active=[]
        for tr in self.contacts:
            w=clips.weight(t,tr['at'],tr['until'],tr['fade_in'],tr['fade_out'])*tr['weight']
            if w:active.append((tr,w,target_pos(tr['target'],t,self.actors,self.props)))
        # Fixed R6 feet can be root-corrected within a strict budget. Do not move authored clock.
        corrections=[]
        for tr,w,target in active:
            if tr['root_shift']:
                err=target-kin.endpoint(a,p,tr['limb']);err[2]=0.
                length=np.linalg.norm(err);max_shift=tr['root_shift'];corrections.append(err*min(1.,max_shift/max(length,1e-9))*w)
        if corrections:
            x,y,_=np.mean(corrections,axis=0);p['root.x']+=float(x);p['root.y']+=float(y)
        # Aim once; sequential constraints are checked on the final pose, not presumed exact.
        for tr,w,target in active:
            p=kin.aim(a,p,tr['limb'],target,w,tr['limit'])
            for key,(lo,hi) in tr['joint_limits'].items():
                ch=kin.LIMBS[tr['limb']][1]+'.'+key;v=p[ch];equiv=[v+360*n for n in (-2,-1,0,1,2)];closest=min(equiv,key=lambda q:abs(q-float(np.clip(q,lo,hi))));p[ch]=kin.blend_angle(v,float(np.clip(closest,lo,hi)),w)
        for tr in self.gazes:
            w=clips.weight(t,tr['at'],tr['until'],tr['fade_in'],tr['fade_out'])*tr['weight']
            if w:p=kin.gaze(a,p,target_pos(tr['target'],t,self.actors,self.props),w,tr['turn_limit'],tr['nod_limit'])
        return p


def bind(scene,raw,at=lambda t:t):
    if raw is None:return
    fields(raw,'tracks contacts gaze attachments animals dialogue',())
    dur=scene.duration;actors={a.name:a for a in scene.actors};props={}
    for k in raw:check(isinstance(raw[k],list),k+' must be a list')
    referenced_props={x.get('prop') for x in raw.get('attachments',[]) if isinstance(x,dict)}|{x.get('animal') for x in raw.get('animals',[]) if isinstance(x,dict)}|{x['target'].get('prop') for kind in ('contacts','gaze') for x in raw.get(kind,[]) if isinstance(x,dict) and isinstance(x.get('target'),dict)}
    for p in scene.props:
        n=p.get('name')
        if n:
            check(n not in props or n not in referenced_props,'ambiguous prop '+n);props[n]=p
    tracks=[prepare_clip(r,at,dur) for r in raw.get('tracks',[])];tracks.sort(key=lambda r:r['priority'])
    for tr in tracks:check(tr['actor'] in actors,'unknown motion actor')
    contacts=[];gazes=[];attachments=[];animals=[]
    for i,r in enumerate(raw.get('contacts',[])):
        fields(r,'actor limb target at until fade_in fade_out weight tolerance limit root_shift joint_limits',('actor','limb','target','at','until'))
        check(r['actor'] in actors and r['limb'] in kin.LIMBS,'unknown contact actor/limb');target=target_ok(r['target'],actors,props,at,dur);w=window(r,at,dur)
        tol,limit,shift=r.get('tolerance',.25),r.get('limit',180),r.get('root_shift',0.)
        check(num(tol,.001,5) and num(limit,0,180) and num(shift,0,2),'invalid contact bounds');check(not shift or r['limb'].endswith('foot'),'root shift only allowed for feet')
        joint_limits=r.get('joint_limits',{});check(isinstance(joint_limits,dict) and set(joint_limits)<={'swing','raise','twist'},'invalid joint limit channels')
        for k,v in joint_limits.items():check(isinstance(v,list) and len(v)==2 and all(num(x,-360,360) for x in v) and v[0]<=v[1],'invalid joint limit range '+k)
        tr={**w,'actor':r['actor'],'limb':r['limb'],'target':target,'tolerance':tol,'limit':limit,'root_shift':shift,'joint_limits':joint_limits,'id':i}
        check(not any(q['actor']==tr['actor'] and q['limb']==tr['limb'] and max(q['at'],tr['at'])<min(q['until'],tr['until']) for q in contacts),'overlapping same-limb contacts');contacts.append(tr)
    for r in raw.get('gaze',[]):
        fields(r,'actor target at until fade_in fade_out weight turn_limit nod_limit',('actor','target','at','until'));check(r['actor'] in actors,'unknown gaze actor');target=target_ok(r['target'],actors,props,at,dur);w=window(r,at,dur);tl,nl=r.get('turn_limit',75),r.get('nod_limit',55);check(num(tl,0,180) and num(nl,0,90),'bad gaze limits');gazes.append({**w,'actor':r['actor'],'target':target,'turn_limit':tl,'nod_limit':nl})
    from physics_engine import assets as prop_assets
    for r in raw.get('attachments',[]):
        fields(r,'actor limb prop at until offset yaw tolerance grip_offset orientation rotation',('actor','limb','prop','at','until'));check(r['actor'] in actors and r['limb'] in ('left_hand','right_hand') and r['prop'] in props,'unknown attachment actor/hand/prop');p=props[r['prop']];check(prop_assets.supports(p,'attachment') and not p.get('path') and not p.get('orientation_path'),'attachment requires stationary compatible named prop');a,b=time(r['at'],at,dur),time(r['until'],at,dur);off=r.get('offset',[0,0,0]);yaw=r.get('yaw',0);tol=r.get('tolerance',.5);check(a<b and vec(off) and num(yaw,-360,360) and num(tol,.001,5),'invalid attachment');check(not any(q['prop']==r['prop'] for q in attachments),'one pickup/release per prop per beat')
        orientation=r.get('orientation','upright');grip_offset=r.get('grip_offset',[0,0,0]);rotation=r.get('rotation',[0,0,0]);check(orientation in ('upright','hand') and vec(grip_offset) and vec(rotation) and all(abs(x)<=360 for x in rotation),'invalid grip orientation')
        check(orientation=='hand' or not any(rotation),'rotation requires hand orientation')
        attachments.append({**r,'at':a,'until':b,'offset':off,'yaw':yaw,'tolerance':tol,'orientation':orientation,'grip_offset':grip_offset,'rotation':rotation})
    moving_names={tr['prop'] for tr in attachments}
    for tr in contacts+gazes:
        check(not isinstance(tr['target'],dict) or tr['target'].get('prop') not in moving_names,'contacts/gaze on an attached prop require an explicit independent target')
    for r in raw.get('animals',[]):
        fields(r,'animal action at until weight fade_in fade_out cycles',('animal','action','at','until'));check(r['animal'] in props and str(props[r['animal']].get('style','')).split(':')[0]=='dog','animal track requires named native dog');check(r['action'] in dog.ACTIONS and num(r.get('cycles',1),.01,100),'unknown dog action/cycles');animals.append({**window(r,at,dur),'animal':r['animal'],'action':r['action'],'cycles':r.get('cycles',1)})
    for r in raw.get('dialogue',[]):
        fields(r,'actor phonemes',('actor','phonemes'));check(r['actor'] in actors and (actors[r['actor']].facial_design is not None or r['actor'] not in getattr(scene,'articulated',{})),'dialogue requires a compatible native layered face');a=actors[r['actor']];a.facial_keys=dialogue.merge(a.facial_keys,dialogue.schedule(r['phonemes'],dur))
    for n,a in actors.items():
        ts=[t for t in tracks if t['actor']==n];cs=[t for t in contacts if t['actor']==n];gs=[t for t in gazes if t['actor']==n]
        if ts or cs or gs:a.performance=Performance(ts,cs,gs,actors,props)
    scene.motion_data=(actors,props,contacts,attachments,animals)


def bake(scene,fps):
    """Return independent rendered prop paths and numeric contact diagnostics."""
    actors,props,contacts,attachments,animals=scene.motion_data;out=copy.deepcopy(scene.props);byname={p.get('name'):p for p in out};n=round(scene.duration*fps);times=[i/fps for i in range(n)];issues=[];metrics=[]
    deferred=getattr(scene,'contact_craft',{})
    for tr in contacts:
        if tr['actor'] in deferred:continue
        errors=[];partial=[]
        for t in times:
            w=clips.weight(t,tr['at'],tr['until'],tr['fade_in'],tr['fade_out'])*tr['weight']
            if w>0:
                a=actors[tr['actor']];err=(float(np.linalg.norm(kin.endpoint(a,a.sample(t),tr['limb'])-target_pos(tr['target'],t,actors,props))),t)
                (errors if w>=.999 else partial).append(err)
        maxerr,tt=max(errors,default=(0.,0.));m=dict(kind='contact',id=tr['id'],actor=tr['actor'],limb=tr['limb'],samples=len(errors),partial_samples=len(partial),max_partial_error=max(partial,default=(0.,0.))[0],max_error=maxerr if errors else None,tolerance=tr['tolerance'],time=tt if errors else None);metrics.append(m)
        if tr['weight']>0 and not errors and not partial:issues.append(f"Motion contact {tr['id']} has no active rendered frame")
        if tr['weight']==1 and not errors:issues.append(f"Motion contact {tr['id']} has no full-weight rendered frame")
        if errors and maxerr>tr['tolerance']:issues.append(f"Motion contact {tr['id']} {tr['actor']} {tr['limb']} residual {maxerr:.3f} exceeds {tr['tolerance']:.3f} studs at {tt:.3f}s")
    for tr in attachments:
        if tr['actor'] in deferred:continue
        a=actors[tr['actor']];p=byname[tr['prop']];initial=np.asarray(p['pos']);keys=[];orientations=[]
        def grip(t):
            pose=a.sample(t);w=a.world_from_pose(pose);o,B,M,v=kin.basis(a,pose,tr['limb']);R=B@M
            pos=o+R@(v+np.asarray(tr['grip_offset']))+np.array(tr['offset']);yaw=math.degrees(w['yaw'])+tr['yaw']
            Q=kin.quaternion(R@np.asarray(kin.api().euler_matrix(tuple(math.radians(x) for x in tr['rotation'])))) if tr['orientation']=='hand' else None
            return pos,yaw,Q
        end,yaw,endq=grip(tr['until']);start,_,startq=grip(tr['at']);err=float(np.linalg.norm(start-initial));metrics.append(dict(kind='pickup',prop=tr['prop'],max_error=err,tolerance=tr['tolerance']))
        if err>tr['tolerance']:issues.append(f"Motion pickup {tr['prop']} jumps {err:.3f} studs at {tr['at']:.3f}s")
        initialq=kin.quaternion(np.asarray(kin.api()._rz(math.radians(p.get('yaw',0)))))
        prev=None
        for t in times:
            if t<tr['at']:pos,y,q=initial,p.get('yaw',0),initialq
            elif t<=tr['until']:pos,y,q=grip(t)
            else:pos,y,q=end,yaw,endq
            keys.append([t,float(pos[0]),float(pos[1]),float(y),float(pos[2]),0.])
            if tr['orientation']=='hand':
                if prev is not None and np.dot(prev,q)<0:q=-q
                orientations.append([t,*map(float,q)]);prev=q
        p['path']=keys
        if orientations:p['orientation_path']=orientations
    for name in {tr['animal'] for tr in animals}:
        p=byname[name];ts=[tr for tr in animals if tr['animal']==name];p['dog_pose']=[dog.sample(ts,t) for t in times]
    return out,dict(metrics=metrics,issues=issues,passed=not issues)
