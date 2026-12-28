"""Bounded triangle surface distance and closed-solid separation at integer frames.

No convexification, root-envelope approximation or continuous-collision claim.
The rehearsal uses registry samples; the renderer repeats the check on actual
world-space evaluated component meshes after production transforms.
"""
import math
import heapq
import itertools
import numpy as np

KINDS={'mesh_surface_distance','mesh_clearance'}
MAX_PAIRS=250_000
MAX_WORK=8_000_000
EPS=1e-8


def need(ok,msg):
    if not ok:raise ValueError(msg)


def geometry(mesh):
    v=np.asarray(mesh['vertices'],float);f=np.asarray(mesh['triangles'])
    need(v.ndim==2 and v.shape[1]==3 and 3<=len(v)<=20000 and np.isfinite(v).all() and np.max(abs(v))<=10000,'Invalid relation vertices')
    need(f.ndim==2 and f.shape[1]==3 and f.dtype.kind in 'iu' and 1<=len(f)<=20000 and f.min()>=0 and f.max()<len(v),'Invalid relation triangles')
    t=v[f];need(np.all(np.linalg.norm(np.cross(t[:,1]-t[:,0],t[:,2]-t[:,0]),axis=1)>EPS),'Degenerate relation surface')
    return v,f,t


def dot(a,b):return np.sum(a*b,axis=-1)


def point_segment(p,a,b):
    d=b-a;q=np.clip(dot(p-a,d)/dot(d,d),0,1);return dot(p-a-q[...,None]*d,p-a-q[...,None]*d)


def point_triangle(p,t):
    a,b,c=t[:,0],t[:,1],t[:,2];u=b-a;v=c-a;n=np.cross(u,v);nn=dot(n,n);h=dot(p-a,n);q=p-h[:,None]*n/nn[:,None]-a
    uu=dot(u,u);uv=dot(u,v);vv=dot(v,v);qu=dot(q,u);qv=dot(q,v);den=uu*vv-uv*uv
    s=(vv*qu-uv*qv)/den;r=(uu*qv-uv*qu)/den
    d=np.where((s>=-EPS)&(r>=-EPS)&(s+r<=1+EPS),h*h/nn,np.inf)
    for x,y in ((a,b),(b,c),(c,a)):d=np.minimum(d,point_segment(p,x,y))
    return d


def segment_segment(a,b,c,d):
    u=b-a;v=d-c;w=a-c;uu=dot(u,u);uv=dot(u,v);vv=dot(v,v);uw=dot(u,w);vw=dot(v,w);den=uu*vv-uv*uv
    valid=den>1e-14*uu*vv;safe=np.where(valid,den,1);s=(uv*vw-vv*uw)/safe;t=(uu*vw-uv*uw)/safe
    diff=w+s[:,None]*u-t[:,None]*v;best=np.where(valid&(s>=0)&(s<=1)&(t>=0)&(t<=1),dot(diff,diff),np.inf)
    for p,x,y in ((a,c,d),(b,c,d),(c,a,b),(d,a,b)):best=np.minimum(best,point_segment(p,x,y))
    return best


def intersects_segment_triangle(p,q,t):
    a,b,c=t[:,0],t[:,1],t[:,2];u=b-a;v=c-a;direction=q-p;cross=np.cross(direction,v);den=dot(u,cross);valid=np.abs(den)>1e-12*np.linalg.norm(u,axis=1)*np.linalg.norm(cross,axis=1);safe=np.where(valid,den,1)
    delta=p-a;x=dot(delta,cross)/safe;y=dot(direction,np.cross(delta,u))/safe;z=dot(v,np.cross(delta,u))/safe
    return valid&(x>=-EPS)&(y>=-EPS)&(x+y<=1+EPS)&(z>=-EPS)&(z<=1+EPS)


