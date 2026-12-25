"""Convert reviewed phoneme timings into explicitly mapped articulated facial shape keys."""
import copy,math
from motion_engine.dialogue import schedule,GROUPS
from .native_armature import validate_action


def apply(action,segments,object_name,mapping,transition=.045):
    validate_action(action);duration=action['frames'][-1]['time']
    if not isinstance(object_name,str) or not object_name or not isinstance(mapping,dict) or set(mapping)-set(GROUPS) or not mapping or not math.isfinite(transition) or not 0<=transition<=.2:raise ValueError('Invalid facial mapping or transition')
    shapes=set()
    for row in mapping.values():
        if not isinstance(row,dict) or any(not isinstance(k,str) or not k or type(v) not in (int,float) or not 0<=v<=1 for k,v in row.items()):raise ValueError('Invalid named facial shape weights')
        shapes.update(row)
    if not 1<=len(shapes)<=128:raise ValueError('Invalid shape count')
    events={0.:'rest',duration:'rest'}
    for e in schedule(segments,duration):events[e['at']]=e['viseme']
    if any(v!='rest' and v not in mapping for v in events.values()):raise ValueError('Missing mapped phoneme/viseme')
    times=sorted(events);weights=lambda v:{n:mapping.get(v,{}).get(n,0.) for n in shapes};keys={0.:weights(events[0.])}
    for i,t in enumerate(times[1:],1):
        previous=weights(events[times[i-1]]);current=weights(events[t]);half=min(transition/2,(t-times[i-1])/2,(times[i+1]-t)/2 if i+1<len(times) else transition/2)
        if half>0:
            keys[t-half]=previous;keys[min(duration,t+half)]=current
        else:keys[t]=current
    keys[duration]=weights(events[duration]);result=copy.deepcopy(action);tracks=result.setdefault('shape_tracks',[]);existing={(r['object'],r['shape']) for r in tracks}
    for shape in sorted(shapes):
        if (object_name,shape) in existing:raise ValueError('Facial shape conflicts with existing authored track')
        tracks.append({'object':object_name,'shape':shape,'keys':[[float(t),float(keys[t][shape])] for t in sorted(keys)]})
    return validate_action(result)
