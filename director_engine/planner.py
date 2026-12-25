"""Evidence-bound, review-gated production direction for native scene plans."""
import base64, copy, json, os, re, urllib.request, urllib.parse
from pathlib import Path
from reference_engine.common import read, write, digest, identifier, FPS
from production_engine import inventory, workflow

# Deliberately restricted to native verbs whose required parameters can be constructed.
ACTIONS={'walk':r'\b(walk|walks|walked|walking)\b','run':r'\b(run|runs|ran|running)\b',
         'wave':r'\b(wave|waves|waved|waving)\b','fall':r'\b(fall|falls|fell|falling)\b',
         'jump':r'\b(jump|jumps|jumped|jumping)\b','sit':r'\b(sit|sits|sat|sitting)\b','stand':r'\b(stand|stands|stood|standing)\b','nod':r'\b(nod|nods|nodded|nodding)\b','sleep':r'\b(sleep|sleeps|slept|sleeping)\b','hop':r'\b(hop|hops|hopped|hopping)\b'}
EXTERNAL_ACTIONS=set(ACTIONS)|{'shock','get_up','turn','look','point','face','hug','high_five','help_up'}
CAMERA_MOVES={'hold','push','pull','orbit'}
LOCATIONS=[('school_hall',r'\b(hallway|corridor|lockers)\b'),('school_front',r'\b(school)\b'),
           ('bedroom',r'\b(bedroom|bed)\b'),('park',r'\b(park)\b'),('cafeteria',r'\b(cafeteria)\b'),
           ('shelter_corridor_v1',r'\b(shelter)\b'),('driveway',r'\b(driveway)\b')]


def catalog_ids():
    rows=inventory.catalog();return {k:{r['id'] for r in rows if r['kind']==k} for k in ('set','character','prop')}


def local_plan(plan,cast,available):
    if not cast: raise ValueError('Local script director requires explicit role-to-avatar mapping')
    draft=copy.deepcopy(plan);draft['cast']=dict(cast);loc='baseplate';previous=[];marks={}
    for b in draft['beats']:
        text=b['text'];low=text.casefold()
        new_loc=next((s for s,r in LOCATIONS if s in available['set'] and re.search(r,low)),loc)
        if new_loc!=loc:marks={}
        loc=new_loc
        mentioned=[(m.start(),r) for r in cast for m in [re.search(r'\b'+re.escape(r.replace('_',' '))+r'\b',low)] if m]
        roles=[r for _,r in sorted(mentioned)] or previous or list(cast)[:1];previous=roles
        place={}
        for i,r in enumerate(roles):
            q=list(marks.get(r,[(i-(len(roles)-1)/2)*4,0,0]))
            if r not in marks:
                while any((q[0]-p[0])**2+(q[1]-p[1])**2<9 for p in list(place.values())+list(marks.values())):q[0]+=4
            place[r]=q
        actions=[]
        for verb,pat in ACTIONS.items():
            for m in re.finditer(pat,low):
                prefix=low[max(0,m.start()-35):m.start()]
                if re.search(r"(?:not|never|don't|doesn't|didn't|cannot|can't)\s+(?:\w+\s+){0,2}$",prefix) or text[:m.start()].count('"')%2:continue
                candidates=[(pos,r) for pos,r in mentioned if pos<m.start()]
                role=max(candidates)[1] if candidates else roles[0]
                a={'who':role,'do':verb,'at':0}
                if verb in ('walk','run'):a['to']=[place[role][0],4]
                actions.append((m.start(),a))
        # The deterministic planner cannot disambiguate negations or actions in quotations.
        # Avoid stacking overlapping actions; direction is a proposal, not accepted evidence.
        chosen={};
        for _,a in sorted(actions,key=lambda x:x[0]): chosen.setdefault(a['who'],a)
        # Explicit visible expressions only; do not infer private mental states.
        expressions={'smiled':'happy','smiles':'happy','grinned':'grin','grins':'grin','cried':'cry','wept':'cry','frowned':'sad','frowns':'sad','scowled':'angry','scowls':'angry','gasped':'shock','gasps':'shock'}
        facial=[]
        for role in roles:
            pattern=r'\b'+re.escape(role.replace('_',' '))+r'\s+('+'|'.join(expressions)+r')\b'
            match=re.search(pattern,low)
            if match and text[:match.start()].count('"')%2==0:facial.append({'who':role,'do':'face','face':expressions[match.group(1)],'at':0})
        camera={'at':0,'on':roles,'size':'medium' if len(roles)==1 else 'wide','move':'hold','amount':0}
        if len(roles)==1 and facial and not chosen:camera.update(size='close',move='push',amount=.15)
        b.update(set=loc,place=place,do=[*chosen.values(),*facial],shots=[camera],life=[0,0],review={'visual':False,'notes':''})
        marks.update({r:list(p) for r,p in place.items()})
        for r,a in chosen.items():
            if a['do'] in ('walk','run'):marks[r]=[*a['to'],0]
    return draft


