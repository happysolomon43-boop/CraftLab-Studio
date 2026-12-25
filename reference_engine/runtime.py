"""Frame-locked adapter for Town's native scene builder. No word-timing fabrication."""
import copy
import os
import sys
from .common import *

def town():
    tools=str(B/'tools')
    if tools not in sys.path: sys.path.insert(0,tools)
    import plan_story as p
    return p

def load_clip(d,document=None):
    from studio_core.types import parse_fps
    p=town(); doc=read(Path(d)/'reference_plan.json') if document is None else document
    fps_val=parse_fps(doc.get('fps',30)); fps_f=fps_val.to_float(); fps_out=fps_val.num if fps_val.den==1 else fps_val.as_str()
    plan=p.Plan.__new__(p.Plan)
    plan.clip=str(d); plan.p=copy.deepcopy(doc); plan.tm=None; plan.fps=fps_out
    for b in plan.p['beats']:
        b['_t0']=b['start_frame']/fps_f; b['_t1']=b['end_frame']/fps_f; b['_wt']=[]
        b.setdefault('text',''); b.setdefault('life',[0,0])
    plan.duration=doc['total_frames']/fps_f
    if any('display_tracks' in prop for beat in doc['beats'] for prop in beat.get('props',[])):
        from fabrication_engine.displays import validate_plan
        validate_plan(doc,{'total_frames':doc['total_frames']})
    def build(index=None):
        i=int(os.environ.get('SEG','0')) if index is None else index
        b=copy.deepcopy(plan.p['beats'][i]); previous=plan.p['beats'][i]; plan.p['beats'][i]=b
        # Native stage builder handles all supported actions/props. Replace its camera
        # with explicitly authored reference cameras (no auto-rotation or auto cuts).
        original=b['shots']; original_cast=plan.p['cast']; plan.p['cast']={**original_cast,**{role:plan.p['characters'][role]['wardrobe'][variant] for role,variant in b.get('wardrobe',{}).items()}}
        # A frame anchor exists even in animal-only or object-only shots.
        b['shots']=[dict(at=0,on={'x':0,'y':0},size='wide',height='high',move='hold',amount=0)]
        try:
            S=p.build_beat(plan,i)
        finally:
            b['shots']=original
            plan.p['beats'][i]=previous
            plan.p['cast']=original_cast
        S.cuts=[]
        S.actors=[a for a in S.actors if not a.name.startswith('_spot')]
        
        actors={a.name:a for a in S.actors}
        # Native creature paths are approximate; optional author-supplied sampled paths are frame-clock aligned.
        animals=[x for x in S.props if x.get('kind')=='turkey']
        for definition, prop in zip(b.get('turkeys',[]),animals):
            if definition.get('reference_path'):
                prop['path']=[tuple(key) for key in definition['reference_path']]
                prop['pos']=tuple([prop['path'][0][1],prop['path'][0][2],prop['path'][0][4]])

        # Optional precisely timed extra actor keys for bespoke choreography.
        for key in b.get('actor_keys',[]):
            a=actors[key['who']]
            if key.get('exact'):
                for ch in key['values']:
                    a.spring[ch]=None
            a.key(key['at'],key['values'],key.get('ease','linear'))
        for sh in b['shots']:
            def resolve(n):
                if isinstance(n,dict): return dict(pos=n['pos'],size=n['size'],yaw=n.get('yaw',0))
                if n.startswith('prop:'):
                    name=n[5:]
                    for prop in S.props:
                        if name in (prop.get('name'),prop.get('prop')):
                            return dict(pos=prop['pos'],size=prop['size'],yaw=prop.get('yaw',0))
                    raise ValueError(f'Unknown camera prop {name}')
                return actors[n]
            on=sh['on']; subject=[resolve(x) for x in on] if isinstance(on,list) else resolve(on)
            if 'keys' in sh:
                keys=sh['keys']; init=keys[0]['values']; c=S.cut(sh['at'],**init)
                subs=subject if isinstance(subject,list) else [subject]
                c.key(sh['at'],ease='linear',**init)
                c.info=dict(t=sh['at'],kind='reference_keyframes',subjects=[s for s in subs if hasattr(s,'bounds')],frame=init,fg=None)
                for k in keys[1:]: c.key(sh['at']+k['at'],ease=k.get('ease','linear'),**k['values'])
            else:
                opts={k:v for k,v in sh.items() if k not in ('at','on','keys')}
                opts.setdefault('move','hold'); opts.setdefault('drift',0); opts.setdefault('amount',0)
                p.C.shot(S,sh['at'],subject,**opts)
        return S
    return plan.fps,plan.segments(),lambda a,b:p.frames_of(a,b,plan.fps),build
