"""Bounded, deterministic Bézier path sampling for the composition renderer."""
from .contracts import fields, require, number, integer, vector

def flatten(layer,bounds):
    fields(layer,('id','kind','commands','fill'),('closed','width','samples','opacity','shadow','clip'),'vector path')
    commands=layer['commands'];require(isinstance(commands,list) and 2<=len(commands)<=64,'Vector command budget exceeded')
    steps=integer(layer.get('samples',12),2,32,'curve subdivisions')
    x,y,w,h=bounds;points=[];current=None
    def pt(v):return vector(v,2,0,1,'vector coordinate')
    for i,c in enumerate(commands):
        require(isinstance(c,list) and c,'Invalid vector command');op=c[0]
        require(op in ('M','L','Q','C') and len(c)=={'M':2,'L':2,'Q':3,'C':4}[op],'Invalid path command')
        require((i==0)==(op=='M'),'Use one continuous contour per vector')
        args=[pt(p) for p in c[1:]]
        if op in ('M','L'):points.append(args[0])
        else:
            for j in range(1,steps+1):
                t=j/steps;s=1-t
                if op=='Q':p=[s*s*current[k]+2*s*t*args[0][k]+t*t*args[1][k] for k in (0,1)]
                else:p=[s**3*current[k]+3*s*s*t*args[0][k]+3*s*t*t*args[1][k]+t**3*args[2][k] for k in (0,1)]
                points.append(p)
        current=args[-1];require(len(points)<=512,'Sampled vector point budget exceeded')
    closed=layer.get('closed',False);require(type(closed) is bool,'Closed must be boolean')
    require(not closed or 'width' not in layer,'Filled path does not accept stroke width')
    require(len(points)>=(3 if closed else 2),'Insufficient vector points')
    return {'id':layer['id'],'kind':'polygon' if closed else 'path','points':[[x+u*(w-1),y+v*(h-1)] for u,v in points],'fill':layer['fill'],**{k:layer[k] for k in ('width','opacity','shadow','clip') if k in layer}}
