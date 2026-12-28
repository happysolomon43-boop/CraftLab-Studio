"""Contact Craft: reviewed limb anchors, native motion instructions, evaluated FK solving.
No rig-specific guessed hand locations, no changes to the production clock.
"""
import copy
import math
from reference_engine.common import finite

HANDS={'left_hand':'L','right_hand':'R'}
FEET={'left_foot':'L','right_foot':'R'}
SCHEMA='contact-craft/v1'

def require(ok,msg):
    if not ok:raise ValueError('Contact Craft: '+msg)


def ancestors(bones,name):
    result=[]
    while name is not None:
        require(name in bones and name not in result,'invalid measured bone hierarchy')
        result.append(name);name=bones[name].get('parent')
    return result


def validate_anchors(grips,profile,limbs):
    from roblox_adapter.rigging.anatomy import transform
    require(isinstance(grips,dict) and set(grips)<=set(limbs),'unknown limb anchor')
    bones=profile['probe']['bones'];world=profile['probe']['anatomy_evidence']['bone_world'];bounds=profile['probe']['bounds'];height=bounds['max'][2]-bounds['min'][2]
    used=set()
    for hand,g in grips.items():
        require(isinstance(g,dict) and set(g)=={'bone','matrix','chain'},'grip requires bone, rigid local matrix and FK chain')
        side=limbs[hand];foot=hand in FEET;upper=('Upperleg.' if foot else 'Upperarm.')+side;lower=('Lowerleg.' if foot else 'Lowerarm.')+side;wrist=('Foot.' if foot else 'Hand.')+side
        chain=g['chain'];bone=g['bone']
        require(isinstance(chain,list) and chain in ([upper],[upper,lower],[upper,lower,wrist]),'chain must be the ordered measured limb controls')
        require(bone in (upper,lower,wrist) and bone in world and all(n in world and n in bones for n in chain),'missing measured endpoint bone')
        require(set(chain)<=set(profile['primary'].values())|set(profile['extra'].values()),'unresponsive FK control')
        ancestry=ancestors(bones,bone);require(all(n in ancestry for n in chain) and list(reversed([n for n in ancestry if n in chain]))==chain,'controls do not lead to grip bone')
        require(not used.intersection(chain),'overlapping limb chains');used.update(chain)
        matrix=transform(g['matrix']);transform(world[bone])
        require(all(abs(sum(matrix[i][j]**2 for i in range(3))-1)<1e-5 for j in range(3)),'grip transform must be rigid, without scale')
        point=[sum(world[bone][i][j]*matrix[j][3] for j in range(4)) for i in range(3)]
        require(all(a-height*.15<=v<=b+height*.15 for a,b,v in zip(bounds['min'],bounds['max'],point)),'neutral grip is outside measured character envelope')
        if foot:require(point[2]<=bounds['min'][2]+height*.2,'reviewed sole must be near the neutral floor')
    return grips


def validate_grips(grips,profile):return validate_anchors(grips,profile,HANDS)
def validate_feet(feet,profile):return validate_anchors(feet,profile,FEET)


def supported(review,needs):
    """Only positively reviewed capabilities may displace a native fallback."""
    # A general precise_contacts request includes cross-character targets and unrestricted constraints, not covered here.
    return set(needs)<={'held_objects','hand_contacts','foot_contacts'} and (not set(needs)&{'held_objects','hand_contacts'} or set(review.get('grips',{}))==set(HANDS)) and ('foot_contacts' not in needs or set(review.get('feet',{}))==set(FEET))


def physics_owned(scene):
    p=getattr(scene,'physics_data',{});return {r['prop'] for r in p.get('rigid',[])}|{r['prop'] for key in ('rotating','collisions') for group in p.get(key,[]) for r in group['bodies']}


