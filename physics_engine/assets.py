"""Versioned production geometry registry for native placement, modeling and imported assets."""
import json,os,shutil,tempfile
from pathlib import Path
from reference_engine.common import ROOT,identifier,read,write,digest
from studio_core.static_data import read_static_dict
import math,re
LIB=ROOT/'assets'/'premium_library'

def safe_mesh(g):
    n=len(g['verts'])
    if not 3<=n<=200000 or len(g['normals'])!=n or len(g['uvs'])!=n:raise ValueError('Invalid mesh geometry counts')
    for k,size in (('verts',3),('normals',3),('uvs',2)):
        if any(len(v)!=size or not all(type(x) in (float,int) and math.isfinite(x) for x in v) for v in g[k]):raise ValueError('Invalid mesh '+k)
    if not g['faces'] or any(len(f)!=3 or len(set(f))!=3 or not all(type(i) is int and 0<=i<n for i in f) for f in g['faces']):raise ValueError('Invalid triangles')
    return g

def _check_registry_toggle(name):
    if os.environ.get('STUDIO_STRICT_REGISTRY') == '1':
        raise ValueError(f'Legacy physics_engine.assets access blocked for {name}; use production_engine.asset_registry')
    import warnings
    warnings.warn('physics_engine.assets is deprecated; use production_engine.asset_registry', DeprecationWarning, stacklevel=3)


def asset(name):
    """Read-through façade delegating to production_engine.asset_registry when using default LIB."""
    if Path(LIB).resolve() == (ROOT / 'assets' / 'premium_library').resolve():
        from production_engine.asset_registry import AssetRegistry
        return AssetRegistry(ROOT).get_asset(name)
    d, m = get(name)
    return {'asset_id': name, 'metadata': m, 'path': str(d)}


def list_assets(query=''):
    if Path(LIB).resolve() == (ROOT / 'assets' / 'premium_library').resolve():
        from production_engine.asset_registry import AssetRegistry
        return AssetRegistry(ROOT).list_assets(query=query)
    if not Path(LIB).is_dir():
        return []
    return [{'asset_id': p.name} for p in sorted(Path(LIB).iterdir()) if p.is_dir() and not p.name.startswith('.')]


def digest_asset(name):
    d, _ = get(name)
    return digest(d / 'manifest.json')


def get(name):
    if os.environ.get('STUDIO_STRICT_REGISTRY') == '1' and Path(LIB).resolve() == (ROOT / 'assets' / 'premium_library').resolve():
        _check_registry_toggle(name)
    identifier(name);d=LIB/name
    if not d.is_dir() or d.is_symlink():raise ValueError('Missing premium asset '+name)
    return d,_validate_directory(d,name)

def _validate_directory(d,name):
    m=read(d/'manifest.json')
    if m.get('schema')==3:
        from visual_asset_engine.construction.publication import verify_directory
        m,r=verify_directory(d,name)
        if m['native_kind'] not in ('prop','set'):raise ValueError('Native collection belongs to a different registry')
        return m
    if m.get('asset')!=name or m.get('schema') not in (1,2) or not all(isinstance(m.get(k),str) and m[k].strip() for k in ('license','source','author','category')):raise ValueError('Invalid asset metadata '+name)
    actual={p.name:digest(p) for p in d.iterdir() if p.is_file() and not p.is_symlink() and p.name!='manifest.json'}
    if actual!=m['files'] or any(p.is_symlink() or not p.is_file() for p in d.iterdir()):raise ValueError('Modified or unexpected files in '+name)
    mesh=safe_mesh(read(d/'mesh.json'));v=mesh['verts'];actual_size=[max(p[i] for p in v)-min(p[i] for p in v) for i in (0,2,1)]
    if not finite_vec(m.get('size'),3) or any(abs(a-b)>1e-6 for a,b in zip(actual_size,m['size'])):raise ValueError('Asset bounds do not match mesh')
    if m['schema']==2:
        validate_behavior(m.get('behavior'),m['size'])
        if 'model.glb' not in actual:raise ValueError('Missing procedural geometry')
        from visual_asset_engine.modeling.geometry import inspect_glb
        info=inspect_glb(d/'model.glb')
        validate_model(m,info)
    if 'sculpt_evidence.json' in actual:
        from visual_asset_engine.modeling.sculpt_pipeline.recipe import validate_publication
        validate_publication(d,m)
    if 'sculpt_assembly_evidence.json' in actual:
        from visual_asset_engine.modeling.sculpt_pipeline.assembly import validate_publication
        validate_publication(d,m)
    if 'native_evidence.json' in actual:
        from visual_asset_engine.modeling.sculpt_pipeline.native_edit import validate_publication
        validate_publication(d,m)
    from fabrication_engine.publication import ATTACHMENTS
    if set(ATTACHMENTS)&set(actual) or any(n.startswith(('fabrication_display_','fabrication_map_')) for n in actual):
        from fabrication_engine.publication import validate_publication
        validate_publication(d,m)
    elif m['schema']==1 and 'behavior' in m:raise ValueError('Rigid behavior requires a fabricated attachment contract')
    if m['schema']==1 and 'behavior' in m:validate_behavior(m['behavior'],m['size'])
    return m

