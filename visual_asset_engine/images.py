"""Local immutable visual reference intake. No implicit semantic recognition or network use."""
import shutil,tempfile
from pathlib import Path
from PIL import Image,ImageOps,ImageDraw
import numpy as np
import cv2
from reference_engine.common import ROOT,identifier,digest,read,write,run
LIB=ROOT/'assets'/'visual_references'
VIEWS={'front','back','left','right','top','bottom','detail','unknown'}

def need(ok,msg):
    if not ok: raise ValueError(msg)

def local(root,name):
    need(isinstance(name,str) and name.strip(),'Expected a local file path')
    p=(Path(root)/name).resolve(strict=True);need(p.is_file(),'Not a file: '+str(p));return p

def load_image(path):
    with Image.open(path) as im:
        need(im.format in ('PNG','JPEG','WEBP'),'Only PNG, JPEG and WebP images supported')
        need(getattr(im,'n_frames',1)==1,'Animated reference image unsupported')
        need(1<=im.width<=8192 and 1<=im.height<=8192 and im.width*im.height<=40_000_000,'Image exceeds 8192 px / 40 MP budget')
        return ImageOps.exif_transpose(im).convert('RGBA')

def palette(im):
    a=np.asarray(im.convert('RGBA'));a=a[a[:,:,3]>127][:,:3];need(len(a)>0,'No visible pixels')
    a=a[::max(1,len(a)//50000)]; q=(a//16).astype(np.int32);keys=q[:,0]*256+q[:,1]*16+q[:,2];u,n=np.unique(keys,return_counts=True);order=np.argsort(-n,kind='stable')[:8]
    return [{'color':'#%02x%02x%02x'%tuple(np.round(a[keys==u[i]].mean(axis=0)).astype(int)), 'fraction':float(n[i]/len(a))} for i in order]

def region(im,quad,size,mask=None):
    # Pixel coordinates after EXIF transpose. Clockwise top-left, top-right, bottom-right, bottom-left.
    q=np.asarray(quad,dtype=float);need(q.shape==(4,2) and np.isfinite(q).all(),'Need 4 finite image points')
    w,h=im.size;need((q>=0).all() and (q[:,0]<w).all() and (q[:,1]<h).all(),'Quad outside image')
    edges=np.roll(q,-1,axis=0)-q; nxt=np.roll(edges,-1,axis=0); cross=edges[:,0]*nxt[:,1]-edges[:,1]*nxt[:,0]
    need(min(cross)>1e-5 and cv2.contourArea(q.astype('float32'))>=4,'Quad must be convex clockwise in image coordinates')
    need(isinstance(size,(list,tuple)) and len(size)==2 and all(type(x)==int and 2<=x<=4096 for x in size),'Region output size must be 2..4096 px')
    a=np.array(im)
    if mask is not None:
        need(mask.size==im.size,'Mask dimensions must match EXIF-normalized reference');a[:,:,3]=np.minimum(a[:,:,3],np.asarray(mask.convert('L')))
    x,y=size;M=cv2.getPerspectiveTransform(q.astype('float32'),np.array([[0,0],[x-1,0],[x-1,y-1],[0,y-1]],np.float32))
    # Premultiplied alpha avoids background color bleeding along the mask edge.
    f=a.astype(np.float32)/255;f[:,:,:3]*=f[:,:,3:4];b=cv2.warpPerspective(f,M,(x,y),flags=cv2.INTER_LINEAR,borderMode=cv2.BORDER_CONSTANT);b[:,:,:3]=np.divide(b[:,:,:3],b[:,:,3:4],out=np.zeros_like(b[:,:,:3]),where=b[:,:,3:4]>1e-6)
    return Image.fromarray(np.uint8(np.clip(b,0,1)*255+.5),'RGBA')

def register(recipe):
    p=Path(recipe).resolve(strict=True);r=read(p);name=identifier(r['name']);need(set(r)<={'name','description','license','source','images'},'Unknown reference recipe field');need(all(isinstance(r.get(k),str) and r[k].strip() for k in ('license','source')),'Record license and source (including user-owned/authorized)');items=r['images'];need(isinstance(items,list) and 1<=len(items)<=64,'Provide 1..64 images');LIB.mkdir(parents=True,exist_ok=True);dst=LIB/name;need(not dst.exists(),'Reference set exists; use a new version')
    with tempfile.TemporaryDirectory(dir=LIB) as t:
        stage=Path(t)/name;stage.mkdir();rows=[];seen=set()
        for item in items:
            need(set(item)<={'id','file','view','notes'},'Unknown image field');i=identifier(item['id']);need(i not in seen,'Duplicate image ID');seen.add(i);view=item.get('view','unknown');need(view in VIEWS,'Invalid view');src=local(p.parent,item['file']);im=load_image(src);original='original_'+i+src.suffix.lower();shutil.copyfile(src,stage/original);normalized='normalized_'+i+'.png';im.save(stage/normalized);rows.append({'id':i,'view':view,'original':original,'normalized':normalized,'original_sha256':digest(stage/original),'normalized_sha256':digest(stage/normalized),'size':list(im.size),'notes':item.get('notes',''),'palette':palette(im)})
        write(stage/'manifest.json',{'schema':'visual-reference/v1','name':name,'description':r.get('description',''),'license':r['license'],'source':r['source'],'images':rows});stage.rename(dst)
    return dst

def get(name):
    d=LIB/identifier(name);m=read(d/'manifest.json');need(m['schema']=='visual-reference/v1' and m['name']==name,'Invalid reference manifest')
    for row in m['images']:
        for k in ('original','normalized'):
            f=d/row[k];need(f.parent==d and f.is_file() and digest(f)==row[k+'_sha256'],'Reference image changed or missing')
    return d,m

def image(name,id):
    d,m=get(name);rows=[r for r in m['images'] if r['id']==id];need(len(rows)==1,'Unknown image ID');return load_image(d/rows[0]['normalized']),rows[0]

def sheet(name,out):
    d,m=get(name); n=len(m['images']);cols=min(n,4);canvas=Image.new('RGB',(cols*300,((n+cols-1)//cols)*345),'#eeeeee');dr=ImageDraw.Draw(canvas)
    for i,r in enumerate(m['images']):
        im=load_image(d/r['normalized']);im.thumbnail((288,300));x=(i%cols)*300;y=(i//cols)*345;canvas.paste(im,(x+(300-im.width)//2,y),im);dr.text((x+6,y+302),f"{r['id']} / {r['view']}",fill='black');
        for j,c in enumerate(r['palette'][:8]):dr.rectangle((x+6+j*35,y+320,x+37+j*35,y+335),fill=c['color'])
    out=Path(out);out.parent.mkdir(parents=True,exist_ok=True);canvas.save(out);return out

def capture(video,frame,out):
    need(type(frame)==int and frame>=0,'Frame must be a nonnegative decoded frame index');out=Path(out).resolve();need(out.suffix.lower()=='.png' and not out.exists(),'Choose an unused PNG output');out.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent) as t:
        tmp=Path(t)/'frame.png';run(['ffmpeg','-v','error','-nostdin','-i',Path(video).resolve(strict=True),'-map','0:v:0','-vf',f'select=eq(n\\,{frame})','-frames:v','1','-threads','1',tmp]);need(tmp.is_file(),'Frame does not exist');load_image(tmp);tmp.rename(out)
    return out
