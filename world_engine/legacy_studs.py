"""Legacy studs set compiler (architectural-set/v1) for the Roblox renderer.

Kept unchanged for existing publications until its readers are rewired; new worlds
use the metric world-shell/v2 compiler in architecture.py.
All coordinates are studs, Z up. Walls and fixtures may rotate; measured contours and meshes support irregular structures.
No input code, network access or Blender dependency at authoring time.
"""
import hashlib
import json
import math
from copy import deepcopy
from fabrication_engine.contracts import fields, require, number, vector, integer, text, color, identifier
from reference_engine.common import digest, read

SCHEMA = 'architectural-set/v1'
MAX_OBJECTS = 2048
SURFACES = ('grass','concrete','tile','wood','carpet','asphalt')
LOOKS = ('day','night','hall','hall_night','room','dusk','aerial','interior')


def fingerprint(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':'),ensure_ascii=False,allow_nan=False).encode()).hexdigest()


def rows(value, limit, label, minimum=0):
    require(isinstance(value,list) and minimum<=len(value)<=limit, 'Invalid '+label+' count')
    return value


def bounds(value):
    x,y,u,v=vector(value,4,-160,160,'bounds')
    require(u-x>=.1 and v-y>=.1,'Empty or reversed bounds')
    return [x,y,u,v]


def inside(inner, outer):
    return all(inner[i]>=outer[i]-1e-7 for i in (0,1)) and all(inner[i]<=outer[i]+1e-7 for i in (2,3))


def overlap(a,b):
    return min(a[2],b[2])-max(a[0],b[0])>1e-7 and min(a[3],b[3])-max(a[1],b[1])>1e-7


def palette(raw):
    require(isinstance(raw,dict) and 1<=len(raw)<=64,'Invalid material palette')
    result={}
    for name,value in sorted(raw.items()):
        identifier(name);fields(value,('color',),('roughness','metallic','transmission','ior','emission','bump','scale'),'finish')
        require(color(value['color'])[3]==255 and len(value['color'])==7,'Architectural finish requires opaque RGB')
        item={'color':value['color'],'roughness':number(value.get('roughness',.65),0,1,'roughness'),'metallic':number(value.get('metallic',0),0,1,'metallic'),'transmission':number(value.get('transmission',0),0,1,'transmission'),'ior':number(value.get('ior',1.45),1,2.5,'ior'),'emission':number(value.get('emission',0),0,5,'emission'),'bump':number(value.get('bump',0),0,.2,'bump'),'scale':number(value.get('scale',8),.1,200,'texture scale')}
        require(not(item['metallic'] and item['transmission']),'Choose metal or transmission, not both')
        result[name]=item
    return result


def footprint(pos,size,yaw):
    c,s=abs(math.cos(math.radians(yaw))),abs(math.sin(math.radians(yaw)))
    a,b=(size[0]*c+size[1]*s)/2,(size[0]*s+size[1]*c)/2
    return [pos[0]-a,pos[1]-b,pos[0]+a,pos[1]+b]


