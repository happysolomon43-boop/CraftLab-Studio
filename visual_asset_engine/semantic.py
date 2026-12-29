"""Local semantic masks, bounded texture repair and observed-color material evidence."""
from pathlib import Path
import numpy as np
import cv2
from PIL import Image
from reference_engine.common import digest
from look_engine.color import srgb_to_linear


def decode(logits,classes,minimum=.6):
    a=np.asarray(logits,float)
    if a.ndim==4 and a.shape[0]==1:a=a[0]
    if not isinstance(classes,list) or any(not isinstance(c,str) or not c for c in classes) or a.ndim!=3 or max(a.shape[1:])>2048 or a.shape[0]!=len(classes) or not 2<=len(classes)<=256 or not np.isfinite(a).all() or not 0<minimum<=1 or len(set(classes))!=len(classes):raise ValueError('Invalid semantic logits/labels')
    z=np.exp(a-a.max(axis=0));p=z/z.sum(axis=0);labels=p.argmax(axis=0);conf=p.max(axis=0)
    return labels,conf


def segment(image,model,output,classes,selected,size=512,minimum=.6):
    if type(size) is not int or not 64<=size<=1024 or not isinstance(classes,list) or not selected or not set(selected)<=set(classes):raise ValueError('Invalid segmentation selection')
    output=Path(output)
    if output.exists() or output.suffix.lower()!='.png':raise ValueError('Choose unused PNG output')
    output.parent.mkdir(parents=True,exist_ok=True)
    with Image.open(image) as im:
        if max(im.size)>8192:raise ValueError('Image exceeds input limit')
        a=np.asarray(im.convert('RGB'))
    net=cv2.dnn.readNetFromONNX(str(model));net.setInput(cv2.dnn.blobFromImage(a,1/255,(size,size),swapRB=False));labels,conf=decode(net.forward(),classes,minimum)
    mask=(np.isin(labels,[classes.index(s) for s in selected])&(conf>=minimum)).astype(np.uint8)*255
    mask=cv2.resize(mask,(a.shape[1],a.shape[0]),interpolation=cv2.INTER_NEAREST)
    if not mask.any():raise ValueError('No confident selected pixels')
    Image.fromarray(np.dstack([a,mask])).save(output)
    return {'output':str(output),'image_sha256':digest(image),'model_sha256':digest(model),'coverage':float(np.mean(mask>0)),'selected':selected,'requires_review':True,'limits':'Model-specific class logits, no automatic geometry fitting.'}


