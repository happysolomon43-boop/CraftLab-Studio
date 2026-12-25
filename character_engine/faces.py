"""Deterministic, identity-specific layered face decals and timeline controls.
No speech recognition is implied: authored phoneme/viseme keys drive the mouth.
"""
import hashlib, math
MOODS={'neutral':(0,0,0),'happy':(.1,0,.8),'grin':(.1,0,1),'joy':(.1,.4,1),'sad':(-.5,-.1,-.7),'angry':(.85,-.25,-.4),'fear':(-.7,.7,-.3),'shock':(-.3,1,0),'confused':(.3,.1,-.1),'disgust':(.55,-.3,-.5),'pain':(.6,-.5,-.8),'cry':(-.7,-.25,-.9),'smug':(.3,-.25,.45),'sleep':(0,-1,0),'worried':(-.65,.2,-.3),'blank':(0,0,0)}
ALIASES={'terror':'fear','scream':'shock','sob':'cry','teary':'cry','furious':'angry','evil':'smug','sus':'smug','love':'happy','blushing':'happy','dizzy':'confused','talk':'neutral'}
VISEMES=('rest','a','e','o','u','m','f','l')
STRENGTH=(0,1,2,3,4)

def mood(name):
    n=ALIASES.get(name,name);return n if n in MOODS else 'neutral'

def state_at(keys,t,base=None,blink=True,seed='',performance=False):
    """Interpolated numeric expression strength, blink/gaze; discrete authored emotion and viseme."""
    base=base or 'neutral';state={'emotion':mood(base),'strength':1.,'gaze':0.,'blink':0.,'viseme':'a' if base=='talk' else 'rest'}
    for k in ('emotion','viseme','strength','gaze','blink','face_asset'):
        pairs=[(float(x['at']),x[k]) for x in keys if k in x]
        before=[x for x in pairs if x[0]<=t+1e-9]; after=[x for x in pairs if x[0]>t+1e-9]
        if before:
            a,v=before[-1];state[k]=v
            if k in ('strength','gaze','blink') and after:
                b,w=after[0];u=(t-a)/(b-a);state[k]=v+(w-v)*u
    if blink and not any('blink' in x for x in keys):
        offset=int(hashlib.sha256(seed.encode()).hexdigest()[:8],16)%160/100.; p=(t+offset)%3.7
        state['blink']=max(0,1-abs(p-2.8)/.11)
    if performance:
        # A talk cue is explicit performance, not a claim that narration belongs to this actor.
        if base=='talk' and not any('viseme' in x for x in keys):
            state['viseme']=('m','a','e','o','a','m')[int(t*10)%6]
        if not any('gaze' in x for x in keys) and state['emotion'] not in ('sleep','blank'):
            offset=int(hashlib.sha256(seed.encode()).hexdigest()[:8],16)%100/100.
            state['gaze']=round(.8*math.sin((t+offset)*2.1))
    if state['emotion']=='sleep':state['blink']=1.
    return {'emotion':mood(state['emotion']),'strength':round(4*state['strength']),'gaze':max(-1,min(1,round(state['gaze']))),'blink':max(0,min(2,round(2*state['blink']))),'viseme':state['viseme'],**({'face_asset':state['face_asset']} if state.get('face_asset') not in (None,'auto') else {})}

def validate_keys(keys,duration,portrait=None):
    if not isinstance(keys,list):raise ValueError('facial keys must be a list')
    last=-1
    for k in keys:
        if not isinstance(k,dict) or set(k)-{'at','emotion','strength','gaze','blink','viseme','face_asset'} or len(k)<2:raise ValueError('Invalid facial key')
        t=k.get('at'); num=lambda x:isinstance(x,(float,int)) and not isinstance(x,bool) and math.isfinite(x)
        if not num(t) or not last<t<=duration+1e-8:raise ValueError('Facial keys must be ordered unique times inside shot')
        last=t
        if 'emotion' in k and k['emotion'] not in MOODS:raise ValueError('Unknown emotion')
        if 'viseme' in k and k['viseme'] not in VISEMES:raise ValueError('Unknown viseme')
        if 'face_asset' in k:
            v=k['face_asset']
            if not isinstance(v,str) or not isinstance(portrait,dict) or portrait.get('schema')!='portrait-composition/v2' or (v!='auto' and v not in portrait['artwork']):raise ValueError('Face asset must be prepared in the managed portrait identity')
        for f,lo,hi in [('strength',0,1),('gaze',-1,1),('blink',0,1)]:
            if f in k and (not num(k[f]) or not lo<=k[f]<=hi):raise ValueError(f'Invalid {f}')