def native_props():
    """Built-in prop table of the legacy renderer, read as data so core never imports the adapter."""
    return read_static_dict(ROOT/'roblox_adapter'/'stages'/'propinfo.py','PROPS')

def register(obj,name,license,source,author,category='prop',scale=1.,texture=None,*,extras=(),behavior=None,model=None):
    identifier(name)
    if not all(isinstance(x,str) and x.strip() for x in (license,source,author,category)):raise ValueError('Asset rights/source/author/category are required')
    if type(scale) not in (int,float) or not math.isfinite(scale) or not 0<scale<=1000:raise ValueError('Invalid scale')
    if name in native_props():raise ValueError('Asset name conflicts with a native prop')
    LIB.mkdir(parents=True,exist_ok=True);dest=LIB/name
    if dest.exists():raise ValueError('Asset already exists; use a versioned name')
    from studio_core.obj_import import load_obj_mesh
    mesh=load_obj_mesh(obj);v=mesh['verts'];lo=[min(p[i] for p in v) for i in range(3)];hi=[max(p[i] for p in v) for i in range(3)];origin=[(lo[0]+hi[0])/2,lo[1],(lo[2]+hi[2])/2]
    mesh['verts']=[[(p[i]-origin[i])*scale for i in range(3)] for p in v];safe_mesh(mesh)
    stage=Path(tempfile.mkdtemp(prefix='.asset-',dir=LIB))
    try:
        write(stage/'mesh.json',mesh)
        if texture:
            from PIL import Image
            with Image.open(texture) as im:
                if max(im.size)>8192:raise ValueError('Texture exceeds 8192 pixels')
                im.convert('RGBA').save(stage/'texture.png')
        for extra in extras:
            extra=Path(extra)
            if extra.name not in ('model.glb','preview.png','recipe.json','geometry.json','sculpt_source.obj','sculpt_recipe.json','sculpt_geometry.json','sculpt_evidence.json','sculpt_source.blend','native_edit.json','native_evidence.json','sculpt_assembly_recipe.json','sculpt_assembly_evidence.json','fabrication_recipe.json','fabrication_evidence.json','fabrication_inputs.zip','fabrication_source.obj') and not re.fullmatch(r'fabrication_display_[0-9]{3}\.png',extra.name) and not re.fullmatch(r'fabrication_map_[a-zA-Z0-9_-]+_(normal|metallic|roughness)_map\.png',extra.name) or not extra.is_file() or extra.is_symlink():raise ValueError('Invalid asset attachment')
            shutil.copyfile(extra,stage/extra.name)
        m=dict(schema=1,asset=name,license=license,source=source,author=author,category=category,size=[(hi[i]-lo[i])*scale for i in (0,2,1)],files={p.name:digest(p) for p in stage.iterdir()})
        if model is not None:
            m.update(schema=2,behavior=validate_behavior(behavior or {},m['size']),model={**model,'origin':[origin[0],-origin[2],origin[1]],'studs_per_unit':scale})
            from visual_asset_engine.modeling.geometry import inspect_glb
            validate_model(m,inspect_glb(stage/'model.glb'))
        elif behavior is not None:
            if 'fabrication_recipe.json' not in m['files']:raise ValueError('Rigid behavior requires a fabricated attachment contract')
            m['behavior']=validate_behavior(behavior,m['size'])
        write(stage/'manifest.json',m)
        _validate_directory(stage,name)
        from production_engine.workspace import reservation
        with reservation(LIB/('.'+name+'.asset_lock')):
            if dest.exists():raise ValueError('Asset already exists; use a versioned name')
            os.rename(stage,dest)
            return m
    finally:
        if stage.exists():shutil.rmtree(stage)


