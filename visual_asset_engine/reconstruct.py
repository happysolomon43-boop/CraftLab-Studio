"""Evidence-based foreground extraction and calibrated silhouette visual hulls."""
from pathlib import Path
import math, tempfile, os
import numpy as np
import cv2
from PIL import Image
from reference_engine.common import digest, write


def foreground(source,output,tolerance=30):
    """Background-colour initialization from border; GrabCut refines ambiguous pixels.
    Assumes an approximately uniform border/background. Returns an RGBA cutout.
    """
    if type(tolerance) not in (int,float) or not 1<=tolerance<=120:raise ValueError('Invalid background tolerance')
    from .images import load_image
    im=np.asarray(load_image(source));h,w=im.shape[:2]
    if min(h,w)<16:raise ValueError('Image too small')
    lab=cv2.cvtColor(im[:,:,:3],cv2.COLOR_RGB2LAB).astype(float)
    border=np.concatenate([lab[:2].reshape(-1,3),lab[-2:].reshape(-1,3),lab[:,:2].reshape(-1,3),lab[:,-2:].reshape(-1,3)])
    bg=np.median(border,axis=0);distance=np.linalg.norm(lab-bg,axis=2)
    if np.percentile(np.linalg.norm(border-bg,axis=1),90)>tolerance:raise ValueError('Background border is not uniform; use a manual mask')
    m=np.full((h,w),cv2.GC_PR_BGD,np.uint8);m[distance>tolerance]=cv2.GC_PR_FGD;m[distance>2*tolerance]=cv2.GC_FGD
    m[[0,-1],:]=cv2.GC_BGD;m[:,[0,-1]]=cv2.GC_BGD;m[im[:,:,3]==0]=cv2.GC_BGD
    if not np.any(m==cv2.GC_FGD):raise ValueError('No reliable foreground seed; use a reviewed mask')
    cv2.grabCut(cv2.cvtColor(im,cv2.COLOR_RGBA2BGR),m,None,np.zeros((1,65)),np.zeros((1,65)),5,cv2.GC_INIT_WITH_MASK)
    alpha=np.where((m==cv2.GC_FGD)|(m==cv2.GC_PR_FGD),im[:,:,3],0).astype(np.uint8)
    if not np.any(alpha):raise ValueError('No foreground recovered')
    result=im.copy();result[:,:,3]=alpha;out=Path(output)
    if out.exists() or out.suffix.lower()!='.png':raise ValueError('Choose unused PNG output')
    out.parent.mkdir(parents=True,exist_ok=True);Image.fromarray(result).save(out)
    return {'output':str(out),'source_sha256':digest(source),'foreground_fraction':float(np.count_nonzero(alpha)/alpha.size),'requires_review':True}


def hull(recipe,base,output):
    """Intersect calibrated binary silhouettes in a bounded voxel grid. OBJ is Z-up.
    This reconstructs the visual hull, not concave/occluded surface detail or texture.
    """
    from rigging_engine.solve import array
    lo=array(recipe['min'],(3,),'bounds min');hi=array(recipe['max'],(3,),'bounds max');n=recipe.get('resolution',32)
    if np.any(hi<=lo) or type(n) is not int or not 8<=n<=64:raise ValueError('Invalid hull bounds/resolution')
    views=recipe['views']
    if not isinstance(views,list) or not 2<=len(views)<=16:raise ValueError('Need 2..16 calibrated silhouettes')
    step=(hi-lo)/n;indices=np.indices((n,n,n)).reshape(3,-1).T;points=lo+(indices+.5)*step;keep=np.ones(len(points),bool);hashes=[]
    base=Path(base).resolve()
    for v in views:
        path=(base/v['mask']).resolve()
        if not path.is_relative_to(base):raise ValueError('Mask escapes recipe directory')
        with Image.open(path) as im:
            if max(im.size)>8192:raise ValueError('Mask too large')
            mask=np.asarray(im.getchannel('A') if 'A' in im.getbands() else im.convert('L'))>127
        h,w=mask.shape;P=array(v['projection'],(3,4),'camera matrix');q=np.c_[points,np.ones(len(points))]@P.T
        front=q[:,2]>1e-8;xy=np.zeros((len(q),2));xy[front]=q[front,:2]/q[front,2:];xy=np.floor(xy+.5).astype(int);x,y=xy.T
        valid=front&(x>=0)&(x<w)&(y>=0)&(y<h);inside=np.zeros(len(points),bool);inside[valid]=mask[y[valid],x[valid]];keep&=inside;hashes.append(digest(path))
    occupancy=keep.reshape(n,n,n)
    if not keep.any():raise ValueError('No common silhouette volume; inspect calibration')
    out,vertices,faces=write_occupancy(occupancy,lo,hi,output)
    return {'output':str(out),'mesh_sha256':digest(out),'mask_sha256':hashes,'occupied_voxels':int(keep.sum()),'vertices':len(vertices),'triangles':len(faces),'requires_review':True,'limits':'Silhouette visual hull; no invisible concavities or recovered UV texture.'}


def write_occupancy(occupancy,lo,hi,output):
    """Publish a bounded cubic occupancy array as triangulated outward-facing OBJ."""
    occupancy=np.asarray(occupancy,dtype=bool);n=occupancy.shape[0];lo=np.asarray(lo,float);hi=np.asarray(hi,float)
    if occupancy.shape!=(n,n,n) or not 8<=n<=64 or not occupancy.any() or lo.shape!=(3,) or hi.shape!=(3,) or not np.isfinite(np.r_[lo,hi]).all() or np.any(hi<=lo):raise ValueError("Invalid occupancy volume")
    step=(hi-lo)/n
    # Exposed voxel faces only, outward winding. Shared vertices are deduplicated.
    faces=[];vertices=[];lookup={};directions=[((-1,0,0),[(0,0,0),(0,0,1),(0,1,1),(0,1,0)]),((1,0,0),[(1,0,0),(1,1,0),(1,1,1),(1,0,1)]),((0,-1,0),[(0,0,0),(1,0,0),(1,0,1),(0,0,1)]),((0,1,0),[(0,1,0),(0,1,1),(1,1,1),(1,1,0)]),((0,0,-1),[(0,0,0),(0,1,0),(1,1,0),(1,0,0)]),((0,0,1),[(0,0,1),(1,0,1),(1,1,1),(0,1,1)])]
    for i in np.argwhere(occupancy):
        for offset,corners in directions:
            j=i+offset
            if np.all((j>=0)&(j<n)) and occupancy[tuple(j)]:continue
            ids=[]
            for corner in corners:
                k=tuple(i+corner)
                if k not in lookup:lookup[k]=len(vertices)+1;vertices.append(lo+np.array(k)*step)
                ids.append(lookup[k])
            faces.extend([(ids[0],ids[1],ids[2]),(ids[0],ids[2],ids[3])])
    if len(faces)>60000:raise ValueError('Hull exceeds native import budget; lower resolution')
    out=Path(output)
    if out.exists() or out.suffix.lower()!='.obj':raise ValueError('Choose unused OBJ output')
    out.parent.mkdir(parents=True,exist_ok=True)
    with out.open('x',encoding='utf8') as f:
        for v in vertices:f.write('v '+' '.join(format(float(x),'.9g') for x in v)+'\n')
        for face in faces:f.write('f '+' '.join(map(str,face))+'\n')
    return out,vertices,faces
