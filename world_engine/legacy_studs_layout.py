"""Legacy studs districts, floor plans, ground routes and crowd schedules for the Roblox renderer.

Travels with legacy_studs.py to roblox_adapter/ once its readers are rewired. New worlds
use the metric modules: architecture, navmesh, layout and crowd.
"""
import heapq, math, random
import numpy as np
from reference_engine.common import identifier


def layout(spec):
    name=identifier(spec['name']);kind=spec['kind'];w=float(spec.get('width',64));d=float(spec.get('depth',64));seed=spec.get('seed',0)
    if kind not in ('district','floorplan') or not all(math.isfinite(x) and 16<=x<=160 for x in (w,d)) or type(seed) is not int:raise ValueError('Invalid layout bounds')
    rng=random.Random(seed);objects=[]
    def box(x,y,z,sx,sy,sz,color):
        objects.append({'kind':'box','pos':[x,y,z],'size':[sx,sy,sz],'color':color})
    def plane(x0,y0,x1,y1,z,color):objects.append({'kind':'plane','bounds':[x0,y0,x1,y1],'z':z,'color':color})
    plane(-w/2,-d/2,w/2,d/2,0,'#777b78' if kind=='district' else '#c8c5b9')
    if kind=='district':
        road=float(spec.get('road_width',8));block=float(spec.get('block_size',18));density=float(spec.get('density',.85))
        if not 4<=road<=20 or not 8<=block<=40 or not 0<=density<=1 or road+block>min(w,d):raise ValueError('Invalid district parameters')
        pitch=block+road
        for ix in range(-math.ceil(w/pitch),math.ceil(w/pitch)+1):
            for iy in range(-math.ceil(d/pitch),math.ceil(d/pitch)+1):
                x=(ix+.5)*pitch;y=(iy+.5)*pitch
                if abs(x)+block/2>w/2 or abs(y)+block/2>d/2:continue
                box(x,y,.1,block,block,.2,'#b9b8ad')
                if rng.random()>density:continue
                height=rng.choice([8,12,16,20,24]);bw=block-4;bd=block-4
                box(x,y,height/2+.2,bw,bd,height,rng.choice(['#b3b3c5','#d4c2a5','#b88b75']))
                for z in range(3,height,4):
                    for side in (-1,1):
                        box(x,y+side*(bd/2+.04),z,bw*.7,.08,1.6,'#84b4d0');box(x+side*(bw/2+.04),y,z,.08,bd*.7,1.6,'#84b4d0')
        for x in range(-int(w/2)+2,int(w/2)-1,3):
            if abs(x%pitch)<road/2 or abs(x%pitch-pitch)<road/2:continue
            box(x,0,.015,1.5,.16,.03,'#f2d772')
    elif kind=='floorplan':
        rooms=spec['rooms'];height=float(spec.get('height',9));wall=float(spec.get('wall',.3))
        if not isinstance(rooms,list) or not 1<=len(rooms)<=32 or not 3<=height<=15 or not .1<=wall<=1:raise ValueError('Invalid floorplan')
        rects=[];walls={}
        for r in rooms:
            x0,y0,x1,y1=map(float,r['bounds']);identifier(r['name'])
            if not -w/2<=x0<x1<=w/2 or not -d/2<=y0<y1<=d/2 or min(x1-x0,y1-y0)<4:raise ValueError('Room outside floorplan')
            if any(min(x1,b)>max(x0,a) and min(y1,e)>max(y0,c) for a,c,b,e in rects):raise ValueError('Overlapping room interiors')
            rects.append((x0,y0,x1,y1));plane(x0,y0,x1,y1,.01,r.get('floor','#c0b59d'))
            sides={'south':(0,y0,x0,x1),'north':(0,y1,x0,x1),'west':(1,x0,y0,y1),'east':(1,x1,y0,y1)}
            for side,(axis,const,a,b) in sides.items():
                doors=[]
                for door in r.get('doors',[]):
                    if door['side'] not in sides:raise ValueError('Invalid door side')
                    if door['side']!=side:continue
                    center=float(door['center']);width=float(door.get('width',3))
                    if not 1<=width<=6 or not a+.2<=center-width/2<center+width/2<=b-.2:raise ValueError('Door outside wall')
                    doors.append((center-width/2,center+width/2))
                key=(axis,const,a,b);doors=sorted(doors)
                if key in walls and walls[key]!=doors:raise ValueError('Shared wall door mismatch')
                walls[key]=doors
            objects.append({'kind':'point','pos':[(x0+x1)/2,(y0+y1)/2,height-.5],'color':'#fff4e0','energy':500,'radius':2})
        # Reject partial collinear overlapping walls rather than silently produce obstructed doorways.
        keys=list(walls)
        for i,(axis,c,a,b) in enumerate(keys):
            for ax,k,u,v in keys[i+1:]:
                if axis==ax and abs(c-k)<1e-8 and min(b,v)>max(a,u)+1e-8:raise ValueError('Partial shared wall; split into aligned room bounds')
        for (axis,c,a,b),doors in walls.items():
            last=a
            for u,v in doors+[(b,b)]:
                if u<last:raise ValueError('Overlapping doors')
                if u-last>1e-8:
                    mid=(last+u)/2;length=u-last;box(mid,c,height/2,length,wall,height,'#d9d7cd') if axis==0 else box(c,mid,height/2,wall,length,height,'#d9d7cd')
                if v>u:
                    dh=min(6.,height-.5);mid=(u+v)/2;box(mid,c,(dh+height)/2,v-u,wall,height-dh,'#d9d7cd') if axis==0 else box(c,mid,(dh+height)/2,wall,v-u,height-dh,'#d9d7cd')
                last=v
    return {'name':name,'metadata':{'use':f'Modular {kind} environment','look':spec.get('look','room' if kind=='floorplan' else 'day'),'surface':'tile' if kind=='floorplan' else 'asphalt','stage':[-w/2,-d/2,w/2,d/2],'lanes':[],'spots':[]},'objects':objects}


