"""Build offline reusable R6 wardrobe variants from the bundled geometry and UVs."""
import copy
import shutil
import tempfile
from PIL import Image, ImageColor
from .common import *

ASSETS=ROOT/'assets'/'avatars_classic'
PARTS={'torso':'Torso','left_arm':'Left Arm','right_arm':'Right Arm','left_leg':'Left Leg','right_leg':'Right Leg'}

def avatar_dir(name):
    p=ASSETS/identifier(name)
    if not (p/'avatar.json').is_file(): raise ValueError(f'Avatar is not built: {name}')
    return p

def build_character(recipe_path):
    from production_engine.inventory import ADAPTER_REGISTRY
    paint_atlas=ADAPTER_REGISTRY.get_hook('paint_atlas')
    specs_fn=ADAPTER_REGISTRY.get_hook('avatars_classic_dir')
    path=Path(recipe_path).resolve(strict=True); r=read(path)
    name=identifier(r['name']); base=avatar_dir(r['base']); target=ASSETS/name
    specs_dir=Path(specs_fn()) if callable(specs_fn) else None
    if target.exists() or (specs_dir is not None and (specs_dir/f'{name}.json').exists()): raise ValueError(f'{name} already exists; use a new wardrobe variant name')
    data=read(base/'avatar.json'); data['name']=name
    if (base/'character_manifest.json').is_file(): raise ValueError('Use character_studio.py outfit recipes for managed identities')
    height=r.get('height',data['height'])
    if not finite(height) or not .5<=height<=2: raise ValueError('height must be between .5 and 2')
    data['height']=height
    skin=r.get('skin'); outfit=r.get('outfit'); atlas=r.get('atlas'); face=r.get('face')
    if outfit and atlas: raise ValueError('Specify either painted outfit or full UV atlas, not both')
    if skin and not (outfit or atlas): raise ValueError('Skin changes need an outfit or matching full atlas to recolour body and head consistently')
    def local_file(value): return (path.parent/value).resolve(strict=True)
    if skin:
        data['parts']['Head']['color']=[v/255 for v in ImageColor.getrgb(skin)]
    with tempfile.TemporaryDirectory(dir=ASSETS) as temp:
        stage=Path(temp)/name; shutil.copytree(base,stage)
        if outfit:
            if paint_atlas is None:
                raise ValueError('Outfit painting requires an active avatar adapter (set STUDIO_ADAPTERS=roblox_adapter)')
            outfit=copy.deepcopy(outfit); outfit['skin']=skin or '#%02x%02x%02x'%tuple(round(x*255) for x in data['parts']['Head']['color'])
            meshes={k:data['parts'][v] for k,v in PARTS.items()}
            paint_atlas(outfit,meshes=meshes).save(stage/'body.png')
        if atlas:
            im=Image.open(local_file(atlas)).convert('RGBA')
            if im.size not in ((1024,512),(2048,1024)): raise ValueError('Full R6 atlas must be 1024x512 or 2048x1024 (not a clothing template)')
            im.save(stage/'body.png')
        if face: Image.open(local_file(face)).convert('RGBA').save(stage/'face.png')
        if 'accessories' in r:
            data['accessories']=[]
            for j,choice in enumerate(r['accessories']):
                donor=avatar_dir(choice['from']); matches=[a for a in read(donor/'avatar.json')['accessories'] if a['id']==choice['id']]
                if len(matches)!=1: raise ValueError(f'Accessory {choice["id"]} not found uniquely in {donor.name}')
                a=copy.deepcopy(matches[0]); tex=a.get('texture')
                if tex:
                    new=f'custom_accessory_{j:02d}.png'; im=Image.open(donor/tex).convert('RGBA')
                    if choice.get('texture'): im=Image.open(local_file(choice['texture'])).convert('RGBA')
                    elif choice.get('tint'):
                        import numpy as np
                        rgba=np.array(im); color=np.array(ImageColor.getrgb(choice['tint']))/255
                        # Recolour while retaining luminance and alpha; approximate, not a new hairstyle mesh.
                        lum=rgba[:,:,:3].astype(float).mean(axis=2)/255
                        rgba[:,:,:3]=np.clip((.45+.55*lum[:,:,None])*color*255,0,255).astype('uint8'); im=Image.fromarray(rgba)
                    im.save(stage/new); a['texture']=new
                elif choice.get('tint'): a['tint']=[v/255 for v in ImageColor.getrgb(choice['tint'])]
                data['accessories'].append(a)
        write(stage/'avatar.json',data)
        # Store a truthful provenance recipe next to built assets; don't claim a native catalogue recipe exists.
        write(stage/'reference_recipe.json',r)
        stage.rename(target)
    print(f'Created reusable character {name}: {target}')
    return target
