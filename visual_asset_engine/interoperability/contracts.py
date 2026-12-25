"""Bounded native subject contract and protection checks, usable without bpy."""
import hashlib,json,math
from .coordinates import require,number,vec,cross,dot,validate as coordinate, CANONICAL
from reference_engine.common import identifier

MAX_VERTICES=200000
MAX_FACES=400000
MAX_SAMPLES=12


def token(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()


def geometry(g):
    # Per-polygon loops retain seam UVs and material assignment; no flattening to OBJ.
    require(isinstance(g,dict) and set(g)=={'vertices','faces','uv_layers','material_slots','material_indices','smooth'},'Invalid exchange geometry')
    vs=g['vertices'];fs=g['faces'];slots=g['material_slots'];uv=g['uv_layers'];mi=g['material_indices'];sm=g['smooth']
    require(isinstance(vs,list) and 3<=len(vs)<=MAX_VERTICES and isinstance(fs,list) and 1<=len(fs)<=MAX_FACES,'Geometry outside vertex/face budget')
    for v in vs:vec(v)
    loops=0;used=set()
    for f in fs:
        require(isinstance(f,list) and 3<=len(f)<=256 and all(type(i) is int and 0<=i<len(vs) for i in f) and len(f)==len(set(f)),'Invalid face indices')
        loops+=len(f);used.update(f)
        # Newell area rejects zero-area polygons; not a general mesh-health proof.
        area=[0.,0.,0.]
        for a,b in zip(f,f[1:]+f[:1]):
            q=cross(vs[a],vs[b]);area=[x+y for x,y in zip(area,q)]
        require(dot(area,area)>1e-20,'Degenerate polygon')
    require(loops<=1200000 and len(used)==len(vs),'Excessive loops or unreferenced vertices')
    require(isinstance(slots,list) and len(slots)<=128 and all(isinstance(s,str) and s for s in slots),'Invalid material slots')
    require(isinstance(mi,list) and len(mi)==len(fs) and all(type(i) is int and 0<=i<max(1,len(slots)) for i in mi),'Invalid polygon material indices')
    require(isinstance(sm,list) and len(sm)==len(fs) and all(type(x) is bool for x in sm),'Invalid smooth flags')
    require(isinstance(uv,dict) and len(uv)<=8,'Invalid UV layers')
    for name,layer in uv.items():
        require(isinstance(name,str) and name and isinstance(layer,list) and len(layer)==loops,'UV layer must cover each polygon corner')
        for v in layer:vec(v,2)
    return g


def frames(v):
    require(isinstance(v,list) and 1<=len(v)<=MAX_SAMPLES and all(type(x) is int and -100000<=x<=1000000 for x in v) and v==sorted(set(v)),'Expected sorted unique explicit sample frames')
    return v


def component_map(raw):
    require(isinstance(raw,dict) and 1<=len(raw)<=128,'Explicit component mapping required')
    for k,v in raw.items():
        identifier(k);require(isinstance(v,str) and v.strip() and len(v)<=256,'Invalid source object name')
    require(len(set(raw.values()))==len(raw),'Component object mapping must be one-to-one')
    return raw


def capture_request(d):
    require(isinstance(d,dict) and set(d)=={'schema','subject','source','components','coordinates','frames','rights','interfaces'},'Invalid native capture request')
    require(d['schema']=='studio-native-capture/v1','Unsupported capture schema');identifier(d['subject']);component_map(d['components']);frames(d['frames']);coordinate(d['coordinates'])
    s=d['source'];require(isinstance(s,dict) and s.get('kind') in ('blend','glb','managed_glb','mesh'),'Unsupported source kind')
    require(set(s)==({'kind','asset'} if s['kind']=='managed_glb' else {'kind','path','attachments'}),'Invalid source fields')
    if s['kind']=='managed_glb':identifier(s['asset'])
    else:
        require(isinstance(s['path'],str) and s['path'] and isinstance(s['attachments'],list) and len(s['attachments'])<=32 and all(isinstance(x,str) and x for x in s['attachments']),'Invalid source path/attachments')
    require(isinstance(d['rights'],dict) and set(d['rights'])=={'source','license','author'} and all(isinstance(x,str) and x.strip() for x in d['rights'].values()),'Source, license and author are required')
    interfaces(d['interfaces'],d['components'])
    return d


def interfaces(raw,components):
    require(isinstance(raw,dict) and len(raw)<=128,'Invalid interface map')
    for k,v in raw.items():
        identifier(k);require(isinstance(v,dict) and set(v) in ({'component','kind','point','direction'},{'component','kind','point','direction','bone'}) and v['component'] in components and v['kind'] in ('anchor','pivot','contact'),'Invalid component interface')
        require('bone' not in v or isinstance(v['bone'],str) and v['bone'].strip(),'Invalid bone interface');vec(v['point']);d=vec(v['direction']);require(abs(dot(d,d)-1)<=1e-6,'Interface direction must be unit length')
    return raw


def mesh_source(raw,components):
    require(isinstance(raw,dict) and set(raw)=={'schema','meshes','materials'} and raw['schema']=='studio-corner-mesh/v1','Invalid corner mesh source')
    require(isinstance(raw['meshes'],dict) and set(raw['meshes'])==set(components.values()),'Mesh names must match component map')
    mats=raw['materials'];require(isinstance(mats,dict) and len(mats)<=128,'Invalid simple materials')
    for name,m in mats.items():
        require(isinstance(name,str) and name and isinstance(m,dict) and set(m)=={'base_color','metallic','roughness'},'Unsupported simple material')
        require(all(0<=v<=1 for v in vec(m['base_color'],4)) and all(number(m[k]) and 0<=m[k]<=1 for k in ('metallic','roughness')),'Invalid simple material values')
    for g in raw['meshes'].values():
        geometry(g);require(set(g['material_slots'])<=set(mats),'Unknown mesh material')
    return raw


def brush_request(raw):
    require(isinstance(raw,dict) and set(raw) in ({'schema','component','strokes'},{'schema','component','strokes','normal_policy'}) and raw['schema']=='studio-native-refine/v1','Invalid refine request');identifier(raw['component'])
    require(raw.get('normal_policy','preserve') in ('preserve','recompute'),'Unknown custom normal policy');require(isinstance(raw['strokes'],list) and 1<=len(raw['strokes'])<=64,'Invalid brush count')
    for s in raw['strokes']:
        require(isinstance(s,dict) and set(s)=={'center','normal','radius','strength'},'Brush needs canonical world-space center, normal, radius and strength');vec(s['center']);vec(s['normal']);require(dot(s['normal'],s['normal'])>0 and number(s['radius']) and 0<s['radius']<=1000 and number(s['strength']) and -1<=s['strength']<=1,'Invalid brush parameters')
    return raw


def static_glb(path):
    from visual_asset_engine.modeling.geometry import inspect_glb,_read_glb
    import struct
    info=inspect_glb(path);data=_read_glb(path);n=struct.unpack_from('<I',data,12)[0];d=json.loads(data[20:20+n]);require(not d.get('cameras') and not d.get('extensionsRequired'),'Unsupported GLB camera/required extension')
    # Reject unknown extensions rather than silently degrade materials or geometry.
    allowed={'KHR_materials_unlit','KHR_texture_transform'}
    require(set(d.get('extensionsUsed',[]))<=allowed,'GLB extension outside bounded adapter')
    def walk(v):
        if isinstance(v,dict):
            require('uri' not in v and set(v.get('extensions',{}))<=allowed,'External resource or unsupported extension');[walk(x) for x in v.values()]
        elif isinstance(v,list):[walk(x) for x in v]
    walk(d)
    require(all(not m.get('weights') and all(not p.get('targets') and p.get('mode',4)==4 for p in m.get('primitives',[])) for m in d['meshes']),'Only static triangle GLB without morphs is supported')
    return info


def compare_refine(before,after,target,normal_policy="preserve"):
    """Require exact protected snapshot fields; only target positions/normals may change."""
    require(set(before)==set(after) and before['frames']==after['frames'] and before['components'].keys()==after['components'].keys(),'Changed component/frame set')
    require(target in before['components'],'Missing refinement component')
    import copy
    a,b=copy.deepcopy(before),copy.deepcopy(after)
    changed=False
    for aa,bb in [(a['components'][target]['mesh'],b['components'][target]['mesh'])]+[(x['components'][target]['mesh'],y['components'][target]['mesh']) for x,y in zip(a['samples'],b['samples'])]:
        require(aa is not None and bb is not None and len(aa['vertices'])==len(bb['vertices']),'Refine changed topology')
        changed|=aa['vertices']!=bb['vertices'];aa.pop('vertices');bb.pop('vertices')
    # Recomputed custom normals require explicit authorization; only the named custom layer may disappear.
    require(normal_policy in ('preserve','recompute'),'Unknown custom normal policy')
    rows=[(a['components'][target],b['components'][target])]+[(x['components'][target],y['components'][target]) for x,y in zip(a['samples'],b['samples'])]
    for x,y in rows:
        p,q=x['mesh_properties'],y['mesh_properties']
        if normal_policy=='recompute':
            require(not q['custom_normals'] and 'custom_normal' not in q['attributes'],'Custom normals were not recomputed')
            p['custom_normals']=False;p['attributes'].pop('custom_normal',None)
        else:require(not p['custom_normals'] and not q['custom_normals'],'Preservation policy refuses to mutate custom normals')
    # Geometric normals derive from changed positions; all other protected attributes remain exact.
    for d in (a,b):
        d['components'][target].pop('normals',None)
        for sample in d['samples']:sample['components'][target].pop('normals',None)
    require(changed and a==b,'No improvement operation or protected snapshot property changed')
    return True


def compare_conversion(before,after,raw):
    """Prove bounded static coordinate conversion did not rewrite local mesh/material data."""
    from .coordinates import point,direction,compose_world,matrix
    import copy
    def close(a,b):
        if type(a) is bool or type(b) is bool:return a==b
        if number(a) and number(b):return abs(a-b)<=max(2e-5,abs(b)*2e-6)
        if isinstance(a,list) and isinstance(b,list):return len(a)==len(b) and all(close(x,y) for x,y in zip(a,b))
        if isinstance(a,dict) and isinstance(b,dict):return a.keys()==b.keys() and all(close(a[k],b[k]) for k in a)
        return a==b
    require(before['components'].keys()==after['components'].keys() and before['frames']==after['frames'] and before['clock']==after['clock'] and before['materials']==after['materials'],'Conversion changed component, frame or material identity')
    if matrix(raw)==matrix(CANONICAL):require(close(before,after),'Canonical capture altered source state');return True
    for k,row in before['components'].items():
        dest=after['components'][k];require(row['type'] in ('MESH','EMPTY'),'Static conversion expected');require(close(compose_world(raw,row['world']),dest['world']),'Component transform mismatch')
        a,b=copy.deepcopy(row),copy.deepcopy(dest)
        for x in (a,b):
            for key in ('world','basis','parent_inverse'):x.pop(key)
        require(a==b,'Conversion altered local geometry, materials or component properties')
    for a,b in zip(before['samples'],after['samples']):
        for k,row in a['components'].items():
            dest=b['components'][k];require(close(compose_world(raw,row['world']),dest['world']),'Evaluated component transform mismatch')
            if row['mesh']:
                aa,bb=copy.deepcopy(row['mesh']),copy.deepcopy(dest['mesh']);vs=aa.pop('vertices');actual=bb.pop('vertices');require(aa==bb and row['mesh_properties']==dest['mesh_properties'] and row['normals']==dest['normals'] and close([point(raw,v) for v in vs],actual),'Evaluated geometry/attribute conversion mismatch')
        for k,i in a['interfaces'].items():
            require(close(point(raw,i['point']),b['interfaces'][k]['point']) and close(direction(raw,i['direction']),b['interfaces'][k]['direction']),'Evaluated interface conversion mismatch')
    require(close({k:{**v,'point':point(raw,v['point']),'direction':direction(raw,v['direction'])} for k,v in before['interfaces'].items()},after['interfaces']),'Authored interface conversion mismatch')
    return True
