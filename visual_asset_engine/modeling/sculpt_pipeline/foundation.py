"""Bounded, deterministic foundation editing in object coordinates.

Selections and landmarks are authored/calibrated, not inferred anatomy. Subdivision
splits triangles without changing the initial surface and interpolates vertex
attributes. It is not automatic retopology, UV unwrapping or rig certification.
"""
import copy
import math
import numpy as np
from studio_core.types import token
from visual_asset_engine.modeling.sculpt_pipeline.native_edit import geometry
from visual_asset_engine.modeling.sculpt_pipeline.recipe import vector, topology

MAX_VERTICES = 200_000
MAX_TRIANGLES = 400_000
MAX_WORK = 10_000_000
TOOLS = frozenset(('move', 'inflate', 'smooth', 'flatten', 'pinch', 'crease', 'scale'))


def need(condition, message):
    if not condition:
        raise ValueError(message)


def fields(value, required, optional=()):
    need(isinstance(value, dict) and set(required) <= set(value) <= set(required) | set(optional), 'Invalid foundation fields')


def quantize(values):
    a=np.round(np.asarray(values,dtype=float),10);a[a==0]=0.;return a.tolist()


def number(value, lo, hi):
    need(type(value) in (int, float) and math.isfinite(value) and lo <= value <= hi, 'Invalid foundation numeric control')
    return float(value)


def vectors(values, n):
    need(isinstance(values, list) and len(values) == n, 'Attribute length differs from topology')
    return [list(vector(v)) for v in values]


def region_masks(raw, g):
    """Resolve normalized bounds on the actual base, not a presumed skeleton."""
    out=copy.deepcopy(raw);p=np.asarray(g['vertices'],float);lo=p.min(axis=0);extent=p.max(axis=0)-lo
    q=np.divide(p-lo,extent,out=np.full_like(p,.5),where=extent>1e-12)
    for name,selection in out.get('regions',{}).items():
        if not isinstance(selection,dict):continue
        fields(selection,('min','max','feather'))
        a=np.asarray(vector(selection['min']));b=np.asarray(vector(selection['max']));f=number(selection['feather'],0,.5)
        need(np.all((a>=0)&(b<=1)&(a<b)),'Invalid normalized region bounds')
        if f==0:w=np.all((q>=a)&(q<=b),axis=1).astype(float)
        else:w=np.prod(np.clip(np.minimum(q-a+f,b-q+f)/f,0,1),axis=1)
        need(np.any(w>0),'Normalized region selected no vertices');out['regions'][name]=quantize(w)
    return out


def validate_attributes(raw, n):
    fields(raw, (), ('weights', 'shapes', 'regions'))
    out = copy.deepcopy(raw)
    if 'weights' in out:
        ws = out['weights']
        need(isinstance(ws, list) and len(ws) == n, 'Weights must cover foundation topology')
        for row in ws:
            need(isinstance(row, dict) and 1 <= len(row) <= 8 and all(isinstance(k, str) and k and type(v) in (int,float) and math.isfinite(v) and 0 < v <= 1 for k,v in row.items()) and abs(sum(row.values())-1) <= 1e-6, 'Invalid normalized weights')
    for key, limit in (('shapes', 32), ('regions', 128)):
        if key not in out:
            continue
        need(isinstance(out[key], dict) and len(out[key]) <= limit and n*len(out[key]) <= 2_000_000, 'Invalid attribute map or attribute budget')
        for name, values in out[key].items():
            need(isinstance(name, str) and bool(name.strip()), 'Missing attribute name')
            if key == 'shapes':
                out[key][name] = vectors(values, n)
            else:
                need(isinstance(values, list) and len(values) == n, 'Region must cover current topology')
                out[key][name] = [number(v, 0, 1) for v in values]
    return out


