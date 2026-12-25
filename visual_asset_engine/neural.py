"""Explicit local image-to-occupancy ONNX contract. Model weights are user supplied."""
import numpy as np
import cv2
from PIL import Image
from reference_engine.common import digest
from .reconstruct import write_occupancy


def decode(raw,threshold=.5,logits=False):
    a=np.asarray(raw,dtype=float).squeeze()
    if a.ndim!=3 or len(set(a.shape))!=1 or not 8<=a.shape[0]<=64 or not np.isfinite(a).all() or not 0<threshold<1:raise ValueError('Model must return a cubic 8..64 occupancy volume')
    if logits:a=1/(1+np.exp(-np.clip(a,-80,80)))
    elif np.any((a<0)|(a>1)):raise ValueError('Occupancy probability outside 0..1')
    return a>=threshold


def infer(image,model,output,bounds,size=224,threshold=.5,logits=False):
    if type(size) is not int or not 64<=size<=1024:raise ValueError('Invalid model input size')
    with Image.open(image) as im:
        if max(im.size)>8192:raise ValueError('Image exceeds input limit')
        a=np.asarray(im.convert('RGB').resize((size,size),Image.Resampling.BILINEAR),dtype=np.float32)/255
    net=cv2.dnn.readNetFromONNX(str(model));net.setInput(a.transpose(2,0,1)[None]);occ=decode(net.forward(),threshold,logits);out,v,f=write_occupancy(occ,bounds['min'],bounds['max'],output)
    return {'output':str(out),'mesh_sha256':digest(out),'image_sha256':digest(image),'model_sha256':digest(model),'vertices':len(v),'triangles':len(f),'occupied_voxels':int(occ.sum()),'requires_review':True,'limits':'Model-specific RGB float NCHW input, XYZ occupancy output. Inferred geometry, no exact unseen surface or texture guarantee.'}