def pair_distance(a,b,best=np.inf):
    """Squared triangle distances over corresponding vectorized pair arrays."""
    for i in range(3):
        j=(i+1)%3
        if np.any(intersects_segment_triangle(a[:,i],a[:,j],b)) or np.any(intersects_segment_triangle(b[:,i],b[:,j],a)):return 0.
        best=min(best,float(np.min(point_triangle(a[:,i],b))),float(np.min(point_triangle(b[:,i],a))))
        for k in range(3):best=min(best,float(np.min(segment_segment(a[:,i],a[:,j],b[:,k],b[:,(k+1)%3]))))
    return best


class SurfaceTree:
    """Median split over triangle centres; AABBs are only pruning bounds."""
    def __init__(self,triangles,indices=None):
        indices=np.arange(len(triangles)) if indices is None else indices
        subset=triangles[indices];self.lo=subset.min(axis=(0,1));self.hi=subset.max(axis=(0,1));self.count=len(indices);self.children=()
        if self.count<=8:self.indices=indices;return
        centres=subset.mean(axis=1);axis=int(np.argmax(np.ptp(centres,axis=0)));order=indices[np.argsort(centres[:,axis],kind='stable')];mid=len(order)//2
        self.children=(SurfaceTree(triangles,order[:mid]),SurfaceTree(triangles,order[mid:]));self.indices=None


def lower_bound(a,b):
    gap=np.maximum(0,np.maximum(a.lo-b.hi,b.lo-a.hi));return float(gap@gap)


def charge(budget,amount,limit=MAX_WORK):
    if budget is not None:
        budget[0]+=amount;need(budget[0]<=limit,'Aggregate mesh interface verification budget exceeded')


def surface_distance(left,right,budget=None):
    _,_,a=geometry(left);_,_,b=geometry(right)
    # Exact branch-and-bound: no convex approximation or sampled closest point.
    # Charge visited node pairs as well as exact triangle pairs; pathological
    # overlapping bounds fail closed rather than accepting a partial search.
    A,B=SurfaceTree(a),SurfaceTree(b);serial=itertools.count();queue=[(lower_bound(A,B),next(serial),A,B)];best=np.inf;tested=0;visited=0
    while queue:
        lower,_,u,v=heapq.heappop(queue)
        if lower>best+EPS**2:break
        visited+=1;charge(budget,1);need(visited<=MAX_PAIRS,'Triangle tree traversal budget exceeded')
        if not u.children and not v.children:
            count=u.count*v.count;tested+=count;charge(budget,count);need(tested<=MAX_PAIRS,'Triangle pair verification budget exceeded')
            best=pair_distance(np.repeat(a[u.indices],v.count,axis=0),np.tile(b[v.indices],(u.count,1,1)),best)
            if best<=EPS**2:return 0.
        else:
            pairs=((x,v) for x in u.children) if u.children and (not v.children or u.count>=v.count) else ((u,x) for x in v.children)
            for x,y in pairs:
                d=lower_bound(x,y)
                if d<=best+EPS**2:heapq.heappush(queue,(d,next(serial),x,y))
    need(math.isfinite(best),'No verified closest surface pair');return math.sqrt(best)


def measure(kind,left,right,budget=None):
    need(kind in KINDS,'Unknown mesh relation');distance=surface_distance(left,right,budget)
    if kind=='mesh_clearance':
        from .mesh_contact import Solid
        need(distance>EPS,'Closed-solid clearance requires non-touching surfaces')
        a=Solid(left['vertices'],left['triangles']);b=Solid(right['vertices'],right['triangles'])
        # Disjoint AABBs already prove no containment. Otherwise check every
        # vertex against signed winding; do not assume internally valid shells.
        if np.all(a.v.max(0)>=b.v.min(0)) and np.all(b.v.max(0)>=a.v.min(0)):
            work=len(a.v)*len(b.f)+len(b.v)*len(a.f);need(work<=MAX_WORK,'Solid containment verification budget exceeded');charge(budget,work)
            need(np.all(a.query(b.v)[0]>EPS) and np.all(b.query(a.v)[0]>EPS),'Closed-solid containment or overlap')
    return distance