def route(recipe,start,goal,clearance=.6,step=.5):
    """Plan a horizontal ground-level path, accounting for box and managed prop footprints and door clearance."""
    bounds=recipe['metadata']['stage'];x0,y0,x1,y1=map(float,bounds)
    if not all(math.isfinite(x) for x in (x0,y0,x1,y1,clearance,step)) or not .1<=step<=2 or not 0<=clearance<=4:raise ValueError('Invalid navigation parameters')
    nx=int((x1-x0)/step)+1;ny=int((y1-y0)/step)+1
    if not 2<=nx<=500 or not 2<=ny<=500:raise ValueError('Navigation grid too large')
    if nx*ny*sum(o['kind'] in ('box','mesh','library') for o in recipe['objects'])>100_000_000:raise ValueError('Navigation obstacle budget exceeded')
    X=x0+np.arange(nx)*step;Y=y0+np.arange(ny)*step;free=(X[:,None]>=x0+clearance)&(X[:,None]<=x1-clearance)&(Y[None,:]>=y0+clearance)&(Y[None,:]<=y1-clearance)
    obstacles=[]
    for o in recipe['objects']:
        if o['kind'] in ('box','mesh'):
            x,y,z=o['pos'];sx,sy,sz=o['size']
        elif o['kind']=='library':
            from physics_engine.assets import resolve
            p=resolve(o['prop'],'navigation',o['pos'],o.get('yaw',0),o.get('scale',1));x,y,z=p['pos'];sx,sy,sz=p['size'];z+=sz/2
        else:continue
        if z-sz/2>=5.5 or z+sz/2<=.25:continue
        # Expand the actual oriented rectangle conservatively in local space.
        yaw=math.radians(o.get('yaw',0));c,s=math.cos(yaw),math.sin(yaw);dx=X[:,None]-x;dy=Y[None,:]-y
        hx,hy=sx/2+clearance,sy/2+clearance
        free &= ~((abs(c*dx+s*dy)<=hx)&(abs(-s*dx+c*dy)<=hy))
        obstacles.append((x,y,c,s,hx,hy))
    # Test the continuous edge against expanded oriented rectangles, rather
    # than trusting two free grid nodes separated by a thin wall.
    edge_ok={}
    for ix,iy in ((1,0),(0,1),(1,1),(1,-1)):
        ok=np.ones((nx,ny),dtype=bool)
        for x,y,c,s,hx,hy in obstacles:
            dx=X[:,None]-x;dy=Y[None,:]-y;u=c*dx+s*dy;v=-s*dx+c*dy;du=(c*ix+s*iy)*step;dv=(-s*ix+c*iy)*step
            lo=np.zeros((nx,ny));hi=np.ones((nx,ny));valid=np.ones((nx,ny),dtype=bool)
            for a,d,h in ((u,du,hx),(v,dv,hy)):
                if abs(d)<1e-12:valid &= abs(a)<=h
                else:
                    t1=(-h-a)/d;t2=(h-a)/d;lo=np.maximum(lo,np.minimum(t1,t2));hi=np.minimum(hi,np.maximum(t1,t2))
            ok &= ~(valid & (lo<=hi))
        edge_ok[ix,iy]=ok
    def cell(p):
        if len(p)!=2 or not all(math.isfinite(v) for v in p) or not x0<=p[0]<=x1 or not y0<=p[1]<=y1:raise ValueError('Invalid route endpoint')
        q=(round((p[0]-x0)/step),round((p[1]-y0)/step))
        if not (0<=q[0]<nx and 0<=q[1]<ny and free[q]):raise ValueError('Route endpoint obstructed')
        return q
    a,b=cell(start),cell(goal);cost={a:0.};prev={};heap=[(math.dist(a,b),0.,a)]
    while heap:
        _,g,u=heapq.heappop(heap)
        if g!=cost[u]:continue
        if u==b:break
        for dx,dy in ((1,0),(-1,0),(0,1),(0,-1),(1,1),(1,-1),(-1,1),(-1,-1)):
            v=(u[0]+dx,u[1]+dy)
            if not (0<=v[0]<nx and 0<=v[1]<ny and free[v]):continue
            if dx and dy and not (free[u[0]+dx,u[1]] and free[u[0],u[1]+dy]):continue
            if dx<0 or (dx==0 and dy<0):edge,origin=(-dx,-dy),v
            else:edge,origin=(dx,dy),u
            if not edge_ok[edge][origin]:continue
            ng=g+math.hypot(dx,dy)
            if ng<cost.get(v,math.inf):cost[v]=ng;prev[v]=u;heapq.heappush(heap,(ng+math.dist(v,b),ng,v))
    if b not in cost:raise ValueError('No clear route')
    path=[b]
    while path[-1]!=a:path.append(prev[path[-1]])
    path.reverse();points=[[float(X[i]),float(Y[j])] for i,j in path]
    return {'schema':'ground-route/v1','points':points,'distance':cost[b]*step,'clearance':clearance,'step':step,'requires_review':True,'limits':'Ground-level grid path; no dynamic obstacles, slopes or stairs.'}


