"""Immutable character and outfit assets; validated, staged publication into native cast."""
import copy, json, math, shutil, tempfile, re
from pathlib import Path
import numpy as np
from reference_engine.common import ROOT, read, write, digest, identifier
from character_engine import geometry as G,faces
from studio_core.actor_contract import check_face_record, require_planar_face
ASSETS=ROOT/'assets'/'avatars_classic'
SCHEMA='cinematic-character/v1'
HAIR={'short','bob','long','ponytail','braids','afro','curly','bun','side_swept'}
CLOTH={'jacket','hoodie','coat','uniform','apron','armour','dress','skirt','traditional','scarf','shoes','boots'}
ACCESS={'glasses','mask','cap','hat','backpack','belt','watch','earrings','handbag'}

def need(ok,msg):
    if not ok:raise ValueError(msg)
def rgb(s):
    from PIL import ImageColor
    c=ImageColor.getrgb(s);need(len(c)==3,'Color must be RGB, not RGBA');return [v/255 for v in c]
def file_at(root,name):
    p=(root/name).resolve(strict=True);need(p.is_file(),f'Not a file: {p}');return p

def image_at(root,name):
    from PIL import Image
    p=file_at(root,name); im=Image.open(p); need(max(im.size)<=4096,'Image maximum dimension 4096'); return im.convert('RGBA')

def asset(name):
    p=ASSETS/identifier(name);need((p/'avatar.json').is_file(),f'Avatar not found: {name}');return p

def hashes(p):return {f.relative_to(p).as_posix():digest(f) for f in sorted(p.rglob('*')) if f.is_file() and f.name!='character_manifest.json'}

def validate_asset(name,verify=True):
    p=asset(name);f=p/'character_manifest.json'
    if not f.is_file():return None
    m=read(f);need(m.get('schema')==SCHEMA and m['asset']==name and m['kind'] in ('identity','outfit'),'Bad character manifest');need(m['identity_asset']==m['identity']+'_v'+str(m['version']),'Invalid identity naming')
    if verify:need(hashes(p)==m['files'],f'{name}: changed/missing character file; build a new version')
    if m['kind']=='identity':
        need(identity_hash(read(p/'avatar.json'),p)==m['identity_hash'],'Canonical identity hash mismatch')
    if m['kind']=='outfit':
        parent=validate_asset(m['identity_asset'],verify);need(parent and parent['kind']=='identity' and parent['identity_hash']==m['identity_hash'],'Outfit no longer matches canonical identity')
        # Core identity geometry, face, hair and head colour must be identical.
        a,b=read(p/'avatar.json'),read(asset(m['identity_asset'])/'avatar.json');need(identity_payload(a)==identity_payload(b),'Outfit altered identity geometry or face/hair');need(identity_hash(a,p)==m['identity_hash'],'Outfit changed face or hair textures')
    return m

def identity_payload(d):
    return {'parts':d['parts'],'root_height':d['root_height'],'height':d['height'],'face_design':d.get('face_design'),'accessories':[a for a in d['accessories'] if a.get('category') in ('hair','identity')],**({key:d[key] for key in ('atelier','head_sculpt','head_fit_reference','body_sculpt_evidence') if key in d})}

def identity_hash(d,stage):
    import hashlib
    h=hashlib.sha256(json.dumps(identity_payload(d),sort_keys=True,separators=(',',':')).encode())
    for p in sorted([stage/'face.png',* (stage/'faces').glob('*.png'), *([stage/'limb_head.png'] if d.get('imported_model') else [])]):
        if p.is_file():h.update(digest(p).encode())
    for a in identity_payload(d)['accessories']:
        if a.get('texture'):h.update(digest(stage/a['texture']).encode())
    return h.hexdigest()

def safe_mesh(g):
    need(isinstance(g,dict) and {'verts','normals','uvs','faces'}<=set(g),'Mesh needs verts/normals/uvs/faces')
    n=len(g['verts']);need(3<=n<=200000 and len(g['normals'])==len(g['uvs'])==n,'Invalid mesh vertex/UV/normal count')
    for key,k in [('verts',3),('normals',3),('uvs',2)]:
        need(all(isinstance(v,(list,tuple)) and len(v)==k and all(isinstance(x,(int,float)) and not isinstance(x,bool) and math.isfinite(x) and abs(x)<=100 for x in v) for v in g[key]),f'Invalid {key}')
    need(len(g['faces'])<=400000 and all(len(f)==3 and len(set(f))==3 and all(type(x)==int and 0<=x<n for x in f) for f in g['faces']),'Invalid triangle faces')
    need(bool(g['faces']),'Empty mesh');return {k:g[k] for k in ('verts','normals','uvs','faces')}

