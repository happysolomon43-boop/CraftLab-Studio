"""Detection-to-track association using bounded geometry, explicit uncertainty and local ONNX inference."""
import numpy as np
import cv2
from scipy.optimize import linear_sum_assignment
from reference_engine.common import digest


def boxes(raw, threshold=.5, person_class=0):
    """Post-NMS Nx6 normalized xyxy, confidence, class; not a raw YOLO tensor."""
    a=np.asarray(raw,float)
    if a.size==0:return []
    if a.ndim==3 and a.shape[0]==1:a=a[0]
    if a.ndim!=2 or a.shape[1]!=6 or not np.isfinite(a).all() or len(a)>1000 or not 0<=threshold<=1:raise ValueError('Expected finite Nx6 post-NMS detections')
    out=[]
    for x,y,z,w,s,k in a:
        if not 0<=s<=1 or k!=int(k):raise ValueError('Invalid detection confidence/class')
        if s<threshold or k!=person_class:continue
        if not 0<=x<z<=1 or not 0<=y<w<=1:raise ValueError('Detection box outside normalized image')
        out.append([float(x),float(y),float(z-x),float(w-y)])
    return out


def _center(b):return b[:2]+b[2:]/2


def associate(samples, max_distance=.18, max_lost=4, ambiguity=.025, max_tracks=16):
    if not 0<max_distance<=1 or not 0<=ambiguity<max_distance or type(max_lost) is not int or max_lost<0 or type(max_tracks) is not int or not 1<=max_tracks<=16:raise ValueError('Invalid association limits')
    active={};records={};last=-1
    for sample in samples:
        frame=sample['source_frame'];d=np.array(sample['boxes'],float).reshape(-1,4)
        if type(frame) is not int or frame<=last or not np.isfinite(d).all() or len(d)>64 or np.any(d[:,:2]<0) or np.any(d[:,2:]<=0) or np.any(d[:,:2]+d[:,2:]>1+1e-8):raise ValueError('Invalid detection sample')
        last=frame; ids=list(active);used=set();matches={};ambiguous=set()
        if ids and len(d):
            cost=np.array([[np.linalg.norm(_center(active[k]['box'])-_center(b))+.15*np.linalg.norm(active[k]['box'][2:]-b[2:]) for b in d] for k in ids])
            for i,j in zip(*linear_sum_assignment(cost)):
                v=cost[i,j]
                if v>max_distance:continue
                row=np.sort(cost[i]);col=np.sort(cost[:,j]);uncertain=(len(row)>1 and row[1]-row[0]<ambiguity) or (len(col)>1 and col[1]-col[0]<ambiguity)
                if uncertain:ambiguous.add(j);continue
                matches[ids[i]]=j;used.add(j)
        for k in ids:
            if k in matches:
                b=d[matches[k]];active[k]={'box':b,'lost':0};records[k].append({'source_frame':frame,'box':b.tolist(),'status':'estimated'})
            else:
                active[k]['lost']+=1;records[k].append({'source_frame':frame,'status':'lost'})
                if active[k]['lost']>max_lost:del active[k]
        for j,b in enumerate(d):
            if j in used or j in ambiguous or len(records)>=max_tracks:continue
            # Do not create duplicate tracks from detections near unresolved existing tracks.
            if any(np.linalg.norm(_center(a['box'])-_center(b))<=max_distance for a in active.values()):continue
            k=f'actor_{len(records)+1:02d}';active[k]={'box':b,'lost':0};records[k]=[{'source_frame':frame,'box':b.tolist(),'status':'estimated'}]
    return records


def video(source,model,size=640,stride=1,max_frames=1800,threshold=.5,person_class=0):
    if type(size) is not int or not 64<=size<=1280 or type(stride) is not int or stride<1 or not 1<=max_frames<=10000:raise ValueError('Invalid detection limits')
    net=cv2.dnn.readNetFromONNX(str(model));cap=cv2.VideoCapture(str(source));samples=[];i=0
    try:
        if not cap.isOpened():raise ValueError('Cannot open video')
        while len(samples)<max_frames:
            ok,img=cap.read()
            if not ok:break
            if i%stride==0:
                net.setInput(cv2.dnn.blobFromImage(img,1/255,(size,size),swapRB=True));samples.append({'source_frame':i,'boxes':boxes(net.forward(),threshold,person_class)})
            i+=1
    finally:cap.release()
    if not samples:raise ValueError('No video samples')
    h=digest(source);return {k:{'role':k,'source_sha256':h,'model_sha256':digest(model),'samples':v,'requires_review':True} for k,v in associate(samples).items()}
