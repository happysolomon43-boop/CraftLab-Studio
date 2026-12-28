"""Portrait Composer: reviewed HD artwork and the native independent performance layers.
Reviewed artwork and feature layers. Source assets remain immutable; Pillow work stays on the host.
"""
from studio_core import extensions
from pathlib import Path
from reference_engine.common import digest, finite, read, identifier
from character_engine import faces; L=extensions.lazy('starter_library')
from studio_core.actor_contract import require_planar_face


def actor_record(folder):
    """The avatar a folder belongs to, when it has been written."""
    path = Path(folder) / 'avatar.json'
    return read(path) if path.is_file() else {}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def region(box):
    require(isinstance(box,list) and len(box)==4 and all(finite(v) for v in box), 'Portrait region requires four normalized coordinates')
    a,b,c,d=box
    require(0<=a<c<=1 and 0<=b<d<=1, 'Portrait region outside decal')
    return box


def overlap(a,b):
    return max(a[0],b[0])<min(a[2],b[2]) and max(a[1],b[1])<min(a[3],b[3])


def pixels(box, size):
    w,h=size
    out=tuple(round(v*(w if i%2==0 else h)) for i,v in enumerate(box))
    require(out[0]<out[2] and out[1]<out[3], 'Region smaller than a pixel')
    return out


def palette(name,library=None):
    lib,_=L.manifest(library);p=lib/'portrait_palettes'/(identifier(name)+'.json')
    require(p.is_file() and not p.is_symlink() and not p.parent.is_symlink(),'Unknown private portrait palette: '+name)
    d=read(p);require(d.get('schema') in ('portrait-palette/v1','portrait-palette/v2') and d.get('name')==name,'Invalid portrait palette')
    e=validate(d['spec'],library);require(d['sources']==e,'Palette artwork changed since review')
    return d['spec']


def validate(spec, library=None):
    if isinstance(spec,dict) and spec.get('collection')=='hd_faces':
        from character_engine.portrait_collection import source_evidence
        return source_evidence(spec,library)
    required={'reviewed','notes','resolution','expressions','eyes','mouth'}
    require(isinstance(spec,dict) and required<=set(spec)<=required|{'eye_motion'}, 'Invalid Portrait Composer specification')
    require(spec['reviewed'] is True and isinstance(spec['notes'],str) and spec['notes'].strip(), 'Review facial artwork and regions before composition')
    require(type(spec['resolution']) is int and spec['resolution'] in (384,512,768,1024), 'Invalid portrait resolution')
    eyes,mouth=region(spec['eyes']),region(spec['mouth'])
    require(not overlap(eyes,mouth), 'Eye and mouth regions must not overlap')
    expr=spec['expressions'];require(isinstance(expr,dict) and 'neutral' in expr and set(expr)<=set(faces.MOODS), 'Reviewed neutral portrait required')
    motion=spec.get('eye_motion',{});require(isinstance(motion,dict) and set(motion)<=set(expr),'Unknown eye-motion expression')
    for emotion,boxes in motion.items():
        require(isinstance(boxes,list) and len(boxes)==2,'Eye motion requires two reviewed eye regions')
        a,b=map(region,boxes);require(a[2]<b[0] and all(eyes[0]<=v[0]<v[2]<=eyes[2] and eyes[1]<=v[1]<v[3]<=eyes[3] for v in (a,b)),'Eye motion regions overlap or escape upper face')
    result={}
    for emotion,face in expr.items():
        _,row=L.asset('faces',face,library)
        require(row['alpha'] is True, 'Portrait artwork must have an alpha channel')
        result[emotion]={'id':face,'sha256':row['sha256']}
    return result