def components(items,category,data,stage,root,s,head_fit=None):
    need(isinstance(items,list),'Components must be an array'); result=[]
    for i,item in enumerate(items):
        need(isinstance(item,dict),'Component must be object');need(not set(item)-{'kind','from','id','mesh','geometry_asset','part','color','texture','offset','scale','name','fit_surface','starter_fit'},'Unknown component property');name=item.get('name',item.get('kind',f'{category}_{i}'));identifier(name)
        choices=sum(k in item for k in ('kind','from','mesh','geometry_asset'));need(choices==1,'Choose procedural kind, donor, local mesh, or registered geometry')
        color=item.get('color');scl=item.get('scale',1);off=item.get('offset',[0,0,0]);need(isinstance(scl,(float,int)) and not isinstance(scl,bool) and .3<=scl<=2,'Component scale .3..2');need(len(off)==3 and all(isinstance(x,(int,float)) and math.isfinite(x) and abs(x)<=3 for x in off),'Invalid component offset')
        donor=None
        if 'kind' in item:
            allowed=HAIR if category=='hair' else CLOTH if category=='clothing' else ACCESS
            need(item['kind'] in allowed,f'Unsupported {category} kind'); meshes=G.procedural(item['kind'],eye_spacing=data.get('face_design',{}).get('eye_spacing',1.))
        elif 'from' in item:
            donor=asset(item['from']);raw=read(donor/'avatar.json');need('root_height' not in raw,'Use unscaled native donor (avoids double proportion transform)'); found=[a for a in raw['accessories'] if str(a['id'])==str(item.get('id'))];need(len(found)==1,'Donor accessory ID missing or ambiguous');a=found[0];meshes=[(a['part'],name,a)]
        elif 'geometry_asset' in item:
            from physics_engine.assets import get as get_geometry
            folder,manifest=get_geometry(item['geometry_asset']);need(item.get('part') in G.PARTS and color is not None and 'texture' not in item,'Registered geometry requires an explicit R6 part and flat colour; texture fitting is separate')
            need(not manifest.get('behavior',{}).get('joints'),'Character rigid component cannot import articulated prop joints')
            meshes=[(item['part'],name,safe_mesh(read(folder/'mesh.json')))]
        else:
            need(item.get('part') in G.PARTS,'External mesh needs a valid R6 part');meshes=[(item['part'],name,safe_mesh(read(file_at(root,item['mesh']))))]
        for j,(part,sub,g) in enumerate(meshes):
            if category=='hair':need(part=='Head','Hair must attach to Head')
            ident=f'p2_{category}_{i:02d}_{j:02d}';a=safe_mesh(g);a=G.transform_mesh(a,G.scales(s)[part]);a['verts']=[[v[k]*scl+off[k] for k in range(3)] for v in a['verts']];a.update(id=ident,name=name+'_'+sub,part=part,category=category,texture=None,tint=rgb(color or ('#553324' if category=='hair' else '#344b64')))
            if donor and g.get('texture') or item.get('texture'):
                im=image_at(root,item['texture']) if item.get('texture') else image_at(donor,g['texture']);tex=ident+'.png';im.save(stage/tex);a['texture']=tex;a['tint']=rgb(color) if color else g.get('tint',[1,1,1])
            elif donor and not color:a['tint']=g['tint']
            if 'geometry_asset' in item:a['geometry_source']={'asset':item['geometry_asset'],'manifest_sha256':digest(folder/'manifest.json'),'license':manifest['license'],'source':manifest['source'],'author':manifest['author']}
            a=head_fit.mesh(a) if head_fit and part=='Head' else a
            if 'fit_surface' in item:
                from rigging_engine.surface_fit import fit
                from visual_asset_engine.modeling.sculpt_pipeline.foundation import fields, normals
                cfg=item['fit_surface'];fields(cfg,('clearance','maximum'),('iterations',));body=data['parts'][part]
                def geom(mesh):return {'vertices':mesh['verts'],'faces':mesh['faces'],'uvs':mesh['uvs']}
                fitted=fit({'schema':'studio-surface-fit/v1','body':geom(body),'garment':geom(a),**cfg});g=fitted['geometry'];a.update(verts=g['vertices'],uvs=g['uvs'],normals=normals(np.asarray(g['vertices'],float),g['faces']).tolist(),surface_fit_evidence=fitted['evidence'])
            if 'starter_fit' in item:
                from rigging_engine.foundation_native import validate_garment_fit
                need('fit_surface' not in item,'Choose native R6 or Starter surface fit, not both');a['starter_fit']=copy.deepcopy(validate_garment_fit(item['starter_fit']))
            safe_mesh(a);result.append(a)
    return result