def motion_tracks(route_doc,actor,duration,gait='walk'):
    """Map a reviewed route to native planar root keys plus gait cycles."""
    from reference_engine.common import identifier
    identifier(actor);p=np.asarray(route_doc['points'],float);duration=float(duration)
    if route_doc.get('schema')!='ground-route/v1' or p.ndim!=2 or p.shape[1]!=2 or not 2<=len(p)<=10000 or not np.isfinite(p).all() or np.max(abs(p))>720 or not math.isfinite(duration) or duration<=0 or gait not in ('walk','run'):raise ValueError('Invalid route track')
    delta=np.diff(p,axis=0);d=np.linalg.norm(delta,axis=1)
    if np.any(d<=1e-8):raise ValueError('Duplicate route points')
    total=float(d.sum());speed=total/duration
    if speed> (10 if gait=='run' else 6):raise ValueError('Route too long for selected gait and beat duration')
    # Native forward is +Y at yaw zero. Match its yaw convention and unwrap to avoid 360-degree jumps.
    headings=np.unwrap(np.arctan2(-delta[:,0],delta[:,1]))*180/math.pi;headings=np.r_[headings,headings[-1]]
    times=np.r_[0,np.cumsum(d)/total];times[-1]=1.;keys=[{'u':float(u),'pose':{'root.x':float(x),'root.y':float(y),'root.yaw':float(a)}} for u,(x,y),a in zip(times,p,headings)]
    if np.max(abs(headings))>720:raise ValueError('Route yaw exceeds native motion range')
    root={'actor':actor,'at':0,'until':duration,'keys':keys,'interpolation':'linear','fade_in':0,'fade_out':0,'priority':20};cycles=max(.01,total/(3.5 if gait=='walk' else 5.5))
    if cycles>100:raise ValueError('Route gait exceeds clip budget')
    movement={'actor':actor,'at':0,'until':duration,'clip':gait,'loop':True,'cycles':cycles,'fade_in':0,'fade_out':0,'priority':10}
    from reference_engine.runtime import require_story_backend
    require_story_backend();from motion_engine.runtime import prepare_clip
    for tr in (root,movement):prepare_clip(tr,lambda t:t,duration)
    return [root,movement]


