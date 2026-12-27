"""Original sculpted component assemblies through the existing managed GLB/joint registry."""
import json, struct, tempfile
from pathlib import Path
from reference_engine.common import read,write,identifier
from studio_core.types import token
from visual_asset_engine.modeling.sculpt_pipeline.native_edit import geometry
from visual_asset_engine.modeling.sculpt_pipeline.recipe import evaluate, obj_text


def compile_recipe(spec):
    required={'asset','logical_id','revision','license','source','author','studs_per_unit','components','behavior'}
    if not isinstance(spec,dict) or set(spec)!=required:raise ValueError('Invalid sculpt assembly recipe')
    logical=identifier(spec['logical_id']);v=spec['revision']
    if type(v) is not int or v<1 or spec['asset']!=f'{logical}_v{v}':raise ValueError('Invalid immutable assembly name')
    scale=spec['studs_per_unit']
    if type(scale) not in (int,float) or not 0<scale<=1000:raise ValueError('Invalid assembly scale')
    for key in ('license','source','author'):
        if not isinstance(spec[key],str) or not spec[key].strip():raise ValueError('Assembly rights metadata required')
    if not isinstance(spec['components'],list) or not 2<=len(spec['components'])<=32:raise ValueError('Assembly requires 2–32 named components')
    out=[];names=set();measurements={}
    for c in spec['components']:
        if not isinstance(c,dict) or not {'name','geometry','color'}<=set(c) or set(c)-{'name','geometry','color','strokes'}:raise ValueError('Invalid assembly component')
        n=identifier(c['name']);color=c['color']
        if n in names or not isinstance(color,list) or len(color)!=3 or any(type(x) not in (float,int) or not 0<=x<=1 for x in color):raise ValueError('Invalid component identity/material')
        names.add(n);g=geometry(c['geometry'])
        if 'strokes' in c:
            recipe={k:spec[k] for k in ('asset','logical_id','revision','license','source','author','studs_per_unit')};recipe.update(g,strokes=c['strokes']);g,e=evaluate(recipe);measurements[n]=e
        out.append((n,g,color))
    if not measurements:raise ValueError('Assembly requires at least one actually sculpted component')
    if sum(len(g['vertices']) for _,g,_ in out)>200000 or sum(len(g['faces']) for _,g,_ in out)>400000:raise ValueError('Assembly geometry exceeds budget')
    return out,{'schema':'studio-sculpt-assembly/v1','asset':spec['asset'],'recipe_sha256':token(spec),'components':{n:token(g) for n,g,_ in out},'sculpted':measurements}


def combined_obj(parts):
    vs=[];fs=[];uvs=[];has_uv=all(g['uvs'] is not None for _,g,_ in parts)
    for _,g,_ in parts:
        offset=len(vs);vs+=g['vertices'];fs.extend([[offset+i for i in f] for f in g['faces']])
        if has_uv:uvs+=g['uvs']
    return obj_text({'vertices':vs,'faces':fs,'uvs':uvs if has_uv else None})