def wardrobe(recipe,stage,data,root):
    from PIL import Image
    from production_engine.inventory import ADAPTER_REGISTRY
    from reference_engine.wardrobe import PARTS
    # Painting uses unscaled native UV mesh: the garment follows UVs after reshaping.
    if data.get('custom_body_uv') and any(k in recipe for k in ('outfit','templates')):
        raise ValueError('Imported character uses custom UVs; supply an authored full atlas or explicit overlays, not native paint/templates')
    if 'outfit' in recipe:
        paint_atlas=ADAPTER_REGISTRY.get_hook('paint_atlas')
        if paint_atlas is None:raise ValueError('Outfit painting requires an active avatar adapter (set STUDIO_ADAPTERS=roblox_adapter)')
        r=copy.deepcopy(recipe['outfit']);r['skin']='#%02x%02x%02x'%tuple(round(v*255) for v in data['parts']['Head']['color']);base=read(asset(data['base_avatar'])/'avatar.json');scale=recipe.get('texture_scale',2);need(type(scale)==int and scale in (1,2,4),'texture_scale must be 1,2,4');paint_atlas(r,scale=scale,meshes={k:base['parts'][v] for k,v in PARTS.items()}).save(stage/'body.png')
    elif 'templates' in recipe:
        build_atlas=ADAPTER_REGISTRY.get_hook('build_atlas')
        if build_atlas is None:raise ValueError('Classic templates require an active avatar adapter (set STUDIO_ADAPTERS=roblox_adapter)')
        t=recipe['templates'];need(isinstance(t,dict) and t and set(t)<={'shirt','pants'},'templates must contain shirt and/or pants');scale=recipe.get('texture_scale',2);need(type(scale)==int and scale in (1,2,4),'texture_scale must be 1,2,4');paths={}
        for key,value in t.items():
            fp=file_at(root,value);need(Image.open(fp).size==(585,559),'Classic templates must be 585x559');paths[key]=str(fp)
        try:build_atlas({k:tuple(data['parts']['Head']['color']) for k in PARTS},scale=scale,**paths).save(stage/'body.png')
        except (FileNotFoundError,KeyError) as e:raise ValueError('Classic templates require installed Roblox compositing meshes; use an offline full UV atlas or painted outfit instead') from e
    elif 'atlas' in recipe:
        im=image_at(root,recipe['atlas']);need(im.size in ((1024,512),(2048,1024),(4096,2048)),'R6 UV atlas must be 2:1 1024, 2048 or 4096 wide');im.save(stage/'body.png')
    if 'overlays' in recipe:
        body=Image.open(stage/'body.png').convert('RGBA')
        for overlay in recipe['overlays']:
            need(set(overlay)=={'image','box'},'Overlay needs image and UV pixel box [x,y,w,h]');x,y,w,h=overlay['box'];need(all(type(v)==int for v in (x,y,w,h)) and x>=0 and y>=0 and w>0 and h>0 and x+w<=body.width and y+h<=body.height,'Overlay outside atlas');im=image_at(root,overlay['image']).resize((w,h),Image.Resampling.LANCZOS);body.alpha_composite(im,(x,y))
        body.save(stage/'body.png')
    if 'fabric' in recipe:
        opts=recipe['fabric'];need(isinstance(opts,dict) and set(opts)<={'roughness','strength','normal','roughness_map','mask'},'Invalid fabric options');rough=opts.get('roughness',.78);strength=opts.get('strength',.3);need(0<=rough<=1 and 0<=strength<=1,'Fabric roughness/strength range 0..1')
        body=Image.open(stage/'body.png').convert('RGB');w,h=body.size
        # Explicit garment mask recommended; fallback identifies colours dissimilar to head skin, approximate only.
        if 'mask' in opts:mask=image_at(root,opts['mask']).convert('L');need(mask.size==body.size,'Mask dimensions differ from atlas');m=np.asarray(mask)/255.
        else:
            arr=np.asarray(body,dtype=np.float32)/255;skin=np.array(data['parts']['Head']['color']);m=(np.linalg.norm(arr-skin,axis=2)>.20).astype(float)
        yy,xx=np.ogrid[:h,:w];grain=(np.sin(xx*math.tau/5)*np.sin(yy*math.tau/5))*m;roughmap=np.clip((.58*(1-m)+rough*m+grain*.03)*255,0,255).astype('uint8');nx=-np.cos(xx*math.tau/5)*np.sin(yy*math.tau/5)*m;ny=-np.sin(xx*math.tau/5)*np.cos(yy*math.tau/5)*m;n=np.stack([nx,ny,np.ones((h,w))],axis=2);n/=np.linalg.norm(n,axis=2,keepdims=True);normal=np.uint8((n*.5+.5)*255+.5)
        Image.fromarray(roughmap).save(stage/'body_roughness.png');Image.fromarray(normal).save(stage/'body_normal.png')
        for key,dest in [('normal','body_normal.png'),('roughness_map','body_roughness.png')]:
            if key in opts:
                im=image_at(root,opts[key]);need(im.size==body.size,'PBR map dimensions differ from atlas');im.save(stage/dest)
        data['body_pbr']={'normal':'body_normal.png','roughness':'body_roughness.png','strength':strength}
    elif any(k in recipe for k in ('outfit','atlas','templates','overlays')) and data.get('body_pbr'):
        data.pop('body_pbr');(stage/'body_normal.png').unlink(missing_ok=True);(stage/'body_roughness.png').unlink(missing_ok=True)