def paths(s,portrait=None):
    if isinstance(portrait,dict) and portrait.get('schema')=='portrait-composition/v2':
        from character_engine.portrait_collection import layer_paths
        return layer_paths(s,portrait)
    if 'face_asset' in s:raise ValueError('Explicit HD face requires a prepared collection portrait')
    return (f'faces/eyes_{s["emotion"]}_{s["strength"]}_{s["gaze"]+1}_{s["blink"]}.png',f'faces/mouth_{s["emotion"]}_{s["strength"]}.png' if s['viseme']=='rest' else f'faces/viseme_{s["viseme"]}.png')

def generate(folder,design,states=None):
    from PIL import Image, ImageDraw, ImageColor
    folder.mkdir(parents=True,exist_ok=True)
    unknown=set(design)-{'ink','iris','eye_spacing','eye_size','mouth_width','brows','lashes','freckles','auto_blink','ink_style'}
    if unknown:raise ValueError(f'Unknown face design keys: {unknown}')
    if design.get('ink_style','layered') not in ('layered','classic'):raise ValueError('Unknown facial ink style')
    classic=design.get('ink_style')=='classic'
    ink=ImageColor.getrgb(design.get('ink','#291d20'));iris=ImageColor.getrgb(design.get('iris','#553627'))
    spacing=design.get('eye_spacing',1);size=design.get('eye_size',1);mouth=design.get('mouth_width',1)
    for x in (spacing,size,mouth):
        if not isinstance(x,(int,float)) or isinstance(x,bool) or not .7<=x<=1.3:raise ValueError('Face proportions must be .7..1.3')
    for k in ('brows','lashes','freckles','auto_blink'):
        if k in design and not isinstance(design[k],bool):raise ValueError(f'{k} must be boolean')
    # Face UV decal uses center of texture. Supersampling keeps curved edges clean.
    S=384
    def canvas():
        im=Image.new('RGBA',(S,S));return im,ImageDraw.Draw(im)
    def eyes(em,strength,gaze,blink):
        im,d=canvas();brow,opened,_=MOODS[em];f=strength/4;brow*=f;opened*=f
        if em=='blank':return im
        for side in (-1,1):
            cx=192+side*55*spacing;cy=146;rx=20*size;ry=max(2,28*size*(1+opened*.5)*(1-blink*.49));
            if blink==2 or em=='sleep':d.line((cx-rx,cy,cx+rx,cy),fill=ink,width=6)
            else:
                d.ellipse((cx-rx+(gaze*rx*.22 if classic else 0),cy-ry,cx+rx+(gaze*rx*.22 if classic else 0),cy+ry),fill=ink)
                if ry>8 and not classic:
                    pr=min(rx*.52,ry*.60);px=cx+gaze*rx*.3;d.ellipse((px-pr,cy-pr,px+pr,cy+pr),fill=iris);d.ellipse((px-pr*.55,cy-pr*.55,px+pr*.55,cy+pr*.55),fill=(22,17,18));d.ellipse((px-pr*.5,cy-pr*.75,px-pr*.05,cy-pr*.3),fill='white')
            if design.get('brows',True):
                y=cy-ry-14;d.line((cx-rx,y+side*brow*12,cx+rx,y-side*brow*12),fill=ink,width=6)
            if design.get('lashes',False) and blink!=2:d.line((cx+side*rx*.7,cy-ry*.7,cx+side*(rx+8),cy-ry-5),fill=ink,width=4)
            if em=='cry' and strength:
                d.rounded_rectangle((cx-7,cy+ry+5,cx+7,cy+ry+48*f),radius=6,fill=(69,170,238,210))
            if design.get('freckles'):
                for j in range(3):d.ellipse((cx-14+j*10,191+(j%2)*5,cx-10+j*10,195+(j%2)*5),fill=(133,75,51,180))
        return im
    def lips(em,strength,viseme='rest'):
        im,d=canvas();_,_,curve=MOODS[em];curve*=strength/4;cx,cy=192,238;w=47*mouth
        if em=='blank':return im
        if viseme!='rest' or em=='shock':
            sizes={'a':(31,27),'e':(40,12),'o':(22,28),'u':(15,22),'m':(30,3),'f':(33,9),'l':(25,18),'rest':(26,30)};rx,ry=sizes[viseme];rx*=mouth
            d.ellipse((cx-rx,cy-ry,cx+rx,cy+ry),fill=ink)
            if ry>10:d.ellipse((cx-rx*.56,cy+ry*.18,cx+rx*.56,cy+ry*.78),fill=(195,82,94))
            if viseme in ('e','f','l'):d.rounded_rectangle((cx-rx*.7,cy-ry*.65,cx+rx*.7,cy-ry*.14),radius=2,fill='white')
        elif curve>.55:
            d.arc((cx-w,cy-27,cx+w,cy+22),0,180,fill=ink,width=7)
        elif curve<-.15:d.arc((cx-w*.7,cy-7,cx+w*.7,cy+32),180,360,fill=ink,width=7)
        elif curve>.05:d.arc((cx-w*.8,cy-25,cx+w*.8,cy+19),0,180,fill=ink,width=6)
        else:d.line((cx-w*.55,cy,cx+w*.55,cy),fill=ink,width=6)
        return im
    if states is None:
        states=[dict(emotion=em,strength=strength,gaze=gaze,blink=blink,viseme='rest') for em in MOODS for strength in STRENGTH for gaze in (-1,0,1) for blink in range(3)]
        states += [dict(emotion='neutral',strength=4,gaze=0,blink=0,viseme=v) for v in VISEMES[1:]]
    drawn=set()
    for state in states:
        em,strength,gaze,blink,v=(state[k] for k in ('emotion','strength','gaze','blink','viseme'))
        e,m=map(lambda x:folder/x.split('/')[-1],paths(state))
        if e not in drawn:eyes(em,strength,gaze,blink).save(e,compress_level=3);drawn.add(e)
        if m not in drawn:lips(em,strength).save(m,compress_level=3) if v=='rest' else lips('neutral',4,v).save(m,compress_level=3);drawn.add(m)
    return Image.alpha_composite(eyes('neutral',4,0,0),lips('neutral',4))