def tracks_for(scene,actor,spec):
    """Validate existing native motion tracks against measured limb mappings."""
    motion=getattr(scene,'motion_data',None)
    if not motion:return None
    _,props,contacts,attachments,_=motion
    own_c=[r for r in contacts if r['actor']==actor.name];own_a=[r for r in attachments if r['actor']==actor.name]
    # No caller can target a hidden proxy landmark of a Starter-based character.
    for r in contacts:
        target=r.get('target');require(not (isinstance(target,dict) and target.get('actor')==actor.name),'actor-target contact requires evaluated cross-character constraints')
    for other in motion[0].values():
        for r in getattr(getattr(other,'performance',None),'gazes',[]):
            t=r.get('target');require(not(isinstance(t,dict) and t.get('actor')==actor.name and t.get('point','head')!='root'),'gaze at Starter geometry requires evaluated target landmarks')
    if not (own_c or own_a):return None
    require('atelier_avatar' in spec,'native contact/attachment geometry is a proxy; use reviewed Atelier limb mappings')
    from roblox_adapter.rigging.anatomy import get
    review,_=get(spec['starter']);grips=review.get('grips',{});anchors={**grips,**review.get('feet',{})};owned=physics_owned(scene)
    require(len(own_c)+len(own_a)<=16,'too many limb/attachment tracks')
    for r in own_c:
        require(r['limb'] in anchors,'contact needs a reviewed limb anchor')
        require(not r['joint_limits'],'native Euler joint limits cannot be mapped to this evaluated solver')
        require(not r['root_shift'] or r['limb'] in FEET,'root shift requires a reviewed foot anchor')
        t=r['target'];require(not isinstance(t,dict) or 'actor' not in t,'actor contact needs evaluated cross-character constraints')
        require(not isinstance(t,dict) or t.get('prop') not in owned,'contact with simulated prop requires a coupled physics solver')
    for r in own_a:
        require(r['limb'] in grips,'attachment needs a reviewed hand anchor')
        require(r['prop'] not in owned,'hand attachment and rigid/rotating physics cannot own the same prop')
        p=props[r['prop']];require(not p.get('orientation_path'),'attachment conflicts with authored prop orientation')
        require(not p.get('vis') or p['vis']==[[0.,True]],'timed prop visibility requires a coupled attachment visibility contract')
    return {'contacts':copy.deepcopy(own_c),'attachments':copy.deepcopy(own_a),'anchors':copy.deepcopy(anchors)}


def configure(scene,placements):
    """Separate only the tracks which must be solved on evaluated geometry."""
    if not getattr(scene,'motion_data',None):return
    actors=scene.motion_data[0];result={}
    for role,spec in placements.items():
        if 'starter' in spec:
            row=tracks_for(scene,actors[role],spec)
            if row:result[role]=row
    if not result:return
    # The already registered legacy anchor path cannot also control these props.
    legacy={a['prop'] for rows in getattr(scene,'articulated_attachments',{}).values() for a in rows}
    require(not legacy.intersection(a['prop'] for row in result.values() for a in row['attachments']),'prop owned by another articulated attachment')
    for role in result:
        perf=getattr(actors[role],'performance',None)
        if perf:perf.contacts=[] # native proxy must not aim a second time
    scene.contact_craft=result


