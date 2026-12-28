"""Orthographic, reviewer-guided image projection to actual per-part UV triangles."""
from studio_core import extensions
from pathlib import Path
import struct,tempfile,copy
import numpy as np
from PIL import Image
from reference_engine.common import read,write,digest,identifier
from character_engine import geometry; library=extensions.lazy('character_library')
from . import images
need=images.need
# Image horizontal axis (viewer-right), vertical axis (viewer-down), face normal, in R6 space.
AXES={'front':((-1,0,0),(0,-1,0),(0,0,-1)),'back':((1,0,0),(0,-1,0),(0,0,1)),'left':((0,0,1),(0,-1,0),(-1,0,0)),'right':((0,0,-1),(0,-1,0),(1,0,0)),'top':((1,0,0),(0,0,1),(0,1,0)),'bottom':((1,0,0),(0,0,-1),(0,-1,0))}
PARTS=set(geometry.PARTS)-{'Head'}

def occlusion_free(mesh,face,points,resolution=256):
    """1 where no other triangle of the part lies in front along the view normal."""
    u,v,n=(np.asarray(a,float) for a in AXES[face]);V=np.asarray(mesh['verts'],float);plane=np.stack([V@u,V@v],axis=1);lo=plane.min(0);span=np.maximum(plane.max(0)-lo,1e-9)
    xy=(plane-lo)/span*(resolution-1);height=V@n;depth=np.full((resolution,resolution),-np.inf)
    for f in mesh['faces']:
        a,b,c=xy[list(f)];d1,d2=b-a,c-a;area=d1[0]*d2[1]-d1[1]*d2[0]
        if abs(area)<1e-12:continue
        l=np.floor(np.min([a,b,c],axis=0)).astype(int);r=np.ceil(np.max([a,b,c],axis=0)).astype(int)+1
        gx,gy=np.meshgrid(np.arange(l[0],min(r[0],resolution)),np.arange(l[1],min(r[1],resolution)));dx,dy=gx-a[0],gy-a[1]
        b1=(dx*d2[1]-dy*d2[0])/area;b2=(d1[0]*dy-d1[1]*dx)/area;inside=(b1>=-1e-7)&(b2>=-1e-7)&(b1+b2<=1+1e-7)
        if inside.any():
            h=height[list(f)];z=(1-b1-b2)*h[0]+b1*h[1]+b2*h[2];np.maximum.at(depth,(gy[inside],gx[inside]),z[inside])
    cell=np.clip(np.round((np.stack([points@u,points@v],axis=1)-lo)/span*(resolution-1)).astype(int),0,resolution-1)
    tolerance=max(float(np.linalg.norm(V.max(0)-V.min(0)))*.02,1e-6)
    return (points@n>=depth[cell[:,1],cell[:,0]]-tolerance).astype(np.float32)


def write_exr(path,planes):
    """Uncompressed 32-bit float scanline EXR from an (H,W,4) RGBA array."""
    h,w=planes.shape[:2]
    def attribute(name,kind,value):return name.encode()+b'\0'+kind.encode()+b'\0'+struct.pack('<i',len(value))+value
    channels=b''.join(c+b'\0'+struct.pack('<iB3xii',2,0,1,1) for c in (b'A',b'B',b'G',b'R'))+b'\0'
    window=struct.pack('<iiii',0,0,w-1,h-1)
    header=(struct.pack('<ii',20000630,2)+attribute('channels','chlist',channels)+attribute('compression','compression',b'\0')
            +attribute('dataWindow','box2i',window)+attribute('displayWindow','box2i',window)+attribute('lineOrder','lineOrder',b'\0')
            +attribute('pixelAspectRatio','float',struct.pack('<f',1))+attribute('screenWindowCenter','v2f',struct.pack('<ff',0,0))
            +attribute('screenWindowWidth','float',struct.pack('<f',1))+b'\0')
    row=8+w*16;start=len(header)+8*h
    with open(path,'wb') as f:
        f.write(header);f.write(struct.pack('<%dQ'%h,*(start+i*row for i in range(h))))
        for y in range(h):
            f.write(struct.pack('<ii',y,w*16));f.write(np.ascontiguousarray(planes[y][:,[3,2,1,0]].T,dtype='<f4').tobytes())


# provenance.exr: R status, G view, B cos(theta), A unoccluded.
STATUS_PROJECTED,STATUS_MASKED=1.0,0.5


