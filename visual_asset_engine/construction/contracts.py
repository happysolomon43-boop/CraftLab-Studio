"""Shared evidence, construction and review vocabulary. Standard library only."""
from pathlib import Path
import hashlib,json,math,re,os

STAGES=('structure','detail','surface','performance','final')
ID=re.compile(r'[a-z][a-z0-9_]{0,62}\Z')
PURPOSES=('still','animation','game','print','fit')
DOMAINS=('architecture','environment','object','character','surface','existing')

def require(ok,msg):
    if not ok: raise ValueError(msg)

def fields(x,required,optional=(),label='record'):
    require(isinstance(x,dict),f'{label}: expected object')
    require(set(required)<=set(x)<=set(required)|set(optional),f'{label}: missing {sorted(set(required)-set(x))}; unknown {sorted(set(x)-set(required)-set(optional))}')
    return x

def ident(x):
    require(isinstance(x,str) and ID.fullmatch(x),f'Invalid identifier: {x!r}');return x

def text(x,label='text'):
    require(isinstance(x,str) and bool(x.strip()) and len(x)<=32768,f'{label}: nonempty text required');return x

def num(x,lo=-1e6,hi=1e6):
    require(type(x) in (int,float) and math.isfinite(x) and lo<=x<=hi,f'Number outside {lo}..{hi}: {x!r}');return float(x)

def vec(x,n=3,lo=-1e6,hi=1e6):
    require(isinstance(x,list) and len(x)==n,f'Expected {n} coordinates');return [num(a,lo,hi) for a in x]

def rows(x,label,limit=4096):
    require(isinstance(x,list) and len(x)<=limit,f'{label}: invalid array');d={}
    for a in x:
        require(isinstance(a,dict),f'{label}: invalid row');k=ident(a.get('id'));require(k not in d,f'{label}: duplicate {k}');d[k]=a
    return d

def rel(root,name):
    text(name,'path');require(not any(c in name for c in '\\:?#') and not name.startswith('/') and all(p not in ('','.','..') for p in name.split('/')),f'Unsafe path {name!r}')
    p=Path(root)
    for part in name.split('/'):
        p=p/part;require(not p.is_symlink(),f'Symlink refused: {name}')
    return p

def file(root,name):
    p=rel(root,name);require(p.is_file() and p.stat().st_size>0,f'Missing/empty file: {name}');return p

def sha(p):
    h=hashlib.sha256()
    with Path(p).open('rb') as f:
        for b in iter(lambda:f.read(1024*1024),b''):h.update(b)
    return h.hexdigest()

def canonical(x):return hashlib.sha256(json.dumps(x,sort_keys=True,ensure_ascii=False,separators=(',',':'),allow_nan=False).encode()).hexdigest()

def read(p):return json.loads(Path(p).read_text(encoding='utf-8-sig'),parse_constant=lambda x: (_ for _ in ()).throw(ValueError(f'Nonfinite JSON {x}')))

def write(p,x):
    p=Path(p);p.parent.mkdir(parents=True,exist_ok=True);tmp=p.with_name('.'+p.name+'.tmp')
    with tmp.open('x',encoding='utf8') as f:json.dump(x,f,indent=2,ensure_ascii=False,allow_nan=False);f.write('\n')
    os.replace(tmp,p)

def fingerprint(root,names):return {n:sha(file(root,n)) for n in sorted(set(names))}