class Compiler:
    def __init__(self,spec):
        fields(spec,('name','kind','use','bounds','materials','floor','walls'),('look','surface','zones','fixtures','assets','lights','routes','ceiling','forms','dressing'),'architectural world')
        require(spec['kind']=='architecture','Invalid architectural world kind')
        self.spec=deepcopy(spec);self.name=identifier(spec['name']);require(not self.name.endswith('_night'),'Use the look field instead of the reserved _night suffix');self.stage=bounds(spec['bounds']);self.materials=palette(spec['materials']);self.objects=[];self.ids=set();self.walls={};self.supports={};self.dependencies={};self.openings=[];self.zones=[];self.mounts=[];self.asset_bounds=[]
        self.use=text(spec['use'],'location use');self.look=spec.get('look','room');self.surface=spec.get('surface','tile');require(self.look in LOOKS and self.surface in SURFACES,'Invalid world look or floor surface')
        require(max(self.stage[2]-self.stage[0],self.stage[3]-self.stage[1])<=160,'Architectural span exceeds budget')

    def add(self, row):
        name=row['id'];identifier(name);require(name not in self.ids,'Duplicate architectural component '+name);require(len(self.objects)<MAX_OBJECTS,'Architectural object budget exceeded');self.ids.add(name);self.objects.append(row)

    def mat(self, name):
        identifier(name);require(name in self.materials,'Unknown finish '+name);return name

    def box(self,name,pos,size,finish,yaw=0,bevel=0):
        pos=vector(list(pos),3,-200,200,'component center');size=vector(list(size),3,.001,160,'component size');yaw=number(yaw,-360,360,'component yaw');bevel=number(bevel,0,min(size)/2,'bevel')
        # Permit wall thickness and trim just beyond nominal floor bounds, but not arbitrary scenery outside it.
        outer=[self.stage[0]-2,self.stage[1]-2,self.stage[2]+2,self.stage[3]+2]
        require(inside(footprint(pos,size,yaw),outer) and pos[2]-size[2]/2>=-1.000001 and pos[2]+size[2]/2<=40,'Component outside construction envelope: '+name)
        self.add(dict(id=name,kind='box',pos=pos,size=size,yaw=yaw,bevel=bevel,finish=self.mat(finish),color=self.materials[finish]['color']))

    def plane(self,name,b,z,finish):
        self.add(dict(id=name,kind='plane',bounds=b,z=z,finish=self.mat(finish),color=self.materials[finish]['color']))

    def floor(self,name,b,raw,z):
        fields(raw,('material',),('pattern','joint','tile_size','surface'),'floor finish')
        mat=self.mat(raw['material']);pattern=raw.get('pattern','solid');require(pattern in ('solid','grid','running_bond'),'Unknown floor pattern')
        surface=raw.get('surface',self.surface);require(surface in SURFACES,'Unknown floor contact surface')
        if pattern=='solid':
            require(not set(raw)&{'joint','tile_size'},'Solid floor has no joints or tile size');self.plane(name,b,z,mat);return
        require('joint' in raw and 'tile_size' in raw,'Patterned floor requires joint and tile size')
        joint=fields(raw['joint'],('material','width'),label='floor joint');j=self.mat(joint['material']);gap=number(joint['width'],.005,.2,'joint width');sx,sy=vector(raw['tile_size'],2,.25,20,'tile size');require(gap<min(sx,sy)/3,'Floor joint too wide')
        self.plane(name+'_joint',b,z,j)
        nx=math.ceil((b[2]-b[0])/sx)+1;ny=math.ceil((b[3]-b[1])/sy);require(nx*ny<=MAX_OBJECTS-len(self.objects),'Floor pattern exceeds object budget')
        for k in range(ny):
            y0=b[1]+k*sy;y1=min(b[3],y0+sy);offset=-sx/2 if pattern=='running_bond' and k%2 else 0
            for i in range(nx):
                x=b[0]+offset+i*sx;x0=max(b[0],x);x1=min(b[2],x+sx)
                if x1-x0<=gap or y1-y0<=gap:continue
                self.plane(f'{name}_{k}_{i}',[x0+gap/2,y0+gap/2,x1-gap/2,y1-gap/2],z+.002,mat)

    def wall(self,raw):
        fields(raw,('id','start','end','height','thickness','material'),('openings','baseboard','cornice','panel'),'wall')
        name=identifier(raw['id']);require(name not in self.walls,'Duplicate wall id');a=vector(raw['start'],2,-160,160,'wall start');b=vector(raw['end'],2,-160,160,'wall end');require(inside([*a,*a],self.stage) and inside([*b,*b],self.stage),'Wall endpoints outside stage')
        dx,dy=b[0]-a[0],b[1]-a[1];length=math.hypot(dx,dy);require(length>=.5,'Wall too short');u=(dx/length,dy/length);n=(-u[1],u[0]);yaw=math.degrees(math.atan2(dy,dx));h=number(raw['height'],.5,30,'wall height');t=number(raw['thickness'],.05,2,'wall thickness');mat=self.mat(raw['material'])
        wall={'start':a,'u':u,'n':n,'length':length,'height':h,'thickness':t,'yaw':yaw,'openings':[]};self.walls[name]=wall
        def piece(tag,x0,x1,z0,z1,material,depth=t,offset=0,bevel=0):
            if x1-x0<=1e-8 or z1-z0<=1e-8:return
            mid=(x0+x1)/2;self.box(name+'_'+tag,[a[0]+u[0]*mid+n[0]*offset,a[1]+u[1]*mid+n[1]*offset,(z0+z1)/2],[x1-x0,depth,z1-z0],material,yaw,bevel)
        openings=[];seen=set()
        for o in rows(raw.get('openings',[]),24,'wall openings'):
            fields(o,('id','kind','center','width','bottom','height'),('frame','glazing','leaf'),'opening');oid=identifier(o['id']);require(oid not in seen,'Duplicate opening id');seen.add(oid);kind=o['kind'];require(kind in ('door','window','passage'),'Unknown opening kind')
            width=number(o['width'],.2,length,'opening width');center=number(o['center'],0,length,'opening center');x0=center-width/2;x1=center+width/2;z0=number(o['bottom'],0,h,'opening bottom');z1=z0+number(o['height'],.2,h,'opening height');require(x0>=.05 and x1<=length-.05 and z1<=h-.05,'Opening outside wall');require((kind=='window' and z0>0) or (kind!='window' and z0==0),'Door/passages start at floor; windows have a sill')
            require(all(x0>=v[1]-1e-8 or x1<=v[0]+1e-8 for v in openings),'Overlapping horizontal opening spans')
            openings.append((x0,x1,z0,z1,o));wall['openings'].append([x0,x1,z0,z1]);self.openings.append({'wall':name,'id':oid,'kind':kind,'span':[x0,x1,z0,z1]})
        openings.sort(key=lambda x:x[0]);last=0;gaps=[]
        for i,(x0,x1,z0,z1,o) in enumerate(openings):
            piece(f'solid_{i}',last,x0,0,h,mat);gaps.append((last,x0));piece(f'sillwall_{i}',x0,x1,0,z0,mat);piece(f'header_{i}',x0,x1,z1,h,mat);last=x1
            if 'frame' in o:
                f=fields(o['frame'],('material','width','depth'),label='opening frame');fm=self.mat(f['material']);fw=number(f['width'],.015,min((x1-x0)/3,(z1-z0)/3),'frame width');fd=number(f['depth'],.02,t+1,'frame depth')
                # Jambs and header are inside the opening, so the reported clear aperture is honest.
                piece(f'jamb_l_{i}',x0,x0+fw,z0,z1,fm,fd);piece(f'jamb_r_{i}',x1-fw,x1,z0,z1,fm,fd);piece(f'lintel_{i}',x0+fw,x1-fw,z1-fw,z1,fm,fd)
                if o['kind']=='window':piece(f'sill_{i}',x0+fw,x1-fw,z0,z0+fw,fm,fd)
            else:fw=0
            if 'glazing' in o:
                require(o['kind']=='window','Glazing belongs to a window, not a traversable opening');g=fields(o['glazing'],('material','thickness'),('mullions','mullion_material','mullion_width'),'glazing');gm=self.mat(g['material']);require(self.materials[gm]['transmission']>0,'Glazing requires a transmissive finish');gt=number(g['thickness'],.005,t,'glazing thickness');piece(f'glass_{i}',x0+fw,x1-fw,z0+fw,z1-fw,gm,gt)
                count=integer(g.get('mullions',0),0,12,'mullion count');require(count==0 or {'mullion_material','mullion_width'}<=set(g),'Mullion finish and width required');require(count or not set(g)&{'mullion_material','mullion_width'},'Unused mullion fields')
                if count:
                    mm=self.mat(g['mullion_material']);pitch=(x1-x0-2*fw)/(count+1);mw=number(g['mullion_width'],.01,pitch/2,'mullion width')
                    for j in range(count):
                        cx=x0+fw+(j+1)*pitch;piece(f'mullion_{i}_{j}',cx-mw/2,cx+mw/2,z0+fw,z1-fw,mm,max(gt+.02,.04))
            if 'leaf' in o:
                require(o['kind']=='door','Only a door can carry a leaf');r=fields(o['leaf'],('material','thickness','hinge','angle'),('gap','handle'),'door leaf');lm=self.mat(r['material']);lt=number(r['thickness'],.02,.3,'leaf thickness');gap=number(r.get('gap',.04),.005,.2,'leaf gap');require(r['hinge'] in ('start','end'),'Invalid door hinge');angle=number(r['angle'],-90,90,'static door angle');clear=x1-x0-2*fw-2*gap;lh=z1-z0-fw-2*gap;require(clear>.2 and lh>.2 and gap>=lt/2,'Door leaf cannot fit frame or rotate clear of jamb');sign=1 if r['hinge']=='start' else -1;hx=x0+fw+gap if sign==1 else x1-fw-gap;hy=0
                # Static leaf rotates about a vertical measured jamb hinge. A moving door is a scene prop.
                ra=math.radians(angle);cs,sn=math.cos(ra),math.sin(ra);wyaw=(yaw+angle+180)%360-180
                def leafpoint(x,y,z):
                    X=hx+cs*x-sn*y;Y=hy+sn*x+cs*y;return [a[0]+u[0]*X+n[0]*Y,a[1]+u[1]*X+n[1]*Y,z]
                self.box(name+f'_leaf_{i}',leafpoint(sign*clear/2,0,z0+gap+lh/2),[clear,lt,lh],lm,wyaw,min(.015,lt/4))
                if 'handle' in r:
                    v=fields(r['handle'],('material','height'),label='door handle');hm=self.mat(v['material']);hh=number(v['height'],z0+gap+.1,z0+gap+lh-.1,'handle height');handle_x=sign*(clear-min(.25,clear/4))
                    for side in (-1,1):self.box(name+f'_handle_{i}_{int(side>0)}',leafpoint(handle_x,side*(lt/2+.045),hh),[.18,.09,.09],hm,wyaw,.015)
            next(v for v in self.openings if v['wall']==name and v['id']==o['id'])['clear_span']=[x0+fw,x1-fw,z0+(fw if o['kind']=='window' else 0),z1-fw]
        piece('solid_end',last,length,0,h,mat);gaps.append((last,length))
        for key in ('baseboard','cornice','panel'):
            if key not in raw:continue
            r=fields(raw[key],('material','height','depth','side'),('bottom',) if key=='panel' else (),key);rm=self.mat(r['material']);rh=number(r['height'],.01,h,'trim height');rd=number(r['depth'],.01,.8,'trim depth');side=r['side'];require(side in ('left','right','both'),'Invalid trim side');z0=0 if key=='baseboard' else h-rh if key=='cornice' else number(r.get('bottom',0),0,h-rh,'panel bottom');z1=z0+rh
            # Split each band at the opening spans only when its vertical interval meets the aperture.
            pieces=[];start=0
            for x0,x1,a0,a1,_ in openings:
                if z0<a1 and z1>a0:pieces.append((start,x0));start=x1
            pieces.append((start,length))
            for side_name,sign in (('left',1),('right',-1)):
                if side not in (side_name,'both'):continue
                for j,(x0,x1) in enumerate(pieces):piece(f'{key}_{side_name}_{j}',x0,x1,z0,z1,rm,rd,sign*(t+rd)/2)

    def fixture(self,raw):
        fields(raw,('id','origin','components'),('yaw',),'fixture');name=identifier(raw['id']);require(name not in self.supports,'Duplicate fixture id');origin=vector(raw['origin'],3,-160,160,'fixture origin');yaw=number(raw.get('yaw',0),-360,360,'fixture yaw');c,s=math.cos(math.radians(yaw)),math.sin(math.radians(yaw));supports={};self.supports[name]=supports
        for p in rows(raw['components'],128,'fixture components',1):
            fields(p,('id','center','size','material'),('bevel','support','yaw'),'fixture component');pid=identifier(p['id']);x,y,z=vector(p['center'],3,-80,80,'local component center');size=vector(p['size'],3,.001,80,'component dimensions');pos=[origin[0]+c*x-s*y,origin[1]+s*x+c*y,origin[2]+z];pyaw=yaw+number(p.get('yaw',0),-180,180,'local yaw');pyaw=(pyaw+180)%360-180
            self.box(name+'_'+pid,pos,size,p['material'],pyaw,p.get('bevel',0));require(type(p.get('support',False)) is bool,'Support must be boolean')
            if p.get('support'):supports[pid]={'pos':pos,'size':size,'yaw':pyaw,'top':pos[2]+size[2]/2}

    def asset(self,raw):
        fields(raw,('id','prop','revision'),('pos','yaw','scale','wall_mount','support_mount','required_capabilities'),'environment asset');name=identifier(raw['id']);prop=identifier(raw['prop']);from physics_engine.assets import get
        d,m=get(prop);e=None;rev=digest(d/'manifest.json');require(raw['revision']==rev,'Architectural asset revision mismatch: '+prop);scale=number(raw.get('scale',1),.001,20,'asset scale');size=[v*scale for v in m['size']];caps=[]
        if 'fabrication_evidence.json' in m['files']:
            from fabrication_engine.publication import capabilities
            e=read(d/'fabrication_evidence.json');caps=capabilities(e,m);require(not (e.get('displays') or e.get('streams')),'Changing displays belong to timed scene props, not static set mounts')
        requested=raw.get('required_capabilities',[]);require(isinstance(requested,list) and all(isinstance(x,str) and x in caps for x in requested) and len(set(requested))==len(requested),'Asset lacks requested fabricated surface capability');require(sum(k in raw for k in ('pos','wall_mount','support_mount'))==1,'Choose one placement method');yaw=number(raw.get('yaw',0),-360,360,'asset yaw')
        if 'wall_mount' in raw:
            require('yaw' not in raw,'Wall mount determines orientation');r=fields(raw['wall_mount'],('wall','side','center','bottom'),('gap','surface'),'wall mount');w=self.walls.get(r['wall']);require(w is not None and r['side'] in ('left','right'),'Unknown wall or side');center=number(r['center'],0,w['length'],'mount center');z=number(r['bottom'],0,w['height'],'mount bottom');gap=number(r.get('gap',.03),.001,2,'mount gap');sign=1 if r['side']=='left' else -1;x0=center-size[0]/2;x1=center+size[0]/2;z1=z+size[2];require(x0>=0 and x1<=w['length'] and z1<=w['height'],'Mounted asset outside wall');require(all(not (x0<b and x1>a and z<c1 and z1>c0) for a,b,c0,c1 in w['openings']),'Mounted asset crosses a wall opening')
            if e is not None and any('artwork' in v for v in e['surfaces'].values()):require('surface' in r,'A graphic wall mount needs its named outward artwork surface')
            if 'surface' in r:
                sid=identifier(r['surface']);require(e is not None and sid in e['surfaces'] and 'artwork' in e['surfaces'][sid],'Mount surface is not published artwork');mesh=read(d/'mesh.json');faces=[f for f,k in zip(mesh['faces'],e['face_surfaces']) if k==sid];require(faces and all(mesh['normals'][i][2]>.99 for f in faces for i in f),'Wall-mounted artwork must face local -Y, not an inward or sideways surface')
            # Managed object's front is local -Y; face it outward, put its back outside wall face.
            yaw=(w['yaw']+(180 if sign==1 else 0)+180)%360-180;u,n,a=w['u'],w['n'],w['start'];offset=sign*(w['thickness']/2+size[1]/2+gap);pos=[a[0]+u[0]*center+n[0]*offset,a[1]+u[1]*center+n[1]*offset,z];self.mounts.append({'id':name,'kind':'wall','target':r['wall'],'span':[x0,x1,z,z1],'side':r['side'],**({'surface':r['surface']} if 'surface' in r else {})})
        elif 'support_mount' in raw:
            r=fields(raw['support_mount'],('fixture','component','offset'),label='support mount');support=self.supports.get(r['fixture'],{}).get(r['component']);require(support is not None,'Unknown designated support surface');x,y=vector(r['offset'],2,-80,80,'support offset');angle=support['yaw'];c,s=math.cos(math.radians(angle)),math.sin(math.radians(angle));local=footprint([x,y,0],size,yaw);a,b=support['size'][:2];require(inside(local,[-a/2,-b/2,a/2,b/2]),'Asset overhangs support');pos=[support['pos'][0]+c*x-s*y,support['pos'][1]+s*x+c*y,support['top']];yaw=(yaw+angle+180)%360-180;self.mounts.append({'id':name,'kind':'support','target':r['fixture']+'_'+r['component'],'top':support['top']})
        else:pos=vector(raw['pos'],3,-160,160,'asset base position')
        require(inside(footprint(pos,size,yaw),[self.stage[0]-2,self.stage[1]-2,self.stage[2]+2,self.stage[3]+2]) and pos[2]>=0 and pos[2]+size[2]<=40,'Asset outside construction envelope');self.dependencies[prop]=rev
        rect=footprint(pos,size,yaw);lo,hi=pos[2],pos[2]+size[2]
        if 'wall_mount' in raw or 'support_mount' in raw:
            for o in self.objects:
                if o['kind'] in ('box','mesh'):
                    oz=o['pos'][2];oz0,oz1=oz-o['size'][2]/2,oz+o['size'][2]/2
                    require(not (min(hi,oz1)-max(lo,oz0)>1e-6 and overlap(rect,footprint(o['pos'],o['size'],o['yaw']))),'Mounted asset intersects construction: '+o['id'])
            for oid,b,z0,z1 in self.asset_bounds:require(not (min(hi,z1)-max(lo,z0)>1e-6 and overlap(rect,b)),'Mounted assets overlap: '+oid)
        self.asset_bounds.append((name,rect,lo,hi))
        self.add({'id':name,'kind':'library','prop':prop,'pos':pos,'yaw':yaw,'scale':scale,'revision':rev})

    def build(self, *, check_routes=True):
        s=self.spec;self.floor('floor',self.stage,s['floor'],0);regions=[]
        for z in rows(s.get('zones',[]),32,'zones'):
            fields(z,('id','bounds','use','floor'),label='functional zone');name=identifier(z['id']);b=bounds(z['bounds']);require(inside(b,self.stage),'Zone outside stage');require(all(name!=v['id'] and not overlap(b,v['bounds']) for v in self.zones),'Duplicate or overlapping functional zone');self.zones.append({'id':name,'bounds':b,'use':text(z['use'],'zone use')});self.floor('zone_'+name,b,z['floor'],.012);regions.append([b,z['floor'].get('surface',self.surface)])
        for w in rows(s['walls'],64,'walls',0 if s.get('forms') else 1):self.wall(w)
        # True oriented rectangles determine junctions. Angled walls do not
        # become solid bounding boxes for junction or route checks.
        walls=list(self.walls.items())
        def wallrect(q,x0=0,x1=None):
            if x1 is None:x1=q['length']
            p,u,n,t=q['start'],q['u'],q['n'],q['thickness']
            return [[p[0]+u[0]*x+n[0]*d,p[1]+u[1]*x+n[1]*d] for x,d in ((x0,-t/2),(x1,-t/2),(x1,t/2),(x0,t/2))]
        def intersects(a,b):
            for poly in (a,b):
                for i in (0,1):
                    dx=poly[i+1][0]-poly[i][0];dy=poly[i+1][1]-poly[i][1];axis=(-dy,dx);aa=[p[0]*axis[0]+p[1]*axis[1] for p in a];bb=[p[0]*axis[0]+p[1]*axis[1] for p in b]
                    if min(max(aa),max(bb))-max(min(aa),min(bb))<=1e-8:return False
            return True
        for i,(name,w) in enumerate(walls):
            for other,v in walls[i+1:]:
                if not intersects(wallrect(w),wallrect(v)):continue
                require(abs(w['u'][0]*v['u'][1]-w['u'][1]*v['u'][0])>.01,'Overlapping parallel walls: '+name+' / '+other)
                for a,b in ((w,v),(v,w)):
                    for x0,x1,_,_ in a['openings']:require(not intersects(wallrect(a,x0,x1),wallrect(b)),'Wall junction crosses an opening')
        if 'ceiling' in s:
            q=fields(s['ceiling'],('height','thickness','material'),label='ceiling');h=number(q['height'],.5,30,'ceiling height');t=number(q['thickness'],.02,1,'ceiling thickness');x,y,u,v=self.stage;self.box('ceiling',[(x+u)/2,(y+v)/2,h+t/2],[u-x,v-y,t],q['material'])
        form_evidence=[];total_triangles=0
        from .forms import compile_form
        for f in rows(s.get('forms',[]),64,'architectural forms'):
            ob,proof=_stored_form(f,compile_form);total_triangles+=proof['triangles'];require(total_triangles<=60000,'Architectural form triangle budget exceeded');lo,hi=proof['bounds'];require(inside([lo[0],lo[1],hi[0],hi[1]],[self.stage[0]-2,self.stage[1]-2,self.stage[2]+2,self.stage[3]+2]) and lo[2]>=-1 and hi[2]<=40,'Measured form outside construction envelope');ob['color']=self.materials[self.mat(ob['finish'])]['color'];self.add(ob);form_evidence.append(proof)
        for f in rows(s.get('fixtures',[]),128,'fixtures'):self.fixture(f)
        for a in rows(s.get('assets',[]),256,'assets'):self.asset(a)
        dressing=None
        if 'dressing' in s:
            from .legacy_studs_dressing import solve
            dressing=solve(self,s['dressing'])
        for l in rows(s.get('lights',[]),64,'lights'):
            fields(l,('id','pos','color','energy','radius'),label='practical light');p=vector(l['pos'],3,-160,160,'light position');require(inside([p[0],p[1],p[0],p[1]],self.stage) and 0<=p[2]<=40,'Light outside stage');require(color(l['color'])[3]==255 and len(l['color'])==7,'Light RGB required');self.add({'id':identifier(l['id']),'kind':'point','pos':p,'color':l['color'],'energy':number(l['energy'],0,50000,'light energy'),'radius':number(l['radius'],.01,10,'light radius')})
        meta={'use':self.use,'look':self.look,'surface':s['floor'].get('surface',self.surface),'stage':self.stage,'lanes':[],'spots':[],'regions':regions}
        result={'name':self.name,'metadata':meta,'objects':self.objects};proof=[];seen=set()
        route_cost=0
        for r in rows(s.get('routes',[]),16,'route checks'):
            fields(r,('id','start','goal','clearance'),('step',),'route check');rid=identifier(r['id']);require(rid not in seen,'Duplicate route id');seen.add(rid);start=vector(r['start'],2,-160,160,'route start');goal=vector(r['goal'],2,-160,160,'route goal');require(start!=goal,'Route endpoints must differ');clearance=number(r['clearance'],.1,4,'route clearance');step=number(r.get('step',.5),.1,2,'route step')
            route_cost+=(int((self.stage[2]-self.stage[0])/step)+1)*(int((self.stage[3]-self.stage[1])/step)+1)*sum(o['kind'] in ('box','mesh','library') for o in self.objects);require(route_cost<=100_000_000,'Architectural route inspection budget exceeded')
            if check_routes:
                from .legacy_studs_layout import route
                p=route(result,start,goal,clearance,step);require(math.dist(p['points'][0],start)<1e-6 and math.dist(p['points'][-1],goal)<1e-6,'Route endpoints must be on the navigation grid');proof.append({'id':rid,**p})
        require(set(self.materials)=={o['finish'] for o in self.objects if 'finish' in o},'Unused architectural material palette entry')
        evidence={'schema':SCHEMA,'geometry_sha256':fingerprint(self.objects),'recipe_sha256':fingerprint(s),'materials':self.materials,'dependencies':self.dependencies,'openings':self.openings,'zones':self.zones,'mounts':self.mounts,'routes':proof,'object_count':len(self.objects),'rendered_review':False}
        if form_evidence:evidence['forms']=form_evidence
        if dressing is not None:evidence['dressing']=dressing
        meta['architecture']={'recipe':s,'evidence':evidence};return result