def glb(parts):
    blob=bytearray();views=[];accessors=[];nodes=[];meshes=[];materials=[]
    def add(values,fmt,kind,component,target,minimum=None,maximum=None):
        while len(blob)%4:blob.append(0)
        raw=struct.pack('<'+fmt*len(values),*values);offset=len(blob);blob.extend(raw);views.append({'buffer':0,'byteOffset':offset,'byteLength':len(raw),'target':target})
        size={'VEC3':3,'VEC2':2,'SCALAR':1}[kind];a={'bufferView':len(views)-1,'componentType':component,'count':len(values)//size,'type':kind}
        if minimum is not None:a['min']=minimum;a['max']=maximum
        accessors.append(a);return len(accessors)-1
    def axis(v):return [v[0],v[2],-v[1]]
    for i,(name,g,color) in enumerate(parts):
        vs=[axis(v) for v in g['vertices']];norms=[axis(list(map(float,l.split()[1:]))) for l in obj_text(g).splitlines() if l.startswith('vn ')]
        pos=add([v for p in vs for v in p],'f','VEC3',5126,34962,[min(p[j] for p in vs) for j in range(3)],[max(p[j] for p in vs) for j in range(3)])
        normal=add([v for p in norms for v in p],'f','VEC3',5126,34962);attrs={'POSITION':pos,'NORMAL':normal}
        if g['uvs'] is not None:attrs['TEXCOORD_0']=add([x for u,v in g['uvs'] for x in (u,1-v)],'f','VEC2',5126,34962)
        indices=add([v for f in g['faces'] for v in f],'I','SCALAR',5125,34963)
        materials.append({'name':name,'pbrMetallicRoughness':{'baseColorFactor':[*color,1],'metallicFactor':0,'roughnessFactor':.65}})
        meshes.append({'name':name,'primitives':[{'attributes':attrs,'indices':indices,'material':i,'mode':4}]});nodes.append({'name':name,'mesh':i,'extras':{'studio_component_id':name}})
    length=len(blob);blob.extend(b'\0'*(-length%4));doc={'asset':{'version':'2.0','generator':'Roblox Reference Studio sculpt assembly'},'scene':0,'scenes':[{'nodes':list(range(len(nodes)))}],'nodes':nodes,'meshes':meshes,'materials':materials,'buffers':[{'byteLength':length}],'bufferViews':views,'accessors':accessors}
    raw=json.dumps(doc,separators=(',',':'),allow_nan=False).encode();raw+=b' '*(-len(raw)%4)
    return struct.pack('<4sII',b'glTF',2,12+8+len(raw)+8+len(blob))+struct.pack('<I4s',len(raw),b'JSON')+raw+struct.pack('<I4s',len(blob),b'BIN\0')+blob


def validate_publication(d,m):
    spec=read(d/'sculpt_assembly_recipe.json');parts,e=compile_recipe(spec)
    if spec['asset']!=m['asset'] or read(d/'sculpt_assembly_evidence.json')!=e or (d/'sculpt_source.obj').read_text()!=combined_obj(parts) or (d/'model.glb').read_bytes()!=glb(parts):raise ValueError('Sculpt assembly evidence or mesh changed')
    from physics_engine.assets import validate_behavior
    if m['behavior']!=validate_behavior(spec['behavior'],m['size']):raise ValueError('Assembly joint behavior changed')
    from studio_core.obj_import import load_obj_mesh
    mesh=load_obj_mesh(d/'sculpt_source.obj');v=mesh['verts'];lo=[min(p[i] for p in v) for i in range(3)];hi=[max(p[i] for p in v) for i in range(3)];origin=[(lo[0]+hi[0])/2,lo[1],(lo[2]+hi[2])/2];mesh['verts']=[[(p[i]-origin[i])*spec['studs_per_unit'] for i in range(3)] for p in v]
    if mesh!=read(d/'mesh.json'):raise ValueError('Assembly runtime mesh mismatch')
    return e


def publish(recipe):
    from physics_engine import assets
    spec=read(recipe);parts,e=compile_recipe(spec)
    with tempfile.TemporaryDirectory(prefix='studio-sculpt-assembly-') as t:
        d=Path(t);obj=d/'sculpt_source.obj';obj.write_text(combined_obj(parts),encoding='utf8');(d/'model.glb').write_bytes(glb(parts));write(d/'sculpt_assembly_recipe.json',spec);write(d/'sculpt_assembly_evidence.json',e)
        return assets.register(obj,spec['asset'],spec['license'],spec['source'],spec['author'],'sculpt_assembly',spec['studs_per_unit'],extras=[obj,d/'model.glb',d/'sculpt_assembly_recipe.json',d/'sculpt_assembly_evidence.json'],behavior=spec['behavior'],model={'meters_per_unit':1})
