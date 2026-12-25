"""Bounded declarative input contracts. No executable artwork or remote paths."""
import math
import re
from reference_engine.common import identifier

MAX_PIXELS=16_777_216
MAX_INPUT_BYTES=48_000_000
MAX_LAYERS=256

def require(ok, message):
    if not ok: raise ValueError(message)

def fields(value, required, optional=(), label='object'):
    require(isinstance(value,dict), f'{label}: expected object')
    require(set(required)<=set(value) and not set(value)-set(required)-set(optional), f'{label}: missing or unknown fields')
    return value

def integer(v, lo, hi, label):
    require(type(v) is int and lo<=v<=hi, f'{label}: expected integer {lo}..{hi}')
    return v

def number(v, lo, hi, label):
    require(type(v) in (int,float) and math.isfinite(v) and lo<=v<=hi, f'{label}: expected finite number {lo}..{hi}')
    return v

def text(v,label,limit=4096):
    require(isinstance(v,str) and v.strip() and len(v)<=limit and all(ord(c)>=32 or c=='\n' for c in v), f'{label}: invalid text')
    return v

def color(v):
    require(isinstance(v,str) and re.fullmatch(r'#[0-9a-fA-F]{6}(?:[0-9a-fA-F]{2})?',v), 'Use #RRGGBB or #RRGGBBAA colors')
    return tuple(bytes.fromhex(v[1:])) + ((255,) if len(v)==7 else ())

def vector(v,n,lo,hi,label):
    require(isinstance(v,list) and len(v)==n, f'{label}: expected {n} values')
    return [number(x,lo,hi,label) for x in v]

def size(v):
    require(isinstance(v,list) and len(v)==2,'Canvas requires [width,height]')
    w,h=[integer(x,16,4096,'canvas dimension') for x in v]
    require(w*h<=MAX_PIXELS,'Canvas exceeds pixel budget');return w,h

def rect(v,w,h,label='bounds'):
    require(isinstance(v,list) and len(v)==4,f'{label}: expected [x,y,width,height]')
    x,y,a,b=[integer(x,0,4096,label) for x in v]
    require(a>0 and b>0 and x+a<=w and y+b<=h,f'{label}: outside canvas or empty')
    return x,y,a,b

def points(v,w,h,minimum=2):
    require(isinstance(v,list) and minimum<=len(v)<=512,'Invalid path point count')
    return [tuple(vector(p,2,0,max(w,h),'point')) for p in v if _point(p,w,h)]

def _point(p,w,h):
    require(isinstance(p,list) and len(p)==2 and number(p[0],0,w-1,'point x')>=0 and number(p[1],0,h-1,'point y')>=0,'Point outside canvas')
    return True

FONT_NAMES={'fredoka':'Fredoka-var.ttf','montserrat_800':'Montserrat-800.ttf','montserrat_900':'Montserrat-900.ttf'}

def resource_spec(spec):
    fields(spec,('kind','license','source','author'),('path','studio_font','photograph','revision'),'resource')
    require(spec['kind'] in ('font','image'),'Resource kind must be font or image')
    for key in ('license','source','author'):text(spec[key],key,1024)
    require(sum(k in spec for k in ('path','studio_font','photograph'))==1,'Choose local path, bundled font or registered photograph')
    require(('revision' in spec)==('photograph' in spec),'Photograph requires its exact revision')
    if 'photograph' in spec:
        require(spec['kind']=='image','Photograph must be an image resource');identifier(spec['photograph']);require(isinstance(spec['revision'],str) and re.fullmatch(r'[0-9a-f]{64}',spec['revision']),'Invalid photograph revision');return spec
    if 'studio_font' in spec:require(spec['kind']=='font' and spec['studio_font'] in FONT_NAMES,'Unknown bundled font')
    else:text(spec['path'],'resource path',1024)
    return spec
