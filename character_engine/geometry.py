"""Pure-Python R6 geometry. Roblox coordinates: X right, Y up, -Z forward.
Meshes are expressed in local coordinates of the attached body part, not world space.
"""
import math
from copy import deepcopy

PARTS=('Torso','Head','Left Arm','Right Arm','Left Leg','Right Leg')
DEFAULT={'height':1.,'width':1.,'depth':1.,'head':1.,'arm_width':1.,'leg_width':1.,'torso_length':1.,'arm_length':1.,'leg_length':1.}

def shape(values):
    if not isinstance(values,dict) or set(values)-set(DEFAULT): raise ValueError('Unknown body proportion')
    result={**DEFAULT,**values}
    for k,v in result.items():
        lo,hi=(.65,1.35) if k!='height' else (.65,1.5)
        if isinstance(v,bool) or not isinstance(v,(float,int)) or not math.isfinite(v) or not lo<=v<=hi: raise ValueError(f'{k}: expected {lo}..{hi}')
    return result

def norm(v):
    l=math.sqrt(sum(x*x for x in v)); return [x/l for x in v] if l>1e-10 else [0,1,0]

def scales(s):
    h,w,d=s['height'],s['width'],s['depth']; return {
        'Torso':(h*w,h*s['torso_length'],h*d), 'Head':(h*s['head'],)*3,
        **{p:(h*w*s['arm_width'],h*s['arm_length'],h*d*s['arm_width']) for p in PARTS[2:4]},
        **{p:(h*w*s['leg_width'],h*s['leg_length'],h*d*s['leg_width']) for p in PARTS[4:]}}

def mul(v,s): return [x*y for x,y in zip(v,s)]
def transform_mesh(g,s):
    g=deepcopy(g);g['verts']=[mul(v,s) for v in g['verts']];g['normals']=[norm([x/y for x,y in zip(v,s)]) for v in g['normals']];return g

def reshape(data,s):
    """Reposition rigid joints with resized torso/limbs, preserving UVs and local offsets."""
    if data.get('rig','R6')!='R6' or set(data['parts'])!=set(PARTS): raise ValueError('character engine requires classic R6 topology')
    data=deepcopy(data); ss=scales(s); torso=ss['Torso']; parts=data['parts']
    for p in PARTS:
        old=parts[p]; new=transform_mesh(old,ss[p]); pivot=mul(old['pivot'],torso) if p!='Torso' else [0,0,0]
        if p in PARTS[4:]:
            # Keep legs edge-to-edge even for wide or slim leg geometry.
            pivot[0]=(-1 if p=='Left Leg' else 1)*ss[p][0]/2
        new['pivot']=pivot
        new['center']=[a+b for a,b in zip(pivot,mul([a-b for a,b in zip(old['center'],old['pivot'])],ss[p]))]
        parts[p]=new
    data['accessories']=[transform_mesh(a,ss[a['part']]) for a in data['accessories']]
    low=min(p['center'][1]+min(v[1] for v in p['verts']) for p in parts.values());data['root_height']=-low
    data['height']=s['height']; return data

def bounds(g): return tuple((min(v[i] for v in g['verts']),max(v[i] for v in g['verts'])) for i in range(3))

def body_model(data):
    """Pose bounds from actual transformed mesh AABBs in Blender coordinates."""
    cv=lambda v:(v[0],-v[2],v[1])
    result={}
    for name,p in data['parts'].items():
        b=bounds(p); lo=(b[0][0],-b[2][1],b[1][0]);hi=(b[0][1],-b[2][0],b[1][1]); off=cv([a-b for a,b in zip(p['center'],p['pivot'])]);
        if name=='Torso': off=cv(p['center'])
        result[name]=(cv(p['pivot']),tuple((b-a)/2 for a,b in zip(lo,hi)),tuple((a+b)/2+c for a,b,c in zip(lo,hi,off)))
    extra=[]
    for a in data['accessories']:
        p=data['parts'][a['part']];b=bounds(a);lo=(b[0][0],-b[2][1],b[1][0]);hi=(b[0][1],-b[2][0],b[1][1]);off=cv([x-y for x,y in zip(p['center'],p['pivot'])]);extra.append((a['part'],(cv(p['pivot']),tuple((y-x)/2 for x,y in zip(lo,hi)),tuple((x+y)/2+z for x,y,z in zip(lo,hi,off)))))
    return {'root_height':data['root_height'],'parts':result,'extras':extra}