def world(mesh,position,yaw,scale):
    v=np.asarray(mesh['vertices'],float);c,s=math.cos(yaw),math.sin(yaw);r=np.array([[c,-s,0],[s,c,0],[0,0,1]])
    return {'vertices':(v@r.T*scale+np.asarray(position)).tolist(),'triangles':mesh['triangles']}


def sample_for(data,participant,frame,cache):
    from visual_asset_engine.construction import publication as P, surface_cache
    from reference_engine.common import digest
    kind=participant['kind'];asset=participant['asset_id'];name=participant['instance'];component=participant['component'];key=(kind,asset)
    if key not in cache:
        native=P.native_metadata(kind,asset);need(native is not None,'Mesh relation requires evaluated native collection: '+asset);d,m,r=native;frames=surface_cache.load(d)['frames'];numbers=getattr(frames,'frame_numbers',None) or [x['frame'] for x in frames];cache[key]=(d,m,r,frames,{n:i for i,n in enumerate(numbers)})
    d,m,r,frames,index=cache[key];need(m['files']==participant['files'],'Native relation dependency changed')
    timing=r['timing'];start=data['production_frame_start'];fps=data['fps'];source=timing['start']+start+frame-timing['interval'][0] if timing['animated'] else timing['start'];need(not timing['animated'] or timing['fps']==fps and timing['interval'][0]<=start+frame<timing['interval'][1],'Native relation clock differs');need(source in index,'Native relation frame was not sampled');components=frames[index[source]]['components'];need(component in components,'Unknown evaluated relation component')
    if kind=='set':need(data['set']==asset and name==asset,'Native set relation instance differs');pos,yaw,scale=[0,0,0],0,1
    elif kind=='articulated_rig':
        a=data['frames'][frame]['actors'][name];q=data['articulated'][name];need(a['vis'] and q['asset']==asset and q['files']==m['files'],'Native relation actor absent or changed');pos,yaw,scale=a['loc'],a['yaw'],q['scale']
    else:
        matches=[p for p in data['props'] if p.get('name')==name and p.get('asset')==asset];need(len(matches)==1,'Native relation prop absent');q=matches[0];need(not any(q.get(k) for k in ('path','orientation_path','attach','attachment','components')) and not any(name in str(v) for v in data.get('held',{}).values()),'Mesh relation requires static prop root; internally authored component motion is supported');need(next((v for t,v in reversed(q.get('vis',[])) if t<=frame/fps+1e-8),True),'Native relation prop hidden');pos,yaw,scale=q['pos'],math.radians(q['yaw']),q['scale']
    return world(components[component],pos,yaw,scale)


def summary(spec,values):
    need(len(values)==spec['interval'][1]-spec['interval'][0] and bool(values),'Incomplete mesh relation frame coverage');a,b=min(values),max(values);need(a+EPS>=spec['minimum'] and b-EPS<=spec['maximum'],'Mesh interface outside engineering tolerance: '+spec['id']);return {'id':spec['id'],'kind':spec['kind'],'interval':spec['interval'],'minimum':a,'maximum':b,'samples':len(values),'scope':'evaluated triangle surfaces at every required integer frame; not continuous collision certification'}


def rehearsed(data):
    cache={};out=[];work=[0]
    for spec in data.get('mesh_interfaces',[]):
        values=[]
        for f in range(*spec['interval']):
            left,right=[sample_for(data,s,f,cache) for s in (spec['a'],spec['b'])];values.append(measure(spec['kind'],left,right,work))
        out.append(summary(spec,values))
    return out


