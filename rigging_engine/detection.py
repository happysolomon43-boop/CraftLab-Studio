"""Explicit MoveNet-compatible ONNX landmark extraction, no bundled model weights."""
import cv2, numpy as np
from reference_engine.common import digest
NAMES=('nose','left_eye','right_eye','left_ear','right_ear','left_shoulder','right_shoulder','left_elbow','right_elbow','left_wrist','right_wrist','left_hip','right_hip','left_knee','right_knee','left_ankle','right_ankle')

def decode(output,width,height,scale,pad):
    a=np.asarray(output,dtype=float).reshape(-1,3)
    if a.shape!=(17,3) or not np.isfinite(a).all():raise ValueError('Expected MoveNet 17 x [y,x,confidence] output')
    if np.any(a[:,2]<0) or np.any(a[:,2]>1):raise ValueError('Invalid landmark scores')
    # scale holds resized dimensions in pixels; pad includes square size.
    size,px,py=pad
    return {n:[float((x*size-px)/scale),float((y*size-py)/scale),float(c)] for n,(y,x,c) in zip(NAMES,a)}

def video(source,model,size=192,stride=1,max_frames=1800,layout='nchw',normalization='unit'):
    if type(size) is not int or not 64<=size<=1024 or type(stride) is not int or stride<1 or type(max_frames) is not int or not 1<=max_frames<=10000:raise ValueError('Invalid inference limits')
    if layout not in ('nchw','nhwc') or normalization not in ('unit','raw'):raise ValueError('Invalid model input contract')
    net=cv2.dnn.readNetFromONNX(str(model));cap=cv2.VideoCapture(str(source));frames=[]
    try:
        fps=cap.get(cv2.CAP_PROP_FPS)
        if not cap.isOpened() or not np.isfinite(fps) or fps<=0:raise ValueError('Cannot decode video')
        i=0
        while len(frames)<max_frames:
            ok,im=cap.read()
            if not ok:break
            if i%stride==0:
                h,w=im.shape[:2];scale=size/max(w,h);rw,rh=round(w*scale),round(h*scale);x,y=(size-rw)//2,(size-rh)//2
                canvas=np.zeros((size,size,3),np.uint8);canvas[y:y+rh,x:x+rw]=cv2.cvtColor(cv2.resize(im,(rw,rh)),cv2.COLOR_BGR2RGB)
                arr=canvas.astype(np.float32)/(255 if normalization=='unit' else 1);arr=arr.transpose(2,0,1) if layout=='nchw' else arr
                net.setInput(arr[None]);points=decode(net.forward(),w,h,scale,(size,x,y));frames.append({'time':i/fps,'frame':i,'joints':points})
            i+=1
        if not frames:raise ValueError('No decoded pose samples')
    finally:cap.release()
    return {'schema':'image-landmarks/v1','video_sha256':digest(source),'model_sha256':digest(model),'fps':fps,'frames':frames,'limits':'Single-person model; inspect tracking/occlusions. Pixel coordinates, not 3D. Frame times use nominal FPS; use constant-frame-rate input.'}


def tracked_video(source,model,tracks,size=192,layout='nchw',normalization='unit'):
    """Estimate pose independently in review-anchored per-role crop tracks.
    Lost boxes remain missing; role IDs are never reassigned by the pose model.
    """
    if not isinstance(tracks,dict) or not 1<=len(tracks)<=16 or type(size) is not int or not 64<=size<=1024 or layout not in ('nchw','nhwc') or normalization not in ('unit','raw'):raise ValueError('Invalid tracked pose parameters')
    from reference_engine.common import identifier
    from production_engine.tracking import box_pixels
    indexed={};total=0
    for role,records in tracks.items():
        identifier(role);last=-1
        if isinstance(records,dict):
            if records.get('role')!=role or records.get('source_sha256')!=digest(source):raise ValueError('Track identity/source mismatch')
            records=records['samples']
        for r in records:
            i=r['source_frame']
            if type(i) is not int or i<=last or i<0 or i>100000:raise ValueError('Invalid tracked frame indices')
            last=i;indexed.setdefault(i,{})[role]=r.get('box') if r.get('status')!='lost' else None;total+=1
    if not indexed or total>20000:raise ValueError('Tracked pose budget exceeded')
    net=cv2.dnn.readNetFromONNX(str(model));cap=cv2.VideoCapture(str(source));result={role:[] for role in tracks}
    try:
        fps=cap.get(cv2.CAP_PROP_FPS)
        if not cap.isOpened() or not np.isfinite(fps) or fps<=0:raise ValueError('Invalid video')
        for i in sorted(indexed):
            cap.set(cv2.CAP_PROP_POS_FRAMES,i);ok,im=cap.read()
            if not ok:raise ValueError(f'Cannot decode tracked frame {i}')
            h,w=im.shape[:2]
            for role,box in indexed[i].items():
                if box is None:result[role].append({'time':i/fps,'frame':i,'joints':{},'status':'lost'});continue
                x,y,bw,bh=box_pixels(box,w,h);x0=max(0,int(np.floor(x)));y0=max(0,int(np.floor(y)));x1=min(w,int(np.ceil(x+bw)));y1=min(h,int(np.ceil(y+bh)));crop=im[y0:y1,x0:x1];ch,cw=crop.shape[:2];scale=size/max(cw,ch);rw,rh=max(1,round(cw*scale)),max(1,round(ch*scale));px,py=(size-rw)//2,(size-rh)//2;canvas=np.zeros((size,size,3),np.uint8);canvas[py:py+rh,px:px+rw]=cv2.cvtColor(cv2.resize(crop,(rw,rh)),cv2.COLOR_BGR2RGB);a=canvas.astype(np.float32)/(255 if normalization=='unit' else 1);net.setInput((a.transpose(2,0,1) if layout=='nchw' else a)[None]);j=decode(net.forward(),cw,ch,scale,(size,px,py));result[role].append({'time':i/fps,'frame':i,'joints':{n:[v[0]+x0,v[1]+y0,v[2]] for n,v in j.items()},'status':'estimated'})
    finally:cap.release()
    return {'schema':'tracked-image-landmarks/v1','video_sha256':digest(source),'model_sha256':digest(model),'fps':fps,'roles':result,'requires_review':True,'limits':'Explicit role/crop tracks; no automatic identity recovery or overlapping-person disambiguation.'}
