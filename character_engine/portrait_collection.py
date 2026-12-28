"""Source-bound artwork, measured feature regions and existing Portrait Composer layers.
All source artwork stays private. Composition is host-side; Blender reads only the
same two facial texture nodes already used by managed character identities.
"""
from studio_core import extensions
from pathlib import Path
from reference_engine.common import read, digest, identifier
from character_engine import faces; L=extensions.lazy('starter_library')
from studio_core.actor_contract import require_planar_face

SCHEMA='portrait-collection/v1'
COMPOSITION='portrait-composition/v2'
RESOLUTIONS=(384,512,768,1024,1280,2000,2048,2280)
COMPONENTS={'eye_left','eye_right','brow_left','brow_right','mouth','lower_face'}


def need(ok,msg):
    if not ok:raise ValueError(msg)


def _box(box,size):
    need(isinstance(box,list) and len(box)==4 and all(type(x) is int for x in box),'Invalid portrait pixel box')
    a,b,c,d=box;w,h=size
    need(0<=a<c<=w and 0<=b<d<=h,'Portrait feature outside source artwork')
    return tuple(box)


def collection(library=None):
    lib,m=L.manifest(library);p=lib/'portrait_catalog.json'
    need(p.is_file() and not p.is_symlink(),'Reviewed HD portrait collection is not installed')
    doc=read(p);need(doc.get('schema')==SCHEMA and doc.get('name')=='hd_faces' and doc.get('private_only') is True and doc.get('source_archive_sha256')==m['face_source_sha256'],'Portrait catalog belongs to different source collection')
    rows=doc.get('faces');need(isinstance(rows,dict) and set(rows)==set(m['faces']),'Portrait collection coverage differs from installed source faces')
    need(sorted(r.get('index') for r in rows.values())==list(range(1,len(rows)+1)),'Portrait review indexes are incomplete')
    for fid,r in rows.items():
        identifier(fid);need(r.get('sha256')==m['faces'][fid]['sha256'] and r.get('size')==m['faces'][fid]['size'],'Portrait source evidence changed: '+fid)
        need(r.get('mood') in faces.MOODS and r.get('mood')!='blank' and type(r.get('intensity')) is int and 1<=r['intensity']<=4,'Invalid portrait expression metadata')
        need(r.get('review',{}).get('status')=='2d_reviewed','Unreviewed portrait mapping')
        cap=r.get('capabilities',{});need(set(cap)=={'whole_face','blink','gaze','lip_sync','brow_animation'} and all(type(v) is bool for v in cap.values()) and cap['whole_face'] and not cap['brow_animation'] and (not cap['gaze'] or cap['blink']),'Invalid portrait capabilities')
        expected='layered' if cap['blink'] and cap['lip_sync'] else 'eyes_only' if cap['blink'] else 'mouth_only' if cap['lip_sync'] else 'whole_face'
        need(r.get('mode')==expected and type(r.get('gaze_pixels')) is int and 0<=r['gaze_pixels']<=round(r['size'][0]*.018) and bool(r['gaze_pixels'])==cap['gaze'],'Invalid portrait feature mode')
        _box(r['alpha_bounds'],r['size']);parts=r.get('components',{});need(isinstance(parts,dict) and set(parts)<=COMPONENTS,'Unknown portrait component')
        if cap['blink']:need({'eye_left','eye_right'}<=set(parts),'Independent eye artwork unavailable')
        if cap['lip_sync']:
            need('mouth' in parts and r.get('speech_envelope') is not None,'Independent mouth artwork unavailable');_box(r['speech_envelope'],r['size'])
        else:need(r.get('speech_envelope') is None,'Static mouth cannot have a speech envelope')
        for k,v in parts.items():
            _box(v['box'],r['size']);need(v['file']==f'portrait_components/{fid}/{k}.png','Unexpected portrait component path')
    return lib,doc


def catalog(query='',library=None,*,mood=None,style=None,intensity=None,capability=None):
    _,doc=collection(library);q=query.casefold();result=[]
    for fid,r in doc['faces'].items():
        item={'id':fid,'index':r['index'],'name':r['name'],'expression':r['expression'],'mood':r['mood'],'intensity':r['intensity'],'style':r['style'],'features':r['features'],'mode':r['mode'],'capabilities':r['capabilities'],'private_only':True,'acceptance':'2d_reviewed_blender_pending'}
        if (q in str(item).casefold() and (mood is None or mood==r['mood']) and (style is None or style==r['style']) and (intensity is None or intensity==r['intensity']) and (capability is None or r['capabilities'].get(capability) is True)):result.append(item)
    return result


