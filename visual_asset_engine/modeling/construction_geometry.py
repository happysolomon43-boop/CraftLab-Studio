"""Host-independent structural construction. All geometry in metres, Z up."""
import math
from visual_asset_engine.construction.contracts import require, num, vec, ident, fields

def rect_overlap(a,b):return min(a[2],b[2])-max(a[0],b[0])>1e-8 and min(a[3],b[3])-max(a[1],b[1])>1e-8

def wall_parts(row):
    """Partition a straight wall around real apertures. Angles are radians."""
    a,b=vec(row['start'],2),vec(row['end'],2);dx,dy=b[0]-a[0],b[1]-a[1];L=math.hypot(dx,dy);require(L>.001,'Wall must have length');h=num(row['height'],.01,1000);d=num(row['thickness'],.001,100)
    openings=[]
    for o in row.get('openings',[]):
        fields(o,('id','span','vertical'),('frame','glazing'),'opening');ident(o['id']);x0,x1=vec(o['span'],2,0,L);z0,z1=vec(o['vertical'],2,0,h);require(x1>x0 and z1>z0,'Empty aperture');r=(x0,z0,x1,z1);require(not any(rect_overlap(r,v[0]) for v in openings),'Overlapping apertures');openings.append((r,o))
    require(len({o['id'] for _,o in openings})==len(openings),'Duplicate opening')
    ux,uy=dx/L,dy/L;yaw=math.atan2(dy,dx);out=[]
    def box(id,x0,z0,x1,z1,depth,mat):
        if x1-x0<=1e-8 or z1-z0<=1e-8:return
        s=(x0+x1)/2;out.append({'id':id,'kind':'box','size':[x1-x0,depth,z1-z0],'position':[a[0]+ux*s,a[1]+uy*s,(z0+z1)/2+row.get('base',0)],'rotation':[0,0,math.degrees(yaw)],'material':mat})
    xs=sorted({0,L,*[x for r,_ in openings for x in (r[0],r[2])]});zs=sorted({0,h,*[z for r,_ in openings for z in (r[1],r[3])]})
    for i,(x0,x1) in enumerate(zip(xs,xs[1:])):
        for j,(z0,z1) in enumerate(zip(zs,zs[1:])):
            if not any(rect_overlap((x0,z0,x1,z1),r) for r,_ in openings):box(f'{row["id"]}_wall_{i}_{j}',x0,z0,x1,z1,d,row['material'])
    for (x0,z0,x1,z1),o in openings:
        p=f'{row["id"]}_{o["id"]}';f=o.get('frame');glass=o.get('glazing')
        if f:
            fields(f,('width','depth','material'),label='frame');w=num(f['width'],.001,min((x1-x0)/3,(z1-z0)/3));t=num(f['depth'],.001,100);mat=f['material']
            box(p+'_jamb_a',x0,z0,x0+w,z1,t,mat);box(p+'_jamb_b',x1-w,z0,x1,z1,t,mat);box(p+'_head',x0+w,z1-w,x1-w,z1,t,mat)
            x0+=w;x1-=w;z1-=w
            if z0>0:box(p+'_sill',x0,z0,x1,z0+w,t,mat);z0+=w
        if glass:
            fields(glass,('thickness','material'),label='glazing');box(p+'_glass',x0,z0,x1,z1,num(glass['thickness'],.001,d),glass['material'])
    return out

def weight_segments(points,bones,temperature,maximum=4):
    """Distance-to-segment softmax, restricted to caller-supplied eligible bones.
    Not a heat/diffusion solver: explicit masks are necessary at crossing limbs."""
    t=num(temperature,.000001,100);require(type(maximum)is int and 1<=maximum<=8,'Invalid max influences');require(bones,'No deform bones')
    seg=[]
    for name,(a,b) in bones.items():
        a,b=vec(a),vec(b);u=[y-x for x,y in zip(a,b)];ss=sum(v*v for v in u);require(ss>1e-16,f'Degenerate bone {name}');seg.append((name,a,u,ss))
    out=[]
    for p,allowed in points:
        p=vec(p);ds=[]
        for name,a,u,ss in seg:
            if name not in allowed:continue
            k=max(0.,min(1.,sum((x-y)*z for x,y,z in zip(p,a,u))/ss));d=math.dist(p,[a[i]+k*u[i] for i in range(3)]);ds.append((d,name))
        require(ds,'Vertex has no eligible deform bone');ds=sorted(ds)[:maximum];v=[math.exp(-(d-ds[0][0])/t) for d,_ in ds];total=sum(v);out.append({name:w/total for (_,name),w in zip(ds,v)})
    return out

def edge_audit(rest,posed,edges,lo,hi):
    require(len(rest)==len(posed) and len(rest)>0 and edges,'Topology missing or changed');require(0<lo<=1<=hi,'Invalid edge limits');bad=[];ratios=[]
    for a,b in edges:
        require(0<=a<len(rest) and 0<=b<len(rest) and a!=b,'Invalid edge');d=math.dist(rest[a],rest[b]);p=math.dist(posed[a],posed[b]);require(math.isfinite(d) and math.isfinite(p) and d>1e-10,'Invalid baseline edge or vertex');r=p/d;ratios.append(r)
        if not lo<=r<=hi:bad.append([a,b,r])
    return {'violations':len(bad),'min_ratio':min(ratios),'max_ratio':max(ratios),'examples':bad[:30]}

def aabb(points):
    require(points,'Empty geometry');return [[min(v[i] for v in points) for i in range(3)],[max(v[i] for v in points) for i in range(3)]]

