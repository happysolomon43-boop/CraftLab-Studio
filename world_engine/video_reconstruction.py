"""Bounded local structure from motion and measured architectural surface proposals.

A static, textured scene with translation is required. Camera intrinsics, pose,
feature associations and supported patch topology can be estimated locally.
A sparse solution is not dense reconstruction; never fill unobserved space as fact.

Output is in metres. Frames are never downscaled: features are detected per
overlapping tile at source resolution, and pixel tolerances grow with the frame
so that they keep the same angular meaning as on a 1600 px frame.
"""
from pathlib import Path
import hashlib
import math
import numpy as np
from fabrication_engine.contracts import require

TILE_PX = 1600                  # largest side detected in one pass
TILE_OVERLAP_PX = 128           # margin so a feature on a seam keeps its support
TILE_FEATURES = 3500
MAX_FEATURES = 9000             # bounds brute-force matching cost
MAX_VIEW_PIXELS = 7680 * 4320
MAX_TOTAL_PIXELS = 240_000_000
FIT_MARGIN_M = 0.5             # how far fitted surfaces may reach past the site bounds
FIT_HEADROOM_M = 10.0          # parapets, gables and signs above the top storey


def _hash_file(path):
    h=hashlib.sha256()
    with open(path,'rb') as f:
        for block in iter(lambda:f.read(1024*1024),b''):h.update(block)
    return h.hexdigest()


def _pixel_scale(width, height):
    """How much wider pixel tolerances are than on a ``TILE_PX`` frame."""
    return max(1.0, max(width, height) / TILE_PX)


def _tiles(width, height):
    """``(core, window)`` rectangles. Cores partition the frame; windows add overlap."""
    cols, rows = math.ceil(width / TILE_PX), math.ceil(height / TILE_PX)
    xs = [round(width * i / cols) for i in range(cols + 1)]
    ys = [round(height * j / rows) for j in range(rows + 1)]
    margin = TILE_OVERLAP_PX if cols * rows > 1 else 0
    return [((x0, y0, x1, y1), (max(0, x0 - margin), max(0, y0 - margin),
                                min(width, x1 + margin), min(height, y1 + margin)))
            for y0, y1 in zip(ys, ys[1:]) for x0, x1 in zip(xs, xs[1:])]