CAPABILITIES=frozenset(('attachment','rigid_translation','spherical_collision','spherical_rotation'))

def finite_vec(value,n):
    return isinstance(value,(list,tuple)) and len(value)==n and all(type(x) in (int,float) and math.isfinite(x) for x in value)

def validate_behavior(raw,size):
    """Explicit authoring permissions and local stud-space anchors, not rendered interaction approval."""
    if not isinstance(raw,dict) or set(raw)-{'capabilities','anchors','joints'}:raise ValueError('Invalid asset behavior')
    caps=raw.get('capabilities',[]);anchors=raw.get('anchors',{});joints=raw.get('joints',{})
    if not isinstance(caps,list) or any(not isinstance(c,str) or c not in CAPABILITIES for c in caps) or len(caps)!=len(set(caps)):raise ValueError('Invalid asset capabilities')
    if not isinstance(anchors,dict) or len(anchors)>64 or not isinstance(joints,dict) or len(joints)>64:raise ValueError('Invalid asset anchor/joint map')
    def local(p):
        return finite_vec(p,3) and all(a-.001<=x<=b+.001 for x,a,b in zip(p,[-size[0]/2,-size[1]/2,0],[size[0]/2,size[1]/2,size[2]]))
    for name,p in anchors.items():
        identifier(name)
        if not local(p):raise ValueError('Anchor outside normalized geometry bounds: '+name)
    nodes=set()
    for name,j in joints.items():
        identifier(name)
        if not isinstance(j,dict) or set(j)!={'node','pivot','axis','limits'} or not isinstance(j['node'],str) or not j['node'] or j['node'] in nodes or not local(j['pivot']) or not finite_vec(j['axis'],3) or abs(sum(x*x for x in j['axis'])-1)>1e-6 or not finite_vec(j['limits'],2) or not -360<=j['limits'][0]<=0<=j['limits'][1]<=360:raise ValueError('Invalid revolute joint: '+name)
        nodes.add(j['node'])
    if joints and any(c in caps for c in ('spherical_collision','spherical_rotation')):raise ValueError('Articulated assets cannot declare spherical rigid dynamics')
    return {'capabilities':caps,'anchors':anchors,'joints':joints}

def validate_model(m,info):
    model=m.get('model',{})
    if not isinstance(model,dict) or set(model)!={'origin','studs_per_unit','meters_per_unit'} or not finite_vec(model['origin'],3) or any(type(model[k]) not in (int,float) or not math.isfinite(model[k]) or model[k]<=0 for k in ('studs_per_unit','meters_per_unit')):raise ValueError('Invalid model normalization')
    for j in m['behavior']['joints'].values():
        if j['node'] not in info['leaf_mesh_names']:raise ValueError('Joint needs a uniquely named leaf mesh node: '+j['node'])

def supports(prop,capability):
    if prop.get('kind')=='lib':return True
    if prop.get('kind')!='premium':return False
    _,m=get(prop['asset']);return capability in m.get('behavior',{}).get('capabilities',[])

def anchor(prop,name):
    if prop.get('kind')!='premium':raise ValueError('Named geometry anchors require a managed asset')
    _,m=get(prop['asset'])
    try:return m['behavior']['anchors'][name]
    except KeyError:raise ValueError('Unknown asset anchor: '+str(name)) from None

