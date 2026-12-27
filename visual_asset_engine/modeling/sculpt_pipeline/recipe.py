"""Deterministic object-space ordinary brush, based on SculptGL Brush.js (MIT).
No viewport or remeshing assumptions. Input coordinates are Blender XYZ, Z up.
Mask is protection (1 = fully protected); alpha is brush opacity (1 = full).
"""
import math
import tempfile
from pathlib import Path
from reference_engine.common import read, write, digest, identifier
from studio_core.types import token

UPSTREAM='8e45dafc0f7906e5238dfffc1a2df742bd25f29d'


def vector(value):
    if not isinstance(value,(list,tuple)) or len(value)!=3 or not all(type(x) in (int,float) and math.isfinite(x) and abs(x)<=10000 for x in value):
        raise ValueError('Expected finite object-space XYZ')
    return tuple(map(float,value))


def topology(vertices,faces):
    return token({'vertices':len(vertices),'faces':faces})


def brush(vertices, center, normal, radius, strength, mask=None, alpha=None, symmetry=None):
    points=[vector(v) for v in vertices];c=vector(center);n=vector(normal);length=math.sqrt(sum(x*x for x in n))
    if not length or not math.isfinite(length) or type(radius) not in (int,float) or not 0<radius<=1000 or type(strength) not in (int,float) or not -1<=strength<=1:
        raise ValueError('Invalid brush radius, normal or signed strength')
    n=tuple(x/length for x in n)
    if symmetry not in (None,'x','y','z'):raise ValueError('Symmetry must be x, y, z or null')
    mask=[0.]*len(points) if mask is None else mask;alpha=[1.]*len(points) if alpha is None else alpha
    for values in (mask,alpha):
        if not isinstance(values,list) or len(values)!=len(points) or any(type(x) not in (int,float) or not 0<=x<=1 for x in values):raise ValueError('Invalid per-vertex mask/alpha')
    axes=[]
    if symmetry is not None:axes=['xyz'.index(symmetry)]
    centers=[(c,n)]
    if axes:
        axis=axes[0];mirror=lambda v:tuple(-x if i==axis else x for i,x in enumerate(v));centers.append((mirror(c),mirror(n)))
    result=[]
    for i,v in enumerate(points):
        delta=[0.,0.,0.];weights=[]
        for center,direction in centers:
            d=math.dist(v,center)/radius
            if d>=1:continue
            # Ordinary SculptGL brush: 3*d^4 - 4*d^3 + 1.
            weight=3*d**4-4*d**3+1
            weights.append((weight,direction))
        if weights:
            # Equal overlapping mirrored influences average to avoid double displacement on seam.
            best=max(w for w,_ in weights);selected=[(w,n) for w,n in weights if abs(w-best)<1e-12]
            for w,n in selected:
                amount=w*strength*radius*.1*(1-mask[i])*alpha[i]/len(selected)
                for j in range(3):delta[j]+=amount*n[j]
        result.append([v[j]+delta[j] for j in range(3)])
    return result


def evaluate(spec):
    allowed={'asset','logical_id','revision','license','source','author','studs_per_unit','vertices','faces','strokes','uvs','base_asset'}
    if not isinstance(spec,dict) or set(spec)-allowed:raise ValueError('Unknown sculpt recipe fields')
    for k in ('license','source','author'):
        if not isinstance(spec.get(k),str) or not spec[k].strip():raise ValueError('Asset rights/source/author required')
    logical=identifier(spec['logical_id']);version=spec['revision']
    if type(version) is not int or version<1 or spec['asset']!=f'{logical}_v{version}':raise ValueError('Use logical_id_vN immutable asset name')
    scale=spec['studs_per_unit']
    if type(scale) not in (int,float) or not 0<scale<=1000:raise ValueError('Invalid studs_per_unit')
    vs=spec['vertices'];faces=spec['faces'];uv=spec.get('uvs')
    if not isinstance(vs,list) or not 3<=len(vs)<=200000 or not isinstance(faces,list) or not 1<=len(faces)<=400000:raise ValueError('Invalid sculpt geometry counts')
    initial=[list(vector(v)) for v in vs]
    if any(not isinstance(f,list) or len(f)!=3 or any(type(i) is not int or not 0<=i<len(vs) for i in f) or len(set(f))!=3 for f in faces):raise ValueError('Require ordered triangulated topology')
    if uv is not None and (not isinstance(uv,list) or len(uv)!=len(vs) or any(not isinstance(v,list) or len(v)!=2 or any(type(x) not in (int,float) or not math.isfinite(x) for x in v) for v in uv)):raise ValueError('Invalid vertex UVs')
    strokes=spec['strokes']
    if not isinstance(strokes,list) or not 1<=len(strokes)<=256 or len(vs)*len(strokes)>10000000:raise ValueError('Invalid stroke count or work budget')
    result=initial
    for stroke in strokes:
        if not isinstance(stroke,dict) or set(stroke)-{'center','normal','radius','strength','mask','alpha','symmetry'} or not {'center','normal','radius','strength'}<=set(stroke):raise ValueError('Invalid stroke')
        result=brush(result,**stroke)
    changed=[math.dist(a,b) for a,b in zip(initial,result)]
    if max(changed)<=1e-9:raise ValueError('Sculpt must actually change geometry')
    for a,b,c in faces:
        u=[result[b][j]-result[a][j] for j in range(3)];v=[result[c][j]-result[a][j] for j in range(3)];cross=[u[1]*v[2]-u[2]*v[1],u[2]*v[0]-u[0]*v[2],u[0]*v[1]-u[1]*v[0]]
        if sum(x*x for x in cross)<1e-16:raise ValueError('Sculpt produced degenerate triangle')
    geometry={'vertices':result,'faces':faces,'uvs':uv}
    evidence={'schema':'studio-sculpt/v1','operation':'sculptgl_ordinary_brush','upstream':UPSTREAM,'logical_id':logical,'revision_number':version,'base_geometry_sha256':token(initial),'geometry_sha256':token(geometry),'ordered_topology':topology(result,faces),'changed_vertices':sum(d>1e-9 for d in changed),'max_displacement':max(changed),'topology_preserved':True,'coordinate_space':'Blender object XYZ','studs_per_unit':scale}
    return geometry,evidence


