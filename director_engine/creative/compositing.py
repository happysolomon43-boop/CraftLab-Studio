"""Bounded, frame-addressed compositing on actual rendered images.

Two adjacent shot windows are stretched onto one fixed editorial interval. This
uses real moving pictures from both sides, not fictitious render handles. The
source-to-output mapping is explicit and does not resimulate motion or audio.
"""
import math
import subprocess
import tempfile
from pathlib import Path
import cv2
import numpy as np
from scipy.spatial import Delaunay, QhullError
from studio_core.types import need, integer, number, fields, text, array

OVERLAPS={'dissolve','wipe_left','wipe_right','wipe_up','wipe_down','wipe_radial','morph'}


def mesh(points):
    """Corresponding normalized image points, with fixed boundary corners."""
    array(points,24,'morph landmarks'); need(len(points)>=1,'morph requires reviewed correspondence')
    a=[[0,0],[1,0],[1,1],[0,1]]; b=[p[:] for p in a]
    for p in points:
        fields(p,('from','to'),label='morph landmark')
        for k,target in [('from',a),('to',b)]:
            need(isinstance(p[k],list) and len(p[k])==2,'morph point must be XY');target.append([number(v,.001,.999,'morph coordinate') for v in p[k]])
    a=np.asarray(a,dtype=float);b=np.asarray(b,dtype=float)
    for x in (a,b):
        distances=np.linalg.norm(x[:,None]-x[None,:],axis=2)+np.eye(len(x));need(distances.min()>.0001,'duplicate morph points')
    try: tris=Delaunay((a+b)/2).simplices
    except QhullError as e: raise ValueError('Degenerate morph landmarks') from e
    def det(x):return (x[1,0]-x[0,0])*(x[2,1]-x[0,1])-(x[1,1]-x[0,1])*(x[2,0]-x[0,0])
    for tri in tris:
        v0,v1,vm=det(a[tri]),det(b[tri]),det((a[tri]+b[tri])/2)
        # Signed triangle area is quadratic in time. Reject any interior fold.
        q=2*(v0+v1-2*vm);r=v1-v0-q;values=[v0,v1]
        if abs(q)>1e-12 and 0< -r/(2*q)<1:
            t=-r/(2*q);values.append(q*t*t+r*t+v0)
        need(min(values)>1e-7 or max(values)<-1e-7,'morph correspondence folds or collapses')
    return a,b,tris


def morph(a,b,t,geometry):
    if t==0:return a.copy()
    if t==1:return b.copy()
    h,w=a.shape[:2];p,q,tris=geometry;scale=np.array([w-1,h-1]);p=p*scale;q=q*scale;m=p*(1-t)+q*t
    ax=np.zeros((h,w),np.float32);ay=ax.copy();bx=ax.copy();by=ax.copy();covered=np.zeros((h,w),bool)
    for tri in tris:
        s=m[tri];x0=max(0,int(np.floor(s[:,0].min())));x1=min(w,int(np.ceil(s[:,0].max()))+1);y0=max(0,int(np.floor(s[:,1].min())));y1=min(h,int(np.ceil(s[:,1].max()))+1)
        yy,xx=np.mgrid[y0:y1,x0:x1];uv=np.linalg.solve(np.stack((s[1]-s[0],s[2]-s[0]),axis=1),np.stack((xx-s[0,0],yy-s[0,1])).reshape(2,-1)).reshape(2,*xx.shape)
        u,v=uv;mask=(u>=-1e-5)&(v>=-1e-5)&(u+v<=1+1e-5)
        for source,mx,my in ((p,ax,ay),(q,bx,by)):
            x=source[tri];xy=x[0]+u[...,None]*(x[1]-x[0])+v[...,None]*(x[2]-x[0]);mx[y0:y1,x0:x1][mask]=xy[...,0][mask];my[y0:y1,x0:x1][mask]=xy[...,1][mask]
        covered[y0:y1,x0:x1]|=mask
    need(covered.all(),'morph mesh left an uncovered pixel')
    aa=cv2.remap(a,ax,ay,cv2.INTER_LINEAR,borderMode=cv2.BORDER_REPLICATE);bb=cv2.remap(b,bx,by,cv2.INTER_LINEAR,borderMode=cv2.BORDER_REPLICATE)
    return cv2.addWeighted(aa,1-t,bb,t,0)


def composite(a,b,t,kind,geometry=None):
    if t<=0:return a.copy()
    if t>=1:return b.copy()
    if kind=='dissolve':return cv2.addWeighted(a,1-t,b,t,0)
    if kind=='morph':return morph(a,b,t,geometry)
    h,w=a.shape[:2];out=a.copy()
    if kind=='wipe_left':out[:,:round(w*t)]=b[:,:round(w*t)]
    elif kind=='wipe_right':out[:,w-round(w*t):]=b[:,w-round(w*t):]
    elif kind=='wipe_up':out[:round(h*t)]=b[:round(h*t)]
    elif kind=='wipe_down':out[h-round(h*t):]=b[h-round(h*t):]
    elif kind=='wipe_radial':
        y,x=np.ogrid[:h,:w];mask=((x-(w-1)/2)**2+(y-(h-1)/2)**2)<=(t*math.hypot(w-1,h-1)/2)**2;out[mask]=b[mask]
    else:raise ValueError('Unknown compositor')
    return out


def window(t):
    return (t['start_frame'],t['end_frame']) if t['kind'] in ('retime','replace') else (t['frame']-t['out_frames'],t['frame']+t['in_frames'])