def _path(route_doc,speed,delay,duration):
    p=np.asarray(route_doc['points'],float);d=np.linalg.norm(np.diff(p,axis=0),axis=1);t=delay+np.r_[0,np.cumsum(d)/speed]
    if t[-1]>duration+1e-8:return None
    if delay>0:p=np.vstack((p[0],p));t=np.r_[0,t]
    if t[-1]<duration-1e-8:p=np.vstack((p,p[-1]));t=np.r_[t,duration]
    return t,p


def minimum_distance(a,b):
    """Exact minimum center separation over piecewise-linear trajectories."""
    t=np.unique(np.r_[a[0],b[0]])
    def interp(path):return np.stack([np.interp(t,path[0],path[1][:,k]) for k in range(2)],axis=1)
    d=interp(a)-interp(b);v=np.diff(d,axis=0);q=np.einsum('ij,ij->i',v,v);u=np.clip(-np.einsum('ij,ij->i',d[:-1],v)/np.maximum(q,1e-12),0,1)
    return float(np.min(np.linalg.norm(d[:-1]+v*u[:,None],axis=1)))


def schedule_crowd(geometry,spec,duration):
    actors=spec['actors'];duration=float(duration);step=float(spec.get('step',.5));delay_step=float(spec.get('delay_step',.1));clearance=float(spec.get('clearance',.6));separation=float(spec.get('separation',2.))
    if not isinstance(actors,list) or not 1<=len(actors)<=16 or not 0<duration<=120 or not .1<=delay_step<=2 or not .25<=separation<=10 or not 0<=clearance<=4:raise ValueError('Invalid crowd scheduling bounds')
    paths=[];entries=[];seen=set()
    for a in actors:
        name=identifier(a['actor']);speed=float(a.get('speed',3.));gait=a.get('gait','walk')
        if name in seen or gait not in ('walk','run') or not .1<=speed<=(6 if gait=='walk' else 10):raise ValueError('Duplicate actor or invalid gait speed')
        seen.add(name);r=route(geometry,a['start'],a['goal'],clearance,step)
        if len(r['points'])<2 or len(r['points'])>1000 or math.dist(r['points'][0],a['start'])>1e-7 or math.dist(r['points'][-1],a['goal'])>1e-7:raise ValueError('Crowd endpoints must be distinct navigation grid points')
        # Check stationary starts/goals as part of each trajectory, not just motion segments.
        available=duration-r['distance']/speed
        for i in range(max(0,math.floor(available/delay_step+1e-9))+1):
            delay=i*delay_step;p=_path(r,speed,delay,duration)
            if p is not None and all(minimum_distance(p,q)>=separation-1e-8 for q in paths):break
        else:raise ValueError('No safe staggered schedule for '+name)
        if p is None or any(minimum_distance(p,q)<separation-1e-8 for q in paths):raise ValueError('No safe staggered schedule for '+name)
        paths.append(p);entries.append({'actor':name,'route':r,'delay':delay,'travel_time':r['distance']/speed,'speed':speed,'gait':gait})
    minimum=min((minimum_distance(a,b) for i,a in enumerate(paths) for b in paths[i+1:]),default=None)
    return {'schema':'crowd-schedule/v1','duration':duration,'spec':spec,'actors':entries,'min_center_separation':minimum,'requires_review':True,'limits':'Prioritized static planar paths, continuous center-distance checking, waits at starts/goals; not real-time replanning or mesh/body collisions.'}


def crowd_tracks(doc):
    duration=doc['duration'];out=[]
    for a in doc['actors']:
        travel=a['travel_time'];delay=a['delay'];end=delay+travel;root,gait=motion_tracks(a['route'],a['actor'],travel,a['gait'])
        keys=[{'u':(delay+k['u']*travel)/duration,'pose':dict(k['pose'])} for k in root['keys']]
        if delay>1e-8:keys.insert(0,{'u':0.,'pose':dict(keys[0]['pose'])})
        else:keys[0]['u']=0.
        if end<duration-1e-8:keys.append({'u':1.,'pose':dict(keys[-1]['pose'])})
        else:keys[-1]['u']=1.
        root.update(at=0,until=duration,keys=keys);gait.update(at=delay,until=min(duration,end));out.extend([root,gait])
    from reference_engine.runtime import require_story_backend
    require_story_backend();from motion_engine.runtime import prepare_clip
    for tr in out:prepare_clip(tr,lambda t:t,duration)
    return out