class Mesh:
    def __init__(self): self.v=[];self.n=[];self.uv=[];self.f=[]
    def polygon(self,pts,n=None):
        if n is None:
            a,b,c=pts[:3];u=[y-x for x,y in zip(a,b)];v=[y-x for x,y in zip(a,c)];n=norm([u[1]*v[2]-u[2]*v[1],u[2]*v[0]-u[0]*v[2],u[0]*v[1]-u[1]*v[0]])
        i=len(self.v);self.v.extend(pts);self.n.extend([n]*len(pts));self.uv.extend([(0,0),(1,0),(1,1),(0,1)][:len(pts)]);self.f.extend([[i,i+j,i+j+1] for j in range(1,len(pts)-1)])
    def box(self,c,s):
        x,y,z=c; a,b,d=[v/2 for v in s];v=[(x+i*a,y+j*b,z+k*d) for i,j,k in [(-1,-1,-1),(1,-1,-1),(1,1,-1),(-1,1,-1),(-1,-1,1),(1,-1,1),(1,1,1),(-1,1,1)]]
        for f in [(3,2,1,0),(4,5,6,7),(0,1,5,4),(1,2,6,5),(2,3,7,6),(3,0,4,7)]:self.polygon([v[i] for i in f])
    def rings(self,c,rings,segments=16,cap=True):
        """Y-up elliptical rings (y offset, radius x, radius z)."""
        x,y,z=c; rr=[[(x+rx*math.cos(2*math.pi*i/segments),y+dy,z+rz*math.sin(2*math.pi*i/segments)) for i in range(segments)] for dy,rx,rz in rings]
        for a,b in zip(rr,rr[1:]):
            for i in range(segments):j=(i+1)%segments;self.polygon([a[i],b[i],b[j],a[j]])
        if cap:
            for i in range(segments):
                j=(i+1)%segments;self.polygon([(x,y+rings[0][0],z),rr[0][i],rr[0][j]]);self.polygon([(x,y+rings[-1][0],z),rr[-1][j],rr[-1][i]])
    def rectangular_shell(self,c,y0,y1,rx,rz):
        x,y,z=c; a=[(x-rx,y+y0,z-rz),(x+rx,y+y0,z-rz),(x+rx,y+y0,z+rz),(x-rx,y+y0,z+rz)];b=[(xx,y+y1,zz) for xx,_,zz in a]
        for i in range(4):j=(i+1)%4;self.polygon([a[i],b[i],b[j],a[j]])
    def ellipsoid(self,c,r,segments=16):
        # Avoid zero radius rings (degenerate faces).
        rings=[(r[1]*math.sin(t),r[0]*math.cos(t),r[2]*math.cos(t)) for t in [-1.55,-1.18,-.78,-.39,0,.39,.78,1.18,1.55]];self.rings(c,rings,segments)
    def json(self):return {'verts':self.v,'normals':self.n,'uvs':self.uv,'faces':self.f}

def _eyewear(mesh, spacing):
    """Rounded frames aligned to the layered R6 eye landmarks."""
    radius_x = .137 * min(1., spacing)
    centers = (-.172*spacing, .172*spacing)
    eye_line = .144

    def front(x):
        return -.633 + .27*x*x

    for center in centers:
        def rim(rx, ry, depth):
            points = []
            for i in range(20):
                angle = i * math.tau / 20
                x = center + rx*math.cos(angle)
                points.append((x, eye_line + ry*math.sin(angle), front(x)+depth))
            return points
        outer = rim(radius_x, .148, -.016)
        inner = rim(radius_x-.024, .124, -.016)
        back_outer = rim(radius_x, .148, .015)
        back_inner = rim(radius_x-.024, .124, .015)
        for i in range(len(outer)):
            j = (i+1) % len(outer)
            mesh.polygon([outer[i], inner[i], inner[j], outer[j]])
            mesh.polygon([back_outer[j], back_inner[j], back_inner[i], back_outer[i]])
            mesh.polygon([outer[j], back_outer[j], back_outer[i], outer[i]])
            mesh.polygon([inner[i], back_inner[i], back_inner[j], inner[j]])
    mesh.box((0, eye_line + .015, -.638), (2*(centers[1]-radius_x)+.035, .026, .03))
    for sign in (-1, 1):
        edge = centers[1]+radius_x
        y = eye_line+.034
        # Swept ear pieces follow the side of the head behind each open lens.
        for (x0,z0),(x1,z1) in zip(((edge-.008,front(edge)),(.535,-.46),(.59,-.19)),
                                  ((.535,-.46),(.59,-.19),(.57,.08))):
            length = math.hypot(x1-x0,z1-z0)
            nx,nz = .017*(z1-z0)/length, -.017*(x1-x0)/length
            a = [(sign*(x+u*nx),y-.015,z+u*nz) for x,z,u in ((x0,z0,-1),(x1,z1,-1),(x1,z1,1),(x0,z0,1))]
            if sign < 0:
                a.reverse()
            b = [(x,y+.015,z) for x,_,z in a]
            mesh.polygon(a[::-1]);mesh.polygon(b)
            for i in range(4):
                j = (i+1) % 4
                mesh.polygon([a[i],a[j],b[j],b[i]])