def _component(lib,fid,key,row):
    from PIL import Image
    v=row['components'][key];p=lib/v['file']
    need(not p.is_symlink() and not p.parent.is_symlink() and not p.parent.parent.is_symlink() and p.is_file() and digest(p)==v['sha256'],'Portrait component changed: '+fid+'/'+key)
    with Image.open(p) as im:part=im.convert('RGBA')
    a,b,c,d=_box(v['box'],row['size']);need(part.size==(c-a,d-b) and part.getchannel('A').getbbox() is not None,'Portrait component dimensions or alpha differ')
    return part,(a,b,c,d)


def artwork(fid,library=None,loaded=None,verify_pixels=True):
    """Resolve a single original and exact extracted crops, rejecting stale or altered assets."""
    from PIL import Image,ImageChops
    lib,doc=loaded or collection(library);identifier(fid);need(fid in doc['faces'],'Unknown HD portrait '+fid)
    row=doc['faces'][fid];p,_=L.asset('faces',fid,lib)
    with Image.open(p) as im:src=im.convert('RGBA')
    need(list(src.size)==row['size'] and list(src.getchannel('A').getbbox() or ())==row['alpha_bounds'],'Portrait alpha bounds changed')
    parts={k:_component(lib,fid,k,row) for k in row['components']}
    if verify_pixels:
        for k,(part,box) in parts.items():need(part.tobytes()==src.crop(box).tobytes(),'Extracted portrait artwork does not match original: '+fid+'/'+k)
    return row,src,parts


def resolve_spec(spec,library=None):
    """A character opts into a face, explicit intensity slots and additional prepared artwork.
    No automatic cross-style substitution: unspecified emotions retain the base face.
    """
    need(isinstance(spec,dict) and set(spec)<={'collection','face','resolution','expressions','additional_faces'} and spec.get('collection')=='hd_faces' and 'face' in spec,'Invalid collection portrait specification')
    lib,doc=collection(library);rows=doc['faces'];res=spec.get('resolution',1024);need(type(res) is int and res in RESOLUTIONS,'Unsupported portrait resolution')
    def exists(v):identifier(v);need(v in rows,'Unknown HD portrait '+v);return v
    base=exists(spec['face']);raw=spec.get('expressions',{});need(isinstance(raw,dict) and set(raw)<=set(faces.MOODS)-{'blank'},'Unknown portrait expression mapping')
    mapping={}
    for mood,value in raw.items():
        slots={'4':value} if isinstance(value,str) else value
        need(isinstance(slots,dict) and slots and set(slots)<=set(map(str,range(1,5))),'Expression variations require strength slots 1–4')
        mapping[mood]={k:exists(v) for k,v in slots.items()}
    additional=spec.get('additional_faces',[]);need(isinstance(additional,list) and len(additional)<=382 and all(isinstance(v,str) for v in additional) and len(additional)==len(set(additional)),'Invalid additional portrait list')
    ids=sorted({base,*[v for slots in mapping.values() for v in slots.values()],*[exists(v) for v in additional]})
    # Bound per-identity generation; each source creates 9 upper layers, rest mouth and 7 speech variants only where supported.
    need(len(ids)*res*res<=64*1024*1024,'Portrait layer budget exceeded; prepare a smaller face selection or lower resolution')
    metadata={'schema':COMPOSITION,'collection':'hd_faces','private_only':True,'resolution':res,'base':base,'expressions':mapping,'artwork':{fid:{'id':fid,'sha256':rows[fid]['sha256'],'mood':rows[fid]['mood'],'intensity':rows[fid]['intensity'],'style':rows[fid]['style'],'mode':rows[fid]['mode'],'capabilities':rows[fid]['capabilities'],'components':{k:v['sha256'] for k,v in rows[fid]['components'].items()}} for fid in ids}}
    return metadata,(lib,doc)


def source_evidence(spec,library=None):
    metadata,_=resolve_spec(spec,library);return metadata['artwork']


