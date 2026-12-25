"""Small, strict JSON contracts. No generated code, implicit permissions or approvals."""
import hashlib,json,math,re


def need(ok,message):
    if not ok: raise ValueError('Cinematic Atelier: '+message)


def fields(value,required=(),optional=(),label='record'):
    need(isinstance(value,dict),label+' must be an object')
    need(set(required)<=set(value)<=set(required)|set(optional),label+' missing or unknown fields: '+str(sorted((set(required)-set(value))|(set(value)-set(required)-set(optional)))))
    return value


def text(value,label='text',limit=4000):
    need(isinstance(value,str) and bool(value.strip()) and len(value)<=limit,label+' must be nonempty bounded text')
    return value


def ident(value,label='identifier'):
    need(isinstance(value,str) and re.fullmatch(r'[a-z][a-z0-9_]{0,63}',value) is not None,label+' invalid')
    return value


def integer(value,lo,hi,label):
    need(type(value) is int and lo<=value<=hi,label+' outside integer range')
    return value


def number(value,lo,hi,label):
    need(type(value) in (int,float) and math.isfinite(value) and lo<=value<=hi,label+' outside numeric range')
    return value


def array(value,limit=512,label='array'):
    need(isinstance(value,list) and len(value)<=limit,label+' invalid or too long')
    return value


def token(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':'),ensure_ascii=False,allow_nan=False).encode()).hexdigest()


def clock_check(clock):
    from studio_core.types import parse_fps
    fields(clock,('fps','total_frames','segments'),label='clock')
    fps_val=parse_fps(clock['fps'])
    integer(clock['total_frames'],1,math.ceil(fps_val.to_float()*3600),'total frames')
    last=0;ids=set()
    for row in array(clock['segments'],512,'segments'):
        fields(row,('shot_id','start_frame','end_frame'),label='segment')
        need(type(row['shot_id']) in (str,int) and row['shot_id'] not in ids,'duplicate or invalid segment ID');ids.add(row['shot_id'])
        integer(row['start_frame'],0,clock['total_frames'],'segment start');integer(row['end_frame'],1,clock['total_frames'],'segment end')
        need(row['start_frame']==last<row['end_frame'],'noncontiguous segment clock');last=row['end_frame']
    need(last==clock['total_frames'],'incomplete clock')
    return clock