def midpoint_weights(a, b):
    values = {k: (a.get(k,0)+b.get(k,0))/2 for k in sorted(set(a)|set(b))}
    # Never silently prune transferred influences. The author must explicitly
    # resolve an over-budget junction before publishing a skinned rig.
    need(len(values) <= 8, 'Subdivision creates more than eight skin influences; explicitly reauthor weights')
    total = sum(values.values())
    return {k:v/total for k,v in values.items() if v > 0}


def subdivide(g, attrs):
    """Conforming edge-midpoint subdivision, with exact vertex lineage."""
    need(len(g['faces'])*4 <= MAX_TRIANGLES, 'Subdivision triangle budget exceeded')
    v = copy.deepcopy(g['vertices']); uv = copy.deepcopy(g['uvs']); out = copy.deepcopy(attrs)
    edges = {}; faces = []
    def mid(a,b):
        key = tuple(sorted((a,b)))
        if key in edges:
            return edges[key]
        i = len(v);need(i < MAX_VERTICES, 'Subdivision vertex budget exceeded')
        edges[key]=i;v.append([(x+y)/2 for x,y in zip(v[a],v[b])])
        if uv is not None:uv.append([(x+y)/2 for x,y in zip(uv[a],uv[b])])
        if 'weights' in out:out['weights'].append(midpoint_weights(out['weights'][a],out['weights'][b]))
        for values in out.get('regions',{}).values():values.append((values[a]+values[b])/2)
        for values in out.get('shapes',{}).values():values.append([(x+y)/2 for x,y in zip(values[a],values[b])])
        return i
    for a,b,c in g['faces']:
        ab,bc,ca=mid(a,b),mid(b,c),mid(c,a)
        faces.extend(([a,ab,ca],[ab,b,bc],[ca,bc,c],[ab,bc,ca]))
    return geometry({'vertices':v,'faces':faces,'uvs':uv}),out


def normals(p, faces):
    q = np.asarray(faces,dtype=np.int64);cross=np.cross(p[q[:,1]]-p[q[:,0]],p[q[:,2]]-p[q[:,0]])
    result=np.zeros_like(p)
    for i in range(3):np.add.at(result,q[:,i],cross)
    lengths=np.linalg.norm(result,axis=1)
    need(np.all(lengths>1e-12),'Undefined vertex normals; inspect foundation winding')
    return result/lengths[:,None]


def smooth_targets(p, faces):
    f=np.asarray(faces,dtype=np.int64);e=np.concatenate((f[:,[0,1]],f[:,[1,2]],f[:,[2,0]]));e=np.unique(np.sort(e,axis=1),axis=0);e=np.concatenate((e,e[:,::-1]))
    target=np.zeros_like(p);counts=np.zeros(len(p));np.add.at(target,e[:,0],p[e[:,1]]);np.add.at(counts,e[:,0],1)
    need(np.all(counts>0),'Unreferenced foundation vertices')
    return target/counts[:,None]