def repair(image,output,mask_output,maximum_fraction=.05,radius=3,*,protected_mask=None,protected_regions=None):
    """Repair only small enclosed transparent defects, leaving exterior, large, and protected regions intact.

    Never inpaints protected unreadable text, signage, logos, or markings; reports them as
    ``epistemic_tag: "observed"`` with ``readability: "unreadable"``.
    """
    if not 0<maximum_fraction<=.2 or type(radius) is not int or not 1<=radius<=10:raise ValueError('Invalid repair bounds')
    output=Path(output);mask_output=Path(mask_output)
    if output.resolve()==mask_output.resolve() or any(p.exists() or p.suffix.lower()!='.png' for p in (output,mask_output)):raise ValueError('Choose distinct unused PNG outputs')
    for p in (output,mask_output):p.parent.mkdir(parents=True,exist_ok=True)
    with Image.open(image) as im:
        if max(im.size)>8192:raise ValueError('Image too large')
        a=np.array(im.convert('RGBA'))
    holes=(a[:,:,3]==0).astype(np.uint8);n,lab,stats,_=cv2.connectedComponentsWithStats(holes,8);mask=np.zeros_like(holes)
    h,w=holes.shape
    prot=np.zeros((h,w),dtype=bool)
    if protected_mask is not None:
        pm=np.asarray(protected_mask)
        if pm.shape!=(h,w):raise ValueError(f'protected_mask shape {pm.shape} does not match image ({h},{w})')
        prot|=pm>0
    sidecar=Path(image).with_name(Path(image).stem+'.protected.png')
    sidecar_meta=Path(image).with_name(Path(image).stem+'.protected.json')
    if sidecar.is_file():
        if not sidecar_meta.is_file():
            raise ValueError(f'Unbound protection mask {sidecar.name}: missing {sidecar_meta.name} source hash binding')
        from studio_core.io import read_json_strict
        meta=read_json_strict(sidecar_meta)
        if meta.get('source_sha256')!=digest(image):
            raise ValueError(f'Stale protection mask {sidecar.name}: source image SHA-256 mismatch')
        if meta.get('mask_sha256')!=digest(sidecar):
            raise ValueError(f'Tampered protection mask {sidecar.name}: mask SHA-256 mismatch')
        with Image.open(sidecar) as sm:
            saved=np.array(sm.convert('L'))
        if saved.shape!=(h,w):raise ValueError(f'Stale protection mask {sidecar.name}: size differs from the image')
        prot|=saved>0
    skipped_protected=[]
    for region in (protected_regions or ()):
        if not isinstance(region,dict):continue
        if 'bbox_xyxy' in region:
            x0,y0,x1,y1=[int(round(v)) for v in region['bbox_xyxy']]
            x0,y0=max(0,x0),max(0,y0);x1,y1=min(w,x1),min(h,y1)
            prot[y0:y1,x0:x1]=True
            skipped_protected.append({'label':region.get('label','protected'),'bbox_xyxy':[x0,y0,x1,y1],'epistemic_tag':'observed','readability':'unreadable'})
        elif 'polygon' in region:
            pts=np.asarray(region['polygon'],dtype=np.int32).reshape(-1,1,2)
            if len(pts)>=3:
                poly_mask=np.zeros((h,w),dtype=np.uint8)
                cv2.fillPoly(poly_mask,[pts],1)
                prot|=poly_mask>0
                xs,ys=pts[:,0,0],pts[:,0,1]
                skipped_protected.append({'label':region.get('label','protected'),'bbox_xyxy':[int(max(0,xs.min())),int(max(0,ys.min())),int(min(w,xs.max()+1)),int(min(h,ys.max()+1))],'epistemic_tag':'observed','readability':'unreadable'})
    # Dilate protected border by 1px so holes touching a protected boundary are never altered.
    prot_guard=cv2.dilate(prot.astype(np.uint8),np.ones((3,3),np.uint8),iterations=1)>0 if np.any(prot) else prot
    refused_protected_pixels=0
    for i in range(1,n):
        x,y,bw,bh,area=stats[i]
        if x==0 or y==0 or x+bw==w or y+bh==h or area>maximum_fraction*h*w:continue
        comp=(lab==i)
        if np.any(comp & prot_guard):
            refused_protected_pixels+=int(np.count_nonzero(comp))
            continue
        mask[comp]=255
    if np.count_nonzero(mask)>maximum_fraction*h*w:raise ValueError('Combined repair area exceeds limit')
    if np.any(mask):
        rgb=cv2.inpaint(a[:,:,:3],mask,radius,cv2.INPAINT_TELEA);a[mask>0,:3]=rgb[mask>0];a[mask>0,3]=255
    Image.fromarray(a).save(output);Image.fromarray(mask).save(mask_output)
    return {'output':str(output),'inferred_mask':str(mask_output),'pixels_repaired':int(np.count_nonzero(mask)),'refused_protected_pixels':refused_protected_pixels,'protected_regions':skipped_protected,'epistemic_tag':'inferred' if np.any(mask) else 'observed','requires_review':True,'limits':'Local image inpainting, not recovery of unseen texture. Protected markings are never inpainted.'}


def color_evidence(image):
    with Image.open(image) as im:
        if max(im.size)>8192:raise ValueError('Image too large')
        a=np.array(im.convert('RGBA'))
    p=a[:,:,:3][a[:,:,3]>=250]/255
    if len(p)<32:raise ValueError('Insufficient opaque material samples')
    linear=srgb_to_linear(p)
    return {'schema':'observed-material/v1','source_sha256':digest(image),'median_srgb':np.median(p,axis=0).tolist(),'median_linear_rgb':np.median(linear,axis=0).tolist(),'srgb_percentiles':np.percentile(p,[10,90],axis=0).tolist(),'roughness':None,'metallic':None,'requires_review':True,'limits':'Observed color includes lighting; roughness and metallic cannot be inferred uniquely from uncalibrated RGB.'}