def _curl_crown(mesh, kind):
    """Leave the eyebrow area clear and retain more volume behind the face."""
    fullness = 1.15 if kind == 'afro' else 1.
    for i in range(14):
        angle = (i+.13*math.sin(i*2.1))*math.tau/14
        front = max(0., -math.sin(angle))
        variation = 1. + .11*math.sin(i*2.7)
        mesh.ellipsoid((.486*math.cos(angle), .445+.15*front, .475*math.sin(angle)),
                       (.235*fullness*variation, (.25-.07*front)*fullness*variation, .225*fullness), 14)
    for i in range(7):
        angle = (i+.33)*math.tau/7
        mesh.ellipsoid((.278*math.cos(angle), .677+.034*math.sin(i*1.7), .275*math.sin(angle)),
                       (.25*fullness, .214*fullness, .25*fullness), 14)
    mesh.ellipsoid((0, .70, .015), (.27*fullness, .23*fullness, .27*fullness), 16)


def procedural(kind, *, eye_spacing=1.):
    """Original local-coordinate meshes; not exact reproductions of reference photos."""
    out=[]
    def add(part,name,fn):
        m=Mesh();fn(m);out.append((part,name,m.json()))
    hair={'short','bob','long','ponytail','braids','afro','curly','bun','side_swept'}
    if kind in hair:
        def head(m):
            m.rings((0,0,0),[(.27,.64,.62),(.43,.66,.65),(.60,.53,.52),(.72,.28,.29),(.75,.08,.08)],20,False)
            if kind in ('bob','long','ponytail','braids','side_swept'): m.ellipsoid((0,.12,.45),(.59,.55,.24))
            if kind=='bob':
                for x in (-.53,.53):m.ellipsoid((x,.04,.12),(.19,.53,.35))
            if kind=='long':
                for x in (-.42,.42):m.ellipsoid((x,-.60,.46),(.25,.9,.26))
            if kind=='ponytail':m.ellipsoid((0,-.45,.78),(.26,.88,.25));m.ellipsoid((0,.31,.70),(.3,.28,.31))
            if kind=='bun':m.ellipsoid((0,.85,.18),(.32,.33,.32))
            if kind=='braids':
                for x in (-.48,.48):
                    for i in range(8):m.ellipsoid((x+(.035 if i%2 else -.035),.21-i*.18,.35),(.16,.16,.16),12)
            if kind in ('afro','curly'):_curl_crown(m,kind)
            if kind=='side_swept':m.ellipsoid((-.27,.39,-.54),(.38,.18,.13))
        add('Head',kind,head)
    elif kind in ('jacket','hoodie','coat','uniform','apron','armour','dress','skirt','traditional','scarf'):
        if kind in ('jacket','hoodie','coat','uniform','armour','dress','traditional'):
            # Open-front pieces, not a solid box filling the torso. Back/side panels avoid coincident surfaces.
            def shell(m):
                for x in (-.56,.56):m.box((x,0,-.56),(.94,1.94,.11))
                m.box((0,0,.56),(2.08,1.94,.11))
                for x in (-1.06,1.06):m.box((x,0,0),(.11,1.94,1.06))
                if kind in ('coat','dress','traditional'):m.rings((0,-.9,0),[(-.65,1.36,.78),(0,1.12,.65)],16,False)
                if kind=='hoodie':m.ellipsoid((0,.88,.53),(.69,.36,.32));m.box((0,-.47,-.65),(.92,.37,.12))
                if kind in ('uniform','armour'):m.box((-.53,.48,-.64),(.36,.30,.12));m.box((.53,.48,-.64),(.36,.30,.12))
            add('Torso',kind,shell)
            if kind not in ('dress','traditional'):
                for part in PARTS[2:4]:add(part,kind+'_sleeve',lambda m:m.rectangular_shell((0,0,0),-.91,.95,.56,.56))
        elif kind=='skirt':add('Torso',kind,lambda m:m.rings((0,-.92,0),[(-.86,1.48,.81),(0,1.14,.65)],16,False))
        elif kind=='apron':add('Torso',kind,lambda m:(m.box((0,-.18,-.61),(1.42,1.55,.10)),m.box((0,-1.05,-.63),(1.64,.45,.10))))
        else:add('Torso',kind,lambda m:(m.rectangular_shell((0,.90,0),-.16,.14,1.07,.56),m.box((.30,.40,-.56),(.35,.80,.12))))
    elif kind in ('shoes','boots'):
        for p in PARTS[4:]:add(p,kind,lambda m:m.box((0,-.80 if kind=='shoes' else -.55,-.08),(1.08,.4 if kind=='shoes' else .9,1.24)))
    elif kind=='glasses':add('Head',kind,lambda m:_eyewear(m,eye_spacing))
    elif kind=='mask':add('Head',kind,lambda m:m.box((0,-.22,-.55),(1.0,.48,.23)))
    elif kind in ('cap','hat'):
        add('Head',kind,lambda m:(m.rings((0,.51,0),[(0,.65,.65),(.24,.52,.52),(.29,.12,.12)],20),m.box((0,.51,-.50),(1.16,.075,.74 if kind=='cap' else .96))))
    elif kind=='backpack':add('Torso',kind,lambda m:(m.box((0,-.05,.82),(1.45,1.62,.62)),m.box((0,-.38,1.19),(1.1,.53,.15))))
    elif kind=='belt':add('Torso',kind,lambda m:(m.rectangular_shell((0,-.84,0),-.10,.10,1.07,.57),m.box((0,-.84,-.67),(.29,.2,.1))))
    elif kind=='watch':add('Left Arm',kind,lambda m:(m.rectangular_shell((0,-.72,0),-.11,.11,.56,.56),m.box((0,-.72,-.6),(.36,.29,.12))))
    elif kind=='earrings':
        for x in (-.60,.60):add('Head',kind,lambda m,x=x:m.ellipsoid((x,-.18,0),(.085,.16,.085),12))
    elif kind=='handbag':add('Right Arm',kind,lambda m:(m.box((.16,-1.12,.15),(.68,.55,.4)),m.box((.16,-.75,.15),(.12,.32,.12))))
    else:raise ValueError(f'Unknown procedural asset: {kind}')
    return out