def edit(g, attrs, op, *, legacy_degenerate=()):
    fields(op, ('tool','strength'), ('center','radius','direction','normal','factor','region','symmetry'))
    tool=op['tool'];need(tool in TOOLS, 'Unsupported foundation editing tool')
    strength=number(op['strength'],-1,1);need(strength!=0,'Zero-strength edit')
    if tool in ('smooth','flatten','scale'):need(strength>0,'This tool requires positive strength')
    p=np.asarray(g['vertices'],dtype=float);region=op.get('region');masks=attrs.get('regions',{})
    need(region is None or isinstance(region,str) and region in masks,'Unknown calibrated region')
    need(('center' in op)==('radius' in op),'Supply both brush center and radius')
    need(region is not None or 'center' in op,'Select a calibrated region or explicit brush footprint')
    axis=op.get('symmetry');need(axis in (None,'x','y','z'),'Invalid symmetry');need(axis is None or 'center' in op,'Mirrored strokes require an explicit footprint')
    # Region-only edits use the authored region centroid as the local pivot.
    mask=np.ones(len(p)) if region is None else np.asarray(masks[region],dtype=float)
    need(np.any(mask>0),'Empty selected region')
    center=np.asarray(vector(op['center'])) if 'center' in op else np.average(p,axis=0,weights=mask)
    radius=number(op['radius'],1e-6,1000) if 'radius' in op else None
    direction=np.asarray(vector(op['direction'])) if 'direction' in op else None
    normal=np.asarray(vector(op['normal'])) if 'normal' in op else None
    factor=np.asarray(vector(op['factor'])) if 'factor' in op else None
    required={'move':{'direction'},'inflate':{'radius'},'smooth':set(),'flatten':{'normal'},'pinch':set(),'crease':{'radius'},'scale':{'factor'}}[tool]
    need(required<=set(op),'Missing tool-specific controls')
    need(set(op)&{'direction','normal','factor'}<=required,'Unused tool-specific control')
    if factor is not None:need(np.all((factor>=.1)&(factor<=4)),'Invalid regional scale')
    if normal is not None:need(np.linalg.norm(normal)>1e-12,'Zero plane normal');normal=normal/np.linalg.norm(normal)
    ns=normals(p,g['faces']) if tool in ('inflate','crease') else None
    avg=smooth_targets(p,g['faces']) if tool=='smooth' else None
    mirror=np.ones(3)
    if axis is not None:mirror['xyz'.index(axis)]=-1
    transforms=[np.ones(3)] if axis is None else [np.ones(3),mirror]
    weights=[];deltas=[]
    for reflect in transforms:
        c=center*reflect;delta=p-c
        if radius is None:w=mask.copy()
        else:
            d=np.clip(np.linalg.norm(delta,axis=1)/radius,0,1);w=(3*d**4-4*d**3+1)*mask
        if tool=='move':change=np.broadcast_to(direction*reflect,p.shape)
        elif tool=='inflate':change=ns*radius*.25
        elif tool=='smooth':change=avg-p
        elif tool=='flatten':
            n=normal*reflect;change=-(delta@n)[:,None]*n
        elif tool=='scale':change=delta*(factor-1)
        elif tool=='pinch':change=-delta*.5
        else:change=-delta*.25-ns*radius*.1
        weights.append(w);deltas.append(change)
    # strongest mirrored influence wins; ties average to avoid double strokes.
    w=np.asarray(weights);best=w.max(axis=0);valid=np.abs(w-best)<=1e-12
    delta=sum(d*wi[:,None]*ok[:,None] for d,wi,ok in zip(deltas,w,valid))/valid.sum(axis=0)[:,None]
    result=p+strength*delta
    need(float(np.max(np.linalg.norm(result-p,axis=1)))>1e-9,'Edit did not modify selected geometry')
    out=geometry({'vertices':quantize(result),'faces':g['faces'],'uvs':g['uvs']},legacy_degenerate=legacy_degenerate)
    # Existing shape deltas remain explicit attributes; their artistic validity
    # must be rechecked under the new rest geometry. They are not auto-resculpted.
    return out


