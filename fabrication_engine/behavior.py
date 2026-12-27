"""Deterministic functional state and animation on the canonical frame clock."""
import copy
from .contracts import fields, require, identifier, integer, number, text

MAX_FRAMES=4096
MAX_KEYS=4096

def _value(value):
    require(type(value) in (str,int,float,bool),'Functional data must be scalar')
    if type(value) in (int,float):number(value,-1e9,1e9,'functional value')
    if isinstance(value,str):require(len(value)<=8192 and all(ord(c)>=32 or c=='\n' for c in value),'Invalid functional text')
    return value

def _mapping(data):
    require(isinstance(data,dict) and len(data)<=128,'Invalid functional data')
    for key,v in data.items():identifier(key);_value(v)
    return data

def _patch(p,initial):
    _mapping(p);require(set(p)<=set(initial),'Patch targets unknown data')
    for k,v in p.items():
        a=initial[k];require(type(a)==type(v) or type(a) in (int,float) and type(v) in (int,float),'Functional data type changed')
    return p

def validate(program):
    fields(program,('frames','fps','initial','states','initial_state','events','transitions','tracks'),('delivery',),label='functional program')
    require(program.get('delivery','atlas') in ('atlas','stream'),'Unknown functional delivery')
    from production_engine.time_contracts import validate_rational_fps
    count=integer(program['frames'],1,MAX_FRAMES,'program frame count')
    try:
        validate_rational_fps(program)
    except Exception as exc:
        raise ValueError(f'Invalid functional clock fps: {exc}') from exc
    initial=_mapping(program['initial']);states=program['states']
    require(isinstance(states,dict) and 1<=len(states)<=64,'Invalid functional states')
    for name,patch in states.items():identifier(name);_patch(patch,initial)
    require(program['initial_state'] in states,'Unknown initial state')
    transitions=program['transitions'];require(isinstance(transitions,list) and len(transitions)<=256,'Transition budget exceeded')
    index={}
    for row in transitions:
        fields(row,('from','event','to'),('set',),'functional transition')
        a,b=row['from'],row['to'];event=identifier(row['event'])
        require(a in states and b in states and (a,event) not in index,'Unknown or ambiguous transition')
        _patch(row.get('set',{}),initial);index[a,event]=row
    events=program['events'];require(isinstance(events,list) and len(events)<=MAX_KEYS,'Event budget exceeded')
    prev=-1;state=program['initial_state']
    for row in events:
        fields(row,('frame','event'),('set',),'functional event')
        f=integer(row['frame'],0,count-1,'event frame');require(f>=prev,'Events must be ordered');prev=f
        event=identifier(row['event']);require((state,event) in index,'Event has no transition in current state: '+event)
        state=index[state,event]['to'];_patch(row.get('set',{}),initial)
    tracks=program['tracks'];require(isinstance(tracks,dict) and len(tracks)<=128,'Invalid animation tracks')
    total=0
    for k,row in tracks.items():
        require(k in initial and type(initial[k]) in (int,float),'Numeric track needs numeric initial data')
        fields(row,('keys','interpolation'),('round',),'animation track')
        require(row['interpolation'] in ('step','linear','ease_in','ease_out','smoothstep'),'Unknown interpolation')
        if 'round' in row:integer(row['round'],0,6,'animation precision')
        keys=row['keys'];require(isinstance(keys,list) and keys,'Missing animation keys')
        total+=len(keys);require(total<=MAX_KEYS,'Animation key budget exceeded')
        previous=-1
        for pair in keys:
            require(isinstance(pair,list) and len(pair)==2,'Animation key must be [frame,value]')
            f=integer(pair[0],0,count-1,'animation key frame');require(f>previous,'Animation keys must strictly increase');previous=f
            number(pair[1],-1e9,1e9,'animation value')
        require(keys[0][0]==0,'Animation track must define frame zero')
        # Animated properties have exclusive ownership; state changes must not silently overwrite them.
        require(all(k not in p for p in states.values()) and all(k not in r.get('set',{}) for r in transitions+events),'Animated field has multiple writers: '+k)
    return index