def select(state,portrait):
    """The canonical emotion/strength state selects a prepared original; explicit face key wins."""
    explicit=state.get('face_asset')
    if explicit is not None:
        need(isinstance(explicit,str) and explicit in portrait['artwork'],'Facial asset is not prepared for this identity: '+str(explicit));return explicit
    if state['emotion']=='blank':return None
    if state['strength']==0:return portrait['base']
    slots=portrait['expressions'].get(state['emotion'],{})
    if not slots:return portrait['base']
    key=min(slots,key=lambda v:(abs(int(v)-state['strength']),int(v)))
    return slots[key]


def layer_paths(state,portrait):
    fid=select(state,portrait)
    if fid is None:return ('faces/hd_blank.png','faces/hd_blank.png')
    cap=portrait['artwork'][fid]['capabilities'];g=state['gaze'] if cap['gaze'] else 0;b=state['blink'] if cap['blink'] else 0
    viseme=state['viseme'] if cap['lip_sync'] else 'rest'
    return (f'faces/hd_{fid}_eyes_{g+1}_{b}.png',f'faces/hd_{fid}_mouth_{viseme}.png')


def _empty(size):
    from PIL import Image
    return Image.new('RGBA',size)


def _paste_part(canvas,part,box):canvas.paste(part,box[:2])


def _clear(canvas,box):canvas.paste((0,0,0,0),box)


def _visible_equal(a,b):
    """Ignore invisible RGB only; retain all alpha and visible original colour."""
    from PIL import ImageChops
    if a.size!=b.size:return False
    aa=a.getchannel('A');ba=b.getchannel('A')
    if ImageChops.difference(aa,ba).getbbox():return False
    mask=aa.point(lambda x:255 if x else 0)
    return all(not ImageChops.multiply(ImageChops.difference(a.getchannel(c),b.getchannel(c)),mask).getbbox() for c in 'RGB')


def _source_layers(row,src,parts):
    """Split by reviewed exact source pixel regions, not guessed facial proportions."""
    cap=row['capabilities'];upper=src.copy();lower=_empty(src.size)
    if cap['lip_sync']:
        part,box=parts['mouth'];_paste_part(lower,part,box);_clear(upper,box)
    from PIL import Image
    need(_visible_equal(Image.alpha_composite(upper,lower),src),'Source portrait split loses artwork')
    return upper,lower


def _eyes(row,upper,parts,gaze,blink):
    """Preserve the exact ink/colour; only move the reviewed eye-shaped feature crop."""
    from PIL import Image,ImageChops
    if not gaze and not blink:return upper.copy()
    cap=row['capabilities'];need(cap['blink'] and (not gaze or cap['gaze']),'Unsupported HD eye control')
    result=upper.copy();patches=[]
    for key in ('eye_left','eye_right'):
        part,box=parts[key];a,b,c,d=box;_clear(result,box)
        h=max(1,round(part.height*(1.,.52,.12)[blink]));dy=round((part.height-h)/2);dx=gaze*row['gaze_pixels']
        patch=part.resize((part.width,h),Image.Resampling.LANCZOS) if blink else part
        patches.append((patch,(a+dx,b+dy)))
    for patch,(x,y) in patches:
        need(0<=x<=result.width-patch.width and 0<=y<=result.height-patch.height,'Eye movement escapes source canvas')
        alpha=result.getchannel('A').crop((x,y,x+patch.width,y+patch.height))
        need(not ImageChops.multiply(alpha,patch.getchannel('A')).getbbox(),'Eye movement intersects retained artwork')
        result.alpha_composite(patch,(x,y))
    return result


def _ink(part):
    """Sample the existing dark stroke colour rather than imposing a new skin/face style."""
    import numpy as np
    a=np.asarray(part);v=a[:,:,:3][(a[:,:,3]>=240)&(a[:,:,:3].max(axis=2)<90)]
    if len(v)==0:return (0,0,0)
    return tuple(int(x) for x in np.median(v,axis=0))


