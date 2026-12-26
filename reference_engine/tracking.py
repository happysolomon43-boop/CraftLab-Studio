"""Evidence-assisted 2D subject tracking from a reviewer-supplied anchor box.
No automatic identity, pose, or world-coordinate inference is claimed.
"""
import math
from pathlib import Path
import cv2
import numpy as np
from reference_engine.common import read,write,digest,identifier,add_rea


def box_pixels(box,width,height):
    if not isinstance(box,list) or len(box)!=4 or any(type(v) not in (int,float) or not math.isfinite(v) for v in box):raise ValueError('box must be four finite normalized values [x,y,w,h]')
    x,y,w,h=box
    if min(x,y)<0 or min(w,h)<=0 or x+w>1.0000001 or y+h>1.0000001:raise ValueError('Box must lie inside image')
    result=[x*width,y*height,w*width,h*height]
    if min(result[2:])<12:raise ValueError('Box too small for reliable tracking')
    return np.array(result,float)


def track_frames(frames,box):
    """Track via robust forward/backward optical flow, never recover silently after losing the target."""
    it=iter(frames);first_index,first=next(it);h,w=first.shape[:2];b=box_pixels(box,w,h)
    prev=cv2.cvtColor(first,cv2.COLOR_BGR2GRAY);lost=False
    def points(gray,rect):
        x,y,bw,bh=rect;mask=np.zeros(gray.shape,np.uint8);x0=max(0,math.ceil(x));y0=max(0,math.ceil(y));x1=min(w,math.floor(x+bw));y1=min(h,math.floor(y+bh));mask[y0:y1,x0:x1]=255
        return cv2.goodFeaturesToTrack(gray,maxCorners=100,qualityLevel=.015,minDistance=4,mask=mask,blockSize=5)
    pts=points(prev,b)
    def sample(index,status,confidence,rect=None):
        return {'source_frame':index,'status':status,'tracking_quality':round(float(confidence),4),'box':[round(float(v),6) for v in rect/np.array([w,h,w,h])] if rect is not None else None}
    yield sample(first_index,'reviewer_anchor',1,b)
    for index,frame in it:
        gray=cv2.cvtColor(frame,cv2.COLOR_BGR2GRAY)
        if gray.shape!=prev.shape:raise ValueError('Frame size changed')
        if lost or pts is None or len(pts)<8:
            lost=True;yield sample(index,'lost',0);continue
        nxt,st,_=cv2.calcOpticalFlowPyrLK(prev,gray,pts,None,winSize=(21,21),maxLevel=3)
        if nxt is None or st is None:
            lost=True;yield sample(index,'lost',0);continue
        back,bst,_=cv2.calcOpticalFlowPyrLK(gray,prev,nxt,None,winSize=(21,21),maxLevel=3)
        if back is None or bst is None:
            lost=True;yield sample(index,'lost',0);continue
        good=(st.ravel()==1)&(bst.ravel()==1)&(np.linalg.norm(pts-back,axis=2).ravel()<1.5)
        p=pts.reshape(-1,2)[good];q=nxt.reshape(-1,2)[good]
        if len(p)<8 or len(p)/len(pts)<.35:
            lost=True;yield sample(index,'lost',0);continue
        # Median flow rejects sparse independent movements. A median robust scale from the fit adjusts the box.
        mat,inliers=cv2.estimateAffinePartial2D(p,q,method=cv2.RANSAC,ransacReprojThreshold=2,maxIters=1000)
        if mat is None or inliers is None:
            lost=True;yield sample(index,'lost',0);continue
        quality=float(inliers.mean())*len(p)/len(pts)
        scale=math.hypot(mat[0,0],mat[1,0]);center=mat[:,:2]@(b[:2]+b[2:]/2)+mat[:,2];sz=b[2:]*scale
        new=np.r_[center-sz/2,sz]; x,y,bw,bh=new
        visible=max(0,min(w,x+bw)-max(0,x))*max(0,min(h,y+bh)-max(0,y))/max(1,bw*bh)
        if quality<.45 or not .8<=scale<=1.25 or visible<.85 or min(sz)<12:
            lost=True;yield sample(index,'lost',quality);continue
        # Clip partial edge boxes, not extrapolate an offscreen actor.
        new=np.array([max(0,x),max(0,y),min(w,x+bw)-max(0,x),min(h,y+bh)-max(0,y)])
        b=new;prev=gray;pts=points(gray,b)
        yield sample(index,'tracked',quality,b)


def build(d,shot_id,role,box,start_frame=None,end_frame=None):
    d=Path(d);identifier(role);m=read(d/'reference.json');s=next((x for x in m['shots'] if x['id']==shot_id),None)
    if not s:raise ValueError('Unknown shot ID')
    src=d/m['reference'];
    if digest(src)!=m['sha256']:raise ValueError('Reference changed')
    a,z=s['source']['start_frame'],s['source']['end_frame'];start=a if start_frame is None else start_frame;end=z if end_frame is None else end_frame
    if not a<=start<end<=z:raise ValueError('Track range must stay inside one detected/reviewed source shot')
    add_rea()
    from rea_video.media import video_info,iter_frames
    info=video_info(src)
    native_width=info.display_size[0] or info.width
    frames=((i,img) for i,img in enumerate(iter_frames(str(src),info,native_width)) if i>=start)
    from itertools import takewhile
    samples=list(track_frames(takewhile(lambda pair:pair[0]<end,frames),box))
    if len(samples)!=end-start:raise ValueError('Incomplete decoded track range')
    path=d/'production_evidence/tracks'/f'{shot_id}_{role}_{start}_{end}.json'
    write(path,{'schema':'reviewer-anchored-2d-track/v1','source_sha256':m['sha256'],'shot_id':shot_id,'role':role,'samples':samples,
                'note':'Normalized image boxes, not 3D positions. Tracking quality is a geometric heuristic, not identity confidence. Inspect and re-anchor after lost samples or drift.'})
    return path
