"""Import explicitly separated rigid R6 meshes, not arbitrary skeletal animation retargeting."""
from studio_core import extensions
import copy,shutil,tempfile,json,struct,sys
from pathlib import Path
from PIL import Image,ImageColor
import numpy as np
from reference_engine.common import ROOT,identifier,read,write,digest,run
from character_engine import geometry as G; lib=extensions.lazy('character_library')
from studio_core.obj_import import load_obj_mesh
def convert(path, axes='blender'):
    return load_obj_mesh(path, axis_map=axes)
from . import images
need=images.need
FORMATS={'.obj','.glb','.gltf','.fbx','.blend'}
BODY_PARTS=G.PARTS

def vector(x):
    need(isinstance(x,list) and len(x)==3 and all(type(y) in (int,float) and np.isfinite(y) and abs(y)<=30 for y in x),'Invalid local transform vector');return x

def color(value):
    c=ImageColor.getrgb(value);need(len(c)==3,'RGB colour required');return c

def inspect_file(path):
    p=Path(path).resolve(strict=True);need(p.is_file() and p.suffix.lower() in FORMATS,'Expected OBJ, GLB, glTF, FBX or BLEND');r={'file':p.name,'sha256':digest(p),'format':p.suffix.lower(),'bytes':p.stat().st_size,'animation_ready':False}
    if r['format']=='.obj':
        counts={'vertices':0,'faces':0,'uvs':0,'normals':0,'nontriangular_faces':0};objects=[];materials=set()
        with p.open(encoding='utf-8-sig') as f:
            for line in f:
                s=line.partition('#')[0].split();
                if not s:continue
                key={'v':'vertices','f':'faces','vt':'uvs','vn':'normals'}.get(s[0]);
                if key:counts[key]+=1
                if s[0]=='f' and len(s)!=4:counts['nontriangular_faces']+=1
                if s[0] in ('o','g'):objects.append(' '.join(s[1:]))
                if s[0]=='usemtl':materials.add(' '.join(s[1:]))
        r.update(counts=counts,objects=objects,materials=sorted(materials));r['needs']='Map six triangulated rigid parts and supply textures or colours. Single mesh requires separation.'
    elif r['format'] in ('.gltf','.glb'):
        if r['format']=='.glb':
            with p.open('rb') as f:
                head=f.read(20);need(len(head)==20,'Truncated GLB');magic,version,total,length,typ=struct.unpack('<4sIIII',head);need(magic==b'glTF' and version==2 and total==p.stat().st_size and typ==0x4e4f534a and 0<length<=32*1024*1024 and length<=total-20,'Invalid GLB header');j=json.loads(f.read(length))
        else:need(p.stat().st_size<=32*1024*1024,'glTF metadata too large');j=read(p)
        need(j.get('asset',{}).get('version')=='2.0','Only glTF 2.0 metadata supported');r.update(meshes=len(j.get('meshes',[])),nodes=[{'index':i,'name':n.get('name',str(i)),'mesh':n.get('mesh'),'skin':n.get('skin')} for i,n in enumerate(j.get('nodes',[]))],skins=len(j.get('skins',[])),animations=len(j.get('animations',[])),materials=len(j.get('materials',[])));r['needs']='Blender extract-model, explicit rigid-part mapping; skins/animation are not retargeted.'
    else:r['needs']='Blender inspect/extract required; metadata is not evidence of rig compatibility.'
    return r

def model_recipe(path):
    p=Path(path).resolve(strict=True);r=read(p);need(set(r)<={'identity','version','base','license','source','description','parts','fit','references','origin','scale','attachments'},'Unknown import recipe field');need(all(isinstance(r.get(k),str) and r[k].strip() for k in ('license','source')),'Record model license and source');identity=identifier(r['identity']);version=r.get('version',1);need(type(version)==int and 1<=version<=9999,'Version 1..9999');name=identifier(f'{identity}_v{version}');need(set(r['parts'])==set(BODY_PARTS),'Map exactly six R6 body parts');fit=r.get('fit','uniform');need(fit in ('uniform','stretch','local','shared'),'Fit must be uniform, stretch, local or shared');base=lib.asset(r.get('base','ben'));raw=read(base/'avatar.json');need('root_height' not in raw and raw.get('rig')=='R6' and set(raw['parts'])==set(BODY_PARTS),'Base must be a native unmodified R6');return p,r,identity,version,name,fit,base,raw