def build(recipe_path):
    path=Path(recipe_path).resolve(strict=True);r=read(path);root=path.parent;need(isinstance(r,dict),'Recipe must be an object');kind=r.get('kind');need(kind in ('identity','outfit'),'Recipe kind identity or outfit');identity=identifier(r['identity']);version=r.get('version',1);need(type(version)==int and 1<=version<=9999,'Invalid version');canonical=identifier(f'{identity}_v{version}');name=canonical if kind=='identity' else identifier(canonical+'_'+identifier(r['outfit_name']))
    allowed={'kind','identity','version','face_mode','description','references','outfit','atlas','templates','fabric','texture_scale','clothing','accessories','overlays'}|({'base','proportions','head_sculpt','body_sculpt','skin','face','face_decal','hair','keep_base_accessories','identity_accessories','atelier'} if kind=='identity' else {'outfit_name'})
    need(not set(r)-allowed,f'Unknown recipe fields: {set(r)-allowed}');need(sum(k in r for k in ('outfit','atlas','templates'))<=1,'Choose outfit, atlas, or templates');need(not (ASSETS/name).exists(),f'Asset {name} exists; choose another version or outfit')
    refs=[]
    need(isinstance(r.get('references',[]),list) and all(isinstance(x,str) for x in r.get('references',[])),'references must be a list of local file paths')
    for ref in r.get('references',[]):
        p=file_at(root,ref);refs.append({'filename':p.name,'sha256':digest(p)})
    need(isinstance(r.get('description',''),str),'Description must be text')
    with tempfile.TemporaryDirectory(dir=ASSETS) as tmp:
        stage=Path(tmp)/name
        head_fit=None
        if kind=='identity':
            base=asset(r['base']);raw=read(base/'avatar.json');need('root_height' not in raw,'Identity base must be unscaled native R6');s=G.shape(r.get('proportions',{}));shutil.copytree(base,stage);data=G.reshape(raw,s);data['base_avatar']=base.name;data['proportions']=s
            need(isinstance(r.get('keep_base_accessories',False),bool),'keep_base_accessories must be boolean');data['accessories']=data['accessories'] if r.get('keep_base_accessories',False) else []
            if 'body_sculpt' in r:
                from visual_asset_engine.modeling.sculpt_pipeline.body import apply as sculpt_body
                need(isinstance(r['body_sculpt'],dict),'Body sculpt recipe must be an object')
                need(r['body_sculpt'].get('base_sha256')==digest(base/'avatar.json'),'Body sculpt base revision differs from selected source')
                need('atelier' not in r or r['atelier'].get('body_style')=='custom','Native body sculpt cannot be replaced by a calibrated Starter foundation')
                need(not any(a['part'] in r['body_sculpt'].get('parts',{}) for a in data['accessories']),'Do not silently retain unfitted base accessories on sculpted parts; author their fit explicitly')
                data=sculpt_body(data,r['body_sculpt']);[safe_mesh(part) for part in data['parts'].values()]
            if 'head_sculpt' in r:
                head_fit=G.HeadFit(G.bounds(data['parts']['Head']),r['head_sculpt'])
                data['head_sculpt']=head_fit.controls;data['head_fit_reference']=head_fit.reference
                data['parts']['Head']=head_fit.mesh(data['parts']['Head'])
                data['accessories']=[head_fit.mesh(a) if a['part']=='Head' else a for a in data['accessories']]
            for a in data['accessories']:a['category']='identity'
            if 'skin' in r:
                need(any(k in r for k in ('outfit','atlas','templates')),'Skin change needs matching outfit, templates or full atlas');data['parts']['Head']['color']=rgb(r['skin'])
            need(not ('face' in r and 'face_decal' in r),'Choose generated face design or external static face decal')
            if 'face_decal' in r:
                im=image_at(root,r['face_decal']);need(im.width==im.height,'Face decal must be square RGBA PNG');im.save(stage/'face.png')
            if 'face' in r or ('atelier' in r and 'face_decal' not in r):
                design=r.get('face',{'ink':'#000000','ink_style':'classic'} if 'portrait' in r.get('atelier',{}) else {})
                require_planar_face({'face_mode':r.get('face_mode',data.get('face_mode'))},'character library face design')
                need(isinstance(design,dict),'Face design must be an object');data['face_design']=design;faces.generate(stage/'faces',design).save(stage/'face.png')
            else:data.pop('face_design',None)
            if 'face_mode' in r:data['face_mode']=r['face_mode']
            check_face_record({**data,'face_decal':r.get('face_decal')})
            data['accessories']+=components(r.get('hair',[]),'hair',data,stage,root,s,head_fit);data['accessories']+=components(r.get('identity_accessories',[]),'identity',data,stage,root,s,head_fit)
            # Identity resolution waits for all wardrobe/components; identity hash is computed below.
            ih=None
        else:
            parent=validate_asset(canonical);need(parent and parent['kind']=='identity','Build identity first');shutil.copytree(asset(canonical),stage);data=read(stage/'avatar.json');s=data['proportions'];ih=parent['identity_hash'];data['accessories']=[a for a in data['accessories'] if a.get('category') in ('hair','identity')]
            if 'head_sculpt' in data:
                head_fit=G.HeadFit(data['head_fit_reference'],data['head_sculpt'])
        # Immutable default outfit: all variants start from the canonical identity, not prior variants.
        wardrobe(r,stage,data,root)
        data['accessories']+=components(r.get('clothing',[]),'clothing',data,stage,root,s,head_fit)+components(r.get('accessories',[]),'accessory',data,stage,root,s,head_fit)
        if kind=='identity' and 'atelier' in r:
            from . import atelier
            data['atelier']=atelier.resolve(data,r['atelier'],stage)
        need(not any('starter_fit' in a for a in data['accessories']) or data.get('atelier',{}).get('foundation','native')!='native','Starter fit requires a resolved Starter foundation')
        if 'atelier' in data:
            from . import atelier
            atelier.surfaces(data,stage)
        if kind=='identity':ih=identity_hash(data,stage)
        data['name']=name;write(stage/'avatar.json',data);write(stage/'character_recipe.json',r)
        # Copy evidence for provenance? hashes + basenames only, not private reference media.
        manifest=dict(schema=SCHEMA,asset=name,kind=kind,identity=identity,version=version,identity_asset=canonical,identity_hash=ih,description=r.get('description',''),references=refs,files=hashes(stage))
        write(stage/'character_manifest.json',manifest);stage.rename(ASSETS/name)
    validate_asset(name);return ASSETS/name

def consistent(base,variant):
    a,b=validate_asset(base),validate_asset(variant)
    if a or b:need(a and b and a['identity_hash']==b['identity_hash'] and a['identity_asset']==b['identity_asset'],f'Wardrobe identity mismatch: {base} vs {variant}')

def catalog():
    result=[]
    for p in sorted(ASSETS.iterdir()):
        if (p/'avatar.json').is_file():
            m=validate_asset(p.name) if (p/'character_manifest.json').is_file() else None
            result.append({'asset':p.name,'managed':bool(m),**({'identity':m['identity'],'version':m['version'],'kind':m['kind']} if m else {})})
    return result
