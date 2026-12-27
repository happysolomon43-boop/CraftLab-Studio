"""Deterministic modular scene construction in the native declarative set format."""
import random, math, tempfile
from pathlib import Path
from reference_engine.common import identifier, write
from reference_engine.set_builder import create_set


def recipe(spec):
    if isinstance(spec,dict) and spec.get('kind')=='architecture':
        from .legacy_studs import recipe as architecture
        return architecture(spec)
    placements=spec.get('assets',[])
    if not isinstance(placements,list) or len(placements)>256:raise ValueError('Invalid environment asset list')
    spec={k:v for k,v in spec.items() if k!='assets'}
    if spec['kind'] in ('district','floorplan'):
        from .legacy_studs_layout import layout
        return add_assets(layout(spec),placements)
    name=identifier(spec['name']);kind=spec['kind'];seed=spec.get('seed',0);w=spec.get('width',40);d=spec.get('depth',40)
    if kind not in ('room','corridor','street','beta_street','forest','courtyard') or type(seed) is not int or not all(type(v) in (int,float) and math.isfinite(v) and 16<=v<=120 for v in (w,d)):raise ValueError('Invalid world specification')
    if set(spec)-{'name','kind','seed','width','depth','look','density'}:raise ValueError('Unknown world field')
    density=spec.get('density',.5)
    if type(density) not in (int,float) or not 0<=density<=1:raise ValueError('Invalid world density')
    rng=random.Random(seed);objects=[];surface='tile' if kind in ('room','corridor') else 'grass' if kind in ('forest','courtyard') else 'asphalt';look=spec.get('look','room' if kind=='room' else 'hall' if kind=='corridor' else 'day')
    def box(x,y,z,sx,sy,sz,color):objects.append(dict(kind='box',pos=[x,y,z],size=[sx,sy,sz],color=color))
    objects.append(dict(kind='plane',bounds=[-w/2,-d/2,w/2,d/2],z=0,color={'tile':'#d4d3c8','grass':'#71994d','asphalt':'#55575b'}[surface]))
    # Central stage is intentionally unobstructed; structures occupy the perimeter.
    if kind in ('room','corridor'):
        h=10;box(0,d/2,h/2,w,.4,h,'#c1c8cd');box(-w/2,0,h/2,.4,d,h,'#c1c8cd');box(w/2,0,h/2,.4,d,h,'#c1c8cd')
        for i in range(max(2,int(w/8))):
            x=-w/2+4+i*(w-8)/max(1,int(w/8)-1);box(x,d/2-.23,6,3,.1,3,'#93c3df');objects.append(dict(kind='point',pos=[x,0,8],color='#fff5df',energy=350,radius=2))
        for side in (-1,1):
            for y in range(int(-d/2+4),int(d/2-3),5):
                if rng.random()>density:continue
                x=side*(w/2-2);box(x,y,2,2,2,4,'#7595a7' if kind=='corridor' else '#bc9876')
    elif kind in ('street','beta_street'):
        for side in (-1,1):
            x=side*(w/2-4);box(x,0,.15,6,d,.3,'#c3c1bb')
            for y in range(int(-d/2+5),int(d/2-4),10):
                if rng.random()>density:continue
                h=rng.choice([8,12,16]);box(x,y,h/2,5,8,h,rng.choice(['#b9876d','#b9b9c9','#ded1b6']))
                for z in range(3,h,4):box(x-side*2.52,y,z,.08,4,2,'#7daec8')
                if kind=='beta_street':
                    # Beta _building: layered cornice, shop band, glazing and awning.
                    face=x-side*2.5;box(x,y,h+.25,5.4,8.4,.5,'#e1d4b6')
                    box(face-side*.12,y,4.8,.24,7.4,.7,'#56483f')
                    box(face-side*.22,y,2.,.24,4.,2.8,'#8cb9c6')
                    box(face-side*.8,y,4.1,1.6,6.6,.25,'#b55345')
                    box(face-side*1.55,y,3.8,.12,6.6,.6,'#b55345')
        for y in range(int(-d/2+2),int(d/2-2),6):box(0,y,.02,.2,3,.04,'#ead982')
    else:
        for side in (-1,1):
            for y in range(int(-d/2+3),int(d/2-2),4):
                if rng.random()>density:continue
                x=side*(w/2-3-rng.random()*2);h=rng.uniform(4,7);box(x,y,h/2,.8,.8,h,'#76523d');box(x,y,h,3,3,3,'#3f7138');box(x,y,h+1.5,2,2,2,'#527f3d')
        if kind=='courtyard':
            for side in (-1,1):box(side*(w/2-5),0,.7,3,1.1,1.4,'#a78a6e')
    return add_assets({'name':name,'metadata':{'use':f'Procedural {kind}; open central performance area','look':look,'surface':surface,'stage':[-w/4,-d/4,w/4,d/4],'lanes':[],'spots':[]},'objects':objects},placements)


def add_assets(recipe,placements):
    from physics_engine.assets import resolve
    for raw in placements:
        if not isinstance(raw,dict) or set(raw)-{'prop','pos','yaw','scale'} or not {'prop','pos'}<=set(raw):raise ValueError('Invalid environment asset placement')
        resolve(raw['prop'],'environment',raw['pos'],raw.get('yaw',0),raw.get('scale',1))
        recipe['objects'].append({'kind':'library',**raw})
    return recipe


def publish(spec,output=None):
    r=recipe(spec)
    if output:write(output,r)
    with tempfile.TemporaryDirectory() as temp:
        p=Path(temp)/'recipe.json';write(p,r);return create_set(p)
