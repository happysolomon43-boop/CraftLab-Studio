"""Deterministic constraint-driven dressing of the legacy studs architecture (retires with it).

The directing agent supplies the semantic brief and ranked, rights-reviewed
candidates. The solver chooses placements, avoiding construction and protected
routes; it never invents content or substitutes an unlisted asset.
"""
import copy
import math
from fabrication_engine.contracts import fields, require, identifier, text, number, vector
from reference_engine.common import digest

MAX_TRIALS=256
MAX_PLACEMENTS=256


def overlaps(c,lo,hi,rect,clearance):
    from .legacy_studs import overlap, footprint
    expanded=[rect[0]-clearance,rect[1]-clearance,rect[2]+clearance,rect[3]+clearance]
    for o in c.objects:
        if o['kind'] not in ('box','mesh'):continue
        p=o['pos'];s=o['size']
        if min(hi,p[2]+s[2]/2)-max(lo,p[2]-s[2]/2)>1e-7 and overlap(expanded,footprint(p,s,o.get('yaw',0))):return True
    return any(min(hi,z1)-max(lo,z0)>1e-7 and overlap(expanded,b) for _,b,z0,z1 in c.asset_bounds)


def placements(slot,c,dim):
    from .legacy_studs import bounds, inside, footprint
    raw=slot['placement'];fields(raw,(),('region','zone','step','preferred','yaw','z','mounts'),'dressing placement')
    if 'mounts' in raw:
        require(set(raw)=={'mounts'} and isinstance(raw['mounts'],list) and 1<=len(raw['mounts'])<=32,'Use explicit candidate mounts only')
        for p in raw['mounts']:
            fields(p,(),('wall_mount','support_mount','yaw'),'dressing mount');require(sum(k in p for k in ('wall_mount','support_mount'))==1,'Choose a wall or support mount')
        return raw['mounts']
    require(sum(k in raw for k in ('zone','region'))==1,'Dressing needs a measured region, zone or mounts')
    if 'zone' in raw:
        z=[r for r in c.zones if r['id']==raw['zone']];require(len(z)==1,'Unknown dressing zone');b=z[0]['bounds']
    else:b=bounds(raw['region'])
    require(inside(b,c.stage),'Dressing region outside stage');step=number(raw.get('step',1),.25,8,'dressing step');yaw=number(raw.get('yaw',0),-360,360,'dressing yaw');z=number(raw.get('z',0),0,0,'Floor dressing must be grounded; use support mounts for elevated objects')
    pref=vector(raw.get('preferred',[(b[0]+b[2])/2,(b[1]+b[3])/2]),2,-160,160,'preferred position');nx=math.floor((b[2]-b[0])/step)+1;ny=math.floor((b[3]-b[1])/step)+1;require(nx*ny<=4096,'Dressing grid too dense');p=[]
    for i in range(nx):
        for j in range(ny):
            x,y=b[0]+i*step,b[1]+j*step
            if inside(footprint([x,y,z],dim,yaw),b):p.append({'pos':[x,y,z],'yaw':yaw})
    return sorted(p,key=lambda r:(math.dist(r['pos'][:2],pref),r['pos']))[:MAX_PLACEMENTS]


def solve(compiler,raw):
    from physics_engine.assets import get
    from fabrication_engine.content import check,inspect_surface
    from .legacy_studs import rows
    slots=rows(raw,32,'dressing slots',1);seen=set();options=[]
    for s in slots:
        fields(s,('id','purpose','evidence','required','candidates','placement'),('clearance','required_capabilities','content'),'dressing slot');name=identifier(s['id']);require(name not in seen and name not in compiler.ids,'Duplicate dressing instance');seen.add(name);text(s['purpose'],'dressing purpose');text(s['evidence'],'dressing source evidence');require(type(s['required']) is bool,'Required must be boolean');number(s.get('clearance',0),0,2,'dressing clearance');candidates=[]
        if 'content' in s:check(s['content']);require(all('mount' not in a and 'state' not in a for a in s['content']),'Static dressing content cannot use mount or display-state assertions')
        for rank,a in enumerate(rows(s['candidates'],16,'ranked dressing candidates',1)):
            fields(a,('prop','revision','reason'),('scale',),'dressing candidate');p=identifier(a['prop']);text(a['reason'],'candidate design reason');d,m=get(p);require(digest(d/'manifest.json')==a['revision'],'Stale dressing candidate revision');scale=number(a.get('scale',1),.001,20,'dressing scale');compiler.dependencies[p]=a['revision']
            try:
                for assertion in s.get('content',[]):inspect_surface(p,assertion,None,0,1)
            except ValueError:continue
            candidates.append((rank,a,[x*scale for x in m['size']]))
        options.append((s,candidates))
    # Required slots first, then authored order; candidate ordering remains intentional.
    options.sort(key=lambda pair:not pair[0]['required']);trials=0;route_work=0
    def routes(c):
        nonlocal route_work
        from .legacy_studs_layout import route
        for r in c.spec.get('routes',[]):
            step=number(r.get('step',.5),.1,2,'route step');route_work+=(int((c.stage[2]-c.stage[0])/step)+1)*(int((c.stage[3]-c.stage[1])/step)+1)*len(c.objects);require(route_work<=100_000_000,'Dressing route search budget exhausted')
            try:route({'metadata':{'stage':c.stage},'objects':c.objects},r['start'],r['goal'],r['clearance'],step)
            except ValueError:return False
        return True
    def visit(c,i,decisions):
        nonlocal trials
        if i==len(options):return (c,decisions) if routes(c) else None
        s,candidates=options[i]
        for rank,a,dim in candidates:
            for p in placements(s,c,dim):
                trials+=1;require(trials<=MAX_TRIALS,'Dressing search budget exhausted; narrow candidate regions')
                fields(p,(),('pos','yaw','wall_mount','support_mount'),'dressing placement candidate')
                if 'wall_mount' in p and s.get('content') and any(v['surface']!=p['wall_mount'].get('surface') for v in s['content']):continue
                candidate={'id':s['id'],'prop':a['prop'],'revision':a['revision'],'scale':a.get('scale',1),'required_capabilities':s.get('required_capabilities',[]),**p};new=copy.deepcopy(c)
                try:new.asset(candidate)
                except ValueError:continue
                _,rect,lo,hi=new.asset_bounds[-1]
                if overlaps(c,lo,hi,rect,s.get('clearance',0)):continue
                hit=visit(new,i+1,decisions+[{'id':s['id'],'purpose':s['purpose'],'source_evidence':s['evidence'],'candidate_rank':rank,'selection_reason':a['reason'],'placement':candidate}])
                if hit:return hit
        if not s['required']:return visit(c,i+1,decisions+[{'id':s['id'],'purpose':s['purpose'],'source_evidence':s['evidence'],'omitted':'No compatible placement selected within the supplied constraints'}])
        return None
    hit=visit(compiler,0,[]);require(hit is not None,'No feasible required environmental dressing; revise design/candidates/clearances')
    c,decisions=hit;compiler.__dict__.update(c.__dict__);return {'decisions':decisions,'trials':trials,'rendered_review':False}
