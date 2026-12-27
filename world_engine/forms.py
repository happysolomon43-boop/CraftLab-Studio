"""Measured architectural contours and reviewed triangle geometry.

Coordinates use the caller's world unit (metres in world-shell/v2, studs in the legacy
compiler). Source evidence remains distinct from inferred or authored closure. No inference about hidden surfaces is made here.
"""
import math
from collections import Counter
from fabrication_engine.contracts import fields, require, vector, number, text, identifier, integer


# Epistemic tags shared by forms, reconstruction and video reconstruction.
CONFIDENCE = ('observed','stated','inferred','authored')


def cross(a,b,c):return (b[0]-a[0])*(c[1]-a[1])-(b[1]-a[1])*(c[0]-a[0])


def _intersects(a,b,c,d):
    def on(p,q,r):return abs(cross(p,q,r))<1e-9 and all(min(p[i],q[i])-1e-9<=r[i]<=max(p[i],q[i])+1e-9 for i in range(2))
    return (cross(a,b,c)*cross(a,b,d)<0 and cross(c,d,a)*cross(c,d,b)<0) or any((on(a,b,c),on(a,b,d),on(c,d,a),on(c,d,b)))


def triangulate(raw):
    require(isinstance(raw,list) and 3<=len(raw)<=128,'Profile needs 3–128 ordered points')
    p=[vector(v,2,-160,160,'profile point') for v in raw];n=len(p)
    require(len(set(map(tuple,p)))==n,'Duplicate contour point')
    for i in range(n):
        require(abs(cross(p[i-1],p[i],p[(i+1)%n]))>1e-8,'Collinear contour point; simplify profile')
        for j in range(i+1,n):
            if j==i+1 or (i==0 and j==n-1):continue
            require(not _intersects(p[i],p[(i+1)%n],p[j],p[(j+1)%n]),'Self-intersecting profile')
    area=sum(p[i][0]*p[(i+1)%n][1]-p[(i+1)%n][0]*p[i][1] for i in range(n))
    require(abs(area)>1e-8,'Empty profile')
    order=list(range(n)) if area>0 else list(reversed(range(n)));tri=[]
    while len(order)>3:
        for i,b in enumerate(order):
            a,c=order[i-1],order[(i+1)%len(order)]
            if cross(p[a],p[b],p[c])<=1e-8:continue
            if any(min(cross(p[a],p[b],p[j]),cross(p[b],p[c],p[j]),cross(p[c],p[a],p[j]))>=-1e-9 for j in order if j not in (a,b,c)):continue
            tri.append([a,b,c]);order.pop(i);break
        else:raise ValueError('Profile triangulation failed')
    tri.append(order);return p,tri,area>0


def provenance(value):
    require(isinstance(value,list) and 1<=len(value)<=32,'Measured form needs source evidence')
    for row in value:
        fields(row,('source','confidence','description'),label='construction evidence');text(row['source'],'source reference',1024);text(row['description'],'measurement or interpretation',2048);require(row['confidence'] in CONFIDENCE,'Unknown construction evidence confidence')
    return value


def _normal(a,b,c):
    u=[b[i]-a[i] for i in range(3)];w=[c[i]-a[i] for i in range(3)]
    return [u[1]*w[2]-u[2]*w[1],u[2]*w[0]-u[0]*w[2],u[0]*w[1]-u[1]*w[0]]


def _box_corner(v,tri,scale):
    """Planar coordinates on the dominant cardinal axis of the face normal."""
    n=[abs(x) for x in _normal(*(v[i] for i in tri))];axis=max(range(3),key=lambda i:(n[i],i==2))
    i,j={0:(1,2),1:(0,2),2:(0,1)}[axis]
    return [[round(v[k][i]/scale,6),round(v[k][j]/scale,6)] for k in tri]