def fit_mesh(mesh,target,fit):
    if fit=='local':return copy.deepcopy(mesh)
    v=np.array(mesh['verts']);lo=v.min(0);hi=v.max(0);a=np.array(target['verts']);a0=a.min(0);a1=a.max(0);span=hi-lo;need(np.all(span>1e-6),'Rigid character part must have nonzero size on each axis');s=(a1-a0)/span
    if fit=='uniform':s=np.full(3,s.min())
    g=G.transform_mesh(mesh,s.tolist());g['verts']=(np.array(g['verts'])-(lo+hi)/2*s+(a0+a1)/2).tolist();return g

def uv_check(g):
    u=np.array(g['uvs']);need((u>=-1e-6).all() and (u<=1+1e-6).all(),'Texture UVs must be in [0,1]; unwrap/repack repeated UVs first');t=u[np.array(g['faces'])];d=t[:,1]-t[:,0];e=t[:,2]-t[:,0];need(np.all(np.abs(d[:,0]*e[:,1]-d[:,1]*e[:,0])>1e-10),'Missing or degenerate textured UV triangle')

def build(path):
    p,r,identity,version,name,fit,base,raw=model_recipe(path);dst=lib.ASSETS/name;need(not dst.exists(),'Character already exists; choose new version');data=G.reshape(raw,G.shape({}));data['accessories']=[];data.pop('face_design',None);data['base_avatar']=base.name;data['proportions']=G.shape({});data['custom_body_uv']=True;data['body_uv_projection']=False;data['imported_model']=True;data['name']=name;data.pop('body_pbr',None)
    if fit=='shared':
        origin=np.asarray(vector(r['origin']),float);scale=r['scale'];need(type(scale) in (int,float) and np.isfinite(scale) and .001<=scale<=100,'Shared scale must be .001..100');scale=float(scale)
    else:
        need('origin' not in r and 'scale' not in r,'Origin/scale only apply to shared fit');origin=np.zeros(3);scale=1.
    # Body texture is a 3x2 atlas of disjoint per-part UV tiles; head has its own protected static texture.
    W,H=2048,1024;tw,th=W//3,H//2;pad=8;atlas=Image.new('RGB',(W,H),'#404040');inputs=[];diag=[];seen_paths=set()
    with tempfile.TemporaryDirectory(dir=lib.ASSETS) as t:
        stage=Path(t)/name;stage.mkdir()
        for i,part in enumerate(BODY_PARTS):
            item=r['parts'][part];need(isinstance(item,dict) and set(item)<={'mesh','axes','texture','color','center','pivot'},'Unknown part field');src=images.local(p.parent,item['mesh']);need(src.suffix.lower()=='.obj' and src not in seen_paths,'Provide a distinct triangulated OBJ file for every part');seen_paths.add(src);mesh=convert(src,item.get('axes','blender'));
            if fit=='shared':
                pts=(np.array(mesh['verts'])-origin)*scale
                # All six pieces use the same source-space transform, preserving their relative proportions.
                center=np.zeros(3) if part=='Torso' else ((np.asarray(vector(item['center']))-origin)*scale if 'center' in item else (pts.min(0)+pts.max(0))/2)
                pivot=np.zeros(3) if part=='Torso' else (np.asarray(vector(item['pivot']))-origin)*scale
                if part=='Torso':need('center' not in item and 'pivot' not in item,'Shared torso origin defines center/pivot; do not override')
                g=copy.deepcopy(mesh);g['verts']=(pts-center).tolist()
            else:g=fit_mesh(mesh,data['parts'][part],fit)
            need(all(np.ptp(np.array(g['verts']),axis=0)>.001),'Part has zero thickness');need(('texture'in item)^('color'in item),'Specify exactly one texture or flat color per part');inputs.append({'part':part,'file':src.name,'sha256':digest(src)})
            if 'texture' in item:
                fp=images.local(p.parent,item['texture']);im=images.load_image(fp);need(np.asarray(im)[:,:,3].min()==255,'Transparent body materials are not supported in imported rigid characters');im=im.convert('RGB');uv_check(g);inputs.append({'part':part,'file':fp.name,'sha256':digest(fp)})
            else:
                im=Image.new('RGB',(32,32),color(item['color']));g['uvs']=[[.5,.5] for _ in g['uvs']]
            old=data['parts'][part];old.update(g)
            if fit=='shared':old['center']=vector(center.tolist());old['pivot']=vector(pivot.tolist())
            elif 'center'in item or 'pivot'in item:
                need(fit=='local' and 'center'in item and 'pivot'in item,'Explicit center/pivot require local fit and both vectors');old['center']=vector(item['center']);old['pivot']=vector(item['pivot'])
            if part=='Torso':need(old['center']==[0,0,0] and old['pivot']==[0,0,0],'Torso center/pivot must be origin')
            if part=='Head':
                im.save(stage/'limb_head.png');im.save(stage/'face.png');old['texture']='limb_head.png';old['color']=[1,1,1]
            else:
                # Head is slot 1; pack torso/arms/legs contiguously, never overlap head texture.
                k=i if i==0 else i-1;x=k%3*tw;y=k//3*th;inner=im.resize((tw-2*pad,th-2*pad),Image.Resampling.LANCZOS);tile=Image.fromarray(np.pad(np.asarray(inner),((pad,pad),(pad,pad),(0,0)),mode='edge'));atlas.paste(tile,(x,y));old['uvs']=[[(x+pad+.5+u*(tw-2*pad-1))/W,(y+pad+.5+v*(th-2*pad-1))/H] for u,v in g['uvs']];old['texture']='body.png'
            lib.safe_mesh(old);diag.append({'part':part,'vertices':len(old['verts']),'triangles':len(old['faces']),'dimensions':np.ptp(np.array(old['verts']),axis=0).tolist(),'center':old['center'],'pivot':old['pivot']})
        attachments=r.get('attachments',[]);need(isinstance(attachments,list) and len(attachments)<=64,'Provide at most 64 attachments');names=set()
        for j,item in enumerate(attachments):
            need(isinstance(item,dict) and set(item)<={'name','category','part','mesh','axes','space','texture','color'},'Unknown attachment field');part=item['part'];need(part in BODY_PARTS,'Unknown attachment part');category=item['category'];need(category in ('hair','identity','clothing','accessory'),'Invalid attachment category');need(category!='hair' or part=='Head','Hair must attach to Head');aname=identifier(item['name']);need(aname not in names,'Duplicate attachment name');names.add(aname);fp=images.local(p.parent,item['mesh']);need(fp.suffix.lower()=='.obj','Attachment requires triangulated OBJ');g=convert(fp,item.get('axes','blender'));space=item.get('space','local');need(space in ('local','shared'),'Invalid attachment space');
            if space=='shared':
                need(fit=='shared','Shared attachment coordinates require shared fit');g['verts']=((np.asarray(g['verts'])-origin)*scale-np.array(data['parts'][part]['center'])).tolist()
            lib.safe_mesh(g);need(('texture' in item)^('color' in item),'Specify texture or flat color per attachment');inputs.append({'attachment':aname,'file':fp.name,'sha256':digest(fp)});g.update(id='p6_import_'+str(j),name=aname,part=part,category=category,texture=None,tint=[1,1,1])
            if 'texture' in item:
                tf=images.local(p.parent,item['texture']);im=images.load_image(tf);need(np.asarray(im)[:,:,3].min()==255,'Transparent attachment materials unsupported');uv_check(g);g['texture']=f'import_attachment_{j}.png';im.convert('RGB').save(stage/g['texture']);inputs.append({'attachment':aname,'file':tf.name,'sha256':digest(tf)})
            else:g['tint']=[c/255 for c in color(item['color'])]
            data['accessories'].append(g)
        low=min(q['center'][1]+min(v[1] for v in q['verts']) for q in data['parts'].values());need(-30<low<-.01,'Model must extend below torso origin');data['root_height']=-low;atlas.save(stage/'body.png');write(stage/'avatar.json',data)
        for s in r.get('references',[]):
            f=images.local(p.parent,s);inputs.append({'file':f.name,'sha256':digest(f)})
        provenance={'schema':'rigid-r6-import/v1','fit':fit,'source':r['source'],'license':r['license'],'inputs':inputs,'parts':diag,'attachments':[{'name':a['name'],'category':a['category'],'part':a['part']} for a in data['accessories']],'limitations':'Rigid R6 rest meshes only. Source armatures, shape keys, animations and complex materials are not transferred. Static head texture; authored R6 movements only. Imported UVs require an explicitly authored atlas for outfit changes.'};write(stage/'import_report.json',provenance);write(stage/'character_recipe.json',r);ih=lib.identity_hash(data,stage);write(stage/'character_manifest.json',dict(schema=lib.SCHEMA,asset=name,kind='identity',identity=identity,version=version,identity_asset=name,identity_hash=ih,description=r.get('description','Imported rigid R6 character'),references=inputs,files=lib.hashes(stage)));stage.rename(dst)
    try:lib.validate_asset(name)
    except Exception:shutil.rmtree(dst);raise
    return dst

