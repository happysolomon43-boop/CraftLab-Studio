"""Declarative information layouts in top-left canvas coordinates.

Components, tokens and data are plain JSON. Expansion is bounded and has no
dependency on font rendering, Blender, external services or executable expressions.
"""
import copy
import math
from .contracts import fields, require, identifier, integer, number, size, rect, MAX_LAYERS

def resolve(value, data, tokens, depth=0):
    require(depth<=32,'Binding nesting limit exceeded')
    if isinstance(value,dict):
        if set(value)=={'data'}:
            path=value['data'];require(isinstance(path,str) and 0<len(path)<=256,'Invalid data path')
            out=data
            for key in path.split('.'):
                require(isinstance(out,dict) and key in out,'Unknown data binding: '+path)
                out=out[key]
            require(not isinstance(out,(dict,list)),'Data binding must resolve to a scalar')
            return copy.deepcopy(out)
        if set(value)=={'token'}:
            key=value['token'];require(isinstance(key,str) and key in tokens,'Unknown design token')
            return resolve(tokens[key],data,tokens,depth+1)
        return {k:resolve(v,data,tokens,depth+1) for k,v in value.items()}
    if isinstance(value,list):return [resolve(v,data,tokens,depth+1) for v in value]
    return value

def _allocate(total, children, gap):
    available=total-gap*(len(children)-1)
    require(available>=len(children),'Layout gap exceeds available space')
    fixed=[];weights=[]
    for node in children:
        if 'extent' in node:
            fixed.append(integer(node['extent'],1,4096,'child extent'));weights.append(0)
        else:
            fixed.append(0);weights.append(number(node.get('weight',1),.001,1000,'child weight'))
    remaining=available-sum(fixed);require(remaining>=0,'Fixed layout extents overflow')
    if sum(weights)==0:
        require(remaining==0,'Fixed children must fill the layout extent')
        return fixed
    # Largest remainder allocation ensures exact pixel closure.
    raw=[remaining*x/sum(weights) for x in weights];extra=[math.floor(x) for x in raw]
    for i in sorted(range(len(raw)),key=lambda i:(-(raw[i]-extra[i]),i))[:remaining-sum(extra)]:extra[i]+=1
    result=[a+b for a,b in zip(fixed,extra)]
    require(all(x>0 for x in result),'Empty layout child');return result

def _intersection(a,b):
    x=max(a[0],b[0]);y=max(a[1],b[1]);r=min(a[0]+a[2],b[0]+b[2]);t=min(a[1]+a[3],b[1]+b[3])
    require(r>x and t>y,'Empty nested clipping region')
    return [x,y,r-x,t-y]