def project_region(atlas,mesh,face,patch,provenance=None):
    """Map selected surface triangles; no depth inference or automatic hidden-side synthesis."""
    need(face in AXES,'Invalid surface');h,w=atlas.shape[:2];u,v,n=np.asarray(AXES[face]);V=np.asarray(mesh['verts'],float);T=np.asarray(mesh['uvs'],float);N=np.asarray(mesh['normals'],float);xy=np.stack([V@u,V@v],axis=1);lo=xy.min(0);span=xy.max(0)-lo;need(np.all(span>1e-8),'Degenerate projected bounds');xy=(xy-lo)/span
    P=T*np.array([w,h]);patch=np.asarray(patch.convert('RGBA'));covered=np.zeros((h,w),bool);painted=np.zeros_like(covered)
    for f in mesh['faces']:
        f=np.asarray(f);normal=N[f].mean(0);mag=np.linalg.norm(normal)
        if mag<1e-8 or normal@n/mag<.70:continue
        t=P[f];a,b,c=t;d1=b-a;d2=c-a;area=d1[0]*d2[1]-d1[1]*d2[0]
        if abs(area)<1e-9:continue
        l=np.maximum(np.floor(t.min(0)).astype(int),0);r=np.minimum(np.ceil(t.max(0)).astype(int),[w,h]);
        if np.any(r<=l):continue
        gx,gy=np.meshgrid(np.arange(l[0],r[0])+.5,np.arange(l[1],r[1])+.5);dx=gx-a[0];dy=gy-a[1];b1=(dx*d2[1]-dy*d2[0])/area;b2=(d1[0]*dy-d1[1]*dx)/area;b0=1-b1-b2;inside=(b0>=-1e-7)&(b1>=-1e-7)&(b2>=-1e-7)
        inside &= ~covered[l[1]:r[1],l[0]:r[0]]
        if not inside.any():continue
        yy,xx=np.nonzero(inside);yy+=l[1];xx+=l[0];bary=np.stack([b0[inside],b1[inside],b2[inside]],axis=1);pts=bary@xy[f];sx=np.clip(np.round(pts[:,0]*(patch.shape[1]-1)).astype(int),0,patch.shape[1]-1);sy=np.clip(np.round(pts[:,1]*(patch.shape[0]-1)).astype(int),0,patch.shape[0]-1);src=patch[sy,sx];alpha=src[:,3:4]/255;dst=atlas[yy,xx,:3];atlas[yy,xx,:3]=np.uint8(np.round(src[:,:3]*alpha+dst*(1-alpha)));covered[yy,xx]=True;painted[yy[alpha[:,0]>0],xx[alpha[:,0]>0]]=True
        if provenance is not None:
            provenance[yy,xx]=np.stack([np.where(alpha[:,0]>0,STATUS_PROJECTED,STATUS_MASKED),np.full(len(xx),(list(AXES).index(face)+1)/len(AXES)),np.full(len(xx),normal@n/mag),occlusion_free(mesh,face,bary@V[f])],axis=1)
    return covered,painted

def audit_imported_uv(data,shape):
    """Conservative texel-interior overlap and degenerate UV check, before any projection.
    Subpixel overlaps can escape raster checks. Complex high-poly UVs need an authored atlas.
    """
    h,w=shape;occupancy=np.zeros((h,w),bool);total=sum(len(data['parts'][p]['faces']) for p in PARTS);need(total<=20000,'Imported UV audit limited to 20,000 body triangles; supply a reviewed authored atlas')
    for part in sorted(PARTS):
        mesh=data['parts'][part];T=np.asarray(mesh['uvs'],float);need(np.isfinite(T).all() and (T>=0).all() and (T<=1).all(),'Imported UV outside atlas');P=T*np.array([w,h])
        for f in mesh['faces']:
            t=P[f];a,b,c=t;d1=b-a;d2=c-a;area=d1[0]*d2[1]-d1[1]*d2[0];need(abs(area)>1e-8,'Imported UV has a degenerate triangle; unwrap the model before projecting');lo=np.maximum(np.floor(t.min(0)).astype(int),0);hi=np.minimum(np.ceil(t.max(0)).astype(int),[w,h]);need(np.all(hi>lo),'Imported UV has no valid atlas area');gx,gy=np.meshgrid(np.arange(lo[0],hi[0])+.5,np.arange(lo[1],hi[1])+.5);dx=gx-a[0];dy=gy-a[1];b1=(dx*d2[1]-dy*d2[0])/area;b2=(d1[0]*dy-d1[1]*dx)/area;b0=1-b1-b2;inside=(b0>1e-6)&(b1>1e-6)&(b2>1e-6)
            dst=occupancy[lo[1]:hi[1],lo[0]:hi[0]];need(not (inside&dst).any(),'Imported UV overlap detected; unwrap/repack before image projection');dst|=inside
    return int(occupancy.sum())