def fit_layer(image, box, size, source_box=None):
    """Map a fixed native feature envelope; different visemes retain relative size."""
    from PIL import Image, ImageOps
    image=image.convert('RGBA');canvas=Image.new('RGBA',size);bounds=source_box or image.getbbox()
    if bounds is None:return canvas
    a,b,c,d=pixels(box,size);part=ImageOps.contain(image.crop(bounds),(c-a,d-b),Image.Resampling.LANCZOS)
    canvas.alpha_composite(part,(a+(c-a-part.width)//2,b+(d-b-part.height)//2));return canvas


def envelope(paths):
    from PIL import Image
    rows=[]
    for path in paths:
        with Image.open(path) as im:
            box=im.convert('RGBA').getbbox()
            if box:rows.append(box)
    require(rows,'Empty native facial feature library')
    return (min(b[0] for b in rows),min(b[1] for b in rows),max(b[2] for b in rows),max(b[3] for b in rows))


def deform_eyes(base,boxes,upper,gaze,blink):
    """Stylized eye-shape animation of reviewed isolated artwork; not pupil tracking."""
    from PIL import Image
    if not gaze and not blink:return base.copy()
    out=base.copy();size=out.size;limit=pixels(upper,size);patches=[]
    for box in boxes:
        a,b,c,d=pixels(box,size);part=base.crop((a,b,c,d));bounds=part.getbbox()
        require(bounds is not None,'Reviewed eye artwork is empty')
        # Reject cuts through opaque artwork rather than distorting a partial feature.
        alpha=part.getchannel('A');require(max(alpha.crop((0,0,part.width,1)).getextrema()[1],alpha.crop((0,part.height-1,part.width,part.height)).getextrema()[1],alpha.crop((0,0,1,part.height)).getextrema()[1],alpha.crop((part.width-1,0,part.width,part.height)).getextrema()[1])<=8,'Reviewed eye box clips artwork')
        part=part.crop(bounds);x=a+bounds[0];y=b+bounds[1];cy=y+part.height/2
        new_h=max(2,round(part.height*(1.,.52,.12)[blink]));dx=round(gaze*size[0]*.018)
        x=max(limit[0],min(limit[2]-part.width,x+dx));y=max(limit[1],min(limit[3]-new_h,round(cy-new_h/2)))
        patches.append((part.resize((part.width,new_h),Image.Resampling.LANCZOS),(x,y)))
        out.paste((0,0,0,0),(a,b,c,d))
    for part,xy in patches:out.alpha_composite(part,xy)
    return out


def compose_layers(base, native_eyes, native_mouth, eye_region, mouth_region, use_hd_eyes, use_hd_mouth,eye_source=None,mouth_source=None):
    """Retain nonfacial accents. Clear explicitly reviewed regions before replacement."""
    from PIL import Image
    base=base.convert('RGBA');size=base.size;upper=base.copy();lower=Image.new('RGBA',size)
    mouth=pixels(mouth_region,size);eye=pixels(eye_region,size)
    upper.paste((0,0,0,0),mouth)
    if not use_hd_eyes:
        upper.paste((0,0,0,0),eye);upper.alpha_composite(fit_layer(native_eyes,eye_region,size,eye_source))
    if use_hd_mouth:lower.paste(base.crop(mouth),mouth[:2])
    else:lower=fit_layer(native_mouth,mouth_region,size,mouth_source)
    return upper,lower


def build(folder, spec, library=None):
    """Replace native layer images in a staged managed identity, preserving their API."""
    require_planar_face(actor_record(folder), 'portrait.build')
    if isinstance(spec, dict):
        require_planar_face(spec if 'face_mode' in spec else {}, 'portrait.build')
    from PIL import Image
    preset=spec if isinstance(spec,str) else None
    if preset:spec=palette(preset,library)
    if isinstance(spec,dict) and spec.get('collection')=='hd_faces':
        from character_engine.portrait_collection import build as build_collection
        return build_collection(folder,spec,library,preset)
    evidence=validate(spec,library);size=(spec['resolution'],)*2;root=folder/'faces'
    artwork={}
    for emotion,entry in evidence.items():
        path,_=L.asset('faces',entry['id'],library)
        with Image.open(path) as im:artwork[emotion]=im.convert('RGBA').resize(size,Image.Resampling.LANCZOS)
        require(artwork[emotion].getchannel('A').getextrema()[0]==0,'Portrait requires transparent background')
    eye_source=envelope(root.glob('eyes_*.png'));mouth_source=envelope([*root.glob('mouth_*.png'),*root.glob('viseme_*.png')]);clear=Image.new('RGBA',size)
    # Preflight every motion mask once on the actual resized source, before publishing any identity.
    for e,boxes in spec.get('eye_motion',{}).items():deform_eyes(artwork[e],boxes,spec['eyes'],0,1)
    for emotion in faces.MOODS:
        for strength in faces.STRENGTH:
            selected_emotion='neutral' if strength==0 and emotion!='blank' else emotion
            base=artwork.get(selected_emotion);full=base is not None and (strength in (0,4)) and emotion!='blank'
            for gaze in (-1,0,1):
                for blink in range(3):
                    p=root/f'eyes_{emotion}_{strength}_{gaze+1}_{blink}.png'
                    with Image.open(p) as im:native=im.convert('RGBA')
                    selected=base if base is not None and emotion!='blank' else clear
                    motion=spec.get('eye_motion',{}).get(selected_emotion)
                    use=full and (gaze==0 and blink==0 or motion is not None)
                    if use and motion is not None and (gaze or blink):selected=deform_eyes(selected,motion,spec['eyes'],gaze,blink)
                    upper=selected.copy();upper.paste((0,0,0,0),pixels(spec['mouth'],size))
                    if not use:
                        upper.paste((0,0,0,0),pixels(spec['eyes'],size));upper.alpha_composite(fit_layer(native,spec['eyes'],size,eye_source))
                    upper.save(p,compress_level=3)
            p=root/f'mouth_{emotion}_{strength}.png'
            with Image.open(p) as im:native=im.convert('RGBA')
            lower=Image.new('RGBA',size)
            if full:
                box=pixels(spec['mouth'],size);lower.paste(base.crop(box),box[:2])
            else:lower=fit_layer(native,spec['mouth'],size,mouth_source)
            lower.save(p,compress_level=3)
    for v in faces.VISEMES[1:]:
        p=root/f'viseme_{v}.png'
        with Image.open(p) as im:native=im.convert('RGBA')
        fit_layer(native,spec['mouth'],size,mouth_source).save(p,compress_level=3)
    a=root/'eyes_neutral_4_1_0.png';b=root/'mouth_neutral_4.png'
    with Image.open(a) as x,Image.open(b) as y:Image.alpha_composite(x.convert('RGBA'),y.convert('RGBA')).save(folder/'face.png')
    return {'schema':'portrait-composition/v1','private_only':True,'artwork':evidence,'regions':{'eyes':spec['eyes'],'mouth':spec['mouth']},'resolution':spec['resolution'],'notes':spec['notes'],'palette':preset,'eye_motion':spec.get('eye_motion',{})}


def compose_frame(folder,state,portrait=None):
    require_planar_face(actor_record(folder),'portrait.compose_frame')
    from PIL import Image
    folder=Path(folder)
    if portrait is None and (folder/'avatar.json').is_file():portrait=(read(folder/'avatar.json').get('atelier') or {}).get('portrait')
    a,b=faces.paths(state,portrait)
    with Image.open(folder/a) as x,Image.open(folder/b) as y:
        require(x.size==y.size,'Portrait layer dimensions differ')
        return Image.alpha_composite(x.convert('RGBA'),y.convert('RGBA'))