def _sample(row,frame):
    from bisect import bisect_right
    keys=row['keys'];i=bisect_right([k[0] for k in keys],frame)-1;a,v=keys[i]
    if i==len(keys)-1 or row['interpolation']=='step':out=v
    else:
        b,w=keys[i+1];t=(frame-a)/(b-a);mode=row['interpolation']
        if mode=='ease_in':t=t*t
        elif mode=='ease_out':t=1-(1-t)**2
        elif mode=='smoothstep':t=t*t*(3-2*t)
        out=v+(w-v)*t
    if 'round' in row:
        out=round(out,row['round'])
        if row['round']==0:out=int(out)
    return out

class Program:
    def __init__(self,program):
        self.spec=copy.deepcopy(program);self.index=validate(self.spec)
    def at(self,frame):
        p=self.spec;integer(frame,0,p['frames']-1,'canonical frame')
        state=p['initial_state'];data={**p['initial'],**p['states'][state]}
        for row in p['events']:
            if row['frame']>frame:break
            t=self.index[state,row['event']];state=t['to']
            data.update(p['states'][state]);data.update(t.get('set',{}));data.update(row.get('set',{}))
        for key,row in p['tracks'].items():data[key]=_sample(row,frame)
        return {'frame':frame,'state':state,'data':data}

def compile_recipe(spec):
    """Bake only distinct, evaluated compositions into the ordinary display registry.

    The authored program remains in the immutable recipe. Schedules are derived
    from its canonical frames, not supplied by a separate unprotected clock.
    """
    if 'programs' not in spec:return spec,{}
    from .layout import expand
    from .publication import token
    result=copy.deepcopy(spec);programs=result['programs']
    require(isinstance(programs,dict) and 1<=len(programs)<=8,'Invalid surface program map')
    displays=result.setdefault('displays',{});art=result['artworks'];schedules={}
    total_work=0;all_frames=set();all_fps=set()
    for surface,definition in sorted(programs.items()):
        identifier(surface);require(surface in result['surfaces'] and surface not in displays,'Program surface missing or has another state owner')
        base=result['surfaces'][surface].get('artwork');require(base in art and 'layout' in art[base],'Program requires structured source artwork')
        # Distinct dynamic surfaces cannot silently rewrite a shared initial artwork.
        require(sum(s.get('artwork')==base for s in result['surfaces'].values())==1,'Program source artwork must belong to one surface')
        require(all(base not in r['states'].values() for r in displays.values()),'Program source artwork already belongs to a display')
        template=copy.deepcopy(art[base]);p=Program(definition);n=p.spec['frames'];all_frames.add(n);all_fps.add(p.spec['fps'])
        if definition.get('delivery')=='stream':
            draft=copy.deepcopy(template);draft['data']={**draft.get('data',{}),**p.at(0)['data']}
            art[base]=expand(draft)
            schedules[surface]={'frames':n,'fps':p.spec['fps'],'keys':[[f,f'frame_{f:04d}'] for f in range(n)]}
            continue
        w,h=template['size'];total_work+=n*w*h;require(total_work<=134_217_728,'Functional composition work budget exceeded')
        states={};seen={};keys=[];previous=None
        for frame in range(n):
            draft=copy.deepcopy(template);draft['data']={**draft.get('data',{}),**p.at(frame)['data']}
            flattened=expand(draft);fingerprint=token(flattened)
            if fingerprint not in seen:
                i=len(seen);require(i<256,'Distinct functional frame budget exceeded')
                state='frame_'+str(i).zfill(4);name=base if i==0 else 'program_'+surface+'_'+str(i).zfill(4)
                if i:require(name not in art,'Generated artwork name collision')
                identifier(name);art[name]=flattened;states[state]=name;seen[fingerprint]=state
            state=seen[fingerprint]
            if state!=previous:keys.append([frame,state]);previous=state
        require(len(states)>=2,'Functional program has no changing visual output')
        displays[surface]={'initial':keys[0][1],'states':states}
        schedules[surface]={'frames':n,'fps':p.spec['fps'],'keys':keys}
    require(len(all_frames)==len(all_fps)==1,'Surface programs must share one canonical clock')
    return result,schedules