def evaluate(spec, *, legacy_degenerate=()):
    fields(spec, ('schema','base','attributes','operations'))
    need(spec['schema']=='studio-foundation-edit/v1','Unknown foundation recipe')
    g=geometry(spec['base'],legacy_degenerate=legacy_degenerate);fields(spec['attributes'],(),('weights','shapes','regions'));need(isinstance(spec['attributes'].get('regions',{}),dict),'Invalid region map');attrs=validate_attributes(region_masks(spec['attributes'],g),len(g['vertices']))
    initial=token(g);initial_topology=topology(g['vertices'],g['faces']);initial_attrs=token(attrs)
    ops=spec['operations'];need(isinstance(ops,list) and 1<=len(ops)<=64,'Foundation operation budget exceeded')
    work=0;receipts=[];changed=False
    for op in ops:
        need(isinstance(op,dict),'Invalid foundation operation')
        before=token(g);work+=len(g['vertices'])+len(g['faces']);need(work<=MAX_WORK,'Foundation work budget exceeded')
        if op.get('tool')=='subdivide':
            need(not legacy_degenerate,'Repair legacy topology before subdivision');fields(op,('tool',));g,attrs=subdivide(g,attrs);attrs=validate_attributes(attrs,len(g['vertices']))
        else:
            g=edit(g,attrs,op,legacy_degenerate=legacy_degenerate);changed=True
        receipts.append({'tool':op['tool'],'input_sha256':before,'output_sha256':token(g),'vertices':len(g['vertices']),'triangles':len(g['faces'])})
    need(changed,'Topology preparation alone does not establish sculpted form')
    need(token(g)!=initial,'Foundation result identical to input')
    return {'geometry':g,'attributes':attrs,'evidence':{'schema':'studio-foundation-edit-result/v1','recipe_sha256':token(spec),'base_geometry_sha256':initial,'base_attributes_sha256':initial_attrs,'geometry_sha256':token(g),'attributes_sha256':token(attrs),'base_topology':initial_topology,'ordered_topology':topology(g['vertices'],g['faces']),'operations':receipts,'artistic_review_required':True,'native_pose_review_required':bool(attrs.get('weights') or attrs.get('shapes'))}}


def avatar_geometry(source, part, metres_per_stud):
    """Exact classic R6 body part in grounded Blender XYZ, with native UV conversion.

    This is a portable rigid mesh, not the calibrated Starter rig surface.
    """
    from character_engine.geometry import PARTS
    need(isinstance(source,dict),'Expected avatar source object')
    need(source.get('rig','R6')=='R6' and set(source.get('parts',{}))==set(PARTS) and part in PARTS,'Expected a native R6 body part')
    need(source.get('atelier',{}).get('foundation','native')=='native','Calibrated Starter surface must be extracted from its actual native mesh, not its R6 metadata')
    scale=number(metres_per_stud,1e-6,1000);parts=source['parts'];p=parts[part];root=source.get('root_height',-min(a['center'][1]+min(v[1] for v in a['verts']) for a in parts.values()))
    xyz=[]
    for v in p['verts']:
        x,y,z=[a+b for a,b in zip(vector(v),vector(p['center']))];xyz.append([x*scale,-z*scale,(y+root)*scale])
    return geometry({'vertices':xyz,'faces':p['faces'],'uvs':[[u,1-v] for u,v in p['uvs']]})


def validate_source(recipe, source, part=None, metres_per_stud=None):
    """Bind a sculpt base to exact portable geometry or a registered sculpt receipt.

    Source byte identity and authorization are checked by the construction ledger.
    """
    if part is not None:
        base=avatar_geometry(source,part,metres_per_stud);attrs={}
    elif isinstance(source,dict) and set(source)=={'vertices','faces','uvs'}:
        base=geometry(source);attrs={}
    elif isinstance(source,dict) and set(source)=={'recipe','evidence','samples'}:
        from visual_asset_engine.modeling.sculpt_pipeline.rig_contract import evaluate_recipe
        base,e=evaluate_recipe(source['recipe']);need(e==source['evidence'],'Sculpt rig source evidence mismatch');attrs={k:source['recipe'][k] for k in ('weights','shapes')}
    elif isinstance(source,dict) and 'after' in source:
        from visual_asset_engine.modeling.sculpt_pipeline.native_edit import validate
        need('uv_seam_sources' not in source,'Foundation editing would tear UV seams; supply an unseamed record')
        base,_=validate(source);attrs={}
    else:raise ValueError('Unsupported portable foundation source; extract a reviewed geometry record')
    need(base==geometry(recipe['base']),'Foundation recipe does not consume exact source geometry')
    need(all(recipe['attributes'].get(k)==v for k,v in attrs.items()),'Foundation recipe discarded source skin or corrective shapes')
    return True
