"""Host-side native facial performance, immutable source layers and render receipts."""
import hashlib
import json
import math
import os
import tempfile
from pathlib import Path

from character_engine import faces
from studio_core.actor_contract import check_face_record, require_planar_face

ROOT = Path(__file__).resolve().parents[1]


def need(ok, message):
    if not ok:
        raise ValueError(message)


def digest(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def mouth_motion(t, role, state):
    """A bounded non-verbal aperture/tension channel, not inferred dialogue.

    Absolute production seconds make adjacent and independently baked shots agree.
    Authored visemes retain priority; this channel only varies their tension.
    """
    if state['emotion'] in ('blank', 'sleep'):
        return 2
    offset = int(hashlib.sha256(role.encode()).hexdigest()[:8],16) / 2**32 * math.tau
    wave = .72*math.sin(math.tau*.67*t+offset)+.28*math.sin(math.tau*1.19*t+offset*.5)
    return max(0,min(4,round(2+2*wave)))


def check_portrait(state, portrait):
    if not isinstance(portrait,dict) or portrait.get('schema')!='portrait-composition/v2':
        return
    from character_engine.portrait_collection import select
    fid=select(state,portrait)
    if fid is None: return
    cap=portrait['artwork'][fid]['capabilities']
    need(all(cap.get(k) for k in ('blink','gaze','lip_sync')),
         'Animated production requires independently controllable eyes and mouth; prepare a layered portrait instead of '+fid)


def deform_mouth(lower, motion):
    """Deform only the independent mouth decal. Preserve colour and original alpha."""
    from PIL import Image
    need(type(motion) is int and 0<=motion<=4,'Invalid mouth performance sample')
    bounds=lower.getchannel('A').getbbox()
    if bounds is None or motion==2:return lower.copy()
    a,b,c,d=bounds;part=lower.crop(bounds);w,h=part.size
    # Small non-speaking lip tension; a closed mouth does not become a speech pose.
    k=motion-2
    nw=max(1,round(w*(1+.045*k)));nh=max(1,round(h*(1+.13*k)))
    part=part.resize((nw,nh),Image.Resampling.LANCZOS)
    x=round((a+c-nw)/2);y=round((b+d-nh)/2)+round(k*lower.height/384)
    need(0<=x<=lower.width-nw and 0<=y<=lower.height-nh,'Mouth motion escapes its decal')
    out=Image.new('RGBA',lower.size);out.alpha_composite(part,(x,y));return out


def compose(upper,lower,motion,state):
    from PIL import Image,ImageChops
    need(upper.size==lower.size,'Facial layer dimensions differ')
    if state['emotion']!='blank':
        need(upper.getchannel('A').getbbox() is not None and lower.getchannel('A').getbbox() is not None,'Visible face requires independent eye and mouth artwork')
    animated=deform_mouth(lower,motion)
    # Reject new collisions introduced by deformation, retain any reviewed pre-existing antialiasing.
    before=ImageChops.multiply(upper.getchannel('A'),lower.getchannel('A'))
    after=ImageChops.multiply(upper.getchannel('A'),animated.getchannel('A'))
    need(not ImageChops.subtract(after,before).point(lambda x:255 if x>32 else 0).getbbox(),'Animated mouth intersects upper face')
    return Image.alpha_composite(upper,animated)


def compose_managed(folder,state,portrait,motion):
    path=Path(folder)/'avatar.json'
    require_planar_face(json.loads(path.read_text()) if path.is_file() else {},'facial_animation.compose_managed')
    from PIL import Image
    check_portrait(state,portrait)
    a,b=faces.paths(state,portrait)
    with Image.open(Path(folder)/a) as x,Image.open(Path(folder)/b) as y:
        return compose(x.convert('RGBA'),y.convert('RGBA'),motion,state)


def key_for(state,motion):
    return hashlib.sha256(json.dumps([state,motion],sort_keys=True,separators=(',',':')).encode()).hexdigest()


def avatar_dir(avatar):
    classic=ROOT/'assets'/'avatars_classic'/avatar
    return classic if classic.is_dir() and (not os.environ.get('PAINTED') or (classic/'character_manifest.json').is_file()) else ROOT/'assets'/'avatars'/avatar


def planar_actor(avatar):
    """False for anatomical and faceless actors. A missing avatar stays planar so it fails loudly."""
    path=avatar_dir(avatar)/'avatar.json'
    return not path.is_file() or check_face_record(json.loads(path.read_text()))=='planar_2d'


def prepare_native(data,bake_path):
    """Compose only used frame states and never modify published character files."""
    from PIL import Image
    base=Path(bake_path).resolve().parent;out=base/'facial_animation';report={}
    for role,avatar in data.get('actors',{}).items():
        if role in data.get('articulated',{}):continue # Atelier uses the UV-mapped portrait timeline.
        samples=[f['actors'][role] for f in data.get('frames',[])]
        if not samples or not any('mouth_motion' in s for s in samples):continue
        folder=avatar_dir(avatar);doc=json.loads((folder/'avatar.json').read_text())
        if check_face_record(doc)!='planar_2d':continue   # its face rig drives it, not decals
        need(not doc.get('imported_model') and 'Head' in doc['parts'],'Native facial performance needs a compatible head; author a reviewed facial rig for '+role)
        managed='face_design' in doc;portrait=(doc.get('atelier') or {}).get('portrait')
        bank=folder/'faces' if managed else None
        with tempfile.TemporaryDirectory(prefix='native-face-') as td:
            if not managed:
                bank=Path(td)
                # Native classic ink, same independent eyes/mouth and visemes as managed characters.
                faces.generate(bank,{'ink':'#291d20','ink_style':'classic'},states=[s['facial'] for s in samples])
            images={};timeline=[];mouth_hashes=set();eye_hashes=set()
            for s in samples:
                state=s['facial'];motion=s['mouth_motion'];key=key_for(state,motion);timeline.append(key)
                if key in images:continue
                check_portrait(state,portrait)
                a,b=faces.paths(state,portrait);upper=folder/a if managed else bank/Path(a).name;lower=folder/b if managed else bank/Path(b).name
                with Image.open(upper) as x,Image.open(lower) as y:
                    u=x.convert('RGBA');m=y.convert('RGBA');im=compose(u,m,motion,state)
                    mouth_hashes.add(hashlib.sha256(deform_mouth(m,motion).tobytes()).hexdigest());eye_hashes.add(hashlib.sha256(u.tobytes()).hexdigest())
                # The path is scoped to the immutable avatar and state; the receipt verifies actual PNG bytes.
                rel=f'facial_animation/{hashlib.sha256((avatar+key).encode()).hexdigest()}.png';dest=base/rel
                out.mkdir(parents=True,exist_ok=True);need(not out.is_symlink(),'Linked facial animation output')
                with tempfile.NamedTemporaryFile(dir=out,suffix='.png',delete=False) as f:tmp=Path(f.name)
                try:im.save(tmp,compress_level=3);os.replace(tmp,dest)
                finally:tmp.unlink(missing_ok=True)
                images[key]={'file':rel,'sha256':digest(dest)}
            report[role]={'avatar':avatar,'frames':timeline,'images':images,'mouth_pixel_states':len(mouth_hashes),'eye_pixel_states':len(eye_hashes),'source':'managed_layers' if managed else 'native_classic_ink'}
    if report:data['facial_animation']=report
    else:data.pop('facial_animation',None)
    return report


def validate_native(data,bake_path):
    """Verify canonical per-frame state mapping and texture bytes before Blender loads them."""
    base=Path(bake_path).resolve().parent;result={}
    rows=data.get('facial_animation',{})
    expected={role for role,avatar in data.get('actors',{}).items() if role not in data.get('articulated',{}) and any('mouth_motion' in f['actors'][role] for f in data.get('frames',[])) and planar_actor(avatar)}
    need(set(rows)==expected,'Missing or unexpected native facial animation evidence')
    for role,row in rows.items():
        need(row['avatar']==data['actors'][role] and len(row['frames'])==len(data['frames']) and set(row['frames'])==set(row['images']),'Invalid facial frame binding: '+role)
        for i,f in enumerate(data['frames']):
            s=f['actors'][role];need(row['frames'][i]==key_for(s['facial'],s['mouth_motion']),'Facial animation frame mismatch: '+role)
        checked={}
        for key,image in row['images'].items():
            rel=f'facial_animation/{hashlib.sha256((row["avatar"]+key).encode()).hexdigest()}.png';p=base/rel
            need(image['file']==rel and not p.is_symlink() and not p.parent.is_symlink() and p.is_file() and digest(p)==image['sha256'],'Missing or changed facial texture: '+role)
            checked[key]=p
        result[role]=checked
    return result


def verify_render(data,report):
    actual=report.get('facial_animation',{});expected=data.get('facial_animation',{})
    need(set(actual)==set(expected),'Renderer facial animation receipt missing')
    for role,row in expected.items():
        r=actual[role];need(r.get('frames')==[[i,k] for i,k in enumerate(row['frames'])] and r['loaded']==sorted(row['images']) and r['images']=={k:v['sha256'] for k,v in row['images'].items()},'Renderer did not apply all facial states for '+role)