def schedule(scene,frames,fps):
    from motion_engine.runtime import target_pos
    from motion_engine.clips import weight
    actors,props,*_=scene.motion_data;result={};count=0
    for role,row in scene.contact_craft.items():
        contacts=[];attachments=[]
        for c in row['contacts']:
            samples=[]
            for i,fr in enumerate(frames):
                t=i/fps;w=weight(t,c['at'],c['until'],c['fade_in'],c['fade_out'])*c['weight']
                if not w:continue
                require(fr['actors'][role]['vis'],'active contact on invisible character')
                v=list(map(float,target_pos(c['target'],t,actors,props)));require(all(finite(x) for x in v),'nonfinite contact target')
                samples.append({'frame':i,'weight':w,'target':v})
            require(not c['weight'] or samples,'contact has no canonical samples')
            require(c['weight']!=1 or any(s['weight']>=.999 for s in samples),'full-weight contact has no full-weight canonical sample')
            count+=len(samples);contacts.append({**{k:c[k] for k in ('id','limb','tolerance','limit','root_shift')},'samples':samples})
        for a in row['attachments']:
            indices=[i for i in range(len(frames)) if a['at']<=i/fps<=a['until']]
            require(indices and all(frames[i]['actors'][role]['vis'] for i in indices),'attachment has no visible canonical samples')
            count+=len(frames);attachments.append({**{k:a[k] for k in ('limb','prop','offset','yaw','tolerance','orientation','grip_offset','rotation')},'first':indices[0],'last':indices[-1]})
        result[role]={'contacts':contacts,'attachments':attachments,'anchors':row['anchors']}
    require(count<=4000,'evaluated contact sample budget exceeded (split the beat)')
    return {'schema':SCHEMA,'frames':len(frames),'fps':fps,'actors':result}


def root_shift_delta(rows):
    """Native horizontal shift semantics, but based on evaluated sole positions."""
    shifts=[]
    for spec,sample,origin in rows:
        budget=spec['root_shift']
        if not budget:continue
        require(spec['limb'] in FEET and finite(budget) and 0<budget<=2,'invalid evaluated root-shift budget')
        v=[sample['target'][i]-origin[i] for i in (0,1)];length=math.hypot(*v);scale=min(1.,budget/max(length,1e-12))*sample['weight'];shifts.append([x*scale for x in v])
    return [sum(v[i] for v in shifts)/len(shifts) for i in (0,1)] if shifts else [0.,0.]


def ground_correction(low,current,native_root_z,desired,weight,height):
    """Remove the old correction before solving the new evaluated floor equation."""
    require(all(finite(x) for x in (low,current,native_root_z,desired,weight,height)) and 0<=weight<=1 and height>0,'invalid measured ground state')
    local_low=low-native_root_z-current
    correction=desired-native_root_z-weight*local_low
    return max(-height*.5,min(height*.5,correction)),desired+(1-weight)*local_low


def solve_fk(evaluate,target,joints,limit,tolerance,initial_offsets=None):
    """Damped finite-difference Jacobian solve on *evaluated* positions.
    evaluate receives per-joint rotation vectors in radians relative to authored pose.
    No analytic skeleton assumptions. Returns best bounded position and offsets.
    """
    import numpy as np
    require(type(joints) is int and 1<=joints<=3 and finite(limit) and 0<=limit<=180 and finite(tolerance) and .001<=tolerance<=5,'invalid solver limits')
    target=np.asarray(target,dtype=float);require(target.shape==(3,) and np.isfinite(target).all(),'invalid target')
    x=np.zeros(joints*3);cap=math.radians(limit)
    def bounded(v):
        v=v.copy()
        for q in v.reshape(-1,3):
            norm=float(np.linalg.norm(q))
            if norm>cap:q*=cap/norm
        return v
    def at(v):
        p=np.asarray(evaluate(v.reshape(joints,3)),dtype=float);require(p.shape==(3,) and np.isfinite(p).all(),'nonfinite evaluated grip');return p
    p=at(x);initial=float(np.linalg.norm(target-p));steps=0
    if initial_offsets is not None:
        seed=np.asarray(initial_offsets,float);require(seed.shape==(joints,3) and np.isfinite(seed).all(),'invalid temporal solver seed')
        x=bounded(seed.reshape(-1));p=at(x)
    error=float(np.linalg.norm(target-p))
    for i in range(24):
        if error<=min(tolerance*.2,.005) or cap==0:break
        h=.001;cols=[]
        for k in range(len(x)):
            q=x.copy();q[k]+=h;cols.append((at(q)-p)/h)
        J=np.column_stack(cols);damping=max(.001,float(np.linalg.norm(J))*.005)
        delta=J.T@np.linalg.solve(J@J.T+np.eye(3)*damping*damping,target-p)
        if np.linalg.norm(delta)>.35:delta*=.35/np.linalg.norm(delta)
        accepted=False
        for fraction in (1.,.5,.25,.125):
            q=bounded(x+delta*fraction);v=at(q);e=float(np.linalg.norm(target-v))
            if e<error-1e-8:x,p,error=q,v,e;accepted=True;steps+=1;break
        if not accepted:
            # Straight chains can have a zero first-order gradient for radial reach.
            candidates=[]
            for j in range(joints):
                for k in range(3):
                    for sign in (-1.,1.):
                        trial=x.copy();trial[j*3+k]+=sign*.18
                        if j+1<joints:trial[(j+1)*3+k]-=sign*.36
                        q=bounded(trial);v=at(q);e=float(np.linalg.norm(target-v));candidates.append((e,float(np.linalg.norm(q)),q,v))
            if not candidates:break
            e,_,q,v=min(candidates,key=lambda row:(row[0],row[1]))
            if e>=error-1e-8:break
            x,p,error=q,v,e;steps+=1
    p=at(x);error=float(np.linalg.norm(target-p))
    if initial_offsets is not None and error>tolerance:
        # Warm-start continuity is preferred, but a failed prior branch must not hide a reachable target.
        return solve_fk(evaluate,target,joints,limit,tolerance)
    return {'offsets':x.reshape(joints,3).tolist(),'position':p.tolist(),'error':error,'initial_error':initial,'steps':steps}


