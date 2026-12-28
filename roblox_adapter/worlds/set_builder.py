"""Build saved Town set definitions from declarative geometry, with no arbitrary input-code execution."""
from pathlib import Path
import os, tempfile
from reference_engine.common import *
from reference_engine.validate import require

LIB=B.parent/'roblox_adapter'/'stages'/'setlib'
def vec(v,n,positive=False): return isinstance(v,list) and len(v)==n and all(finite(x) and (not positive or x>0) for x in v)
def create_set(recipe):
    from production_engine.workspace import reservation
    name=identifier(read(recipe)['name'])
    LIB.mkdir(parents=True,exist_ok=True)
    with reservation(LIB/('.'+name+'.set_lock')):
        return _create_set(recipe,name)

def _create_set(recipe,expected_name):
    from PIL import ImageColor
    r=read(recipe); name=identifier(r['name']); require(name==expected_name,'Set name changed during publication'); meta=r['metadata']; objects=r['objects']
    if 'architecture' in meta:
        from .studs import validate
        require(meta['architecture']['recipe']['name']==name,'Architectural set identity mismatch')
        validate(meta,objects)
        from roblox_adapter.stages.setinfo import SETS
        require(name not in SETS,'Set name conflicts with an installed set')
    require(not (LIB/f'{name}.json').exists() and not (LIB/f'{name}.py').exists(),f'Set {name} already exists')
    require(isinstance(meta.get('use'),str) and bool(meta['use'].strip()),'Set use required')
    require(meta.get('look') in ('day','night','hall','hall_night','room','dusk','aerial','interior'),'Invalid look')
    require(meta.get('surface') in ('grass','concrete','tile','wood','carpet','asphalt'),'Invalid surface')
    require(vec(meta.get('stage'),4) and meta['stage'][0]<meta['stage'][2] and meta['stage'][1]<meta['stage'][3],'Invalid stage bounds')
    require(isinstance(objects,list) and len(objects)>0,'Set geometry is empty')
    for j,o in enumerate(objects):
        require(o.get('kind') in ('box','plane','point','library','mesh'),f'object {j}: unknown kind')
        if o['kind']=='mesh':require('architecture' in meta,'Measured mesh requires validated architectural recipe')
        if o['kind'] in ('box','library','point'):require(vec(o.get('pos'),3),f'object {j}: position required')
        if o['kind']=='box':require(vec(o.get('size'),3,True),f'object {j}: invalid size')
        if o['kind']=='plane':require(vec(o.get('bounds'),4) and finite(o.get('z',0)),f'object {j}: invalid bounds')
        if o['kind'] in ('box','plane','point'):ImageColor.getrgb(o['color'])
        if 'material_name' in o: require(o['kind'] in ('box','plane') and isinstance(o['material_name'],str) and 0<len(o['material_name'])<=63,'Invalid material name')
        if o['kind']=='library':
            from physics_engine.assets import resolve
            identifier(o['prop']);resolve(o['prop'],f'set_{j}',o['pos'],o.get('yaw',0),o.get('scale',1))
        if 'cutaway' in o:require(o['kind']=='box' and vec(o['cutaway'].get('point'),3) and vec(o['cutaway'].get('normal'),3) and any(o['cutaway']['normal']),'Invalid cutaway')
    meta={**meta,'lanes':meta.get('lanes',[]),'spots':meta.get('spots',[]),'ambience':None}
    meta['reference_geometry']=objects
    source='''# Generated declarative set; edit the companion JSON to adjust geometry.\nimport json\nfrom pathlib import Path
import os, tempfile\nimport sets as S\nimport proplib\n\ndef build(rng, lk):\n    recipe=json.loads(Path(__file__).with_suffix(".json").read_text(encoding="utf-8"))\n    for i,o in enumerate(recipe["reference_geometry"]):\n        name=o["prop"] if "native_collection" in recipe else "refset_"+str(i)\n        k=o["kind"]\n        if k=="box":\n            material=S.mat(o.get("material_name",name),o["color"],o.get("roughness",.65))\n            ob=S.box(name,tuple(o["pos"]),tuple(o["size"]),material,o.get("yaw",0),bevel=o.get("bevel",.04))\n            if "cutaway" in o: S.cutaway([ob],tuple(o["cutaway"]["point"]),tuple(o["cutaway"]["normal"]))\n        elif k=="plane":\n            S.plane(name,*o["bounds"],o.get("z",0),S.mat(o.get("material_name",name),o["color"],o.get("roughness",.8)))\n        elif k=="point":\n            S.point(tuple(o["pos"]),o["color"],o.get("energy",300),o.get("radius",.5))\n        else:\n            from physics_engine.assets import resolve\n            S.prop(resolve(o["prop"],name,o["pos"],o.get("yaw",0),o.get("scale",1)))\n'''
    if 'architecture' in meta:
        source='''# Generated declarative set; authored architectural assembly.\nimport json\nfrom pathlib import Path\nimport sets as S\nfrom roblox_adapter.worlds.studs_backend import build as build_architecture\n\ndef build(rng, lk):\n    build_architecture(S,json.loads(Path(__file__).with_suffix(".json").read_text(encoding="utf8")))\n'''
    # Publish Python first and JSON last; the set catalog treats JSON as the registration marker.
    with tempfile.TemporaryDirectory(prefix='.set_',dir=LIB) as td:
        tmp=Path(td);(tmp/'set.py').write_text(source,encoding='utf8');compile(source,str(LIB/f'{name}.py'),'exec');write(tmp/'set.json',meta)
        dest=LIB/f'{name}.py';os.replace(tmp/'set.py',dest)
        try:os.replace(tmp/'set.json',LIB/f'{name}.json')
        except BaseException:
            dest.unlink(missing_ok=True);raise
    print(f'Reusable set {name} created. Inspect with Blender before approving any shot.')
    return LIB/f'{name}.json'