def estimate_visemes(words,duration):
    """Approximate English spelling-based mouth timing from reviewed word intervals.
    Never infer which character is speaking. Input must be isolated dialogue for one actor.
    This is not phonetic forced alignment and requires visual review.
    """
    import re
    keys={};last=0.
    for row in words:
        if not isinstance(row,dict) or set(row)!={'word','start','end'}:raise ValueError('Each word needs word/start/end')
        w,a,b=row['word'],row['start'],row['end']
        if not isinstance(w,str) or not all(isinstance(x,(int,float)) and not isinstance(x,bool) and math.isfinite(x) for x in (a,b)) or not last<=a<b<=duration:raise ValueError('Invalid word timing')
        last=b;spelling=re.sub('[^a-z]','',w.lower());seq=[]
        for ch in spelling:
            v= 'm' if ch in 'mbp' else 'f' if ch in 'fv' else 'a' if ch in 'ah' else 'e' if ch in 'eiy' else 'o' if ch=='o' else 'u' if ch in 'uw' else 'l' if ch in 'ltnd' else 'rest'
            if not seq or seq[-1]!=v:seq.append(v)
        if not seq:continue
        # Keep mouth shapes >= ~two frames where feasible; avoid impossible subframe chatter.
        count=min(len(seq),max(1,int((b-a)*15)));seq=[seq[min(len(seq)-1,int(i*len(seq)/count))] for i in range(count)]
        for j,v in enumerate(seq):keys[a+(b-a)*j/count]=v
        keys[b]='rest'
    return [{'at':t,'viseme':v} for t,v in sorted(keys.items())]
