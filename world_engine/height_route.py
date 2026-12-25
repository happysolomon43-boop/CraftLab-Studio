"""Height-aware route on the registered terraced world; bounded step ascent/descent."""
import heapq,math
import numpy as np
from .layout import motion_tracks


def route(recipe,start,goal,step=.5,max_rise=.35):
    meta=recipe['metadata'];bounds=meta['stage'];x0,y0,x1,y1=map(float,bounds)
    if meta.get('use')!='Modular terrain environment' or not .2<=step<=2 or not .01<=max_rise<=2:raise ValueError('Height routes require a registered terraced terrain')
    nx=int((x1-x0)/step)+1;ny=int((y1-y0)/step)+1
    if not 3<=nx<=500 or not 3<=ny<=500:raise ValueError('Height grid budget exceeded')
    X=x0+np.arange(nx)*step;Y=y0+np.arange(ny)*step;Z=np.zeros((nx,ny))
    for o in recipe['objects']:
        if o['kind']=='plane':continue
        if o['kind']!='box' or o.get('yaw',0):raise ValueError('Unsupported terrain geometry')
        x,y,z=o['pos'];sx,sy,sz=o['size']
        if abs(z-sz/2)>1e-6:raise ValueError('Terrain block must start at ground')
        sel=(abs(X[:,None]-x)<=sx/2+1e-8)&(abs(Y[None,:]-y)<=sy/2+1e-8);Z[sel]=np.maximum(Z[sel],z+sz/2)
    def cell(p):
        if len(p)!=2 or not all(math.isfinite(x) for x in p):raise ValueError('Invalid route point')
        a,b=round((p[0]-x0)/step),round((p[1]-y0)/step)
        if not 0<a<nx-1 or not 0<b<ny-1 or math.dist(p,[X[a],Y[b]])>1e-6:raise ValueError('Endpoints must be interior grid points')
        return a,b
    a,b=cell(start),cell(goal)
    if a==b:raise ValueError('Distinct endpoints required')
    cost={a:0.};prev={};heap=[(math.dist(a,b)*step,0.,a)]
    while heap:
        _,g,u=heapq.heappop(heap)
        if g!=cost[u]:continue
        if u==b:break
        for dx,dy in ((1,0),(-1,0),(0,1),(0,-1)):
            v=u[0]+dx,u[1]+dy
            if not 0<v[0]<nx-1 or not 0<v[1]<ny-1:continue
            rise=abs(Z[v]-Z[u])
            if rise>max_rise+1e-9:continue
            ng=g+math.hypot(step,rise)
            if ng<cost.get(v,math.inf):cost[v]=ng;prev[v]=u;heapq.heappush(heap,(ng+math.dist(v,b)*step,ng,v))
    if b not in cost:raise ValueError('No traversable height route')
    p=[b]
    while p[-1]!=a:p.append(prev[p[-1]])
    p.reverse();return {'schema':'terrain-route/v1','points':[[float(X[i]),float(Y[j]),float(Z[i,j])] for i,j in p],'distance':cost[b],'step':step,'max_rise':max_rise,'requires_review':True,'limits':'Terrace step heights; no continuous slope, body-clearance or exact foot placement guarantee.'}


def tracks(doc,actor,duration,gait='walk'):
    p=np.asarray(doc['points'],float)
    if doc.get('schema')!='terrain-route/v1' or p.ndim!=2 or p.shape[1]!=3 or not np.isfinite(p).all() or np.any(p[:,2]<0):raise ValueError('Invalid height route')
    if doc['distance']/duration>(6 if gait=='walk' else 10):raise ValueError('Height route exceeds gait speed')
    base=motion_tracks({'schema':'ground-route/v1','points':p[:,:2].tolist()},actor,duration,gait)
    for k,z in zip(base[0]['keys'],p[:,2]):k['pose']['root.z']=float(z)
    from motion_engine.runtime import prepare_clip
    prepare_clip(base[0],lambda t:t,duration)
    return base
