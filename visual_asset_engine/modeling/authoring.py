"""Bounded declarative modeling for evidence-driven direction and ordinary production authoring."""
from reference_engine.common import identifier


def number(x,lo,hi):
    return type(x) in (float,int) and lo<=x<=hi


def vector(x,n,lo,hi):
    return isinstance(x,list) and len(x)==n and all(number(v,lo,hi) for v in x)


def recipe(spec,source):
    """Compile only validated primitive and material fields; never execute model-supplied code."""
    if not isinstance(spec,dict) or set(spec)!={'name','parts','approximation'}:raise ValueError('Invalid procedural asset request')
    name=identifier(spec['name']);parts=spec['parts'];note=spec['approximation']
    if not isinstance(note,str) or not 0<len(note.strip())<=1000 or not isinstance(parts,list) or not 1<=len(parts)<=32:raise ValueError('Model requires bounded parts and approximation evidence')
    lines=[];seen=set()
    def fmt(x):return format(x,'.10g')
    def tup(x):return '('+','.join(fmt(v) for v in x)+')'
    for p in parts:
        if not isinstance(p,dict) or set(p)!={'name','shape','size','position','color'}:raise ValueError('Invalid procedural part fields')
        n=identifier(p['name']);shape=p['shape'];size=p['size'];pos=p['position'];color=p['color']
        if n in seen or shape not in ('box','cyl','sphere') or not vector(pos,3,-30,30) or not vector(color,3,0,1) or not vector(size,{'box':3,'cyl':2,'sphere':1}[shape],.03,30):raise ValueError('Invalid procedural primitive')
        seen.add(n)
        lines.append(f'part_{n} = {shape}'+tup(size)+f' | move{tup(pos)} | mat("material_{n}",color={tup(color)})')
    return {'asset':name,'script':'\n'.join(lines),'dialect':'pipe','studs_per_unit':1,'license':'Project-generated geometry; redistribution rights require review','source':source,'author':'Studio production authoring','category':'prop','behavior':{}}
