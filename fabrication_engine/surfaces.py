"""Named physical surfaces, UV atlas packing and rigid triangulated mesh construction.
Coordinates are Blender XYZ, Z up, in studs. Artwork uses top-left pixel origin;
OBJ UVs use bottom-left origin. Every mesh triangle has a named surface.
"""
import math
from .contracts import *

SIDES=('front','back','left','right','top','bottom')


def surface_specs(spec,artworks):
    require(isinstance(spec,dict) and 1<=len(spec)<=128,'Invalid named surface count')
    result={}
    for name,s in sorted(spec.items()):
        identifier(name);fields(s,(),('artwork','color','roughness','metallic','emission','emission_track','ior','transmission','coat','coat_roughness','anisotropy','alpha_mode','alpha_cutoff','normal_map','metallic_map','roughness_map','smooth_shading'),'surface')
        require(('artwork' in s)!=('color' in s),'Each surface needs artwork or a solid color')
        alpha_mode=s.get('alpha_mode','OPAQUE')
        require(alpha_mode in ('OPAQUE','MASK','BLEND'),"alpha_mode must be 'OPAQUE', 'MASK', or 'BLEND'")
        alpha_cutoff=number(s.get('alpha_cutoff',0.5),0,1,'alpha_cutoff')
        if 'artwork' in s:require(s['artwork'] in artworks,'Unknown surface artwork')
        elif alpha_mode=='OPAQUE':require(color(s['color'])[3]==255,'Opaque physical solid surfaces must have alpha=255')
        for mkey in ('normal_map','metallic_map','roughness_map'):
            if mkey in s:require(s[mkey] in artworks or isinstance(s[mkey],str),f'Invalid {mkey} reference')
        if 'smooth_shading' in s:require(type(s['smooth_shading']) is bool,'smooth_shading must be boolean')
        if 'emission_track' in s:
            track=s['emission_track']
            require(isinstance(track,list) and len(track)>=1,'emission_track must be a non-empty list of [frame, strength] pairs')
            for pt in track:
                require(isinstance(pt,(list,tuple)) and len(pt)==2,'emission_track key must be [frame, strength]')
                integer(pt[0],0,1_000_000,'emission_track frame')
                number(pt[1],0,100,'emission_track strength')
        for key,lo,hi in [('ior',1,3),('transmission',0,1),('coat',0,1),('coat_roughness',0,1),('anisotropy',0,1)]:
            if key in s:number(s[key],lo,hi,key)
        entry={**s,'roughness':number(s.get('roughness',.65),0,1,'roughness'),'metallic':number(s.get('metallic',0),0,1,'metallic'),'emission':number(s.get('emission',0),0,100,'emission')}
        if 'alpha_mode' in s:entry['alpha_mode']=alpha_mode
        if 'alpha_cutoff' in s:entry['alpha_cutoff']=alpha_cutoff
        result[name]=entry
    return result


def atlas(surfaces,artworks):
    from PIL import Image
    # Pack deterministically, using replicated edge pixels so linear filtering
    # cannot sample an adjacent design at a UV boundary.
    has_alpha=any(s.get('alpha_mode','OPAQUE')!='OPAQUE' for s in surfaces.values())
    mode='RGBA' if has_alpha else 'RGB'
    pad=8;tiles={}
    for name,s in surfaces.items():
        alpha_mode=s.get('alpha_mode','OPAQUE')
        im=artworks[s['artwork']] if 'artwork' in s else Image.new('RGBA',(16,16),color(s['color']))
        if alpha_mode=='OPAQUE':
            require(im.getchannel('A').getextrema()==(255,255),'Opaque physical artwork must have alpha=255; set alpha_mode="MASK" or "BLEND" for transparency')
        tiles[name]=im.convert(mode)
    require(sum((i.width+2*pad)*(i.height+2*pad) for i in tiles.values())<=MAX_PIXELS,'Texture atlas exceeds pixel budget')
    order=sorted(tiles,key=lambda k:(-tiles[k].height,-tiles[k].width,k))
    layout=None
    for width in (256,512,1024,2048,4096,8192):
        x=y=row=0;positions={};valid=True
        for name in order:
            im=tiles[name];a,b=im.width+2*pad,im.height+2*pad
            if a>width:valid=False;break
            if x+a>width:y+=row;x=row=0
            positions[name]=[x+pad,y+pad,im.width,im.height];x+=a;row=max(row,b)
        height=y+row
        if valid and height<=8192 and width*height<=MAX_PIXELS:
            if layout is None or width*height<layout[0]*layout[1]:layout=(width,height,positions)
    require(layout is not None,'Artwork does not fit bounded atlas; reduce artwork resolution or divide assets')
    w,h,positions=layout;out=Image.new(mode,(w,h))
    for name,(x,y,a,b) in positions.items():
        im=tiles[name];out.paste(im,(x,y))
        out.paste(im.crop((0,0,1,b)).resize((pad,b)),(x-pad,y));out.paste(im.crop((a-1,0,a,b)).resize((pad,b)),(x+a,y))
        out.paste(out.crop((x-pad,y,x+a+pad,y+1)).resize((a+2*pad,pad)),(x-pad,y-pad))
        out.paste(out.crop((x-pad,y+b-1,x+a+pad,y+b)).resize((a+2*pad,pad)),(x-pad,y+b))
    return out,positions