def quaternion_ok(q):
    return isinstance(q,list) and len(q)==4 and all(finite(v) for v in q) and abs(sum(v*v for v in q)-1)<1e-4


def quaternion_multiply(a,b):
    w,x,y,z=a;v,i,j,k=b
    return [w*v-x*i-y*j-z*k,w*i+x*v+y*k-z*j,w*j-x*k+y*v+z*i,w*k+x*j-y*i+z*v]


def rotated(q,vec):
    a=quaternion_multiply(quaternion_multiply(q,[0.,*vec]),[q[0],-q[1],-q[2],-q[3]])
    return a[1:]


def euler_xyz(angles):
    x,y,z=[math.radians(a)/2 for a in angles]
    return quaternion_multiply([math.cos(z),0,0,math.sin(z)],quaternion_multiply([math.cos(y),0,math.sin(y),0],[math.cos(x),math.sin(x),0,0]))


def attachment_transform(spec,anchor,rotation,yaw):
    require(quaternion_ok(rotation) and len(anchor)==3 and all(finite(v) for v in anchor),'invalid measured hand transform')
    pos=[a+b+c for a,b,c in zip(anchor,rotated(rotation,spec['grip_offset']),spec['offset'])]
    q=quaternion_multiply(rotation,euler_xyz(spec['rotation'])) if spec['orientation']=='hand' else [math.cos((yaw+math.radians(spec['yaw']))/2),0,0,math.sin((yaw+math.radians(spec['yaw']))/2)]
    return pos,q