HEAD_CONTROLS = ('jaw', 'cheeks', 'temples', 'face_depth')


def head_sculpt(values):
    """Validate signed sculpt controls in the inclusive range [-1, 1]."""
    if not isinstance(values, dict) or not values or set(values) - set(HEAD_CONTROLS):
        raise ValueError('Head sculpt needs jaw, cheeks, temples or face_depth controls')
    if any(type(v) not in (float, int) or not -1 <= v <= 1 for v in values.values()):
        raise ValueError('Head sculpt controls must be finite numbers in -1..1')
    return {key: float(values.get(key, 0)) for key in HEAD_CONTROLS}


class HeadFit:
    """Continuous native R6 deformation in head-local coordinates.

    The same map fits the skin, inherited hair, and new head-mounted components.
    Its positive Jacobian preserves orientation, topology, UVs, and the neck pivot.
    """
    def __init__(self, reference, controls):
        self.controls = head_sculpt(controls)
        self.reference = reference
        _, (bottom, top), (front, back) = reference
        self.mid_y, self.half_y = (top + bottom) / 2, (top - bottom) / 2
        self.mid_z, self.half_z = (front + back) / 2, (back - front) / 2
        if min(self.half_y, self.half_z) <= 1e-8:
            raise ValueError('Head sculpt requires nondegenerate native head dimensions')

    def _sample(self, vertex):
        x, y, z = vertex
        h = (y - self.mid_y) / self.half_y
        side, side_y = 1., 0.
        for key, center, amplitude in (('jaw', -.62, .23), ('cheeks', -.12, .15), ('temples', .63, .18)):
            d = (h - center) / .40
            value = amplitude * self.controls[key] * math.exp(-d * d)
            side += value
            side_y -= 2 * d * value / (.40 * self.half_y)
        depth = self.controls['face_depth'] * .18
        d = (h - .02) / .70
        profile = math.exp(-d * d)
        t = math.tanh((self.mid_z - z) / self.half_z * 1.8)
        front = (1 + t) / 2
        dz_dy = depth * self.half_z * front * profile * 2 * d / (.70 * self.half_y)
        dz_dz = 1 + depth * profile * .9 * (1 - t * t)
        return [x * side, y, z - depth * self.half_z * profile * front], side, x * side_y, dz_dy, dz_dz

    def mesh(self, mesh):
        if not any(self.controls.values()):
            return mesh
        vertices, normals = [], []
        for vertex, normal in zip(mesh['verts'], mesh['normals'], strict=True):
            point, width, dx_dy, dz_dy, depth = self._sample(vertex)
            nx, ny, nz = normal
            nx, nz = nx / width, nz / depth
            vertices.append(point)
            normals.append(norm([nx, ny - dx_dy * nx - dz_dy * nz, nz]))
        return {**mesh, 'verts': vertices, 'normals': normals}
