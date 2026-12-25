"""Geometric boolean operations on sampled, closed vector contours."""
from .contracts import *
from .vector import flatten

def shape(layer,bounds):
    from shapely.geometry import Polygon
    fields(layer,('id','kind','bounds','fill','operands'),('opacity','clip','shadow','samples','antialias'),'compound vector')
    operands=layer['operands'];require(isinstance(operands,list) and 1<=len(operands)<=32,'Compound contour budget exceeded')
    result=None
    for i,row in enumerate(operands):
        fields(row,('operation','commands'),label='compound contour')
        op=row['operation'];require(op in ('union','difference','intersection','xor') and (i!=0 or op=='union'),'Invalid compound operation')
        v=flatten({'id':'contour','kind':'vector','commands':row['commands'],'fill':'#ffffff','closed':True,'samples':layer.get('samples',16)},bounds)
        poly=Polygon(v['points']);require(poly.is_valid and poly.area>1e-8,'Contour must be a valid nondegenerate polygon')
        if result is None:result=poly
        else:result={'union':result.union,'difference':result.difference,'intersection':result.intersection,'xor':result.symmetric_difference}[op](poly)
        require(result.is_valid,'Vector boolean produced invalid topology')
    require(not result.is_empty and result.geom_type in ('Polygon','MultiPolygon'),'Boolean result has no filled area')
    polys=[result] if result.geom_type=='Polygon' else list(result.geoms)
    require(sum(len(p.exterior.coords)+sum(len(r.coords) for r in p.interiors) for p in polys)<=16384,'Compound result vertex budget exceeded')
    return result,polys

def raster(layer,canvas):
    from PIL import Image,ImageDraw
    x,y,w,h=rect(layer['bounds'],*canvas)
    geometry,polys=shape(layer,[x,y,w,h]);aa=integer(layer.get('antialias',2),1,4,'vector antialias')
    require(w*h*aa*aa<=MAX_PIXELS,'Compound supersampling pixel budget exceeded')
    mask=Image.new('L',(w*aa,h*aa));draw=ImageDraw.Draw(mask)
    def xy(ring):return [((a-x)*aa,(b-y)*aa) for a,b in ring.coords]
    for p in polys:
        draw.polygon(xy(p.exterior),fill=255)
        for r in p.interiors:draw.polygon(xy(r),fill=0)
    if aa!=1:mask=mask.resize((w,h),Image.Resampling.LANCZOS)
    c=color(layer['fill']);tile=Image.new('RGBA',(w,h),c);tile.putalpha(mask.point(lambda v:round(v*c[3]/255)))
    return tile,(x,y),{'area':round(geometry.area,6),'polygons':len(polys),'holes':sum(len(p.interiors) for p in polys)}