def blender_bridge(action,source,out,mapping=None):
    import settings
    p=Path(source).resolve(strict=True);need(p.suffix.lower() in FORMATS,'Unsupported model format');b=settings.blender_exe(required=False);need(bool(b),'Blender required for model inventory/extraction');out=Path(out).resolve();need(not out.exists(),'Output already exists');out.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent) as t:
        from blender_runtime import run_managed
        stage=Path(t)/'out';stage.mkdir();script_args=[action,p,stage]
        if action=='extract':
            m=read(mapping);need(set(m)==set(BODY_PARTS) and all(isinstance(v,str) and v for v in m.values()) and len(set(m.values()))==6,'Mapping must name six distinct mesh objects');mp=Path(t)/'mapping.json';write(mp,m);script_args.append(mp)
        run_managed(ROOT/'visual_asset_engine/blender_bridge.py',script_args,project_dir=out.parent,job_id=f'model_bridge_{action}',executable=b,cwd=ROOT);need((stage/'inventory.json').is_file(),'Blender inventory missing');stage.rename(out)
    return out


def split_obj(source,mapping,output,selector='object',axes='blender'):
    """Split an OBJ with named rigid pieces without Blender, preserving relative indices and UV seams."""
    p=Path(source).resolve(strict=True);need(p.suffix.lower()=='.obj','Offline split requires OBJ');m=read(mapping);need(set(m)==set(BODY_PARTS) and all(isinstance(v,str) and v for v in m.values()) and len(set(m.values()))==6,'Mapping needs six distinct object/group names');need(selector in ('object','group') and axes in ('blender','roblox'),'Invalid selector/axes');tag='o' if selector=='object' else 'g';out=Path(output).resolve();need(not out.exists(),'Output exists');out.parent.mkdir(parents=True,exist_ok=True)
    targets={v:k for k,v in m.items()};active=None;counts={k:0 for k in m};materials={k:set() for k in m};material=None
    with tempfile.TemporaryDirectory(dir=out.parent) as t:
        stage=Path(t)/'work';stage.mkdir();from contextlib import ExitStack
        filenames={k:k.lower().replace(' ','_')+'.obj' for k in m}
        with ExitStack() as stack:
            streams={k:stack.enter_context((stage/f).open('w',encoding='utf8')) for k,f in filenames.items()};src=stack.enter_context(p.open(encoding='utf-8-sig'))
            for line in src:
                fields=line.partition('#')[0].split()
                if not fields:continue
                key=fields[0]
                if key==tag:active=targets.get(' '.join(fields[1:]));continue
                if key in ('v','vt','vn'):
                    # Keep original vertex/UV/normal statement order to preserve absolute and relative indices.
                    for h in streams.values():h.write(line if line.endswith('\n') else line+'\n')
                elif key=='usemtl':material=' '.join(fields[1:])
                elif key=='f' and active:
                    need(len(fields)==4,'Triangulate selected OBJ faces first');streams[active].write(line if line.endswith('\n') else line+'\n');counts[active]+=1
                    if material:materials[active].add(material)
        result={}
        for part,f in filenames.items():
            need(counts[part]>0,'No faces for mapped part '+part);g=convert(stage/f,axes);result[part]={'mesh':f,'axes':axes,'source_object':m[part],'triangles':len(g['faces']),'materials':sorted(materials[part])}
        write(stage/'inventory.json',{'source':p.name,'sha256':digest(p),'selector':selector,'extracted':result,'coordinate_note':'Original shared OBJ coordinates. Uniform/stretch fit or explicit shared fit with source pivots; material textures must be supplied.'});stage.rename(out)
    return out
