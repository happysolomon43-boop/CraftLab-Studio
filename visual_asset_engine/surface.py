"""Automatic per-triangle UV atlas and evidence-projected texture with visibility testing."""
from pathlib import Path
import numpy as np
from PIL import Image
from reference_engine.common import digest
from rigging_engine.solve import array
from visual_asset_engine.uv_pack import chart_texels, pack_triangles, texel_uvs


def parse_obj(path):
    vertices=[];faces=[]
    for line in Path(path).read_text(encoding='utf8').splitlines():
        f=line.split()
        if not f or f[0].startswith('#'):continue
        if f[0]=='v':vertices.append([float(x) for x in f[1:4]])
        elif f[0]=='f':
            if len(f)!=4:raise ValueError('Only triangulated OBJ supported')
            ids=[int(x.split('/')[0]) for x in f[1:]];faces.append([i-1 if i>0 else len(vertices)+i for i in ids])
    v=np.asarray(vertices,float);f=np.asarray(faces,int)
    if v.ndim!=2 or v.shape[1]!=3 or not np.isfinite(v).all() or not 3<=len(v)<=60000 or f.ndim!=2 or f.shape[1]!=3 or not 1<=len(f)<=12000 or np.any(f<0) or np.any(f>=len(v)):raise ValueError('Invalid OBJ geometry')
    if np.any(np.linalg.norm(np.cross(v[f[:,1]]-v[f[:,0]],v[f[:,2]]-v[f[:,0]]),axis=1)<1e-10):raise ValueError('Degenerate triangle')
    return v,f


def _source(view, base, vertices, faces):
    """Load one calibrated view and rasterize its camera depth test."""
    path=(base/view['image']).resolve()
    if not path.is_relative_to(base):raise ValueError('Image escapes recipe directory')
    P=array(view['projection'],(3,4),'projection');center=array(view['center'],(3,),'camera center')
    if np.linalg.norm(P@np.r_[center,1])>1e-4*max(1,np.linalg.norm(P)):raise ValueError('Camera center inconsistent with projection')
    with Image.open(path) as im:
        if max(im.size)>2048:raise ValueError('Source view exceeds 2048px')
        rgb=np.asarray(im.convert('RGBA'))
    h,w=rgb.shape[:2];q=np.c_[vertices,np.ones(len(vertices))]@P.T;z=q[:,2]
    xy=q[:,:2]/np.where(z[:,None]>1e-8,z[:,None],1.);depth=np.full((h,w),np.inf)
    for ids in faces:
        if np.any(z[ids]<=1e-8):continue
        pts=xy[ids];lo=np.maximum(np.ceil(pts.min(axis=0)).astype(int),0);hi=np.minimum(np.floor(pts.max(axis=0)).astype(int),[w-1,h-1])
        if np.any(lo>hi):continue
        A=np.c_[pts,np.ones(3)].T
        if abs(np.linalg.det(A))<1e-10:continue
        X,Y=np.meshgrid(np.arange(lo[0],hi[0]+1),np.arange(lo[1],hi[1]+1))
        b=np.linalg.solve(A,np.stack([X.ravel(),Y.ravel(),np.ones(X.size)]));ok=np.min(b,axis=0)>=-1e-7
        ds=1/np.maximum(b.T@(1/z[ids]),1e-12);xx=X.ravel()[ok];yy=Y.ravel()[ok]
        depth[yy,xx]=np.minimum(depth[yy,xx],ds[ok])
    return P,center,rgb,depth,digest(path)


def atlas(mesh,views,base,output,resolution=1024):
    """Pack independent triangle charts and project visible RGB evidence.
    Unknown texels are explicitly transparent; no hidden detail synthesized.
    """
    v,f=parse_obj(mesh);base=Path(base).resolve();out=Path(output)
    if type(resolution) is not int or not 128<=resolution<=4096 or not isinstance(views,list) or not 1<=len(views)<=12 or out.exists():raise ValueError('Invalid atlas parameters/output')
    charts=pack_triangles(v,f,resolution)
    sources=[_source(view,base,v,f) for view in views]
    canvas=np.zeros((resolution,resolution,4),np.uint8);covered=0;total=0
    for i,ids in enumerate(f):
        X,Y,bary,inside=chart_texels(charts[i],resolution);p=bary@v[ids]
        normal=np.cross(v[ids[1]]-v[ids[0]],v[ids[2]]-v[ids[0]]);normal/=np.linalg.norm(normal)
        best=np.zeros(len(p));colors=np.zeros((len(p),4),np.uint8)
        for P,C,rgb,depth,_ in sources:
            q=np.c_[p,np.ones(len(p))]@P.T;z=q[:,2];xy=np.rint(q[:,:2]/np.where(z[:,None]>1e-8,z[:,None],1)).astype(int);a,b=xy.T;valid=(z>1e-8)&(a>=0)&(b>=0)&(a<rgb.shape[1])&(b<rgb.shape[0]);k=np.flatnonzero(valid)
            if not len(k):continue
            direction=C-p[k];score=(direction@normal)/np.maximum(np.linalg.norm(direction,axis=1),1e-9);visible=(score>best[k])&(rgb[b[k],a[k],3]>127)&(abs(depth[b[k],a[k]]-z[k])<=np.maximum(.03,.02*z[k]));k=k[visible];best[k]=score[visible];colors[k]=rgb[b[k],a[k]]
        canvas[Y,X]=colors;covered+=int(np.count_nonzero(best[inside]));total+=int(inside.sum())
    if not covered:raise ValueError('No visible texture evidence; check mesh winding and cameras')
    uv=texel_uvs(charts,resolution).reshape(-1,2).tolist()
    # Publication into an unused directory; OBJ + MTL + RGBA texture + report.
    out.mkdir(parents=True,exist_ok=False)
    try:
        Image.fromarray(canvas).save(out/'texture.png');(out/'mesh.mtl').write_text('newmtl evidence\nKd 1 1 1\nmap_Kd texture.png\n',encoding='utf8')
        with (out/'mesh.obj').open('x',encoding='utf8') as fp:
            fp.write('mtllib mesh.mtl\nusemtl evidence\n');fp.writelines('v '+' '.join(map(str,p))+'\n' for p in v);fp.writelines('vt '+' '.join(map(str,p))+'\n' for p in uv)
            for i,ids in enumerate(f):fp.write('f '+' '.join(f'{j+1}/{i*3+k+1}' for k,j in enumerate(ids))+'\n')
        from reference_engine.common import write
        result={'source_mesh_sha256':digest(mesh),'view_hashes':[s[-1] for s in sources],'covered_texels':covered,'chart_texels':total,'coverage':covered/total,'requires_review':True,'limits':'Independent triangle charts; calibrated evidence only, unknown texels transparent. No unseen surface recovery.'};write(out/'report.json',result);return result
    except BaseException:
        import shutil;shutil.rmtree(out);raise