def request_model(endpoint,model,key_env,messages,timeout=120):
    u=urllib.parse.urlparse(endpoint)
    if u.scheme!='https' and not (u.scheme=='http' and u.hostname in ('localhost','127.0.0.1','::1')):raise ValueError('Use HTTPS or an explicit loopback HTTP endpoint')
    if u.username or u.password or u.fragment:raise ValueError('Invalid endpoint')
    headers={'Content-Type':'application/json'}
    if key_env:
        token=os.environ.get(key_env)
        if not token:raise ValueError('Configured model key environment variable is absent')
        headers['Authorization']='Bearer '+token
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self,*args,**kwargs):return None
    req=urllib.request.Request(endpoint,data=json.dumps({'model':model,'messages':messages,'temperature':0.2}).encode(),headers=headers,method='POST')
    with urllib.request.build_opener(NoRedirect()).open(req,timeout=timeout) as resp:
        raw=resp.read(4_000_001)
    if len(raw)>4_000_000:raise ValueError('Model response too large')
    content=json.loads(raw)['choices'][0]['message']['content']
    return json.loads(content)


def model_plan(d,plan,mode,available,endpoint,model,key_env,allow_images):
    prompt=('Return JSON only: {"cast": {"role":"avatar_id"}, "characters":{}, "beats":[...]}. '
            'Use the exact existing beat order, text, shot_id and frame bounds. Select only installed assets. '
            'Each beat needs set, place mapping role to [x,y,yaw], do (native actions, e.g. walk/run need to:[x,y]), '
            'Allowed actions: '+', '.join(sorted(EXTERNAL_ACTIONS))+'. Use at:0 for script; reference may use numeric times within its shot. '
            'Use to:role for hug/high_five, target:role for help_up, face:emotion for face, yaw for turn, turn/nod for look, xy for point. '
            'Shots (at:0,on:role or roles,size:wide/medium/close,move:hold/push/pull/orbit,amount:0..0.6, optional az, follow, height), life:[0,0]. '
            'For reference mode include description and characters mapping each role to appearance and evidence shot IDs. '
            'Do not invent verified observations or approvals. Do not include executable code, external paths or arbitrary fields. '
            'Use only facts visible in supplied evidence or explicit script, and make provisional staging choices. Maintain persistent role identities and wardrobe across shots unless evidence supports change. Do not equate image-plane motion with camera motion. Mark uncertain appearance and actions in descriptions; prefer restrained staging over fabricated precision.')
    message=[{'type':'text','text':json.dumps({'mode':mode,'plan':plan,'available':{k:sorted(v) for k,v in available.items()}},ensure_ascii=False)}]
    brief=None;ref=None
    if allow_images and mode in ('reference','hybrid'):
        ref=d if mode=='reference' else workflow.project(read(d/'production.json')['visual_project'])
        from .semantic import for_plan
        semantic=for_plan(d,ref)
        if semantic:message.append({'type':'text','text':'Unapproved semantic evidence candidates: '+json.dumps(semantic,ensure_ascii=False)})
        from .brief import build,verify
        brief=build(ref)
        # Keep all shot timing and measured context; reserve at least one visual sample per shot.
        meta=read(ref/'reference.json');paths=[];shots=meta['shots']
        if len(shots)>24:raise ValueError('Model direction supports at most 24 shots per request; partition the production or author from the reference brief')
        count=24//len(shots)
        for shot in shots:
            evidence=shot['evidence'];indices=sorted({len(evidence)//2} if count==1 else {0,len(evidence)-1} if count==2 else {0,len(evidence)//2,len(evidence)-1})
            paths.extend((str(shot['id'])+' sample '+str(i+1),evidence[i]['path']) for i in indices)
        compact=[{k:v for k,v in row.items() if k!='samples'} for row in brief['shots']]
        message.append({'type':'text','text':'Measured reference brief (not semantic certainty): '+json.dumps({'shots':compact,'limits':brief['limits']})})
        from PIL import Image
        import io
        for sid,name in paths:
            path=(ref/name).resolve()
            if not path.is_relative_to(ref.resolve()):raise ValueError('Evidence path escapes project')
            with Image.open(path) as im:
                im=im.convert('RGB');im.thumbnail((480,480));buf=io.BytesIO();im.save(buf,format='JPEG',quality=80)
            message.extend([{'type':'text','text':f'Shot {sid} evidence frame'},{'type':'image_url','image_url':{'url':'data:image/jpeg;base64,'+base64.b64encode(buf.getvalue()).decode()}}])
    response=request_model(endpoint,model,key_env,[{'role':'system','content':prompt},{'role':'user','content':message}])
    if brief is not None:
        verify(ref,brief)
        if semantic is not None and for_plan(d,ref)!=semantic:raise ValueError("Semantic evidence changed during direction")
    return response


def validate_draft(original,candidate,mode,available,allow_props=False):
    if not isinstance(candidate,dict) or not isinstance(candidate.get('cast'),dict) or not isinstance(candidate.get('beats'),list):raise ValueError('Invalid director result')
    cast=candidate['cast']
    for r,a in cast.items():identifier(r);identifier(a)
    if (not cast and not allow_props) or not set(cast.values())<=available['character']:raise ValueError('Unknown or empty director cast')
    if len(candidate['beats'])!=len(original['beats']):raise ValueError('Director changed beat count')
    out=copy.deepcopy(original);out['cast']=cast
    if mode=='reference':
        chars=candidate.get('characters',{})
        if set(chars)!=set(cast):raise ValueError('Reference director needs per-role appearance and evidence')
        ids={b['shot_id'] for b in original['beats']}
        for c in chars.values():
            if not isinstance(c,dict) or set(c)!={'appearance','evidence'} or not isinstance(c['appearance'],str) or not c['appearance'].strip() or not isinstance(c['evidence'],list) or not c['evidence'] or not set(c['evidence'])<=ids:raise ValueError('Invalid character evidence')
        out['characters']=chars;out['timeline_review']={'approved':False,'notes':''}
    for old,new in zip(out['beats'],candidate['beats']):
        if not isinstance(new,dict):raise ValueError('Invalid beat')
        for k in ('text','shot_id','start_frame','end_frame'):
            if k in old and new.get(k)!=old[k]:raise ValueError('Director changed immutable '+k)
        if new.get('set') not in available['set']:raise ValueError('Unknown set')
        place=new.get('place');actions=new.get('do');shots=new.get('shots')
        if not isinstance(place,dict) or (not place and not allow_props) or not set(place)<=set(cast) or not all(isinstance(v,list) and len(v)==3 and all(type(x) in (int,float) and abs(x)<10000 for x in v) for v in place.values()):raise ValueError('Invalid actor placement')
        if not isinstance(actions,list) or not isinstance(shots,list) or not shots:raise ValueError('Missing actions or camera')
        # Native verb-specific fields; only bounded, declarative values are accepted.
        from character_engine.faces import MOODS
        duration=(old['end_frame']-old['start_frame'])/FPS if mode=='reference' else None
        for a in actions:
            if not isinstance(a,dict) or a.get('who') not in place or a.get('do') not in EXTERNAL_ACTIONS:raise ValueError('Unsupported director action')
            verb=a['do'];at=a.get('at');numeric=lambda x,lo,hi:type(x) in (int,float) and lo<=x<=hi
            if not numeric(at,0,duration-1e-8 if duration is not None else 0):raise ValueError('Invalid director action time')
            extra={'walk':{'to'},'run':{'to'},'hug':{'to'},'high_five':{'to'},'help_up':{'target'},'face':{'face'},'turn':{'yaw'},'look':{'turn','nod'},'point':{'xy'}}.get(verb,set())
            if set(a)-({'who','do','at'}|extra):raise ValueError('Unsupported director action field')
            if verb in ('walk','run','point'):
                v=a.get('xy' if verb=='point' else 'to')
                if not isinstance(v,list) or len(v)!=2 or not all(numeric(x,-720,720) for x in v):raise ValueError('Movement/point needs bounded destination')
            if verb in ('hug','high_five','help_up'):
                target=a.get('target' if verb=='help_up' else 'to')
                if target not in place or target==a['who']:raise ValueError('Interaction requires a distinct placed actor')
            if verb=='face' and a.get('face') not in MOODS:raise ValueError('Unsupported facial expression')
            if verb=='turn' and not numeric(a.get('yaw'),-360,360):raise ValueError('Invalid turn angle')
            if verb=='look' and (not numeric(a.get('turn',0),-90,90) or not numeric(a.get('nod',0),-60,60)):raise ValueError('Invalid look angles')
        for s in shots:
            if not isinstance(s,dict) or set(s)-{'at','on','size','move','amount','az','follow','height'} or s.get('at')!=0 or s.get('size') not in ('wide','medium','close') or s.get('move','hold') not in CAMERA_MOVES:raise ValueError('Unsupported director camera')
            amount=s.get('amount',0);az=s.get('az',0)
            if type(amount) not in (int,float) or not 0<=amount<=.6 or (s.get('move','hold')=='hold' and amount!=0) or type(az) not in (int,float) or not -180<=az<=180 or type(s.get('follow',False)) is not bool or s.get('height','chest') not in ('chest','shoulder','ground','high'):raise ValueError('Invalid camera motion or framing')
            roles=s.get('on');roles=[roles] if isinstance(roles,(str,dict)) else roles
            allowed=set(place) | ({'prop:'+p['name'] for p in new.get('props',[])} if allow_props else set())
            def valid_target(r):
                if isinstance(r,str):return r in allowed
                return (allow_props and isinstance(r,dict) and set(r) <= {'pos','size','yaw'} and
                        all(isinstance(r.get(k),list) and len(r[k])==3 and all(type(x) in (int,float) and -120<=x<=120 for x in r[k]) for k in ('pos','size')) and
                        all(x>0 for x in r['size']) and type(r.get('yaw',0)) in (int,float) and -360<=r.get('yaw',0)<=360)
            if not isinstance(roles,list) or not roles or not all(valid_target(r) for r in roles):raise ValueError('Invalid camera target')
        if len(shots)!=1:raise ValueError('Draft requires one initial camera per beat')
        old.update(set=new['set'],place=place,do=actions,shots=shots,life=[0,0],review={'visual':False,'notes':''})
        if mode=='reference':
            if not isinstance(new.get('description'),str) or not new['description'].strip():raise ValueError('Missing shot description')
            old['description']=new['description']
    return out


def draft(d,cast=None,endpoint=None,model=None,key_env=None,allow_external=False,images=False,apply=False):
    d=Path(d);mode=workflow.mode(d);path=d/('reference_plan.json' if mode=='reference' else 'plan.json')
    with workflow.lock(d):
        plan=read(path);available=catalog_ids();sig=digest(path)
        if apply and any(b.get('review',{}).get('visual') or any(b.get(k) for k in ('motion','physics','actor_keys','wardrobe','outfit_assets','props','articulated','articulation')) for b in plan['beats']):raise ValueError('Existing reviewed or advanced direction must be merged manually with director draft')
        if images and not endpoint:raise ValueError('Image inference requires explicit configured provider')
        if endpoint:
            if not allow_external or not model:raise ValueError('Explicit model and --allow-external required (script/evidence may leave computer)')
            if mode=='reference' and not images:raise ValueError('Reference direction requires --images or manual evidence-based authoring')
            proposal=model_plan(d,plan,mode,available,endpoint,model,key_env,images)
        else:
            if mode=='reference':raise ValueError('Reference direction needs a configured multimodal provider or manual native scene authoring')
            proposal=local_plan(plan,cast or plan.get('cast',{}),available)
        if digest(path)!=sig:raise ValueError('Source plan changed during direction')
        result=validate_draft(plan,proposal,mode,available)
        from director_engine.continuity import review as continuity_review
        out=d/'director_draft.json';write(out,{'continuity':continuity_review(result),'source_plan_sha256':sig,'provider':'external_model' if endpoint else 'local_rules','review_required':True,'plan':result})
        if apply:
            if digest(path)!=sig:raise ValueError('Source plan changed during direction')
            write(path,result)
        return {'draft':str(out),'applied':apply,'review_required':True,'beats':len(result['beats'])}
