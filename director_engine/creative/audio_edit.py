"""Sample-addressed supplementary audio edits, leaving narration timing untouched."""
from pathlib import Path
import wave
import numpy as np
from reference_engine.common import ROOT,digest
from studio_core.types import need, fields, text, ident, integer, number, array, token, clock_check
SR=48000


def assets():
    return {p.stem:p for p in sorted((ROOT/'assets/sfx').glob('*.wav')) if p.is_file()}


def compile_bridges(score,ctx):
    from fractions import Fraction
    from studio_core.types import parse_fps
    rows=array(score.get('audio_bridges',[]),128,'audio bridges');need(not rows or ctx['mode']!='reference','reference soundtrack cannot be redesigned')
    fps_frac=parse_fps(ctx['clock']['fps']).as_fraction()
    n=round(Fraction(ctx['clock']['total_frames']*SR,1)/fps_frac);out=[];catalog=assets()
    for t in rows:
        fields(t,('asset','start_sample','source_start_sample','samples','gain','fade_in','fade_out','reason'),('pan',),label='audio bridge');text(t['reason']);m=next((m for m in ctx.get('editorial_media',[]) if m['id']==t['asset'] and m['kind']=='audio'),None);need(m is not None or t['asset'] in catalog,'unknown audio bridge asset');a=integer(t['start_sample'],0,n-1,'bridge start');length=integer(t['samples'],1,n-a,'bridge length');offset=integer(t['source_start_sample'],0,SR*3600,'bridge source start');number(t['gain'],0,1,'bridge gain');i=integer(t['fade_in'],0,length,'fade in samples');j=integer(t['fade_out'],0,length,'fade out samples');need(i+j<=length,'audio fades overlap')
        if 'pan' in t:number(t['pan'],-1,1,'bridge pan')
        if m:count=m['samples'];h=m['sha256']
        else:
            p=catalog[t['asset']]
            with wave.open(str(p),'rb') as w:count=(w.getnframes()*SR)//w.getframerate()
            h=digest(p)
        need(offset+length<=count,'bridge exceeds real source samples');out.append({**t,'asset_sha256':h,**({'media':m} if m else {})})
    need(sum(x['samples'] for x in out)<=SR*3600*2,'audio edit sample budget exceeded')
    return out


def mix(rows,n,load,project=None):
    out=np.zeros((n,2),np.float32);catalog=assets()
    for t in rows:
        if 'media' in t:
            from .media import file
            need(project is not None,'registered audio requires a project');p=file(project,t['media'])
            with wave.open(str(p),'rb') as w:
                need(w.getframerate()==SR and w.getnchannels()==2 and w.getsampwidth()==2,'registered audio format changed');w.setpos(t['source_start_sample']);raw=w.readframes(t['samples'])
            x=np.frombuffer(raw,dtype='<i2').reshape(-1,2).astype(np.float32)/32768
        else:
            p=catalog[t['asset']];need(digest(p)==t['asset_sha256'],'audio bridge asset changed');src=load(str(p));s=t['source_start_sample'];x=np.repeat(src[s:s+t['samples'],None],2,axis=1)
        a=t['start_sample'];z=a+t['samples'];need(0<=a<z<=n and len(x)==t['samples'],'bridge exceeds source or mix clock');x=x.copy()*t['gain'];i=t['fade_in'];j=t['fade_out'];pan=t.get('pan',0);x[:,0]*=min(1,1-pan);x[:,1]*=min(1,1+pan)
        if i:x[:i]*=np.linspace(0,1,i)[:,None] if i>1 else 0
        if j:x[-j:]*=np.linspace(1,0,j)[:,None] if j>1 else 0
        out[a:z]+=x
    return out
