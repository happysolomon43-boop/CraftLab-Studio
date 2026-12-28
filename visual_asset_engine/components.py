"""Build reviewed reference-derived accessory recipes and comparison evidence."""
from studio_core import extensions
import copy,tempfile
from pathlib import Path
import numpy as np
from PIL import Image,ImageColor
import cv2
from reference_engine.common import read,write,digest,identifier
lib=extensions.lazy('character_library')
from studio_core.obj_import import load_obj_mesh as convert
from . import images
need=images.need

def segment(path,rect,out):
    im=images.load_image(path);w,h=im.size;need(isinstance(rect,list) and len(rect)==4 and all(type(x)==int for x in rect),'Rectangle [x,y,w,h] must be integers');x,y,rw,rh=rect;need(x>0 and y>0 and rw>=2 and rh>=2 and x+rw<w and y+rh<h,'Rectangle must be strictly inside image with background border');a=np.asarray(im);m=np.zeros((h,w),np.uint8);cv2.setRNGSeed(17);cv2.grabCut(cv2.cvtColor(a,cv2.COLOR_RGBA2BGR),m,(x,y,rw,rh),np.zeros((1,65),float),np.zeros((1,65),float),5,cv2.GC_INIT_WITH_RECT);mask=np.where((m==cv2.GC_FGD)|(m==cv2.GC_PR_FGD),a[:,:,3],0).astype(np.uint8);need(mask.max()>0,'Segmentation found no foreground; supply a reviewed manual mask');out=Path(out);need(not out.exists() and out.suffix.lower()=='.png','Choose unused mask PNG');out.parent.mkdir(parents=True,exist_ok=True);Image.fromarray(mask).save(out);return out

def build(recipe,output):
    p=Path(recipe).resolve(strict=True);r=read(p);need(set(r)<={'reference_set','image','quad','mask','category','component','mode','size','notes'},'Unknown component recipe field');need(r['category'] in ('hair','clothing','accessory','identity'),'Invalid category');need(isinstance(r.get('notes'),str) and r['notes'].strip(),'Record evidence and approximations');im,row=images.image(r['reference_set'],r['image']);mask=images.load_image(images.local(p.parent,r['mask'])) if 'mask'in r else None;patch=images.region(im,r['quad'],r.get('size',[512,512]),mask);pal=images.palette(patch);item=copy.deepcopy(r['component']);need(set(item)<={'kind','from','id','mesh','geometry_asset','axes','part','color','offset','scale','name'},'Unknown component property');choices=sum(k in item for k in ('kind','from','mesh','geometry_asset'));need(choices==1,'Select procedural shape, donor, managed geometry or custom fitted OBJ');allowed=lib.HAIR if r['category']=='hair' else lib.CLOTH if r['category']=='clothing' else lib.ACCESS
    if 'kind'in item:need(item['kind'] in allowed,'Unsupported component kind')
    mode=r.get('mode','color');need(mode in ('color','texture'),'Choose color or texture');out=Path(output).resolve();need(not out.exists(),'Output workspace exists');out.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent) as t:
        d=Path(t)/'work';d.mkdir();patch.save(d/'reference_patch.png');item.setdefault('name','visual_component');identifier(item['name'])
        if 'mesh'in item:
            need(item.get('part') in lib.G.PARTS,'Custom mesh needs valid part');fp=images.local(p.parent,item['mesh']);g=convert(fp,axis_map=item.pop('axes','blender'));write(d/'mesh.json',g);item['mesh']='mesh.json'
        else:need('axes' not in item,'Axes only apply to OBJ mesh')
        if 'geometry_asset' in item:
            from physics_engine.assets import get as get_geometry
            get_geometry(item['geometry_asset']);need(mode=='color' and item.get('part') in lib.G.PARTS,'Managed rigid components require explicit part and colour mode')
        if mode=='color':item.setdefault('color',pal[0]['color'])
        else:
            # Texture is a reviewed orthographic patch, not a full unwrapping. Fill transparent pixels with chosen base.
            bg=Image.new('RGBA',patch.size,item.pop('color',pal[0]['color']));bg.alpha_composite(patch);bg.convert('RGB').save(d/'texture.png');item['texture']='texture.png';item['color']='#ffffff'
        key={'hair':'hair','clothing':'clothing','accessory':'accessories','identity':'identity_accessories'}[r['category']];write(d/'component.json',{key:[item]});write(d/'component_report.json',{'schema':1,'category':r['category'],'reference_set':r['reference_set'],'image':row['id'],'source_sha256':row['original_sha256'],'notes':r['notes'],'mode':mode,'palette':pal,'limits':'Agent selected shape and attachment. Texture patch is not a multi-view unwrap. Use paths relative to generated component workspace; review in Blender.'});d.rename(out)
    return out

def compare(a,b,out):
    # These must already be comparable crops; not full-image semantic similarity.
    ia=images.load_image(a);ib=images.load_image(b);aa=np.asarray(ia.resize((256,256),Image.Resampling.LANCZOS));bb=np.asarray(ib.resize((256,256),Image.Resampling.LANCZOS));mask=(aa[:,:,3]>127)&(bb[:,:,3]>127);need(mask.any(),'No overlapping visible pixels');A=cv2.cvtColor(aa[:,:,:3].astype(np.float32)/255,cv2.COLOR_RGB2LAB);B=cv2.cvtColor(bb[:,:,:3].astype(np.float32)/255,cv2.COLOR_RGB2LAB);dist=np.linalg.norm(A[mask]-B[mask],axis=1);r={'reference_sha256':digest(a),'candidate_sha256':digest(b),'mean_delta_e76':float(dist.mean()),'median_delta_e76':float(np.median(dist)),'p90_delta_e76':float(np.percentile(dist,90)),'visible_overlap_fraction':float(mask.mean()),'reference_palette':images.palette(ia),'candidate_palette':images.palette(ib),'limits':'Aligned crop colour comparison only. Lighting, view and scaling affect the result; not a shape/fit or similarity certificate.'};write(out,r);return r
