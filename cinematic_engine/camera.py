"""Cut-aware camera filtering and optical focus; pure Python for deterministic tests."""
import math
from copy import deepcopy

def sub(a,b): return tuple(x-y for x,y in zip(a,b))
def length(v): return math.sqrt(sum(x*x for x in v))
def unit(v):
    n=length(v)
    if n<1e-8: raise ValueError('Camera and target coincide')
    return tuple(x/n for x in v)

def spans(frames):
    a=0
    for i in range(1,len(frames)):
        if frames[i].get('cut',0)!=frames[i-1].get('cut',0): yield a,i; a=i
    if frames: yield a,len(frames)

def smooth(values,radius):
    if not radius or len(values)<3: return list(values)
    result=list(values)
    for i in range(1,len(values)-1):
        r=min(radius,i,len(values)-1-i)
        weights=[r+1-abs(j-i) for j in range(i-r,i+r+1)]
        result[i]=sum(values[j]*w for j,w in zip(range(i-r,i+r+1),weights))/sum(weights)
    return result

def unwrap(angles):
    out=[]
    for v in angles: out.append(v if not out else out[-1]+(v-out[-1]+180)%360-180)
    return out

def prepare(frames,c):
    result=deepcopy(frames)
    for a,z in spans(result):
        fs=result[a:z]; r=c['smooth_frames']
        if r:
            for key in ('pos','target'):
                axes=[smooth([f['cam'][key][j] for f in fs],r) for j in range(3)]
                for i,f in enumerate(fs): f['cam'][key]=[ax[i] for ax in axes]
            for k in ('fov','roll','sx','sy'):
                vals=[f['cam'][k] for f in fs]; vals=unwrap(vals) if k=='roll' else vals
                for f,v in zip(fs,smooth(vals,r)): f['cam'][k]=v
        for f in fs:
            cam=f['cam']; unit(sub(cam['target'],cam['pos']))
            if c['focal_length'] is not None: cam['fov']=math.degrees(2*math.atan(12/c['focal_length']))
            if not .37<=cam['fov']<=172.8: raise ValueError('Invalid camera field of view')
    return result

def interpolate(keys,frame,field,default):
    if frame<=keys[0]['frame']: return keys[0].get(field,default)
    for l,r in zip(keys,keys[1:]):
        if frame<=r['frame']:
            u=(frame-l['frame'])/(r['frame']-l['frame']); u=u*u*(3-2*u)
            v=l.get(field,default); return v+(r.get(field,v)-v)*u
    return keys[-1].get(field,default)

def actor_anchor(state,offset):
    # Preserve explicit relative offsets. For the default legacy eye-height anchor,
    # managed characters track actual posed head centers (including sitting/falling).
    if tuple(offset)==(0,0,4.5) and 'head_world' in state:return state['head_world']
    return [x+y for x,y in zip(state['loc'],offset)]

def focus(frames,c):
    if c['focus_mode']=='off' or (c['focus_mode']=='native' and not c['focus_smooth_frames']): return [None]*len(frames)
    if c['focus_mode']=='keys' and c['focus_keys'][-1]['frame']>=len(frames): raise ValueError('Focus key lies outside the baked shot')
    dist=[]; mode=c['focus_mode']
    for i,f in enumerate(frames):
        cam=f['cam']; direction=unit(sub(cam['target'],cam['pos'])); ap=c['aperture']
        if mode=='keys':
            d=interpolate(c['focus_keys'],i,'distance',1)
            # Aperture is an independent track: omitted keys hold/interpolate between explicit aperture changes.
            apertures=[{'frame':0,'aperture':c['focus_keys'][0].get('aperture',ap or 4.)}]+[k for k in c['focus_keys'][1:] if 'aperture' in k]
            ap=interpolate(apertures,i,'aperture',ap or 4.)
        else:
            p=cam['target']
            if mode=='point': p=c['focus_point']
            elif mode=='actor':
                a=f['actors'].get(c['focus_actor'])
                if not a or not a.get('vis',True): raise ValueError(f'Focus actor absent/hidden at frame {i}: {c["focus_actor"]}')
                p=actor_anchor(a,c['focus_offset'])
            d=sum(x*y for x,y in zip(sub(p,cam['pos']),direction))
            if d<=.01: raise ValueError(f'Focus plane behind camera at frame {i}')
        dist.append([d,ap])
    for a,z in spans(frames):
        for j,d in enumerate(smooth([x[0] for x in dist[a:z]],c['focus_smooth_frames']),a): dist[j][0]=d
    return dist