def project_uvs(raw,kind,v,f):
    """Per-corner UVs in texel_scale_m units, plus rest attributes for triplanar shading."""
    fields(raw,('mode','texel_scale_m'),('ring',),'uv projection')
    mode=raw['mode'];require(mode in ('box','triplanar','seam_sweep'),'Unknown UV projection')
    scale=number(raw['texel_scale_m'],.001,1000,'texel_scale_m')
    require('ring' not in raw or (mode=='seam_sweep' and kind=='mesh'),'ring describes a seam-swept mesh')
    proof={'uv_projection':{'mode':mode,'texel_scale_m':scale},'non_manifold_edges':0}
    if mode!='seam_sweep':
        ob={'uvs':[_box_corner(v,t,scale) for t in f]}
        if mode=='triplanar':
            normals=[[0.0,0.0,0.0] for _ in v]
            for t in f:
                n=_normal(*(v[i] for i in t))
                for i in t:normals[i]=[a+b for a,b in zip(normals[i],n)]
            ob['attributes']={'rest_position':[list(p) for p in v],
                              'rest_normal':[[round(x/(math.hypot(*n) or 1),6) for x in n] for n in normals]}
        return ob,proof
    # A sweep is a run of equal rings: arc length runs along the sweep and around each ring.
    if kind=='profile':ring=len(v)//2
    else:
        require(kind=='mesh' and 'ring' in raw,'seam_sweep needs a profile form, or a mesh with its ring size')
        ring=integer(raw['ring'],3,4096,'ring');require(len(v)%ring==0 and len(v)//ring>=2,'Vertices are not whole rings')
    rings=[v[i:i+ring] for i in range(0,len(v),ring)]
    centres=[[sum(p[i] for p in r)/ring for i in range(3)] for r in rings]
    along=[0.0]
    for a,b in zip(centres,centres[1:]):along.append(along[-1]+math.dist(a,b))
    around=[]
    for r in rings:
        run=[0.0]
        for i in range(ring):run.append(run[-1]+math.dist(r[i],r[(i+1)%ring]))
        around.append(run)
    uvs=[]
    for t in f:
        level=[i//ring for i in t];k=[i%ring for i in t]
        if max(level)-min(level)!=1:uvs.append(_box_corner(v,t,scale));continue   # end caps
        wraps=max(k)==ring-1 and min(k)==0
        uvs.append([[round(along[r]/scale,6),round(around[r][ring if wraps and j==0 else j]/scale,6)] for r,j in zip(level,k)])
    return {'uvs':uvs},proof


def compile_form(raw):
    fields(raw,('id','kind','material','evidence'),('profile','origin','depth','yaw','vertices','triangles','cameras','max_error_px','min_confidence','min_angle_deg','uv_projection'),'architectural form');name=identifier(raw['id']);provenance(raw['evidence']);kind=raw['kind']
    reconstruction=None
    if kind=='multiview':
        require({'cameras','vertices','triangles'}<=set(raw) and not set(raw)&{'profile','origin','depth','yaw'},'Multiview form needs calibrated vertices and topology')
        from .reconstruction import reconstruct
        v,reconstruction=reconstruct(raw);f=raw['triangles'];require(isinstance(f,list) and 4<=len(f)<=24000,'Reconstruction topology exceeds budget')
    elif kind=='profile':
        require(not set(raw)&{'cameras','max_error_px','min_confidence','min_angle_deg'},'Calibration fields belong only to multiview forms')
        require(set(raw)&{'profile','origin','depth','yaw','vertices','triangles'}=={'profile','origin','depth','yaw'},'Profile needs contour, origin, depth and yaw')
        p,faces,ccw=triangulate(raw['profile']);n=len(p);x,y,z=vector(raw['origin'],3,-160,160,'form origin');d=number(raw['depth'],.01,80,'profile extrusion depth');a=math.radians(number(raw['yaw'],-360,360,'profile yaw'));c,s=math.cos(a),math.sin(a)
        # CCW XZ contour has outward -Y normal on the front plane.
        v=[[x+c*u-s*t,y+s*u+c*t,z+w] for t in (-d/2,d/2) for u,w in p]
        f=[*faces,*[[i+n for i in reversed(tri)] for tri in faces]]
        ring=list(range(n)) if ccw else list(reversed(range(n)))
        for i,j in zip(ring,ring[1:]+ring[:1]):f.extend([[j,i,i+n],[j,i+n,j+n]])
    else:
        require(not set(raw)&{'cameras','max_error_px','min_confidence','min_angle_deg'},'Calibration fields belong only to multiview forms')
        require(kind=='mesh' and set(raw)&{'profile','origin','depth','yaw','vertices','triangles'}=={'vertices','triangles'},'Measured mesh needs explicit vertices and triangles');v=raw['vertices'];f=raw['triangles']
        require(isinstance(v,list) and 4<=len(v)<=12000 and isinstance(f,list) and 4<=len(f)<=24000,'Measured mesh exceeds geometry budget');v=[vector(p,3,-162,162,'measured vertex') for p in v]
    require(len(set(map(tuple,v)))==len(v),'Duplicate form vertex')
    directed=Counter();used=set();volume=0
    for tri in f:
        require(isinstance(tri,list) and len(tri)==3 and all(type(i) is int and 0<=i<len(v) for i in tri) and len(set(tri))==3,'Invalid measured triangle')
        a,b,c=[v[i] for i in tri];u=[b[i]-a[i] for i in range(3)];w=[c[i]-a[i] for i in range(3)];n=[u[1]*w[2]-u[2]*w[1],u[2]*w[0]-u[0]*w[2],u[0]*w[1]-u[1]*w[0]];require(sum(x*x for x in n)>1e-14,'Degenerate form triangle');volume+=sum(a[i]*n[i] for i in range(3))/6
        used.update(tri)
        for i,j in zip(tri,tri[1:]+tri[:1]):directed[i,j]+=1
    require(len(used)==len(v) and all(n==1 and directed[j,i]==1 for (i,j),n in directed.items()),'Form must be a closed consistently wound manifold by edges')
    require(volume>1e-8,'Form must have outward winding and positive volume')
    lo=[min(p[i] for p in v) for i in range(3)];hi=[max(p[i] for p in v) for i in range(3)]
    extra_ob,extra_proof=({},{}) if 'uv_projection' not in raw else project_uvs(raw['uv_projection'],kind,v,f)
    return {**extra_ob,'id':name,'kind':'mesh','vertices':v,'triangles':f,'pos':[(a+b)/2 for a,b in zip(lo,hi)],'size':[b-a for a,b in zip(lo,hi)],'finish':identifier(raw['material']),'yaw':0}, {'id':name,'kind':kind,'evidence':raw['evidence'],'vertices':len(v),'triangles':len(f),'volume':volume,'bounds':[lo,hi],**({'reconstruction':reconstruction} if reconstruction is not None else {}),**extra_proof}