def placement(asset,name,pos,yaw=0.,scale=1.,color=None):
    """Build the same scene prop used by cameras, motion, physics and Blender."""
    if not isinstance(name,str) or not name or not finite_vec(pos,3) or max(map(abs,pos))>10000 or type(yaw) not in (int,float) or not math.isfinite(yaw) or abs(yaw)>3600 or type(scale) not in (int,float) or not math.isfinite(scale) or not .001<=scale<=100:raise ValueError('Invalid managed prop placement')
    color=[.55,.55,.55] if color is None else color
    if not finite_vec(color,3) or any(not 0<=x<=1 for x in color):raise ValueError('Invalid managed prop color')
    _,m=get(asset)
    return dict(kind='premium',asset=asset,prop=asset,name=name,pos=list(pos),yaw=yaw,scale=scale,color=color,size=[v*scale for v in m['size']])

def resolve(name,instance,pos,yaw=0.,scale=1.):
    PROPS=native_props()
    if name in PROPS:
        if not isinstance(instance,str) or not instance or not finite_vec(pos,3) or type(yaw) not in (int,float) or not math.isfinite(yaw) or type(scale) not in (int,float) or not math.isfinite(scale) or scale<=0:raise ValueError('Invalid native prop placement')
        return dict(kind='lib',prop=name,name=instance,pos=pos,yaw=yaw,scale=scale,size=tuple(v*scale for v in PROPS[name]['size']))
    return placement(name,instance,pos,yaw,scale)

def joint_tracks(prop,raw,at,duration):
    if prop.get('kind')!='premium' or not isinstance(raw,dict) or not raw:raise ValueError('Component tracks require a managed articulated prop')
    _,m=get(prop['asset']);joints=m.get('behavior',{}).get('joints',{});out={}
    for name,keys in raw.items():
        if name not in joints or not isinstance(keys,list) or not 1<=len(keys)<=10000:raise ValueError('Invalid component track: '+name)
        lo,hi=joints[name]['limits'];last=-1;track=[]
        for key in keys:
            if not isinstance(key,list) or len(key)!=2:raise ValueError('Component keys need [time, angle]')
            if type(key[0]) not in (int,float) or not math.isfinite(key[0]) or not 0<=key[0]<=duration+1e-8:raise ValueError('Component keys require finite beat-local seconds')
            t=at(key[0]);angle=key[1]
            if not finite_vec([t,angle],2) or not 0<=t<=duration+1e-8 or t<=last or not lo<=angle<=hi:raise ValueError('Invalid component key: '+name)
            track.append([t,angle]);last=t
        if track[0][0]>0:track.insert(0,[0.,0.])
        out[name]=track
    return out


def _premium_lib_provider(base):
    """Yield managed props when physics_engine.assets.LIB is redirected (e.g. tests)."""
    default_lib = (Path(base) / 'assets' / 'premium_library').resolve()
    active_lib = Path(LIB).resolve()
    if active_lib == default_lib or not active_lib.is_dir():
        return []
    rows = []
    from studio_core.io import read_json_strict, sha256_file
    for p in sorted(active_lib.iterdir()):
        manifest_path = p / 'manifest.json'
        if not p.is_dir() or p.name.startswith('.') or not manifest_path.is_file():
            continue
        try:
            m = read_json_strict(manifest_path)
            if m.get('schema') == 3 and m.get('native_kind') == 'set':
                continue
            rows.append({
                'kind': 'prop',
                'id': p.name,
                'metadata': m,
                'description': f"{m.get('category', 'prop')} (managed geometry)",
                'revision_descriptor': {
                    'kind': 'prop',
                    'id': p.name,
                    'revision': sha256_file(manifest_path),
                },
            })
        except (OSError, ValueError, KeyError, TypeError) as exc:
            rows.append({'kind': 'invalid_asset', 'id': p.name, 'error': str(exc)})
    return rows


from production_engine import inventory as _inventory
_inventory.register_provider(_premium_lib_provider)