def box_entry(origin,destination,lo,hi):
    """Segment slab intersection; return first fraction, not distance."""
    t0,t1=0.,1.
    for a,b,l,h in zip(origin,destination,lo,hi):
        d=b-a
        if abs(d)<1e-10:
            if not l<=a<=h: return None
        else:
            x,y=sorted(((l-a)/d,(h-a)/d)); t0=max(t0,x); t1=min(t1,y)
            if t0>t1: return None
    return t0

def collision_adjust(frames,boxes,c):
    """Only registered static occluders; bounded dolly toward target, never changes cut clock."""
    reports=[]
    if c['collision']=='legacy': return reports
    for i,f in enumerate(frames):
        cam=f['cam']; o=cam['target']; p=cam['pos']; d=length(sub(p,o)); hits=[]
        for name,lo,hi in boxes:
            t=box_entry(o,p,lo,hi)
            if t is not None and t*d>1.2: hits.append((t,name)) # don't hide/avoid intended subject
        if not hits: continue
        t,name=min(hits); factor=t-c['collision_margin']/d; fixed=False
        if c['collision']=='dolly' and factor>0 and 1-factor<=c['max_dolly_fraction']:
            cam['pos']=[x+(y-x)*factor for x,y in zip(o,p)]; fixed=True
        reports.append(dict(frame=i,object=name,corrected=fixed,original_distance=d,corrected_distance=d*factor if fixed else d))
    return reports

def cross(a,b): return (a[1]*b[2]-a[2]*b[1],a[2]*b[0]-a[0]*b[2],a[0]*b[1]-a[1]*b[0])
def dot(a,b): return sum(x*y for x,y in zip(a,b))

def framing(frames,c,aspect):
    """Bounded optical-axis correction using explicit actor anchors, not full silhouette guarantees."""
    if not c['frame_subjects']: return []
    result=[]
    for i,fr in enumerate(frames):
        cam=fr['cam']; direction=unit(sub(cam['target'],cam['pos'])); axis=cross(direction,(0,0,1))
        if length(axis)<1e-6: axis=(1,0,0)
        right=unit(axis); up=unit(cross(right,direction)); roll=math.radians(cam.get('roll',0))
        right,up=tuple(math.cos(roll)*x+math.sin(roll)*y for x,y in zip(right,up)),tuple(-math.sin(roll)*x+math.cos(roll)*y for x,y in zip(right,up))
        def evaluate(d,r,u):
            projected=[]
            for name in c['frame_subjects']:
                state=fr['actors'].get(name)
                if not state or not state.get('vis',True): raise ValueError(f'Framing actor absent/hidden at frame {i}: {name}')
                anchor=actor_anchor(state,c['focus_offset']); v=sub(anchor,cam['pos']); depth=dot(v,d)
                if depth<=.01: projected.append((name,None,None,anchor)); continue
                h=math.tan(math.radians(cam['fov'])/2)*depth
                projected.append((name,dot(v,r)/(h*aspect)-2*cam['sx']/aspect,dot(v,u)/h-2*cam['sy'],anchor))
            return projected
        points=evaluate(direction,right,up); limit=1-2*c['frame_margin']; outside=[p[0] for p in points if p[1] is None or max(abs(p[1]),abs(p[2]))>limit]
        if not outside: continue
        rec={'frame':i,'outside':outside,'reframed':False,'degrees':0.}
        if c['max_reframe_degrees']>0 and all(p[1] is not None for p in points):
            center=[sum(p[3][j] for p in points)/len(points) for j in range(3)]; wanted=unit(sub(center,cam['pos'])); angle=math.degrees(math.acos(max(-1,min(1,dot(direction,wanted)))))
            if 0<angle<=c['max_reframe_degrees'] and abs(cam['sx'])<1e-8 and abs(cam['sy'])<1e-8:
                nr=unit(cross(wanted,(0,0,1))) if length(cross(wanted,(0,0,1)))>1e-6 else right; nu=unit(cross(nr,wanted)); nr,nu=tuple(math.cos(roll)*x+math.sin(roll)*y for x,y in zip(nr,nu)),tuple(-math.sin(roll)*x+math.cos(roll)*y for x,y in zip(nr,nu))
                after=evaluate(wanted,nr,nu); remaining=[p[0] for p in after if p[1] is None or max(abs(p[1]),abs(p[2]))>limit]
                if len(remaining)<len(outside):
                    distance=length(sub(cam['target'],cam['pos'])); cam['target']=[x+y*distance for x,y in zip(cam['pos'],wanted)]; rec.update(reframed=True,degrees=angle,remaining=remaining)
        result.append(rec)
    return result
