"""Convert fitted triangulated OBJ geometry into a native rigid R6 attachment.
No material or multi-part rig conversion: use one mesh/texture per attachment.
"""
from pathlib import Path
from .geometry import norm
from .library import safe_mesh

def convert(path,axes='blender'):
    if axes not in ('blender','roblox'):raise ValueError('axes must be blender or roblox')
    conv=lambda v:[v[0],v[2],-v[1]] if axes=='blender' else list(v)
    verts=[];uvs=[];normals=[];mesh={'verts':[],'uvs':[],'normals':[],'faces':[]};lookup={}
    def index(s,n):
        if not s:return None
        i=int(s);i=i-1 if i>0 else n+i if i<0 else -1
        if not 0<=i<n:raise ValueError('OBJ index out of range')
        return i
    for no,line in enumerate(Path(path).read_text(encoding='utf-8-sig').splitlines(),1):
        line=line.partition('#')[0].split()
        if not line:continue
        tag,*values=line
        if tag=='v':
            if len(values)<3:raise ValueError(f'OBJ line {no}: missing vertex coordinates')
            verts.append(conv(list(map(float,values[:3]))))
        elif tag=='vt':
            if len(values)<2:raise ValueError(f'OBJ line {no}: missing UV coordinates')
            u,v=map(float,values[:2]);uvs.append([u,1-v])
        elif tag=='vn':
            if len(values)!=3:raise ValueError(f'OBJ line {no}: missing normal coordinates')
            normals.append(norm(conv(list(map(float,values)))))
        elif tag=='f':
            if len(values)!=3:raise ValueError(f'OBJ line {no}: triangulate the model before exporting')
            corners=[]
            for val in values:
                a=(val.split('/')+['',''])[:3];vi=index(a[0],len(verts));ti=index(a[1],len(uvs));ni=index(a[2],len(normals));
                if vi is None:raise ValueError(f'OBJ line {no}: missing vertex index')
                corners.append((vi,ti,ni))
            va,vb,vc=[verts[x[0]] for x in corners];u=[b-a for a,b in zip(va,vb)];v=[c-a for a,c in zip(va,vc)];cross=[u[1]*v[2]-u[2]*v[1],u[2]*v[0]-u[0]*v[2],u[0]*v[1]-u[1]*v[0]]
            if sum(x*x for x in cross)<1e-16:raise ValueError(f'OBJ line {no}: degenerate triangle')
            face=[]
            for vi,ti,ni in corners:
                key=(vi,ti,ni,no if ni is None else None)
                if key not in lookup:
                    lookup[key]=len(mesh['verts']);mesh['verts'].append(verts[vi]);mesh['uvs'].append(uvs[ti] if ti is not None else [0,0]);mesh['normals'].append(normals[ni] if ni is not None else norm(cross))
                face.append(lookup[key])
            mesh['faces'].append(face)
    return safe_mesh(mesh)