def build(recipe,output):
    p=Path(recipe).resolve(strict=True);r=read(p);need(set(r)<={'reference_set','identity_asset','outfit_name','patches','clothing','accessories','fabric','description'},'Unknown projection recipe field');asset=r['identity_asset'];m=library.validate_asset(asset);need(m and m['kind']=='identity','Provide a managed canonical identity');folder=library.asset(asset);d=read(folder/'avatar.json');need(d.get('body_uv_projection',True) or d.get('imported_model'),'Model UV is not compatible with image projection');ref_dir,ref=images.get(r['reference_set']);patches=r['patches'];need(isinstance(patches,list) and 1<=len(patches)<=30,'Provide 1..30 reviewed surface patches');out=Path(output).resolve();need(not out.exists(),'Output workspace exists; choose a new directory');out.parent.mkdir(parents=True,exist_ok=True)
    atlas=np.array(Image.open(folder/'body.png').convert('RGBA'));uv_audit=audit_imported_uv(d,atlas.shape[:2]) if d.get('imported_model') else None;used=np.zeros(atlas.shape[:2],bool);provenance=np.zeros(atlas.shape[:2]+(4,),np.float32);reports=[];seen=set();refs=set()
    with tempfile.TemporaryDirectory(dir=out.parent) as t:
        stage=Path(t)/'work';stage.mkdir()
        for k,item in enumerate(patches):
            need(set(item)<={'image','part','surface','quad','mask','notes','size'},'Unknown patch field');key=(item['part'],item['surface']);need(key[0] in PARTS and key[1] in AXES and key not in seen,'Invalid or duplicate part/surface');seen.add(key);need(isinstance(item.get('notes'),str) and item['notes'].strip(),'Each patch needs actual observation/approximation notes');im,row=images.image(r['reference_set'],item['image']);refs.add(str(ref_dir/row['original']));mask=None
            if 'mask' in item:maskpath=images.local(p.parent,item['mask']);mask=images.load_image(maskpath);refs.add(str(maskpath))
            patch=images.region(im,item['quad'],item.get('size',[512,512]),mask);patch.save(stage/f'patch_{k:02d}.png');cov,paint=project_region(atlas,d['parts'][key[0]],key[1],patch,provenance);need(cov.any() and paint.any(),'Patch projects no visible pixels');need(not (used&cov).any(),'UV overlap with another selected surface; use separately reviewed atlas or fix UVs');used|=cov;reports.append({'part':key[0],'surface':key[1],'reference':item['image'],'quad':item['quad'],'notes':item['notes'],'surface_texels':int(cov.sum()),'painted_texels':int(paint.sum()),'coverage_fraction':float(paint.sum()/cov.sum()),'palette':images.palette(patch)})
        Image.fromarray(atlas).save(stage/'body.png');write_exr(stage/'provenance.exr',provenance);rr={'kind':'outfit','identity':m['identity'],'version':m['version'],'outfit_name':identifier(r['outfit_name']),'description':r.get('description','Reviewed image projection'),'atlas':'body.png','references':sorted(refs)}
        # Component paths are relative to original recipe, not the new workspace.
        for field in ('clothing','accessories'):
            if field in r:
                rr[field]=copy.deepcopy(r[field]);
                for comp in rr[field]:
                    for prop in ('mesh','texture'):
                        if prop in comp:comp[prop]=str(images.local(p.parent,comp[prop]))
        if 'fabric' in r:
            rr['fabric']=copy.deepcopy(r['fabric'])
            for k in ('normal','roughness_map','mask'):
                if k in rr['fabric']:rr['fabric'][k]=str(images.local(p.parent,rr['fabric'][k]))
        write(stage/'outfit.json',rr);write(stage/'projection_report.json',{'schema':1,'reference_set':r['reference_set'],'reference_manifest_sha256':digest(ref_dir/'manifest.json'),'identity_hash':m['identity_hash'],'imported_uv_audited_texels':uv_audit,'patches':reports,'unmapped_surfaces':[list(k) for k in sorted({(a,b) for a in PARTS for b in AXES}-seen)],'limits':'Selected orthographic texture projection only; existing atlas retained on unmapped/masked regions. Lighting and occlusion may be baked into input. Not a fit or rendered appearance guarantee.'})
        dependency_files=set(refs)
        for field in ('clothing','accessories'):
            for comp in rr.get(field,[]):
                for key in ('mesh','texture'):
                    if key in comp:dependency_files.add(comp[key])
        for k in ('normal','roughness_map','mask'):
            if k in rr.get('fabric',{}):dependency_files.add(rr['fabric'][k])
        write(stage/'projection_seal.json',{'schema':1,'files':{f.name:digest(f) for f in stage.iterdir() if f.is_file()},'dependencies':{str(x):digest(x) for x in sorted(dependency_files)}});stage.rename(out)
    return out


def publish(recipe):
    p=Path(recipe).resolve(strict=True);need(p.name=='outfit.json','Publish a generated outfit.json workspace');d=p.parent;seal=read(d/'projection_seal.json');need(seal['schema']==1,'Invalid projection seal');need(set(seal['files'])>={'outfit.json','body.png','projection_report.json'},'Incomplete projection seal')
    for name,h in seal['files'].items():
        f=d/name;need(f.parent==d and f.is_file() and digest(f)==h,'Projection workspace changed; regenerate projection')
    for f,h in seal['dependencies'].items():need(Path(f).is_file() and digest(f)==h,'Reference or component input changed; regenerate projection')
    report=read(d/'projection_report.json');ref,meta=images.get(report['reference_set']);need(digest(ref/'manifest.json')==report['reference_manifest_sha256'],'Reference manifest changed; regenerate projection');r=read(p);canonical=r['identity']+'_v'+str(r['version']);m=library.validate_asset(canonical);need(m and m['identity_hash']==report['identity_hash'],'Identity changed; regenerate projection');return library.build(p)
