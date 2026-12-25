"""Integrity-bound local articulated pose envelopes for native framing and overlap checks."""
import bisect
import math


def validate(report, asset, files, duration):
    if not isinstance(report,dict) or report.get('schema')!='articulated-bounds/v1' or report.get('asset')!=asset or report.get('files')!=files:raise ValueError('Rig bounds do not match registered model/action')
    samples=report['samples'];fps=report['fps']
    if type(fps) is not int or not 1<=fps<=120 or not isinstance(samples,list) or not 2<=len(samples)<=20000:raise ValueError('Invalid rig bounds clock')
    last=-1
    for s in samples:
        t=s['time'];lo=s['min'];hi=s['max'];head=s['head']
        if type(t) not in (int,float) or not math.isfinite(t) or t<=last or t<0 or last>=0 and t-last>1/fps+1e-7:raise ValueError('Invalid rig bounds sampling interval')
        if any(not isinstance(p,list) or len(p)!=3 or any(type(x) not in (int,float) or not math.isfinite(x) or abs(x)>10000 for x in p) for p in (lo,hi,head)):raise ValueError('Invalid rig envelope coordinate')
        if any(not a<b or not a-1e-6<=c<=b+1e-6 for a,b,c in zip(lo,hi,head)):raise ValueError('Head must lie inside nondegenerate rig bounds')
        last=t
    if samples[0]['time']!=0 or last+1e-8<duration:raise ValueError('Rig bounds must cover full beat')
    from .anchors import validate as validate_anchors
    validate_anchors(report)
    return samples


def lowest(samples,t):
    """Interpolate measured local minimum Z on the rig's own sample clock."""
    i=bisect.bisect_left(samples,t,key=lambda s:s['time'])
    if i==0:return samples[0]['min'][2]
    if i==len(samples):return samples[-1]['min'][2]
    a,b=samples[i-1],samples[i];q=(t-a['time'])/(b['time']-a['time'])
    return a['min'][2]+q*(b['min'][2]-a['min'][2])


def world(samples, t, location, yaw, scale):
    """Union adjacent sampled boxes; exact sample uses its own bounds. Head is interpolated."""
    # bisect using key avoids allocating a clock for each native camera query.
    i=bisect.bisect_left(samples,t,key=lambda s:s['time'])
    if i==0:a=b=samples[0]
    elif i==len(samples):a=b=samples[-1]
    elif abs(samples[i]['time']-t)<1e-8:a=b=samples[i]
    else:a,b=samples[i-1],samples[i]
    q=(t-a['time'])/(b['time']-a['time']) if a is not b else 0.
    lo=[min(x,y) for x,y in zip(a['min'],b['min'])];hi=[max(x,y) for x,y in zip(a['max'],b['max'])];head=[x+(y-x)*q for x,y in zip(a['head'],b['head'])]
    c,s=math.cos(yaw),math.sin(yaw);x,y,z=location
    def transform(p):return (x+scale*(c*p[0]-s*p[1]),y+scale*(s*p[0]+c*p[1]),z+scale*p[2])
    pts=[transform((a,b,c)) for a in (lo[0],hi[0]) for b in (lo[1],hi[1]) for c in (lo[2],hi[2])];mn=tuple(min(p[i] for p in pts) for i in range(3));mx=tuple(max(p[i] for p in pts) for i in range(3))
    return {'min':mn,'max':mx,'head':transform(head),'top':mx[2]}