def _features(images, roi, usable=None):
    import cv2
    out = []
    for index, im in enumerate(images):
        gray = cv2.cvtColor(im, cv2.COLOR_BGR2GRAY) if im.ndim == 3 else im
        height, width = gray.shape
        mask = None
        if roi is not None:
            x, y, w, h = roi
            mask = np.zeros(gray.shape, np.uint8)
            mask[round(y * height):round((y + h) * height), round(x * width):round((x + w) * width)] = 255
        if usable is not None:                      # dynamic actors never contribute features
            allowed = np.where(usable[index], 255, 0).astype(np.uint8)
            mask = allowed if mask is None else np.minimum(mask, allowed)
        tiles = _tiles(width, height)
        quota = min(TILE_FEATURES, max(400, MAX_FEATURES // len(tiles)))
        detector = cv2.SIFT_create(nfeatures=quota, contrastThreshold=.025)
        points, descriptors = [], []
        for (cx0, cy0, cx1, cy1), (x0, y0, x1, y1) in tiles:
            window = None if mask is None else mask[y0:y1, x0:x1]
            if window is not None and not window.any():
                continue
            kp, des = detector.detectAndCompute(gray[y0:y1, x0:x1], window)
            if des is None or not kp:
                continue
            found = np.float64([p.pt for p in kp]).reshape(-1, 2) + (x0, y0)
            owned = ((found[:, 0] >= cx0) & (found[:, 0] < cx1) &     # the overlap belongs to one core only
                     (found[:, 1] >= cy0) & (found[:, 1] < cy1))
            points.append(found[owned])
            descriptors.append(des[owned])
        require(sum(len(p) for p in points) >= 60, 'Insufficient static visual features in a sampled view')
        out.append((np.vstack(points), np.vstack(descriptors)))
    return out


def _matches(a,b):
    import cv2
    bf=cv2.BFMatcher(cv2.NORM_L2)
    def ratio(x,y):
        return {m.queryIdx:m.trainIdx for group in bf.knnMatch(x,y,k=2) if len(group)==2 for m,n in [group] if m.distance<.75*n.distance}
    ab=ratio(a[1],b[1]);ba=ratio(b[1],a[1]);return {i:j for i,j in ab.items() if ba.get(j)==i}


def _project(K,R,t,X):
    q=(R@X.T+t.reshape(3,1)).T;return (K@q.T).T[:,:2]/np.maximum(q[:,2,None],1e-12),q[:,2]


def _seed(features,matches,second,K,unit=1.0):
    import cv2
    pairs=matches[second];ids=np.array(sorted(pairs),dtype=int)
    if len(ids)<60:return None
    a=features[0][0][ids];b=features[second][0][[pairs[i] for i in ids]]
    _,hm=cv2.findHomography(a,b,cv2.RANSAC,2.0*unit)
    if hm is None or float(hm.mean())>.88:return None
    E,mask=cv2.findEssentialMat(a,b,K,method=cv2.RANSAC,prob=.999,threshold=1.25*unit)
    if E is None or mask is None:return None
    candidates=[]
    for e in np.asarray(E).reshape(-1,3,3):
        n,R,t,m=cv2.recoverPose(e,a,b,K,mask=mask.copy());keep=m.ravel()!=0
        if n<45:continue
        aa,bb=a[keep],b[keep];ii=ids[keep];P=K@np.c_[np.eye(3),np.zeros(3)];Q=K@np.c_[R,t]
        h=cv2.triangulatePoints(P,Q,aa.T,bb.T);good=np.abs(h[3])>1e-10
        if good.sum()<45:continue
        X=(h[:3,good]/h[3,good]).T;aa,bb,ii=aa[good],bb[good],ii[good]
        p,z=_project(K,np.eye(3),np.zeros(3),X);q,z2=_project(K,R,t,X);C=(-R.T@t).ravel()
        v=X/np.maximum(np.linalg.norm(X,axis=1,keepdims=True),1e-12);w=(X-C)/np.maximum(np.linalg.norm(X-C,axis=1,keepdims=True),1e-12)
        angle=np.degrees(np.arccos(np.clip(np.sum(v*w,axis=1),-1,1)))
        err=np.maximum(np.linalg.norm(p-aa,axis=1),np.linalg.norm(q-bb,axis=1));valid=np.isfinite(X).all(axis=1)&(z>0)&(z2>0)&(angle>=1.5)&(err<=2.0*unit)
        if valid.sum()<45:continue
        candidates.append((ii[valid],X[valid],R,t,float(np.median(angle[valid])),float(np.mean(hm))))
    return max(candidates,key=lambda c:len(c[0])) if candidates else None


def _extend(features,matches,second,K,seed,unit=1.0):
    """Estimate additional camera poses using disjoint fit and validation matches."""
    import cv2
    ids,X,R,t,angle,planar=seed;index={int(i):j for j,i in enumerate(ids)}
    poses={0:(np.eye(3),np.zeros((3,1))),second:(R,t)};checks=[]
    for j,pairs in sorted(matches.items()):
        if j==second:continue
        shared=[i for i in sorted(pairs) if i in index]
        if len(shared)<24:continue
        points=np.array([X[index[i]] for i in shared]);pixels=np.array([features[j][0][pairs[i]] for i in shared]);hold=np.arange(len(shared))%4==0
        if hold.sum()<6:continue
        ok,rv,tv,inliers=cv2.solvePnPRansac(points[~hold],pixels[~hold],K,None,iterationsCount=300,reprojectionError=2.0*unit,confidence=.999,flags=cv2.SOLVEPNP_EPNP)
        if not ok or inliers is None or len(inliers)<15:continue
        rr,_=cv2.Rodrigues(rv);pred,z=_project(K,rr,tv,points[hold]);errors=np.linalg.norm(pred-pixels[hold],axis=1)
        valid=(z>0)&(errors<=3.0*unit)
        if valid.mean()<.75:continue
        poses[j]=(rr,tv);checks.append({'view':j,'held_out':int(hold.sum()),'inlier_fraction':float(valid.mean()),'median_error_px':float(np.median(errors[valid]))})
    if len(poses)<3:return None
    # Re-triangulate on all accepted views, discarding inconsistent associations.
    projections={j:K@np.c_[r,tv] for j,(r,tv) in poses.items()};centers={j:(-r.T@tv).ravel() for j,(r,tv) in poses.items()};out=[];observations=[]
    for i,x in zip(ids,X):
        obs={0:features[0][0][i]}
        for j in poses:
            if j and int(i) in matches[j]:obs[j]=features[j][0][matches[j][int(i)]]
        good={}
        for j,pixel in obs.items():
            pred,z=_project(K,*poses[j],x.reshape(1,3))
            if z[0]>0 and np.linalg.norm(pred[0]-pixel)<=3.0*unit:good[j]=pixel
        if len(good)<3:continue
        A=[]
        for j,(u,v) in good.items():
            P=projections[j];A.extend((u*P[2]-P[0],v*P[2]-P[1]))
        _,s,vt=np.linalg.svd(A);h=vt[-1]
        if s[-2]<1e-9 or abs(h[3])<1e-10:continue
        p=h[:3]/h[3];rays=[];error={}
        for j,pixel in good.items():
            pred,z=_project(K,*poses[j],p.reshape(1,3));err=float(np.linalg.norm(pred[0]-pixel))
            if z[0]<=0 or err>2.5*unit:break
            error[str(j)]=round(err,5);ray=p-centers[j];rays.append(ray/max(np.linalg.norm(ray),1e-12))
        else:
            spread=max(math.degrees(math.acos(float(np.clip(a@b,-1,1)))) for k,a in enumerate(rays) for b in rays[k+1:])
            if spread<1.5:continue
            out.append(p);observations.append({'pixels':{str(j):np.round(v,4).tolist() for j,v in good.items()},'errors_px':error,'parallax_deg':round(spread,5)})
    if len(out)<35:return None
    score=len(out)+10*len(checks)-3*sum(c['median_error_px']/unit for c in checks)
    return score,np.asarray(out),observations,poses,checks,angle,planar


def _patches(points,material,thickness,source):
    """RANSAC planes, short-edge triangulation, connected closed patch meshes.

    Unsupported gaps stay gaps. Planar projection and extrusion are inferred;
    each proposal contains explicit estimated evidence for both operations.
    """
    from scipy.spatial import Delaunay, QhullError, cKDTree
    from .forms import compile_form
    rng=np.random.default_rng(91);forms=[];proof=[]
    span=float(np.linalg.norm(np.ptp(points,axis=0)));tol=max(.0034,span*.006)
    # One representative per spatial cell reduces the influence of many SIFT
    # detections on the same small printed motif. Keep the actual point IDs.
    _,remaining=np.unique(np.floor((points-points.min(axis=0))/max(span/90,.007)).astype(int),axis=0,return_index=True);remaining=np.sort(remaining)
    for _ in range(10):
        if len(remaining)<12:break
        p=points[remaining];best=None
        for __ in range(400):
            a,b,c=p[rng.choice(len(p),3,replace=False)];n=np.cross(b-a,c-a);norm=np.linalg.norm(n)
            if norm<1e-8:continue
            n/=norm;good=np.abs((p-a)@n)<=tol
            if best is None or good.sum()>best.sum():best=good
        if best is None or best.sum()<12:break
        ids=remaining[best];remaining=remaining[~best];cloud=points[ids];origin=cloud.mean(axis=0);_,s,vt=np.linalg.svd(cloud-origin,full_matrices=False)
        if s[1]<tol*2 or s[2]>s[1]*.15:continue
        u,v=vt[:2];n=np.cross(u,v);uv=(cloud-origin)@np.stack([u,v]).T
        # Collapse projected duplicates deterministically; retain original evidence indices.
        _,unique=np.unique(np.round(uv,5),axis=0,return_index=True);unique=np.sort(unique);uv=uv[unique];ids=ids[unique]
        if len(uv)<10:continue
        try:tri=Delaunay(uv).simplices
        except QhullError:continue
        near=cKDTree(uv).query(uv,k=2)[0][:,1];edge_limit=min(span*.18,max(tol*3,float(np.quantile(near,.75))*3.5))
        tri=[list(map(int,t)) for t in tri if max(np.linalg.norm(uv[t[i]]-uv[t[(i+1)%3]]) for i in range(3))<=edge_limit]
        # Orient triangles consistently; separate disconnected edge components.
        edges={};adj=[set() for t in tri]
        for k,t in enumerate(tri):
            a,b,c=uv[t];ab=b-a;ac=c-a
            if ab[0]*ac[1]-ab[1]*ac[0]<0:t[1],t[2]=t[2],t[1]
            for i,j in zip(t,t[1:]+t[:1]):
                e=tuple(sorted((i,j)))
                if e in edges:adj[k].add(edges[e]);adj[edges[e]].add(k)
                else:edges[e]=k
        unseen=set(range(len(tri)))
        while unseen and len(forms)<32:
            stack=[min(unseen)];group=[]
            while stack:
                k=stack.pop()
                if k not in unseen:continue
                unseen.remove(k);group.append(tri[k]);stack.extend(sorted(adj[k]&unseen))
            if len(group)<4:continue
            used=sorted({i for t in group for i in t});remap={i:j for j,i in enumerate(used)};f=[[remap[i] for i in t] for t in group];N=len(used);surface=origin+uv[used]@np.stack([u,v]);vertices=np.vstack([surface-n*thickness,surface]);boundary={}
            for t in f:
                for a,b in zip(t,t[1:]+t[:1]):
                    if (b,a) in boundary:del boundary[b,a]
                    else:boundary[a,b]=True
            faces=[list(reversed(t)) for t in f]+[[i+N for i in t] for t in f]
            for a,b in boundary:faces.extend([[a,b,b+N],[a,b+N,a+N]])
            form={'id':f'view_patch_{len(forms):02d}','kind':'mesh','material':material,'vertices':np.round(vertices,8).tolist(),'triangles':faces,'evidence':[{'source':source,'confidence':'inferred','description':'Plane fit and short-edge triangulation of multi-view points; unsupported gaps omitted.'},{'source':source,'confidence':'authored','description':f'Closure extruded {thickness:g} m; unseen back and side surfaces are not reconstructed observations.'}]}
            try:compile_form(form)
            except ValueError:continue
            forms.append(form);proof.append({'id':form['id'],'support_points':ids[used].tolist(),'plane_rms_m':float(np.sqrt(np.mean(((cloud-origin)@n)**2))),'edge_limit_m':edge_limit,'closure_thickness_m':thickness})
    return forms,proof


def _relief(points,observations,camera_center,image_size,material,thickness,source):
    """Triangulate locally supported nonplanar visible patches in anchor pixels.

    Every triangle must preserve orientation in at least three common views,
    have short edges in both image and world space, and avoid depth jumps.
    Ray-offset closure is authored, not reconstructed. The result is an
    alternative to planar fitting, never a hidden-surface completion.
    """
    from scipy.spatial import Delaunay,QhullError,cKDTree
    from .forms import compile_form
    uv=np.array([o['pixels']['0'] for o in observations]);w,h=image_size
    _,chosen=np.unique(np.floor(uv/max(4,min(w,h)/110)).astype(int),axis=0,return_index=True);chosen=np.sort(chosen)
    if len(chosen)<12:return [],[]
    uv=uv[chosen];p=points[chosen];rays=p-camera_center;depth=np.linalg.norm(rays,axis=1);span=float(np.linalg.norm(np.ptp(points,axis=0)))
    if np.min(depth)<=1e-6:return [],[]
    near=cKDTree(uv).query(uv,k=2)[0][:,1];limit=min(min(w,h)*.12,max(8.,float(np.quantile(near,.75))*3.5));world_limit=span*.16
    try:raw=Delaunay(uv).simplices
    except QhullError:return [],[]
    def area(q):
        a,b,c=q;u=b-a;v=c-a;return float(u[0]*v[1]-u[1]*v[0])
    tri=[];supports=[]
    for candidate in raw:
        t=list(map(int,candidate));a=area(uv[t])
        if abs(a)<1:continue
        if a<0:t[1],t[2]=t[2],t[1]
        if any(np.linalg.norm(uv[i]-uv[j])>limit or np.linalg.norm(p[i]-p[j])>world_limit or abs(depth[i]-depth[j])>min(depth[i],depth[j])*.12 for i,j in zip(t,t[1:]+t[:1])):continue
        obs=[observations[chosen[i]]['pixels'] for i in t];common=set(obs[0])&set(obs[1])&set(obs[2]);good=[]
        for view in sorted(common,key=int):
            q=np.array([o[view] for o in obs]);ar=area(q)
            if ar>1 and max(np.linalg.norm(q[i]-q[(i+1)%3]) for i in range(3))<=limit*1.8:good.append(view)
        if len(good)<3 or '0' not in good:continue
        tri.append(t);supports.append(good)
    edges={};adj=[set() for _ in tri]
    for k,t in enumerate(tri):
        for i,j in zip(t,t[1:]+t[:1]):
            e=tuple(sorted((i,j)))
            if e in edges:adj[k].add(edges[e]);adj[edges[e]].add(k)
            else:edges[e]=k
    unseen=set(range(len(tri)));forms=[];proof=[]
    while unseen and len(forms)<16:
        stack=[min(unseen)];group=[]
        while stack:
            k=stack.pop()
            if k not in unseen:continue
            unseen.remove(k);group.append(k);stack.extend(sorted(adj[k]&unseen))
        if len(group)<6:continue
        used=sorted({i for k in group for i in tri[k]});remap={i:j for j,i in enumerate(used)};f=[[remap[i] for i in tri[k]] for k in group];N=len(used)
        front=p[used];back=front+rays[used]/depth[used,None]*thickness;vertices=np.vstack((front,back));boundary={}
        for t in f:
            for a,b in zip(t,t[1:]+t[:1]):
                if (b,a) in boundary:del boundary[b,a]
                else:boundary[a,b]=True
        faces=[list(reversed(t)) for t in f]+[[i+N for i in t] for t in f]
        for a,b in boundary:faces.extend([[a,b,b+N],[a,b+N,a+N]])
        form={'id':f'view_relief_{len(forms):02d}','kind':'mesh','material':material,'vertices':np.round(vertices,8).tolist(),'triangles':faces,'evidence':[{'source':source,'confidence':'inferred','description':'Short-edge, nonplanar visible surface interpolation; triangle orientation supported by at least three common views, depth discontinuities omitted.'},{'source':source,'confidence':'authored','description':f'Ray-offset closure {thickness:g} m; unseen back and side surfaces are not reconstructed observations.'}]}
        try:compile_form(form)
        except ValueError:continue
        forms.append(form);proof.append({'id':form['id'],'method':'multi_view_relief','support_points':chosen[used].tolist(),'supported_front_triangles':len(f),'common_views_min':min(len(supports[k]) for k in group),'edge_limit_px':limit,'edge_limit_m':world_limit,'closure_thickness_m':thickness})
    return forms,proof


def reconstruct_images(images,*,focal_px=None,span_m=3.,thickness=.03,material='measured_finish',roi=None,source='local views',usable=None):
    """``usable`` is one boolean array per view; ``False`` pixels are never matched."""
    import cv2
    from fabrication_engine.contracts import identifier
    identifier(material);require(3<=len(images)<=12,'Use 3–12 views of one static location with camera translation')
    require(all(im.shape==images[0].shape and im.dtype==np.uint8 for im in images),'Views must have the same dimensions and uint8 pixels')
    h,w=images[0].shape[:2];require(96<=min(h,w) and h*w<=MAX_VIEW_PIXELS and h*w*len(images)<=MAX_TOTAL_PIXELS,'View resolution outside bounded reconstruction envelope')
    unit=_pixel_scale(w,h)
    require(math.isfinite(span_m) and .15<=span_m<=250 and math.isfinite(thickness) and .003<=thickness<=1,'Invalid local scale or closure thickness in metres')
    if roi is not None:require(len(roi)==4 and all(math.isfinite(x) for x in roi) and min(roi)>=0 and roi[2]>0 and roi[3]>0 and roi[0]+roi[2]<=1 and roi[1]+roi[3]<=1,'ROI must be normalized x,y,width,height')
    if focal_px is not None:require(math.isfinite(focal_px) and .3*max(w,h)<=focal_px<=5*max(w,h),'Focal length outside supported range')
    if usable is not None:require(len(usable)==len(images) and all(np.shape(m)==(h,w) for m in usable),'One static-pixel mask per view, at source resolution')
    cv2.setRNGSeed(91);features=_features(images,roi,usable);matches={j:_matches(features[0],features[j]) for j in range(1,len(images))}
    def displacement(j):
        pairs=matches[j];ids=sorted(pairs)
        if len(ids)<60:return -1
        return float(np.median(np.linalg.norm(features[0][0][ids]-features[j][0][[pairs[i] for i in ids]],axis=1)))
    seconds=sorted(matches,key=displacement,reverse=True)[:4];focals=[float(focal_px)] if focal_px is not None else [max(w,h)*f for f in (.65,.85,1.,1.25,1.6,2.1)]
    best=None;trials=[]
    for f in focals:
        K=np.array([[f,0,(w-1)/2],[0,f,(h-1)/2],[0,0,1.]])
        for second in seconds:
            if displacement(second)<3*unit:continue
            seed=_seed(features,matches,second,K,unit)
            if seed is None:continue
            solution=_extend(features,matches,second,K,seed,unit)
            if solution is None:continue
            trials.append({'focal_px':f,'seed_view':second,'support_points':len(solution[1]),'validation_score':round(solution[0],5)})
            if best is None or solution[0]>best[0][0]:best=(solution,K,second)
    require(best is not None,'No supported multi-view solution: use a static textured region, genuine translation, more overlapping views or a measured authoring route; planar/rotation-only footage cannot determine depth')
    (score,X,obs,poses,checks,angle,planar),K,second=best
    # Reject long triangulation tails before fixing a *local*, explicitly estimated scale.
    med=np.median(X,axis=0);r=np.linalg.norm(X-med,axis=1);limit=max(float(np.quantile(r,.95))*1.5,1e-6);keep=r<=limit;X=X[keep];obs=[o for o,k in zip(obs,keep) if k]
    require(len(X)>=35,'Too few supported points after rejecting depth outliers');center=np.median(X,axis=0);extent=float(np.max(np.ptp(X,axis=0)));require(extent>1e-6,'Degenerate measured span');scale=span_m/extent
    # Camera-right, camera-forward, camera-up; not a gravity or floor estimate.
    axis=np.array([[1,0,0],[0,0,1],[0,-1,0]],dtype=float);points=(X-center)@axis.T*scale
    # A solution supported only by one small image region is not reliable scene geometry.
    pixels=np.array([o['pixels']['0'] for o in obs]);cells=np.unique(np.floor(pixels/[w/8,h/6]).astype(int),axis=0)
    require(len(cells)>=8 and np.ptp(pixels[:,0])>=w*.12 and np.ptp(pixels[:,1])>=h*.12,'Feature support is too localized for scene reconstruction')
    forms,patches=_patches(points,material,thickness,source)
    for patch in patches:patch['method']='planar_fit'
    relief,relief_proof=_relief(points,obs,(-center)@axis.T*scale,(w,h),material,thickness,source)
    forms+=relief;patches+=relief_proof
    cameras={str(j):{'rotation_camera_space':r.tolist(),'translation_camera_space':t.ravel().tolist(),'projection_camera_space':(K@np.c_[r,t]).tolist(),'center_local_m':(((-r.T@t).ravel()-center)@axis.T*scale).tolist()} for j,(r,t) in sorted(poses.items())}
    return {'schema':'architectural-video-evidence/v1','source':source,'review_required':True,'status':'surface_candidates' if forms else 'points_only','image_size':[w,h],'detection':{'tiles':len(_tiles(w,h)),'pixel_tolerance_scale':round(unit,4)},'intrinsics':{'matrix':K.tolist(),'origin':'supplied_focal' if focal_px is not None else 'bounded_focal_search','principal_point':'image_center_assumed','distortion':'not_estimated','trials':trials},'local_coordinates':{'units':'metres','scale':'authored span, not measured absolute scale','span_m':span_m,'scale_per_baseline_unit':scale,'origin_camera_space':center.tolist(),'axis_from_camera_space':axis.tolist(),'alignment':'first-camera axes; align to world +Z up and a known metric scale before publication'},'seed_view':second,'anchor_occupied_cells':len(cells),'seed_median_parallax_deg':angle,'seed_homography_fraction':planar,'cameras':cameras,'validation_views':checks,'points':[{**o,'local_m':np.round(p,8).tolist()} for p,o in zip(points,obs)],'forms':forms,'patches':patches,'limitations':['Sparse static feature geometry; moving objects and repeated patterns can still contaminate matches.','Focal search is provisional, not full lens calibration; fixed focal and centered principal point assumed.','Planar fits and nonplanar relief meshes are alternative estimated surfaces with authored closure; hidden surfaces are not observations.','Review matching overlays, source proportions, alignment, real openings and surfaces before inserting forms into a set.']}


def reconstruct_video(path,start,end,step,*,focal_px=None,span_m=3.,thickness=.03,material='measured_finish',roi=None):
    import cv2
    p=Path(path);require(p.is_file() and p.stat().st_size<=2_000_000_000,'Provide a bounded local video file')
    require(all(type(x) is int for x in (start,end,step)) and 0<=start<end and 1<=step and end-start<=3600,'Invalid single-shot frame window')
    ids=list(range(start,end,step));require(3<=len(ids)<=12,'Sample 3–12 frames; adjust step or shot window')
    source_sha=_hash_file(p);cap=cv2.VideoCapture(str(p));images=[];shape=None;total=0
    try:
        require(cap.isOpened(),'Cannot open source video');require(cap.set(cv2.CAP_PROP_POS_FRAMES,start),'Cannot seek to requested source frame')
        require(abs(cap.get(cv2.CAP_PROP_POS_FRAMES)-start)<.5,'Video decoder did not seek to requested source frame')
        for index in range(start,ids[-1]+1):            # decoded one at a time; only sampled frames are kept
            ok,im=cap.read();require(ok,'Incomplete source frame window')
            if index not in ids:continue
            require(im.ndim==3 and im.shape[0]*im.shape[1]<=MAX_VIEW_PIXELS,'Source frame exceeds pixel budget')
            shape=shape or im.shape;require(im.shape==shape,'Source dimensions changed')
            total+=im.shape[0]*im.shape[1];require(total<=MAX_TOTAL_PIXELS,'Sampled frames exceed the pixel budget; use fewer views')
            images.append(im)
    finally:cap.release()
    sha=_hash_file(p);require(sha==source_sha,'Source video changed during decoding');report=reconstruct_images(images,focal_px=focal_px,span_m=span_m,thickness=thickness,material=material,roi=roi,source='video sha256:'+sha)
    report['source_video']={'path':str(p.resolve()),'sha256':sha,'frames':ids,'roi':roi};return report,images


def write_review(report,images,destination):
    """A new review directory, with actual sampled frames and matching overlays."""
    import cv2,json,os,tempfile,shutil
    dest=Path(destination);require(not dest.exists(),'Choose a new reconstruction evidence directory');dest.parent.mkdir(parents=True,exist_ok=True)
    tmp=Path(tempfile.mkdtemp(prefix='.world-reconstruction-',dir=dest.parent))
    try:
        for j,im in enumerate(images):
            frame=report['source_video']['frames'][j];raw=tmp/f'frame_{frame:06d}.png';overlay=im.copy()
            for k,point in enumerate(report['points']):
                if str(j) not in point['pixels']:continue
                x,y=map(round,point['pixels'][str(j)]);c=((k*71)%205+50,(k*113)%205+50,(k*37)%205+50);u=_pixel_scale(*im.shape[1::-1]);cv2.circle(overlay,(x,y),round(3*u),c,max(1,round(u)),cv2.LINE_AA)
                if k%5==0:cv2.putText(overlay,str(k),(x+3,y-3),cv2.FONT_HERSHEY_SIMPLEX,.32*u,c,max(1,round(u)),cv2.LINE_AA)
            require(cv2.imwrite(str(raw),im) and cv2.imwrite(str(tmp/f'matches_{frame:06d}.png'),overlay),'Cannot write reconstruction evidence')
        report_path=tmp/'reconstruction.json';report_path.write_text(json.dumps(report,indent=2,ensure_ascii=False,allow_nan=False)+'\n',encoding='utf-8')
        hashes={p.name:_hash_file(p) for p in sorted(tmp.iterdir())};(tmp/'evidence_manifest.json').write_text(json.dumps(hashes,indent=2)+'\n',encoding='utf-8')
        require(not dest.exists(),'Evidence destination already exists');os.rename(tmp,dest)
    finally:
        if tmp.exists():shutil.rmtree(tmp)
    return {'output':str(dest/'reconstruction.json'),'points':len(report['points']),'surface_candidates':len(report['forms']),'review_required':True}


def fit(shell,evidence_directory,patch_ids,*,rotation,translation,scale,review,source_path=None):
    """Align selected reviewed surface candidates to a ``world-shell/v2`` recipe.

    Keep the report and source hashes in provenance, not executable paths.
    A review note records the author's decision; it is not a rendered approval.
    """
    import copy,json
    from fabrication_engine.contracts import vector,number,text,identifier
    from .architecture import SCHEMA,compile_shell
    d=Path(evidence_directory);manifest=json.loads((d/'evidence_manifest.json').read_text(encoding='utf-8'))
    require(isinstance(manifest,dict) and 7<=len(manifest)<=25 and 'reconstruction.json' in manifest,'Invalid reconstruction evidence manifest')
    for name,sha in manifest.items():
        require(Path(name).name==name and (d/name).is_file() and _hash_file(d/name)==sha,'Reconstruction evidence changed: '+name)
    report=json.loads((d/'reconstruction.json').read_text(encoding='utf-8'));require(report.get('schema')=='architectural-video-evidence/v1' and report.get('status')=='surface_candidates','Evidence has no supported surface candidates')
    require(report.get('local_coordinates',{}).get('units')=='metres','Evidence predates metric reconstruction; run world-reconstruct again')
    video=report['source_video'];source=Path(source_path or video['path']);require(source.is_file() and _hash_file(source)==video['sha256'],'Source video differs from evidence; supply the original source path')
    require(set(manifest)=={'reconstruction.json'}|{f'{kind}_{f:06d}.png' for f in video['frames'] for kind in ('frame','matches')},'Reconstruction evidence frame inventory differs')
    require(isinstance(patch_ids,list) and 1<=len(patch_ids)<=32 and len(set(patch_ids))==len(patch_ids),'Select distinct reviewed surface candidate IDs')
    material_ids={f['material'] for f in report['forms'] if f['id'] in patch_ids}
    review=text(review,'review of support, alignment, openings and uncertainty',2048);require(len(review.strip())>=20,'Record the actual candidate review and alignment rationale')
    rx,ry,rz=np.radians(vector(rotation,3,-360,360,'alignment rotation XYZ'));t=np.asarray(vector(translation,3,-160,160,'alignment translation in metres'));scale=number(scale,.01,100,'alignment scale')
    cx,sx,cy,sy,cz,sz=math.cos(rx),math.sin(rx),math.cos(ry),math.sin(ry),math.cos(rz),math.sin(rz)
    R=np.array([[cz,-sz,0],[sz,cz,0],[0,0,1]])@np.array([[cy,0,sy],[0,1,0],[-sy,0,cy]])@np.array([[1,0,0],[0,cx,-sx],[0,sx,cx]])
    require(isinstance(shell,dict) and shell.get('schema')==SCHEMA,f'Fit into a {SCHEMA} recipe');result=copy.deepcopy(shell)
    require(material_ids<=set(result.get('materials',{})),'Shell has no material named '+', '.join(sorted(material_ids-set(result.get('materials',{})))));selected={f['id']:f for f in report['forms']};existing={f['id'] for f in result.get('forms',[])}
    proof={p['id']:p for p in report['patches']};used=set()
    for name in patch_ids:
        identifier(name);require(name in selected and name not in existing,'Unknown or duplicate candidate: '+name)
        support=set(proof[name]['support_points']);require(not used&support,'Overlapping reconstruction alternatives: select one surface route for shared point support');used.update(support)
        form=copy.deepcopy(selected[name]);form['vertices']=np.round(np.asarray(form['vertices'])@R.T*scale+t,8).tolist();form['evidence'].append({'source':'reconstruction report sha256:'+manifest['reconstruction.json'],'confidence':'inferred','description':'Selected candidate '+name+'; local XYZ rotation '+str(list(rotation))+'; translation '+str(list(translation))+'; scale '+str(scale)+'. '+review});result.setdefault('forms',[]).append(form)
    # Compile the real shell (geometry, materials, budgets) before returning it.
    # No registry publication or approval here.
    record=compile_shell(result);x0,y0,x1,y1=record['bounds_m']
    floor=min(level['z_base_m'] for level in result['levels'])-FIT_MARGIN_M
    ceiling=max(level['z_base_m']+level['clear_height_m'] for level in result['levels'])+FIT_HEADROOM_M
    for form in result['forms']:
        if form['id'] not in patch_ids:continue
        lo=np.min(form['vertices'],axis=0);hi=np.max(form['vertices'],axis=0)
        require(lo[0]>=x0-FIT_MARGIN_M and lo[1]>=y0-FIT_MARGIN_M and hi[0]<=x1+FIT_MARGIN_M and hi[1]<=y1+FIT_MARGIN_M and lo[2]>=floor and hi[2]<=ceiling,
                'Fitted surface lies outside the shell envelope: '+form['id']+'; check translation and scale')
    return result