def expand(spec):
    """Return the ordered low-level composition, retaining exact authored text."""
    if 'layout' not in spec:return spec
    fields(spec,('size','background','layout'),('category','tokens','components','data'),'structured artwork')
    w,h=size(spec['size']);tokens=spec.get('tokens',{});components=spec.get('components',{});data=spec.get('data',{})
    require(all(isinstance(v,dict) and len(v)<=128 for v in (tokens,components,data)),'Invalid artwork design system')
    for k in components:identifier(k)
    result=[];seen=set();visits=0
    def walk(raw,bounds,prefix='',stack=(),clip=None,opacity=1.,depth=0,scope=None):
        nonlocal visits
        visits+=1;require(visits<=1024 and depth<=16,'Layout expansion budget exceeded')
        require(isinstance(raw,dict),'Layout node must be object')
        scope=data if scope is None else scope
        node={k:(v if k=='children' else resolve(v,scope,tokens)) for k,v in raw.items()}
        name=identifier(node.get('id'));key=prefix+name
        identifier(key)
        kind=node.get('kind')
        if kind=='component':
            fields(node,('id','kind','component'),('extent','weight','bounds','data'),'component instance')
            c=node['component'];require(c in components and c not in stack,'Unknown or recursive component')
            child=copy.deepcopy(components[c])
            overrides=node.get('data',{});require(isinstance(overrides,dict) and len(overrides)<=128,'Invalid component data')
            walk(child,bounds,key+'_',stack+(c,),clip,opacity,depth+1,{**scope,**overrides});return
        if kind in ('row','column','grid','group'):
            fields(node,('id','kind','children'),('extent','weight','bounds','padding','gap','columns','clip','opacity','background'),'layout container')
            children=node['children'];require(isinstance(children,list) and 1<=len(children)<=128,'Invalid layout children')
            x,y,a,b=bounds
            require(type(node.get('clip',False)) is bool,'Container clip must be boolean')
            if node.get('clip',False):
                clip=_intersection(clip,bounds) if clip else list(bounds)
            opacity*=number(node.get('opacity',1),0,1,'container opacity')
            if 'background' in node:
                emit({'kind':'rectangle','id':key+'_background','bounds':list(bounds),'fill':node['background']},clip,opacity)
            pad=node.get('padding',0)
            if type(pad) is int:pad=[pad]*4
            require(isinstance(pad,list) and len(pad)==4,'Padding is top/right/bottom/left')
            t,r,bt,l=[integer(i,0,4096,'padding') for i in pad]
            x+=l;y+=t;a-=l+r;b-=t+bt;require(a>0 and b>0,'Padding consumes container')
            gap=integer(node.get('gap',0),0,4096,'gap')
            if kind in ('row','column'):
                ext=_allocate(a if kind=='row' else b,[{k:resolve(v,scope,tokens) for k,v in child.items() if k in ('extent','weight')} for child in children],gap);offset=0
                for child,n in zip(children,ext):
                    walk(child,[x+offset,y,n,b] if kind=='row' else [x,y+offset,a,n],prefix,stack,clip,opacity,depth+1,scope);offset+=n+gap
            elif kind=='grid':
                cols=integer(node.get('columns'),1,32,'grid columns');rows=(len(children)+cols-1)//cols
                cw=_allocate(a,[{} for _ in range(cols)],gap);rh=_allocate(b,[{} for _ in range(rows)],gap)
                for i,child in enumerate(children):
                    j,k=i%cols,i//cols;walk(child,[x+sum(cw[:j])+j*gap,y+sum(rh[:k])+k*gap,cw[j],rh[k]],prefix,stack,clip,opacity,depth+1,scope)
            else:
                for child in children:
                    q=resolve(child.get('bounds',[0,0,a,b]),scope,tokens);u,v,m,n=rect(q,a,b,'local bounds')
                    walk(child,[x+u,y+v,m,n],prefix,stack,clip,opacity,depth+1,scope)
            return
        layer={k:v for k,v in node.items() if k not in ('extent','weight','bounds')}
        layer['id']=key
        if kind=='vector':
            from .vector import flatten
            layer=flatten(layer,bounds)
        elif kind in ('path','polygon'):
            x,y,a,b=bounds
            layer['points']=[[x+number(u,0,1,'local x')*(a-1),y+number(v,0,1,'local y')*(b-1)] for u,v in layer['points']]
        else:layer['bounds']=list(bounds)
        emit(layer,clip,opacity)
    def emit(layer,clip,opacity):
        name=identifier(layer['id']);require(name not in seen,'Duplicate expanded layer id');seen.add(name)
        if clip:layer['clip']=_intersection(clip,layer['clip']) if 'clip' in layer else clip
        if opacity!=1:layer['opacity']=number(layer.get('opacity',1),0,1,'opacity')*opacity
        result.append(layer);require(len(result)<=MAX_LAYERS,'Expanded layer budget exceeded')
    walk(spec['layout'],[0,0,w,h])
    require(result,'Empty graphical layout')
    return {'size':spec['size'],'background':resolve(spec['background'],data,tokens),'layers':result,**({'category':spec['category']} if 'category' in spec else {})}