def _speech(native,source_box,envelope,size,ink):
    from PIL import Image,ImageOps
    import numpy as np
    # The native viseme family is existing procedural artwork. Recolour its dark stroke
    # to the reviewed source ink, retain its teeth/tongue colours and its relative shape.
    raw=np.array(native.convert('RGBA').crop(source_box));dark=(raw[:,:,3]>0)&(raw[:,:,:3].max(axis=2)<90);raw[dark,:3]=ink
    a,b,c,d=envelope;part=ImageOps.contain(Image.fromarray(raw),(c-a,d-b),Image.Resampling.LANCZOS);canvas=_empty(size);canvas.paste(part,(a+(c-a-part.width)//2,b+(d-b-part.height)//2));return canvas


def prepare_layers(row,src,parts,resolution,native_visemes,native_envelope):
    """One native facial layer set per selected original; ready for both native and Starter rigs."""
    from PIL import Image,ImageChops
    size=(resolution,resolution);cap=row['capabilities'];upper,rest=_source_layers(row,src,parts);layers={}
    def scaled(im):return im if im.size==size else im.resize(size,Image.Resampling.LANCZOS)
    for g in ((-1,0,1) if cap['gaze'] else (0,)):
        for b in (range(3) if cap['blink'] else (0,)):
            layers[f'eyes_{g+1}_{b}']=scaled(_eyes(row,upper,parts,g,b))
    layers['mouth_rest']=scaled(rest)
    if cap['lip_sync']:
        box=tuple(row['speech_envelope']);ink=_ink(parts['mouth'][0]);fixed=upper.getchannel('A')
        for v in faces.VISEMES[1:]:
            im=_speech(native_visemes[v],native_envelope,box,src.size,ink)
            need(not ImageChops.multiply(fixed,im.getchannel('A')).getbbox(),'Speech envelope overlaps preserved artwork')
            layers['mouth_'+v]=scaled(im)
    return layers


def build(folder,spec,library=None,preset=None):
    from PIL import Image
    from character_engine.portrait import actor_record, envelope
    require_planar_face(actor_record(folder),'portrait_collection.build')
    metadata,loaded=resolve_spec(spec,library);root=Path(folder)/'faces';res=metadata['resolution']
    paths=[root/f'viseme_{v}.png' for v in faces.VISEMES[1:]];native_envelope=envelope(paths);native={}
    for v,p in zip(faces.VISEMES[1:],paths):
        with Image.open(p) as im:native[v]=im.convert('RGBA')
    for fid in metadata['artwork']:
        row,src,parts=artwork(fid,loaded=loaded);layers=prepare_layers(row,src,parts,res,native,native_envelope)
        for key,im in layers.items():im.save(root/f'hd_{fid}_{key}.png',compress_level=3)
    _empty((res,res)).save(root/'hd_blank.png')
    metadata['palette']=preset
    neutral={'emotion':'neutral','strength':4,'gaze':0,'blink':0,'viseme':'rest'}
    a,b=layer_paths(neutral,metadata)
    with Image.open(Path(folder)/a) as x,Image.open(Path(folder)/b) as y:Image.alpha_composite(x.convert('RGBA'),y.convert('RGBA')).save(Path(folder)/'face.png')
    return metadata


def check_layers(row,src,layers,resolution):
    """Actual pixel acceptance of the independent source-bound texture layers."""
    from PIL import Image,ImageChops
    cap=row['capabilities'];rest=Image.alpha_composite(layers['eyes_1_0'],layers['mouth_rest'])
    original=src.resize((resolution,resolution),Image.Resampling.LANCZOS)
    need(_visible_equal(rest,original),'Composed rest pixels differ from source')
    alpha={}
    for prefix in ('eyes_','mouth_'):
        union=Image.new('L',rest.size)
        for name,im in layers.items():
            if name.startswith(prefix):union=ImageChops.lighter(union,im.getchannel('A'))
        alpha[prefix]=union.point(lambda x:255 if x>8 else 0)
    need(not ImageChops.multiply(alpha['eyes_'],alpha['mouth_']).getbbox(),'Meaningful upper/lower layer overlap')
    if cap['blink']:need(not _visible_equal(layers['eyes_1_0'],layers['eyes_1_2']),'Blink produces no visible change')
    if cap['gaze']:need(not _visible_equal(layers['eyes_0_0'],layers['eyes_2_0']),'Gaze produces no visible change')
    if cap['lip_sync']:need(not _visible_equal(layers['mouth_a'],layers['mouth_m']),'Visemes produce no visible change')
    return len(layers)


def audit(library=None,*,dynamic=False):
    from collections import Counter
    import tempfile
    loaded=collection(library);counts=Counter();modes=Counter();parts_count=0;layer_count=0
    with tempfile.TemporaryDirectory(prefix='portrait-audit-') as td:
        if dynamic:
            faces.generate(Path(td),{'ink':'#000000','ink_style':'classic'});native,bounds=native_viseme_library(td)
        for fid in loaded[1]['faces']:
            row,src,parts=artwork(fid,loaded=loaded);_source_layers(row,src,parts)
            if dynamic:layer_count+=check_layers(row,src,prepare_layers(row,src,parts,384,native,bounds),384)
            for k,v in row['capabilities'].items():counts[k]+=int(v)
            modes[row['mode']]+=1;parts_count+=len(parts)
    return {'faces':len(loaded[1]['faces']),'components':parts_count,'modes':dict(modes),'capabilities':dict(counts),'original_pixels_verified':True,'dynamic_layers_verified':layer_count,'dynamic_resolution':384 if dynamic else None,'private_only':True,'blender_acceptance':'pending'}


def native_viseme_library(folder):
    """Use the existing procedural mouth shapes, not a second facial animation generator."""
    from PIL import Image
    from character_engine.portrait import envelope
    root=Path(folder);paths=[root/f'viseme_{v}.png' for v in faces.VISEMES[1:]];bounds=envelope(paths);native={}
    for v,p in zip(faces.VISEMES[1:],paths):
        with Image.open(p) as im:native[v]=im.convert('RGBA')
    return native,bounds


def preview(fid,output,resolution=768,library=None):
    from PIL import Image,ImageDraw,ImageFont
    import tempfile
    need(type(resolution) is int and resolution in RESOLUTIONS,'Unsupported portrait resolution')
    row,src,parts=artwork(fid,library);cap=row['capabilities']
    with tempfile.TemporaryDirectory(prefix='portrait-preview-') as td:
        folder=Path(td);faces.generate(folder,{'ink':'#000000','ink_style':'classic'});native,bounds=native_viseme_library(folder)
        layers=prepare_layers(row,src,parts,resolution,native,bounds)
    samples=[('Source','source',None,None),('Rest','rest',0,0),('Left gaze' if cap['gaze'] else 'Gaze retained','rest',-1,0),('Half blink' if cap['blink'] else 'Blink retained','rest',0,1),('Closed blink' if cap['blink'] else 'Eyes retained','rest',0,2),('Right gaze' if cap['gaze'] else 'Gaze retained','rest',1,0),*[(f'Viseme {v}' if cap['lip_sync'] else f'{v}: mouth retained',v,0,0) for v in faces.VISEMES[1:]]]
    canvas=Image.new('RGB',(4*230,4*260+72),'#f2f3f5');draw=ImageDraw.Draw(canvas)
    draw.text((15,10),row['name']+' | '+row['mode']+' | '+row['style'],fill='black');draw.text((15,30),'2D decal composition; original artwork, source-bound feature layers and native visemes. Blender acceptance pending.',fill='black')
    # Keep identical source-space crop for every state, so motion is directly comparable.
    a,b,c,d=row['alpha_bounds'];pad=round(max(c-a,d-b)*.20);w,h=src.size;box=(max(0,round((a-pad)*resolution/w)),max(0,round((b-pad)*resolution/h)),min(resolution,round((c+pad)*resolution/w)),min(resolution,round((d+pad)*resolution/h)))
    for i,(label,v,g,blink) in enumerate(samples):
        if v=='source':im=src.resize((resolution,resolution),Image.Resampling.LANCZOS)
        else:
            g=g if cap['gaze'] else 0;blink=blink if cap['blink'] else 0;v=v if cap['lip_sync'] else 'rest';im=Image.alpha_composite(layers[f'eyes_{g+1}_{blink}'],layers['mouth_'+v])
        im=im.crop(box);im.thumbnail((218,224),Image.Resampling.LANCZOS);tile=Image.new('RGBA',(224,224),'#e2b995');tile.alpha_composite(im,((224-im.width)//2,(224-im.height)//2));x=(i%4)*230+3;y=(i//4)*260+62;canvas.paste(tile.convert('RGB'),(x,y));draw.text((x+2,y+229),label,fill='black')
    out=Path(output);out.parent.mkdir(parents=True,exist_ok=True);canvas.save(out);return out