def actual_mesh(bpy,scene,participant):
    matches=[o for o in scene.objects if o.get('studio_native_instance')==participant['instance'] and o.get('studio_native_asset_id')==participant['asset_id'] and o.get('studio_native_component_id')==participant['component']]
    need(len(matches)==1 and not matches[0].hide_render,'Native evaluated relation component absent or hidden');o=matches[0];need(o.get('studio_native_revision')==participant['native_revision'],'Native evaluated relation revision differs');ev=o.evaluated_get(bpy.context.evaluated_depsgraph_get());me=ev.to_mesh()
    try:
        me.calc_loop_triangles();return {'vertices':[list(ev.matrix_world@v.co) for v in me.vertices],'triangles':[list(t.vertices) for t in me.loop_triangles]}
    finally:ev.to_mesh_clear()


def render_measurements(bpy,scene,data):
    out=[];work=[0];prior=scene.frame_current
    try:
        for spec in data.get('mesh_interfaces',[]):
            values=[]
            for f in range(*spec['interval']):
                scene.frame_set(f+1);bpy.context.view_layer.update();a,b=[actual_mesh(bpy,scene,spec[k]) for k in ('a','b')];values.append(measure(spec['kind'],a,b,work))
            out.append(summary(spec,values))
    finally:scene.frame_set(prior)
    return out


def verify_render(data,report):
    expected=data.get('mesh_interfaces',[]);actual=report.get('native_mesh_interfaces',[]);need(len(actual)==len(expected),'Incomplete native mesh relationship receipts')
    for spec,r in zip(expected,actual):
        need(r['id']==spec['id'] and r['kind']==spec['kind'] and r['interval']==spec['interval'] and r['samples']==spec['interval'][1]-spec['interval'][0] and math.isfinite(r['minimum']) and math.isfinite(r['maximum']) and spec['minimum']-EPS<=r['minimum']<=r['maximum']<=spec['maximum']+EPS,'Native evaluated mesh relationship receipt differs')


def beat_specs(root,bindings,start,end,*,scene_revision=None):
    """Build exact native relation participants from SceneRevision or governed kernel design and compiled bindings."""
    from pathlib import Path
    from reference_engine.common import digest
    from studio_core.io import read_json_strict
    interfaces=None
    if scene_revision is not None:
        if hasattr(scene_revision,'to_dict'):
            rev_doc=scene_revision.to_dict()
        elif isinstance(scene_revision,(str,Path)):
            rev_doc=read_json_strict(scene_revision)
        else:
            rev_doc=scene_revision
        interfaces=rev_doc.get('interfaces')
        if interfaces is None:
            interfaces=(rev_doc.get('overrides') or {}).get('interfaces',[])
    else:
        from production_engine import kernel as K  # legacy kernel designs only; SceneRevision needs no production layer
        if not K.enrolled(root):return []
        s,_=K.load(root);p=s['contract'].get('progressive')
        if not p:return []
        interfaces=p['design']['interfaces']
    out=[]
    bound={r['id']:r for r in bindings}
    for spec in interfaces:
        if spec['kind'] not in KINDS:continue
        a,z=max(start,spec['interval'][0]),min(end,spec['interval'][1])
        if a>=z:continue
        from visual_asset_engine.construction.publication import native_metadata  # only when an interface needs it
        r={'id':spec['id'],'kind':spec['kind'],'interval':[a-start,z-start],'minimum':spec['minimum'],'maximum':spec['maximum']}
        for k in ('a','b'):
            b=bound.get(spec[k]);need(b is not None and 'native_collection' in b['dependency']['capabilities'],'Mesh interface requires exact published native collection binding');native=native_metadata(b['kind'],b['asset_id']);need(native is not None,'Native mesh interface dependency missing');d,m,receipt=native;component=spec['components'][k];need(receipt['components'].get(component) in ('MESH','CURVE','FONT','SURFACE','META'),'Mesh interface component has no evaluated geometry')
            r[k]={'kind':b['kind'],'asset_id':b['asset_id'],'instance':b['instance'],'component':component,'native_revision':digest(d/'manifest.json'),'files':m['files']}
        out.append(r)
    return out
