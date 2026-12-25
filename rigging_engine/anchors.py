"""Measured articulated bone endpoints and native prop position attachments."""
import bisect
import copy
import math
from reference_engine.common import identifier


def mapping(specs):
    """CLI NAME:BONE:head|tail. The anatomical mapping is explicitly authored."""
    result={}
    for s in specs:
        parts=s.split(':')
        if len(parts)!=3:raise ValueError('Use anchor NAME:BONE:head or NAME:BONE:tail')
        name,bone,point=parts;identifier(name)
        if name in result or not bone or point not in ('head','tail'):raise ValueError('Invalid or duplicate measured anchor')
        result[name]={'bone':bone,'point':point}
    if len(result)>32:raise ValueError('At most 32 articulated anchors')
    return result


def validate(report):
    defs=report.get('anchors',{});samples=report['samples']
    if not isinstance(defs,dict) or len(defs)>32:raise ValueError('Invalid anchor map')
    for name,spec in defs.items():
        identifier(name)
        if not isinstance(spec,dict) or set(spec)!={'bone','point'} or not isinstance(spec['bone'],str) or not spec['bone'] or spec['point'] not in ('head','tail'):raise ValueError('Invalid anchor definition')
    for sample in samples:
        pts=sample.get('anchors',{})
        if not isinstance(pts,dict) or set(pts)!=set(defs) or any(not isinstance(p,list) or len(p)!=3 or any(type(v) not in (int,float) or not math.isfinite(v) or abs(v)>10000 for v in p) for p in pts.values()):raise ValueError('Incomplete or invalid articulated anchor samples')
    return defs


def local_at(samples,name,t):
    i=bisect.bisect_left(samples,t,key=lambda s:s['time'])
    if i==0:return samples[0]['anchors'][name]
    if i==len(samples):return samples[-1]['anchors'][name]
    a,b=samples[i-1],samples[i];u=(t-a['time'])/(b['time']-a['time'])
    return [x+(y-x)*u for x,y in zip(a['anchors'][name],b['anchors'][name])]


def attachments(raw,defs):
    if not isinstance(raw,list) or len(raw)>32:raise ValueError('Invalid articulated prop attachment list')
    result=[];seen=set()
    for s in raw:
        if not isinstance(s,dict) or set(s)-{'prop','anchor','offset','yaw'} or s.get('anchor') not in defs:raise ValueError('Unknown measured prop anchor')
        prop=identifier(s['prop']);offset=s.get('offset',[0,0,0]);yaw=s.get('yaw',0.)
        if prop in seen or not isinstance(offset,list) or len(offset)!=3 or any(type(v) not in (int,float) or not math.isfinite(v) or abs(v)>100 for v in offset) or type(yaw) not in (int,float) or not math.isfinite(yaw) or abs(yaw)>360:raise ValueError('Invalid or duplicate articulated attachment')
        seen.add(prop);result.append({'prop':prop,'anchor':s['anchor'],'offset':offset,'yaw':yaw})
    return result


def bake(scene,props,frames,fps):
    from physics_engine.assets import supports
    props=copy.deepcopy(props);actors={a.name:a for a in scene.actors};by_name={};used=set()
    for p in props:by_name.setdefault(p.get('name'),[]).append(p)
    records=[]
    for role,specs in scene.articulated_attachments.items():
        actor=actors[role]
        for spec in specs:
            name=spec['prop'];matches=by_name.get(name,[])
            if name in used or len(matches)!=1 or not supports(matches[0],'attachment') or matches[0].get('path') or matches[0].get('orientation_path'):raise ValueError('Articulated attachment requires unique unanimated named library prop')
            used.add(name);p=matches[0];path=[]
            for i,frame in enumerate(frames):
                state=frame['actors'][role]
                if not state['vis']:raise ValueError('Whole-beat articulated attachment requires visible actor')
                t=i/fps;local=local_at(actor.articulated_bounds,spec['anchor'],t);local=[x*actor.articulated_scale+off for x,off in zip(local,spec['offset'])];x,y,z=state['loc'];angle=state['yaw'];c,s=math.cos(angle),math.sin(angle)
                path.append([t,x+c*local[0]-s*local[1],y+s*local[0]+c*local[1],math.degrees(angle)+spec['yaw'],z+local[2],0,p.get('scale',1.)])
            p['path']=path;records.append({'actor':role,'prop':name,'anchor':spec['anchor'],'samples':len(path)})
    return props,{'attachments':records,'limits':'Measured bone endpoint position plus actor-root offset and yaw; not bone-local rotation, grasp geometry, timed release or mesh collision.'}
