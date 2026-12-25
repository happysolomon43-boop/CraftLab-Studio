"""Explicit similarity transforms into Studio Blender XYZ Z-up stud space.
No assumed metres-per-stud. glTF inputs use *post-import* Blender coordinates.
"""
import math
from fractions import Fraction


def require(ok, message):
    if not ok:
        raise ValueError(message)


def number(x):
    return type(x) in (int, float) and math.isfinite(x)


def vec(x, n=3):
    require(isinstance(x, (list, tuple)) and len(x) == n and all(number(v) for v in x), 'Expected finite vector')
    return list(map(float, x))


def dot(a, b):
    return sum(x*y for x, y in zip(a,b))


def cross(a,b):
    return [a[1]*b[2]-a[2]*b[1],a[2]*b[0]-a[0]*b[2],a[0]*b[1]-a[1]*b[0]]


IDENTITY = [[1,0,0],[0,1,0],[0,0,1]]
CANONICAL = {'unit':'stud','studs_per_unit':1,'rotation':IDENTITY,'translation':[0,0,0]}
# Existing character_engine.import_obj convention, without UV flipping.
BLENDER_TO_ROBLOX = [[1,0,0],[0,0,1],[0,-1,0]]


def validate(raw):
    require(isinstance(raw,dict) and set(raw)=={'unit','studs_per_unit','rotation','translation'}, 'Explicit coordinate contract required')
    require(raw['unit'] in ('stud','metre','authored_unit'), 'Unknown coordinate unit')
    s=raw['studs_per_unit'];require(number(s) and 1e-6<=s<=1e6,'Explicit positive studs_per_unit required')
    if raw['unit']=='stud':require(s==1,'Stud coordinates must have unit scale')
    r=raw['rotation'];require(isinstance(r,list) and len(r)==3,'Rotation needs three rows');r=[vec(row) for row in r]
    require(all(abs(dot(r[i],r[j])-(i==j))<=1e-8 for i in range(3) for j in range(3)) and abs(dot(r[0],cross(r[1],r[2]))-1)<=1e-8,'Rotation must be orthonormal and right-handed; reflection/shear is not supported')
    return {'unit':raw['unit'],'studs_per_unit':float(s),'rotation':r,'translation':vec(raw['translation'])}


def point(raw,p):
    c=validate(raw);v=vec(p);return [c['studs_per_unit']*dot(r,v)+t for r,t in zip(c['rotation'],c['translation'])]


def direction(raw,v):
    c=validate(raw);v=vec(v);return [dot(r,v) for r in c['rotation']]


def displacement(raw,v):
    c=validate(raw);return [c['studs_per_unit']*x for x in direction(c,v)]


def normal(raw,v):
    q=direction(raw,v);length=math.sqrt(dot(q,q));require(length>0,'Zero normal');return [x/length for x in q]


def inverse_point(raw,p):
    c=validate(raw);v=[(x-t)/c['studs_per_unit'] for x,t in zip(vec(p),c['translation'])];return [dot(col,v) for col in zip(*c['rotation'])]


def matrix(raw):
    c=validate(raw);return [[c['studs_per_unit']*x for x in row]+[t] for row,t in zip(c['rotation'],c['translation'])]+[[0,0,0,1]]


def length(raw,x):
    require(number(x) and x>=0,'Invalid length');return validate(raw)['studs_per_unit']*x


def managed_glb(model):
    """Same normalization as physics_engine.blender_backend.modeled_prop."""
    require(isinstance(model,dict) and set(model)=={'origin','studs_per_unit','meters_per_unit'},'Invalid managed model metadata')
    a,b=model['studs_per_unit'],model['meters_per_unit'];require(number(a) and number(b) and a>0 and b>0,'Invalid managed model scale')
    return validate({'unit':'metre','studs_per_unit':a/b,'rotation':IDENTITY,'translation':[-a*x for x in vec(model['origin'])]})


def frame_map(frame, source_fps, target_fps, source_start=1, target_start=1):
    """Exact rational sample mapping, no silent rounding or new production clock."""
    def rate(r):
        require(isinstance(r,(list,tuple)) and len(r)==2 and all(type(x) is int and x>0 for x in r),'FPS requires positive rational numerator/denominator');return Fraction(*r)
    require(all(type(v) is int for v in (frame,source_start,target_start)),'Frame indices must be integers')
    q=Fraction(frame-source_start)*rate(target_fps)/rate(source_fps)+target_start
    return [q.numerator,q.denominator]


def compose_world(raw, source_matrix):
    """Left-apply a source-world to target-world similarity to an object transform."""
    require(isinstance(source_matrix,list) and len(source_matrix)==4,'Expected affine matrix')
    m=[vec(row,4) for row in source_matrix];require(all(abs(a-b)<=1e-8 for a,b in zip(m[-1],[0,0,0,1])),'Expected affine matrix')
    return [[dot(row,col) for col in zip(*m)] for row in matrix(raw)]