def relation(rule,boxes):
    """Conservative evaluated world-AABB relations, not mesh collision claims."""
    a,b=boxes[rule['a']],boxes[rule['b']];tol=rule['tolerance'];kind=rule['kind'];overlap=[min(a[1][i],b[1][i])-max(a[0][i],b[0][i]) for i in range(3)]
    if kind=='support':
        gap=a[0][2]-b[1][2];inside=all(a[0][i]>=b[0][i]-tol and a[1][i]<=b[1][i]+tol for i in (0,1));return abs(gap)<=tol and inside,{'gap':gap,'footprint_inside':inside}
    if kind=='clearance':
        gap=math.sqrt(sum(max(0,-v)**2 for v in overlap));return gap>=rule['distance']-tol,{'aabb_gap':gap}
    if kind=='mount':
        i=rule['axis'];gap=a[0][i]-b[1][i] if rule['side']==1 else b[0][i]-a[1][i];inside=all(a[0][j]>=b[0][j]-tol and a[1][j]<=b[1][j]+tol for j in range(3) if j!=i);return abs(gap)<=tol and inside,{'mount_gap':gap,'footprint_inside':inside}
    if kind=='aligned':
        i=rule['axis'];d=max(abs(a[k][i]-b[k][i]) for k in (0,1));return d<=tol,{'boundary_error':d}
    raise ValueError('Unknown spatial relation')


def span_vertices(boxes,anchors,section,embed):
    """Rectangular member between measured world-AABB anchors, with explicit embeds.
    AABB anchors are provisional surface locations; native contact is checked separately.
    """
    def cross(a,b):return [a[1]*b[2]-a[2]*b[1],a[2]*b[0]-a[0]*b[2],a[0]*b[1]-a[1]*b[0]]
    def unit(a):
        length=math.sqrt(sum(x*x for x in a));require(length>1e-9,'Coincident or degenerate span anchors');return [x/length for x in a]
    require(len(anchors)==2 and anchors[0]['component']!=anchors[1]['component'],'Span needs two different neighbours');points=[]
    for a in anchors:
        lo,hi=boxes[a['component']];q=vec(a['fraction'],3,0,1);require(any(x in (0,1) for x in q),'Span anchor must lie on bounding-box boundary');points.append([x+(y-x)*t for x,y,t in zip(lo,hi,q)])
    a,b=points;u=unit([y-x for x,y in zip(a,b)]);v=unit(cross(u,[0,0,1] if abs(u[2])<.99 else [1,0,0]));w=cross(u,v);width,height=vec(section,2,.0001,1000);e0,e1=vec(embed,2,0,100);start=[x-e0*d for x,d in zip(a,u)];end=[x+e1*d for x,d in zip(b,u)];vertices=[]
    for point,anchor in zip((start,end),anchors):
        lo,hi=boxes[anchor['component']];require(all(x-1e-8<=q<=y+1e-8 for x,y,q in zip(lo,hi,point)),'Span embedding extends beyond neighbour bounds or faces the wrong direction')
    for p in (start,end):
        for s,t in ((-1,-1),(1,-1),(1,1),(-1,1)):vertices.append([p[i]+s*width/2*v[i]+t*height/2*w[i] for i in range(3)])
    # v × w = u; orient bottom/top and sides outward.
    faces=[[3,2,1,0],[4,5,6,7],[0,1,5,4],[1,2,6,5],[2,3,7,6],[3,0,4,7]]
    return vertices,faces,{'anchors':points,'endpoints':[start,end],'length':math.dist(start,end),'section':[width,height]}


def rounded_panel_triangles(center, size, radius, segments, yaw=0.):
    """Closed rounded rectangular extrusion with independent planar and edge UVs.

    XYZ, Z up; the front is the -Y face. Each result contains a semantic side,
    three coordinates and three local top-left UV coordinates. The contour is
    convex, and cap triangles preserve outward winding.
    """
    cx,cy,cz=center;w,depth,h=size
    require(all(math.isfinite(v) for v in (*center,*size,radius,yaw)) and
            min(size)>0 and 0<radius<min(w,h)/2 and type(segments) is int and
            2<=segments<=32,'Invalid rounded panel dimensions')
    outline=[]
    for x,z,start in [(w/2-radius,h/2-radius,0),(-w/2+radius,h/2-radius,90),
                      (-w/2+radius,-h/2+radius,180),(w/2-radius,-h/2+radius,270)]:
        for i in range(segments+1):
            a=math.radians(start+90*i/segments)
            outline.append((x+radius*math.cos(a),z+radius*math.sin(a)))
    ca,sa=math.cos(yaw),math.sin(yaw)
    def vertex(p,y):
        x,z=p
        return [cx+x*ca-y*sa,cy+x*sa+y*ca,cz+z]
    def cap_uv(p,back=False):
        u=p[0]/w+.5
        return [1-u if back else u,.5-p[1]/h]
    n=len(outline)
    lengths=[math.dist(outline[i],outline[(i+1)%n]) for i in range(n)]
    perimeter=sum(lengths);travel=0.
    for i,p in enumerate(outline):
        q=outline[(i+1)%n]
        yield 'front',[vertex((0,0),-depth/2),vertex(p,-depth/2),vertex(q,-depth/2)],[cap_uv((0,0)),cap_uv(p),cap_uv(q)]
        yield 'back',[vertex((0,0),depth/2),vertex(q,depth/2),vertex(p,depth/2)],[cap_uv((0,0),True),cap_uv(q,True),cap_uv(p,True)]
        u,v=travel/perimeter,(travel+lengths[i])/perimeter;travel+=lengths[i]
        a,b,c,d=vertex(p,-depth/2),vertex(p,depth/2),vertex(q,depth/2),vertex(q,-depth/2)
        # Front-to-back, then along the counterclockwise contour gives the outward edge normal.
        yield 'edge',[a,b,c],[[u,0],[u,1],[v,1]]
        yield 'edge',[a,c,d],[[u,0],[v,1],[v,0]]