def check_retime(t,n):
    fields(t,('start_frame','end_frame','keys','reason','allow_retiming'),label='retime');a=integer(t['start_frame'],0,n-2,'retime start');z=integer(t['end_frame'],a+2,min(n,a+240),'retime end');text(t['reason']);need(t['allow_retiming'] is True,'retime requires explicit visual timing acknowledgement')
    keys=array(t['keys'],32,'retime keys');need(len(keys)>=2,'retime requires two keys');last=-1
    for k in keys:
        need(isinstance(k,list) and len(k)==2,'retime key is [output offset, source offset]');f=integer(k[0],0,z-a-1,'retime output');number(k[1],0,z-a-1,'retime source');need(f>last,'retime key output order');last=f
    need(keys[0][0]==0 and keys[-1][0]==z-a-1,'retime keys must cover whole interval')
    return {'kind':'retime',**t}


def samples(buf,x):
    # Deterministic nearest-frame temporal sampling. No optical-flow hallucination.
    return np.asarray(buf[min(len(buf)-1,max(0,int(math.floor(x+.5))))])


def render_window(buf,t,write,handles=None):
    n=len(buf);kind=t['kind']
    if kind=='replace':
        for f in handles['source']:write(f)
    elif kind=='retime':
        keys=t['keys'];src=np.interp(np.arange(n),[k[0] for k in keys],[k[1] for k in keys])
        for x in src:write(samples(buf,x))
    elif kind in OVERLAPS:
        a=t['out_frames'];b=t['in_frames'];geo=mesh(t['landmarks']) if kind=='morph' else None
        for i in range(n):
            p=i/(n-1)
            x,y=(handles['outgoing'][i],handles['incoming'][i]) if handles else (samples(buf[:a],p*(a-1)),samples(buf[a:],p*(b-1)))
            write(composite(x,y,p,kind,geo))
    else:
        a=t['out_frames'];col=0 if kind=='fade_black' else 255
        for i in range(n):
            p=i/(a-1) if i<a else 1-(i-a)/(n-a-1);write(cv2.addWeighted(buf[i],1-p,np.full_like(buf[i],col),p,0))


def encode(video,target,clock,edits,size,quality,project=None):
    """Sequential decode, disk-backed windows, bounded memory, audio stream copy."""
    w,h=size;fps=clock['fps'];n=clock['total_frames'];ordered=sorted(edits,key=lambda t:window(t)[0]);cursor=0
    for t in ordered:
        a,z=window(t);need(0<=cursor<=a<z<=n and z-a<=240,'invalid or overlapping edit window');cursor=z
    need(sum((window(t)[1]-window(t)[0])*w*h for t in ordered)<=1_000_000_000,'editorial pixel budget exceeded')
    cap=cv2.VideoCapture(str(video));need(cap.isOpened(),'cannot decode source for editorial composition')
    try:
        with tempfile.TemporaryFile() as log, tempfile.TemporaryDirectory(prefix='windows_',dir=Path(target).parent) as tmp:
            cmd=['ffmpeg','-v','error','-y','-f','rawvideo','-pix_fmt','bgr24','-s',f'{w}x{h}','-r',str(fps),'-i','-','-i',str(video),'-map','0:v:0','-map','1:a:0?','-c:a','copy','-c:v','libx264','-threads','2','-preset','fast','-crf','17' if quality=='preview' else '15','-pix_fmt','yuv420p','-movflags','+faststart',str(target)]
            proc=subprocess.Popen(cmd,stdin=subprocess.PIPE,stderr=log)
            def read_frame():
                ok,f=cap.read();need(ok and f.shape==(h,w,3),'incomplete or inconsistent decoded frames');return f
            def put(f):proc.stdin.write(np.ascontiguousarray(f).tobytes())
            try:
                pos=0
                for t in ordered:
                    a,z=window(t)
                    while pos<a:put(read_frame());pos+=1
                    path=Path(tmp)/'window.dat';buf=np.memmap(path,dtype=np.uint8,mode='w+',shape=(z-a,h,w,3))
                    for i in range(z-a):buf[i]=read_frame()
                    handles={};paths=[]
                    if t['kind']=='replace' or t.get('resample')=='handles':
                        need(project is not None,'registered handles require a project')
                        from .media import file as media_file
                        from reference_engine.common import run
                        from studio_core.types import need as check
                        for k in (('source',) if t['kind']=='replace' else ('outgoing','incoming')):
                            info=t[k];src=media_file(project,info);a0=info['start_frame'];raw=Path(tmp)/(k+'.raw')
                            # Scale uniformly to fit the canonical canvas; no aspect distortion.
                            vf=f'trim=start_frame={a0}:end_frame={a0+z-a},scale={w}:{h}:force_original_aspect_ratio=decrease,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1'
                            run(['ffmpeg','-v','error','-xerror','-y','-threads','1','-i',src,'-map','0:v:0','-vf',vf,'-an','-c:v','rawvideo','-threads','1','-pix_fmt','bgr24','-f','rawvideo',raw],capture_output=True)
                            check(raw.stat().st_size==(z-a)*w*h*3,'incomplete registered handle decode');handles[k]=np.memmap(raw,dtype=np.uint8,mode='r',shape=(z-a,h,w,3));paths.append(raw)
                        render_window(buf,t,put,handles)
                        handles.clear()
                        for raw in paths:raw.unlink()
                    else:render_window(buf,t,put)
                    del buf;path.unlink();pos=z
                while pos<n:put(read_frame());pos+=1
                need(not cap.read()[0],'source contains more frames than canonical clock');proc.stdin.close();rc=proc.wait();log.seek(0);need(rc==0,'editorial encoder failed: '+log.read().decode(errors='replace')[-2000:])
            finally:
                if proc.poll() is None:proc.kill();proc.wait()
                if not proc.stdin.closed:proc.stdin.close()
    finally:cap.release()