def _stored_form(raw, compile_form):
    """Compile a form from a set published before the epistemic enum changed.

    'estimated' is now 'inferred'. The stored evidence keeps its original wording so
    that an existing publication still replays byte for byte.
    """
    old = deepcopy(raw)
    rows_ = [*old.get('evidence', []), *(v for v in old.get('vertices', []) if isinstance(v, dict))]
    if not any(isinstance(r, dict) and r.get('confidence') == 'estimated' for r in rows_):
        return compile_form(raw)
    for r in rows_:
        if isinstance(r, dict) and r.get('confidence') == 'estimated':
            r['confidence'] = 'inferred'
    ob, proof = compile_form(old)
    proof['evidence'] = raw['evidence']
    if 'reconstruction' in proof:
        legacy = {v['id'] for v in raw['vertices'] if v.get('confidence') == 'estimated'}
        for point in proof['reconstruction']['points']:
            if point['id'] in legacy:
                point['confidence'] = 'estimated'
    return ob, proof


def recipe(spec):return Compiler(spec).build()


def validate(meta, objects, *, check_routes=True):
    a=fields(meta['architecture'],('recipe','evidence'),label='architecture record');fresh=Compiler(a['recipe']).build(check_routes=check_routes);expected=fresh['metadata']['architecture']['evidence'];actual=a['evidence']
    if not check_routes:expected={**expected,'routes':actual['routes']}
    require(expected==actual and fresh['objects']==objects,'Architectural publication differs from authored recipe or dependencies')
    for k in ('use','look','surface','stage','lanes','spots','regions'):require(meta.get(k)==fresh['metadata'][k],'Architectural metadata mismatch: '+k)
    return actual


def inspect(name, directory=None):
    from reference_engine.set_builder import LIB
    path=(directory or LIB)/(identifier(name)+'.json');meta=read(path);require('architecture' in meta and meta['architecture']['recipe']['name']==name,'Set is not a matching architectural publication');return {'set':name,'evidence':validate(meta,meta['reference_geometry']),'metadata_sha256':digest(path)}


def expected_receipt(meta):
    e=meta['architecture']['evidence'];return {'set':meta['architecture']['recipe']['name'],'geometry_sha256':e['geometry_sha256'],'components':sorted(o['id'] for o in meta['reference_geometry'])}


def loaded_receipt(meta, objects):
    expected=expected_receipt(meta);rows=[o for o in objects if o.get('studio_architecture_set')==expected['set']]
    require(all(o.get('studio_architecture_geometry')==expected['geometry_sha256'] for o in rows),'Loaded architectural revision differs')
    actual={**expected,'components':sorted(o.get('studio_architecture_component','') for o in rows)}
    require(actual==expected,'Missing or duplicate instantiated architectural components');return actual
