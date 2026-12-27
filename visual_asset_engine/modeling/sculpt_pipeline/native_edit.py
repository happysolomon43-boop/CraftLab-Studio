"""Native editable mesh revision contract shared by viewport and background authoring.
Pure validation can run outside Blender. A Blender adapter captures actual mesh data.
"""
import math, tempfile
from pathlib import Path
from reference_engine.common import read, write, identifier, digest
from studio_core.types import token
from visual_asset_engine.modeling.uv_seams import seam_weld
from visual_asset_engine.modeling.sculpt_pipeline.recipe import vector, topology, obj_text


def geometry(raw, *, legacy_degenerate=()):
    """Strict by default; native rest editing may preserve measured source defects."""
    if not isinstance(raw,dict) or set(raw)!={'vertices','faces','uvs'}:
        raise ValueError('Native geometry requires vertices, triangles and vertex UVs')
    vs=raw['vertices'];fs=raw['faces'];uv=raw['uvs']
    if not isinstance(vs,list) or not 3<=len(vs)<=300000 or not isinstance(fs,list) or not 1<=len(fs)<=600000:raise ValueError('Native mesh size outside budget')
    vs=[list(vector(v)) for v in vs]
    if uv is not None and (not isinstance(uv,list) or len(uv)!=len(vs) or any(not isinstance(v,list) or len(v)!=2 or any(type(x) not in (int,float) or not math.isfinite(x) for x in v) for v in uv)):raise ValueError('Invalid native UV data')
    used=set()
    for fi,f in enumerate(fs):
        if not isinstance(f,list) or len(f)!=3 or any(type(i) is not int or not 0<=i<len(vs) for i in f) or len(set(f))!=3:raise ValueError('Invalid native triangle')
        used.update(f);a,b,c=(vs[i] for i in f);u=[b[i]-a[i] for i in range(3)];v=[c[i]-a[i] for i in range(3)]
        cross=[u[1]*v[2]-u[2]*v[1],u[2]*v[0]-u[0]*v[2],u[0]*v[1]-u[1]*v[0]]
        if sum(x*x for x in cross)<=1e-16 and fi not in legacy_degenerate:raise ValueError('Degenerate native triangle')
    if len(used)!=len(vs):raise ValueError('Unreferenced native vertices')
    return {'vertices':vs,'faces':fs,'uvs':uv}


def validate(spec):
    keys={'asset','logical_id','revision','license','source','author','studs_per_unit','operation','before','after'}
    if not isinstance(spec,dict) or not keys<=set(spec) or set(spec)-keys-{'base_asset','uv_seam_sources'}:raise ValueError('Invalid native edit contract')
    logical=identifier(spec['logical_id']);v=spec['revision']
    if type(v) is not int or v<1 or spec['asset']!=f'{logical}_v{v}':raise ValueError('Expected immutable logical_id_vN')
    for k in ('license','source','author'):
        if not isinstance(spec[k],str) or not spec[k].strip():raise ValueError('Rights metadata required')
    s=spec['studs_per_unit']
    if type(s) not in (float,int) or not 0<s<=1000:raise ValueError('Invalid native scale')
    op=spec['operation']
    if op not in ('brush','interactive_sculpt','voxel_remesh','dyntopo'):raise ValueError('Unsupported native operation')
    before,after=geometry(spec['before']),geometry(spec['after']);a=topology(before['vertices'],before['faces']);b=topology(after['vertices'],after['faces'])
    if before['vertices']==after['vertices'] and a==b:raise ValueError('Native edit did not modify geometry')
    if op=='brush' and a!=b:raise ValueError('Brush must preserve ordered topology')
    if a==b and before['uvs']!=after['uvs']:raise ValueError('Topology-preserving edit changed vertex UVs')
    if a!=b and before['uvs'] is not None and after['uvs'] is None:raise ValueError('Topology-changing edit lost UVs; reauthor UVs first')
    seam_weld(after,spec.get('uv_seam_sources'))
    return after,{'schema':'studio-native-edit/v1','operation':op,'logical_id':logical,'revision_number':v,'before_sha256':token(before),'after_sha256':token(after),'before_topology':a,'ordered_topology':b,'topology_preserved':a==b,'vertex_count':len(after['vertices']),'triangle_count':len(after['faces']),'max_displacement':max(math.dist(x,y) for x,y in zip(before['vertices'],after['vertices'])) if a==b else None,'rigged':False,'picture_review_required':True,**({'uv_seam_vertices':len(spec['uv_seam_sources'])} if 'uv_seam_sources' in spec else {})}


def validate_publication(d,m):
    spec=read(d/'native_edit.json');g,e=validate(spec)
    if spec['asset']!=m['asset'] or read(d/'native_evidence.json')!=e or (d/'sculpt_source.obj').read_text()!=obj_text(g,seam_weld(g,spec.get('uv_seam_sources'))):raise ValueError('Native edit evidence differs from geometry')
    from studio_core.obj_import import load_obj_mesh
    mesh=load_obj_mesh(d/'sculpt_source.obj');v=mesh['verts'];lo=[min(p[i] for p in v) for i in range(3)];hi=[max(p[i] for p in v) for i in range(3)];origin=[(lo[0]+hi[0])/2,lo[1],(lo[2]+hi[2])/2]
    mesh['verts']=[[(p[i]-origin[i])*spec['studs_per_unit'] for i in range(3)] for p in v]
    if mesh!=read(d/'mesh.json'):raise ValueError('Native runtime mesh differs from editable geometry')
    return e


def publish(spec,blend):
    from physics_engine import assets
    g,e=validate(spec);blend=Path(blend)
    if not blend.is_file() or blend.is_symlink():raise ValueError('Editable Blender source required')
    with blend.open('rb') as f:
        if f.read(7)!=b'BLENDER':raise ValueError('Expected uncompressed native Blender file')
    if 'base_asset' in spec:
        d,_=assets.get(spec['base_asset']);old=read(d/'native_edit.json' if (d/'native_edit.json').exists() else d/'sculpt_recipe.json')
        previous=old.get('after') if 'after' in old else read(d/'sculpt_geometry.json')
        if old['logical_id']!=spec['logical_id'] or old['revision']>=spec['revision'] or geometry(previous)!=geometry(spec['before']):raise ValueError('Native edit base revision mismatch')
    import shutil
    with tempfile.TemporaryDirectory(prefix='studio-native-edit-') as t:
        d=Path(t);obj=d/'sculpt_source.obj';obj.write_text(obj_text(g,seam_weld(g,spec.get('uv_seam_sources'))),encoding='utf8');write(d/'native_edit.json',spec);write(d/'native_evidence.json',e);shutil.copyfile(blend,d/'sculpt_source.blend')
        return assets.register(obj,spec['asset'],spec['license'],spec['source'],spec['author'],'native_sculpt',spec['studs_per_unit'],extras=[obj,d/'native_edit.json',d/'native_evidence.json',d/'sculpt_source.blend'])
