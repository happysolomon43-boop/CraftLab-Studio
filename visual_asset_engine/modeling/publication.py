"""Publish procedural geometry through the managed production asset registry."""
import tempfile
from pathlib import Path
from reference_engine.common import read, write, digest, identifier
from physics_engine import assets
from .backend import construct, LIBRARY

def publish(recipe_path):
    recipe = read(recipe_path)
    allowed = {'asset','script','dialect','license','source','author','category','studs_per_unit','behavior'}
    if not isinstance(recipe, dict) or set(recipe) - allowed:
        raise ValueError('Unknown modeling recipe fields')
    if not {'asset', 'script', 'studs_per_unit'} <= recipe.keys():
        raise ValueError('Asset, script and studs_per_unit are required')
    name = identifier(recipe['asset'])
    if (assets.LIB/name).exists():
        raise ValueError('Asset already exists; use a versioned name')
    scale = recipe['studs_per_unit']
    if type(scale) not in (int,float) or not 0 < scale <= 1000:
        raise ValueError('Explicit studs_per_unit must be in (0,1000]')
    for k in ('license','source','author'):
        if not isinstance(recipe.get(k),str) or not recipe[k].strip():
            raise ValueError('Asset rights, source and author are required')
    result = construct({'script':recipe['script'],'dialect':recipe.get('dialect','pipe')})
    with tempfile.TemporaryDirectory(prefix='studio-model-') as tmp:
        d = Path(tmp)
        obj = d/'model.obj'; obj.write_text(result['obj'],encoding='utf-8')
        (d/'model.glb').write_bytes(bytes(result['glb']))
        from .geometry import tag_components
        tag_components(d/'model.glb')
        (d/'preview.png').write_bytes(bytes(result['preview']))
        from PIL import Image
        with Image.open(d/'preview.png') as im:
            if im.format!='PNG' or min(im.size)<1 or max(im.size)>4096:raise ValueError('Invalid modeling preview')
            im.verify()
        write(d/'recipe.json',recipe)
        write(d/'geometry.json',{'backend':'forma','revision':'5cecae80d791c63d0e9524996b51a3183d6f472c','library_sha256':digest(LIBRARY),'meters_per_unit':result['meters_per_unit'],'observation':result['observation']})
        return assets.register(obj,name,recipe['license'],recipe['source'],recipe['author'],recipe.get('category','prop'),scale, extras=[d/x for x in ('model.glb','preview.png','recipe.json','geometry.json')],behavior=recipe.get('behavior',{}),model={'meters_per_unit':result['meters_per_unit']})