def _box(c):
    fields(c,('id','kind','center','size','surfaces'),('yaw',),'box component')
    x,y,z=vector(c['center'],3,-90,90,'box center');a,b,d=vector(c['size'],3,.001,100,'box size');a/=2;b/=2;d/=2
    lo=[x-a,y-b,z-d];hi=[x+a,y+b,z+d]
    l,m,n=lo;p,q,r=hi
    raw=[[(l,m,n),(p,m,n),(p,m,r),(l,m,r)],[(p,q,n),(l,q,n),(l,q,r),(p,q,r)],[(l,q,n),(l,m,n),(l,m,r),(l,q,r)],[(p,m,n),(p,q,n),(p,q,r),(p,m,r)],[(l,m,r),(p,m,r),(p,q,r),(l,q,r)],[(l,q,n),(p,q,n),(p,m,n),(l,m,n)]]
    mapping=c['surfaces'];require(isinstance(mapping,dict) and set(mapping)==set(SIDES),'Box requires every named face surface')
    yaw=math.radians(number(c.get('yaw',0),-3600,3600,'box yaw'));cs,sn=math.cos(yaw),math.sin(yaw)
    for side,quad in zip(SIDES,raw):
        v=[(x+(u-x)*cs-(v-y)*sn,y+(u-x)*sn+(v-y)*cs,w) for u,v,w in quad]
        for idx in ((0,1,2),(0,2,3)):
            yield mapping[side],side,[v[i] for i in idx], [((0,1),(1,1),(1,0),(0,0))[i] for i in idx]


def _tri_budget(tier='HERO_INTERACTIVE'):
    from .prop_tiers import TIERS
    if tier in TIERS:
        return TIERS[tier].max_tris
    return TIERS['HERO_INTERACTIVE'].max_tris


def _mesh(c, *, max_tris=None):
    fields(c,('id','kind','vertices','uvs','triangles','surfaces'),('tier','smooth_flags','custom_normals'),'mesh component')
    cap=_tri_budget(c.get('tier','HERO_INTERACTIVE')) if max_tris is None else max_tris
    v=c['vertices'];uv=c['uvs'];faces=c['triangles'];names=c['surfaces']
    require(isinstance(v,list) and 3<=len(v)<=max(cap,cap*3) and isinstance(uv,list) and len(uv)==len(v),'Invalid mesh vertex/UV count')
    v=[vector(p,3,-100,100,'mesh vertex') for p in v];uv=[vector(p,2,0,1,'mesh top-left UV') for p in uv]
    require(isinstance(faces,list) and 1<=len(faces)<=cap and isinstance(names,list) and len(names)==len(faces),'Mesh requires one surface per triangle')
    for i,(f,s) in enumerate(zip(faces,names)):
        require(isinstance(f,list) and len(f)==3 and all(type(j) is int and 0<=j<len(v) for j in f) and len(set(f))==3,'Invalid mesh triangle')
        yield s,'triangle_'+str(i),[v[j] for j in f],[uv[j] for j in f]