def validate_report(data,report):
    craft=data.get('contact_craft')
    if not craft:return
    require(craft.get('schema')==SCHEMA and craft['frames']==len(data['frames']) and craft['fps']==data['fps'],'contact clock changed')
    actual=report.get('contact_craft');require(isinstance(actual,dict) and set(actual)==set(craft['actors']),'missing evaluated contact evidence')
    for role,expected in craft['actors'].items():
        row=actual[role];contacts=row.get('contacts',[]);attachments=row.get('attachments',[])
        require(len(contacts)==len(expected['contacts']) and len(attachments)==len(expected['attachments']),'incomplete interaction evidence')
        for spec,c in zip(expected['contacts'],contacts):
            require(c.get('id')==spec['id'] and c.get('limb')==spec['limb'] and len(c.get('samples',[]))==len(spec['samples']),'contact identity/sample mismatch')
            for s,v in zip(spec['samples'],c['samples']):
                require(v.get('frame')==s['frame'] and v.get('target')==s['target'] and v.get('weight')==s['weight'],'contact timing/target changed')
                for k in ('position','goal','authored_position'):
                    require(isinstance(v.get(k),list) and len(v[k])==3 and all(finite(x) for x in v[k]),'invalid evaluated contact position')
                goal=[a+(b-a)*s['weight'] for a,b in zip(v['authored_position'],s['target'])]
                require(math.dist(goal,v['goal'])<1e-6,'incorrect contact blend')
                err=math.dist(v['position'],goal)
                require(finite(v.get('error')) and abs(v['error']-err)<1e-6 and err<=spec['tolerance'],'evaluated contact outside tolerance')
        # Every frame with an authored root-shift request must prove the measured horizontal correction.
        shift_events={}
        for spec,c in zip(expected['contacts'],contacts):
            for sample,measured in zip(spec['samples'],c['samples']):
                if spec['root_shift']:shift_events.setdefault(sample['frame'],[]).append((spec,sample,measured['authored_position']))
        shifts=row.get('root_shifts',[]);require(isinstance(shifts,list) and [s['frame'] for s in shifts]==sorted(shift_events),'root-shift frame coverage differs')
        for v in shifts:
            delta=root_shift_delta(shift_events[v['frame']]);require(isinstance(v.get('world_delta'),list) and len(v['world_delta'])==2 and all(finite(x) for x in v['world_delta']) and math.dist(delta,v['world_delta'])<=1e-5,'evaluated horizontal root shift differs from bounded request')
        for spec,a in zip(expected['attachments'],attachments):
            require(a.get('prop')==spec['prop'] and a.get('first')==spec['first'] and a.get('last')==spec['last'] and a.get('samples')==spec['last']-spec['first']+1,'attachment identity/sample mismatch')
            samples=a.get('path');require(isinstance(samples,list) and len(samples)==len(data['frames']),'attachment needs full measured path')
            matches=[p for p in data['props'] if p.get('name')==spec['prop']];require(len(matches)==1,'missing named prop')
            p=matches[0];initial=p['pos'];start_q=euler_xyz([0,0,p.get('yaw',0)]);end=None;pickup=None;errors=[];rot_errors=[]
            for i,v in enumerate(samples):
                require(v.get('frame')==i and isinstance(v.get('position'),list) and len(v['position'])==3 and all(finite(x) for x in v['position']) and quaternion_ok(v.get('rotation')),'invalid prop sample')
                if i<spec['first']:pos,q=initial,start_q;require('anchor' not in v and 'anchor_rotation' not in v,'unexpected hand ownership')
                elif i<=spec['last']:
                    require(isinstance(v.get('anchor'),list) and len(v['anchor'])==3 and quaternion_ok(v.get('anchor_rotation')),'missing evaluated hand transform')
                    pos,q=attachment_transform(spec,v['anchor'],v['anchor_rotation'],data['frames'][i]['actors'][role]['yaw']);end=(pos,q)
                    if i==spec['first']:pickup=math.dist(pos,initial)
                else:pos,q=end;require('anchor' not in v and 'anchor_rotation' not in v,'unexpected hand ownership after release')
                errors.append(math.dist(v['position'],pos));rot_errors.append(1-min(1.,abs(sum(x*y for x,y in zip(v['rotation'],q)))))
            require(pickup is not None and pickup<=spec['tolerance'] and finite(a.get('pickup_error')) and abs(a['pickup_error']-pickup)<=1e-5,'evaluated pickup exceeds tolerance')
            require(max(errors)<=1e-4 and max(rot_errors)<=1e-5 and finite(a.get('maximum_render_error')) and abs(a['maximum_render_error']-max(errors))<=1e-5 and finite(a.get('maximum_rotation_residual')) and abs(a['maximum_rotation_residual']-max(rot_errors))<=1e-5,'evaluated attachment exceeds tolerance')
