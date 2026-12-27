"""Reconstruct reviewed static architectural vertices from calibrated views.

Projection matrices are supplied in the final studio stud coordinate system.
Correspondence, topology and hidden/estimated points are explicit design inputs.
No automatic camera calibration, semantic inference or hidden-surface recovery.
"""
import math
from fabrication_engine.contracts import fields, require, text, identifier, number, vector


def reconstruct(raw):
    import numpy as np
    cameras=raw['cameras'];require(isinstance(cameras,dict) and 2<=len(cameras)<=16,'Reconstruction needs 2–16 calibrated views')
    projections={};centers={};sources={}
    for name,c in sorted(cameras.items()):
        identifier(name);fields(c,('projection','source'),label='calibrated architectural view');sources[name]=text(c['source'],'source frame or still',1024)
        p=c['projection'];require(isinstance(p,list) and len(p)==3,'Projection must be 3x4');p=np.array([vector(r,4,-1e9,1e9,'camera projection row') for r in p],dtype=float)
        norm=np.linalg.norm(p[2,:3]);require(norm>1e-9 and np.linalg.matrix_rank(p[:,:3])==3,'Degenerate or non-perspective camera')
        p=p/norm;projections[name]=p;centers[name]=np.linalg.solve(p[:,:3],-p[:,3])
    require(len(set(sources.values()))>=2,'At least two distinct source views required')
    limit=number(raw.get('max_error_px',2),.05,10,'reprojection tolerance');minimum=number(raw.get('min_confidence',.6),.1,1,'minimum confidence');angle=number(raw.get('min_angle_deg',2),.5,30,'minimum parallax')
    points=raw['vertices'];require(isinstance(points,list) and 4<=len(points)<=1024,'Reconstruction needs 4–1024 reviewed vertices')
    vertices=[];proof=[];names=set();observed=0
    for row in points:
        fields(row,('id',),('observations','point','confidence','reason'),'reconstruction point');name=identifier(row['id']);require(name not in names,'Duplicate reconstruction point');names.add(name)
        if 'observations' not in row:
            require(set(row)=={'id','point','confidence','reason'} and row['confidence'] in ('stated','inferred','authored'),'Unseen point needs a stated, inferred or authored closure');v=vector(row['point'],3,-162,162,'authored closure');proof.append({'id':name,'confidence':row['confidence'],'reason':text(row['reason'],'closure rationale',1024)});vertices.append(v);continue
        require(set(row)=={'id','observations'},'Observed and authored point routes are distinct');obs=row['observations'];require(isinstance(obs,dict) and 2<=len(obs)<=16 and set(obs)<=set(cameras),'Invalid architectural correspondences')
        rows=[];used=[]
        for view,value in sorted(obs.items()):
            x,y,c=vector(value,3,0,1e6,'pixel correspondence');require(c<=1,'Invalid correspondence confidence')
            if c<minimum:continue
            p=projections[view];rows.extend([math.sqrt(c)*(x*p[2]-p[0]),math.sqrt(c)*(y*p[2]-p[1])]);used.append((view,x,y))
        require(len(used)>=2 and len({sources[v] for v,_,_ in used})>=2,'Point needs two confident distinct calibrated views: '+name)
        _,s,vt=np.linalg.svd(np.asarray(rows));h=vt[-1];require(s[-2]>1e-8 and abs(h[3])>1e-8,'Degenerate triangulation: '+name);v=h[:3]/h[3]
        require(np.isfinite(v).all() and np.max(abs(v))<=162,'Reconstructed vertex outside studio envelope')
        v=np.round(v,8);errors={};rays=[]
        for view,x,y in used:
            q=projections[view]@np.r_[v,1.];require(q[2]>1e-8,'Reconstruction point behind camera: '+name);err=float(np.linalg.norm(q[:2]/q[2]-[x,y]));require(err<=limit,'Reprojection exceeds tolerance: '+name);errors[view]=round(err,6)
            ray=v-centers[view];n=np.linalg.norm(ray);require(n>1e-8,'Camera coincides with reconstructed point');rays.append(ray/n)
        spread=max(math.degrees(math.acos(float(np.clip(abs(a@b),0,1)))) for i,a in enumerate(rays) for b in rays[i+1:]);require(spread>=angle,'Insufficient calibrated parallax: '+name)
        observed+=1;vertices.append(v.tolist());proof.append({'id':name,'confidence':'observed','views':sorted(errors),'reprojection_px':errors,'parallax_deg':round(spread,6)})
    require(observed>=3,'Reconstruction must include at least three measured vertices')
    return vertices,{'views':sources,'points':proof,'observed_vertices':observed,'estimated_or_authored_vertices':len(vertices)-observed,'max_error_px':limit,'min_angle_deg':angle}