def triangles(c, *, max_tris=None):
    require(isinstance(c,dict),'Component must be object')
    kind=c.get('kind')
    if kind=='box':yield from _box(c)
    elif kind=='mesh':yield from _mesh(c,max_tris=max_tris)
    elif kind=='rounded_panel':
        fields(c,('id','kind','center','size','radius','surfaces'),('segments','yaw'),'rounded panel')
        center=vector(c['center'],3,-90,90,'panel center');dims=vector(c['size'],3,.001,100,'panel dimensions')
        radius=number(c['radius'],.0001,min(dims[0],dims[2])/2,'panel radius')
        n=integer(c.get('segments',8),2,32,'corner segments');yaw=math.radians(number(c.get('yaw',0),-3600,3600,'panel yaw'))
        mapping=c['surfaces'];require(isinstance(mapping,dict) and set(mapping)=={'front','back','edge'},'Rounded panel needs front, back and edge surfaces')
        from visual_asset_engine.modeling.construction_geometry import rounded_panel_triangles
        for side,v,uv in rounded_panel_triangles(center,dims,radius,n,yaw):
            yield mapping[side],side,v,uv
    elif kind=='native_surface':
        fields(c,('id','kind','portable','surface','studs_per_unit','offset'),('yaw','tier'),'native surface')
        cap=_tri_budget(c.get('tier','HERO_INTERACTIVE')) if max_tris is None else max_tris
        from studio_core.types import token
        import re
        snap=fields(c['portable'],('geometry','attributes','source_vertex_lineage','evidence'),label='portable native geometry')
        e=snap['evidence'];require(isinstance(e,dict) and e.get('schema')=='studio-native-portable-foundation/v1','Expected inspected portable native geometry')
        require(not snap['attributes'],'Skinned or shape-key geometry requires the native articulated publication route')
        require(isinstance(e.get('source_sha256'),str) and re.fullmatch(r'[0-9a-f]{64}',e['source_sha256']) and isinstance(e.get('inspection_sha256'),str) and re.fullmatch(r'[0-9a-f]{64}',e['inspection_sha256']),'Portable geometry requires exact source and inspection fingerprints')
        require(token(snap['geometry'])==e.get('geometry_sha256') and token(snap['attributes'])==e.get('attributes_sha256'),'Portable geometry fingerprint differs')
        g=fields(snap['geometry'],('vertices','faces','uvs'),label='portable mesh')
        vs=g['vertices'];uv=g['uvs'];fs=g['faces'];lineage=snap['source_vertex_lineage']
        require(isinstance(vs,list) and 3<=len(vs)<=max(cap,cap*3) and isinstance(uv,list) and len(uv)==len(vs) and isinstance(lineage,list) and len(lineage)==len(vs) and all(type(i) is int and i>=0 for i in lineage),'Invalid portable vertex, UV or lineage count')
        require(isinstance(fs,list) and 1<=len(fs)<=cap,'Portable triangle budget exceeded')
        scale=number(c['studs_per_unit'],.00001,1000,'native scale');off=vector(c['offset'],3,-100,100,'native offset');a=math.radians(number(c.get('yaw',0),-3600,3600,'native yaw'))
        ca,sa=math.cos(a),math.sin(a);vertices=[]
        for v in vs:
            x,y,z=vector(v,3,-10000,10000,'native vertex')
            vertices.append([off[0]+scale*(ca*x-sa*y),off[1]+scale*(sa*x+ca*y),off[2]+scale*z])
        # Blender corner UV origin is bottom-left; fabrication local UV is top-left.
        coords=[[u,1-v] for u,v in [vector(q,2,0,1,'native UV') for q in uv]]
        yield from _mesh({'id':c['id'],'kind':'mesh','vertices':vertices,'uvs':coords,'triangles':fs,'surfaces':[c['surface']]*len(fs)},max_tris=cap)
    else:raise ValueError('Unknown physical component kind: '+str(kind))


def geometry(components,surfaces,positions,atlas_size,*,tier='HERO_INTERACTIVE'):
    cap=_tri_budget(tier)
    require(isinstance(components,list) and 1<=len(components)<=256,'Invalid physical component count');w,h=atlas_size
    lines=[];faces=[];maps={};seen=set();used=set();index=0
    for c in components:
        require(isinstance(c,dict),'Component must be object');name=identifier(c.get('id'));require(name not in seen,'Duplicate component id');seen.add(name)
        kind=c.get('kind')
        for s,side,v,uv in triangles(c,max_tris=cap):
            identifier(s);require(s in surfaces,'Unknown component surface '+s);used.add(s)
            require(len(faces)<cap,f'Geometry triangle budget exceeded ({cap} for tier {tier})')
            a,b=[tuple(v[j][i]-v[0][i] for i in range(3)) for j in (1,2)];cross=(a[1]*b[2]-a[2]*b[1],a[2]*b[0]-a[0]*b[2],a[0]*b[1]-a[1]*b[0]);length=math.sqrt(sum(t*t for t in cross));require(length>1e-8,'Degenerate physical triangle')
            det=(uv[1][0]-uv[0][0])*(uv[2][1]-uv[0][1])-(uv[2][0]-uv[0][0])*(uv[1][1]-uv[0][1]);require('artwork' not in surfaces[s] or abs(det)>1e-9,'Degenerate artwork UV triangle')
            x,y,tw,th=positions[s];mapped=[((x+.5+u*(tw-1))/w,1-(y+.5+t*(th-1))/h) for u,t in uv]
            lines.extend('v '+' '.join(format(t,'.17g') for t in p) for p in v);lines.extend('vt '+' '.join(format(t,'.17g') for t in p) for p in mapped)
            lines.append('vn '+' '.join(format(t/length,'.17g') for t in cross));normal=len(faces)+1
            lines.append('f '+' '.join(f'{index+j}/{index+j}/{normal}' for j in (1,2,3)));index+=3;faces.append(s)
            if kind in ('box','rounded_panel'):maps.setdefault(name+':'+side,{'surface':s,'triangles':[]})['triangles'].append(len(faces)-1)
            else:maps.setdefault(name+':'+s,{'surface':s,'triangles':[]})['triangles'].append(len(faces)-1)
    require(used==set(surfaces),'Every named surface must be used on physical geometry')
    return '\n'.join(lines)+'\n',faces,maps