def obj_text(geometry, weld=None):
    """`weld` maps each vertex to the one whose normal it shares (UV-seam duplicates)."""
    vertices=geometry['vertices'];faces=geometry['faces'];uvs=geometry['uvs'];normals=[[0.,0.,0.] for _ in vertices]
    for a,b,c in faces:
        u=[vertices[b][j]-vertices[a][j] for j in range(3)];v=[vertices[c][j]-vertices[a][j] for j in range(3)];n=[u[1]*v[2]-u[2]*v[1],u[2]*v[0]-u[0]*v[2],u[0]*v[1]-u[1]*v[0]]
        for i in (a,b,c):
            for j in range(3):normals[i if weld is None else weld[i]][j]+=n[j]
    if weld is not None:normals=[normals[weld[i]] for i in range(len(vertices))]
    lines=['v '+' '.join(format(x,'.17g') for x in v) for v in vertices]
    if uvs is not None:lines+=['vt '+' '.join(format(x,'.17g') for x in uv) for uv in uvs]
    for n in normals:
        length=math.sqrt(sum(x*x for x in n));n=[x/length for x in n] if length else [0,0,1];lines.append('vn '+' '.join(format(x,'.17g') for x in n))
    lines+=['f '+' '.join(f'{i+1}/{i+1}/{i+1}' if uvs is not None else f'{i+1}//{i+1}' for i in face) for face in faces]
    return '\n'.join(lines)+'\n'


def validate_publication(directory,manifest):
    spec=read(directory/'sculpt_recipe.json');geometry,evidence=evaluate(spec)
    if spec['asset']!=manifest['asset'] or read(directory/'sculpt_geometry.json')!=geometry or read(directory/'sculpt_evidence.json')!=evidence or (directory/'sculpt_source.obj').read_text()!=obj_text(geometry):raise ValueError('Sculpt evidence does not match evaluated recipe')
    from studio_core.obj_import import load_obj_mesh
    mesh=load_obj_mesh(directory/'sculpt_source.obj');v=mesh['verts'];lo=[min(p[i] for p in v) for i in range(3)];hi=[max(p[i] for p in v) for i in range(3)];origin=[(lo[0]+hi[0])/2,lo[1],(lo[2]+hi[2])/2];scale=spec['studs_per_unit'];mesh['verts']=[[(p[i]-origin[i])*scale for i in range(3)] for p in v]
    if mesh!=read(directory/'mesh.json'):raise ValueError('Published runtime mesh does not match sculpted geometry')
    return evidence


def publish(recipe_path,editable_blend=False):
    from physics_engine import assets
    spec=read(recipe_path);geometry,evidence=evaluate(spec)
    if 'base_asset' in spec:
        base,m=assets.get(spec['base_asset']);old=read(base/'sculpt_geometry.json');old_spec=read(base/'sculpt_recipe.json')
        if old_spec['logical_id']!=spec['logical_id'] or spec['revision']<=old_spec['revision'] or old['vertices']!=spec['vertices'] or old['faces']!=spec['faces'] or old['uvs']!=spec.get('uvs'):raise ValueError('Sculpt base revision mismatch')
    with tempfile.TemporaryDirectory(prefix='studio-sculpt-') as tmp:
        d=Path(tmp);obj=d/'sculpt_source.obj';obj.write_text(obj_text(geometry),encoding='utf8');write(d/'sculpt_recipe.json',spec);write(d/'sculpt_geometry.json',geometry);write(d/'sculpt_evidence.json',evidence)
        extras=[obj,d/'sculpt_recipe.json',d/'sculpt_geometry.json',d/'sculpt_evidence.json']
        if editable_blend:
            import settings,subprocess
            from reference_engine.common import ROOT
            executable=settings.blender_exe()
            from blender_runtime import run_native
            run_native([executable,'-b','--factory-startup','--disable-autoexec','--python-exit-code','1','--python',str(ROOT/'visual_asset_engine/modeling/sculpt_pipeline/recipe_scene.py'),'--',str(d/'sculpt_geometry.json'),str(d/'sculpt_source.blend')],check=True,timeout=180)
            extras.append(d/'sculpt_source.blend')
        return assets.register(obj,spec['asset'],spec['license'],spec['source'],spec['author'],'sculpt',spec['studs_per_unit'],extras=extras)
