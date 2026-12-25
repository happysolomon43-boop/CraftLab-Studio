"""Planar source/candidate comparison; not an artistic quality score."""
import math,hashlib
from . import kernel as K
from reference_engine.common import digest

def validate(cfg,points):
    K.fields(cfg,('corners','size','minimum_ssim','maximum_mean_delta_e'))
    c=cfg['corners'];K.need(isinstance(c,list) and len(c)==4 and len(set(c))==4 and all(k in points for k in c),'Supply four corresponding ordered corners')
    size=cfg['size'];K.need(isinstance(size,list) and len(size)==2 and all(type(n) is int and 32<=n<=2048 for n in size),'Invalid rectification dimensions')
    for k,lo,hi in [('minimum_ssim',0,1),('maximum_mean_delta_e',0,100)]:
        v=cfg[k];K.need(type(v) in (int,float) and math.isfinite(v) and lo<=v<=hi,'Invalid protected comparison threshold')
    return cfg

def rectify(path,expected,crop,points,cfg):
    import cv2,numpy as np
    from PIL import Image
    K.need(digest(path)==expected,'Comparison image changed')
    with Image.open(path) as im:
        K.need(im.format in ('PNG','JPEG','WEBP') and 0<im.width*im.height<=32000000,'Invalid comparison image')
        x,y,w,h=crop;a,b=im.size
        box=[round(x*a),round(y*b),round((x+w)*a),round((y+h)*b)]
        pixels=np.array(im.convert('RGB').crop(box))
    h,w=pixels.shape[:2]
    corners=np.float32([[points[k][0]*(w-1),points[k][1]*(h-1)] for k in cfg['corners']])
    K.need(cv2.isContourConvex(corners) and cv2.contourArea(corners,oriented=True)>16,'Expected nondegenerate clockwise visible corners in image coordinates')
    a,b=cfg['size'];target=np.float32([[0,0],[a-1,0],[a-1,b-1],[0,b-1]])
    matrix=cv2.getPerspectiveTransform(corners,target)
    K.need(np.isfinite(matrix).all() and abs(np.linalg.det(matrix))>1e-12,'Degenerate rectification')
    return cv2.warpPerspective(pixels,matrix,(a,b),flags=cv2.INTER_LINEAR)

def compare(source_path,source_hash,source_crop,source_points,candidate_path,candidate_hash,candidate_crop,candidate_points,cfg):
    import cv2,numpy as np
    from skimage.metrics import structural_similarity
    validate(cfg,source_points);validate(cfg,candidate_points)
    a=rectify(source_path,source_hash,source_crop,source_points,cfg)
    b=rectify(candidate_path,candidate_hash,candidate_crop,candidate_points,cfg)
    s=float(structural_similarity(a,b,data_range=255,channel_axis=2))
    la=cv2.cvtColor(a.astype(np.float32)/255,cv2.COLOR_RGB2LAB)
    lb=cv2.cvtColor(b.astype(np.float32)/255,cv2.COLOR_RGB2LAB)
    de=float(np.linalg.norm(la-lb,axis=2).mean())
    return {'source_rectified_sha256':hashlib.sha256(a.tobytes()).hexdigest(),'candidate_rectified_sha256':hashlib.sha256(b.tobytes()).hexdigest(),'size':cfg['size'],'ssim':s,'mean_delta_e76':de,'pass':s>=cfg['minimum_ssim'] and de<=cfg['maximum_mean_delta_e'],'scope':'planar visible correspondence; no automatic artistic verdict'}
