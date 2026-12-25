"""Beta-inspired cloud presentation on Studio's canonical clock (MIT source reference).
The renderer consumes bounded, deterministic native samples; no imported camera or timeline.
"""
import math
from director_engine.creative.contracts import fields, ident, integer, number, need, token
from reference_engine.common import digest
from pathlib import Path

UPSTREAM='7142ea3a5b8daee3df8248a491de429b4decbf12'


def definition(raw, total):
    fields(raw,('id','kind','start_frame','end_frame','anchor','offset','seed'),('size','count','intensity','speed'),label='timed effect')
    ident(raw['id']);need(raw['kind']=='raincloud','unsupported timed effect')
    a=integer(raw['start_frame'],0,total-1,'effect start');integer(raw['end_frame'],a+1,total,'effect end')
    anchor=raw['anchor'];fields(anchor,('space',),('actor',),label='effect anchor');need(anchor['space'] in ('world','actor'),'unknown effect space')
    if anchor['space']=='actor':ident(anchor.get('actor'),'effect actor')
    else:need('actor' not in anchor,'world anchor cannot specify actor')
    offset=raw['offset'];need(isinstance(offset,list) and len(offset)==3,'effect offset must be XYZ');[number(v,-1000,1000,'effect offset') for v in offset]
    size=raw.get('size',2.0);number(size,.1,20,'cloud size');count=integer(raw.get('count',64),1,512,'rain count');integer(raw['seed'],0,2**32-1,'effect seed')
    intensity=number(raw.get('intensity',.7),0.01,1,'effect intensity');speed=number(raw.get('speed',1.),.05,10,'effect speed')
    return {**raw,'size':size,'count':count,'intensity':intensity,'speed':speed}


def revision(spec):
    return token({'algorithm':'studio-raincloud/v1','upstream':UPSTREAM,'implementation':digest(Path(__file__)),'spec':spec})


def compile_effects(raw,plan,clock):
    from director_engine.creative.contracts import array
    seen=set();fps=clock['fps'];defs=[]
    for row in array(raw,64,'timed effects'):
        spec=definition(row,clock['total_frames']);name=spec['id'];need(name not in seen,'duplicate timed effect');seen.add(name);defs.append(spec)
        for b,seg in zip(plan['beats'],clock['segments']):
            a=max(spec['start_frame'],seg['start_frame']);z=min(spec['end_frame'],seg['end_frame'])
            if a>=z:continue
            if spec['anchor']['space']=='actor':need(spec['anchor']['actor'] in b['place'],'missing effect anchor actor: '+name)
            b.setdefault('physics',{}).setdefault('effects',[]).append({'kind':'raincloud','at':(a-seg['start_frame'])/fps,'until':(z-seg['start_frame'])/fps,'raincloud':spec,'segment_start_frame':seg['start_frame'],'fps':fps})
    return defs


def cloud_state(e,frame,actor_position=None):
    """Sample canonical phase and position independent of clip/cut selection."""
    spec=e['raincloud'];g=e['segment_start_frame']+frame;fps=e['fps'];age=(g-spec['start_frame'])/fps
    if not spec['start_frame']<=g<spec['end_frame']:return None
    offset=spec['offset'];base=actor_position if spec['anchor']['space']=='actor' else (0,0,0)
    if base is None:raise ValueError('Missing raincloud actor position')
    t=g/fps;pop=min(1.,age/.22);pop=max(.01,pop*(1+.18*math.sin(pop*math.pi)))
    center=(base[0]+offset[0]+.15*math.sin(t*1.7),base[1]+offset[1]+.1*math.cos(t*1.3),base[2]+offset[2])
    return {'position':center,'scale':spec['size']*pop,'age':age,'rain':age>=.25,'global_frame':g}


def rain_samples(e,frame,actor_position=None,randoms=None):
    from .effects import sample
    state=cloud_state(e,frame,actor_position)
    if state is None or not state['rain']:return []
    spec=e['raincloud'];x,y,z=state['position'];s=spec['size'];age=state['age']
    rain={'kind':'rain','at':0.,'until':(spec['end_frame']-spec['start_frame'])/e['fps'], 'pos':[x,y,z-2.5*s],'size':[2*s,2*s,5*s],'wind':[0,0,0],'seed':spec['seed'],'count':spec['count'],'intensity':spec['intensity'],'scale':.5,'speed':spec['speed'],'fade_in':0.,'fade_out':0.}
    return sample(rain,age,randoms)
