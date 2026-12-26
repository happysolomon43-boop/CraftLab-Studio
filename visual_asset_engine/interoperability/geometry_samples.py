"""Evaluated samples for geometry that `to_mesh()` cannot represent (Blender only).

Hair curves, volumes, point clouds and Grease Pencil have no triangle surface.
Each is reduced to bounds, an element count and a digest of its evaluated data,
so publication still detects any change. Collection instances are expanded into
ordinary triangles because collision and framing need their real extent.
"""
import hashlib, itertools, json

from . import dependencies as D
from .coordinates import require

_ATTRIBUTE_KEYS=('value','vector','color','uv')


def canonical(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':'),ensure_ascii=False,allow_nan=False).encode()).hexdigest()


def _attributes(attributes):
    out={}
    for a in attributes:
        if a.name.startswith('.'):continue
        values=[]
        for item in a.data:
            key=next((k for k in _ATTRIBUTE_KEYS if hasattr(item,k)),None)
            require(key is not None,'Unsupported geometry attribute '+a.name)
            values.append(D.value_of(getattr(item,key)))
        out[a.name]={'type':a.data_type,'domain':a.domain,'values':values}
    return out


def _result(kind,count,points,digest):
    require(bool(points),'Empty evaluated '+kind.lower()+' component')
    lo=[min(p[i] for p in points) for i in range(3)];hi=[max(p[i] for p in points) for i in range(3)]
    return {'kind':kind,'count':count,'bounds':[lo,hi],'sha256':canonical(digest)}


def _padded(point,radius):
    return [[point[0]+sx*radius,point[1]+sy*radius,point[2]+sz*radius]
            for sx,sy,sz in itertools.product((-1,1),repeat=3)]


def _radii(data,count):
    a=data.attributes.get('radius')
    return [float(x.value) for x in a.data] if a is not None else [0.0]*count


def _positions(data):
    a=data.attributes.get('position')
    require(a is not None,'Geometry has no positions')
    return [list(x.vector) for x in a.data]


def nonmesh(ev,place,scale):
    """Digest one evaluated non-mesh object. `place` maps a local point to film space."""
    from mathutils import Vector
    world=ev.matrix_world
    # Radii and volume padding follow the largest world axis scale.
    reach=max(world.to_scale().to_tuple(),key=abs)*scale
    kind=ev.type;data=ev.data
    if kind in ('CURVES','POINTCLOUD'):
        local=_positions(data);radii=_radii(data,len(local))
        points=[]
        for p,r in zip(local,radii):points.extend(_padded(place(world@Vector(p)),abs(r*reach)))
        digest={'attributes':_attributes(data.attributes)}
        if kind=='CURVES':digest['offsets']=[c.first_point_index for c in data.curves]
        return _result(kind,len(data.curves) if kind=='CURVES' else len(local),points,digest)
    if kind=='VOLUME':
        data.grids.load()
        require(not data.grids.error_message,'Volume grids failed to load: '+data.grids.error_message)
        points=[place(world@Vector(c)) for c in ev.bound_box]
        grids=[{'name':g.name,'type':g.data_type,'channels':g.channels,'matrix':D.value_of(g.matrix_object)} for g in data.grids]
        require(bool(grids),'Volume has no grids')
        digest={'grids':grids,'render':D.rna_values(data.render),'display_density':D.value_of(data.display.density)}
        return _result(kind,len(grids),points,digest)
    require(kind=='GREASEPENCIL','Unsupported non-mesh component '+kind)
    points=[];layers=[];strokes=0
    for layer in data.layers:
        frame=layer.current_frame();rows=[]
        matrix=world@layer.matrix_local
        for stroke in (frame.drawing.strokes if frame is not None else []):
            samples=[]
            for p in stroke.points:
                at=place(matrix@p.position);samples.append([at,D.value_of(p.radius),D.value_of(p.opacity),D.value_of(p.vertex_color)])
                if not layer.hide:points.extend(_padded(at,abs(p.radius*reach)))
            rows.append({'cyclic':bool(stroke.cyclic),'material':stroke.material_index,'points':samples})
        strokes+=len(rows)
        layers.append({'name':layer.name,'hide':bool(layer.hide),'opacity':D.value_of(layer.opacity),
                       'blend':layer.blend_mode,'tint':[D.value_of(layer.tint_color),D.value_of(layer.tint_factor)],'strokes':rows})
    return _result(kind,strokes,points,{'layers':layers})


def grease_material_signature(m):
    style=m.grease_pencil
    require(style is not None,'Grease Pencil material has no style')
    for name in ('stroke_image','fill_image'):
        require(getattr(style,name,None) is None,'Grease Pencil image textures are unsupported')
    return {'grease_pencil':D.rna_values(style)}


def require_mesh_only_output(o,ev):
    """Geometry nodes may emit more than a mesh; to_mesh() would silently drop it."""
    if not any(m.type=='NODES' for m in o.modifiers):return
    result=ev.evaluated_geometry()
    require(result.instances_pointcloud() is None,'Realize geometry-node instances before publication: '+o.name)
    extra=[n for n in ('pointcloud','curves','grease_pencil','volume') if getattr(result,n) is not None]
    require(not extra,'Geometry nodes on '+o.name+' also emit '+', '.join(extra)+'; publish it as its own component')


def instances(dg,instancer,place):
    """Expand one instancer into (triangle surface, replayable state)."""
    rows=[]
    for item in dg.object_instances:
        if not item.is_instance or item.parent is None or item.parent.original!=instancer:continue
        ob=item.object
        require(ob.type in D.MESHABLE|{'EMPTY'},'Only mesh-like prototypes can be instanced: '+ob.type)
        if ob.type=='EMPTY':continue
        proto=ob.original.get('studio_component_id')
        require(isinstance(proto,str),'Instanced prototype lacks a component identity')
        matrix=item.matrix_world.copy();mesh=ob.to_mesh()
        try:
            mesh.calc_loop_triangles()
            vertices=[place(matrix@v.co) for v in mesh.vertices]
            triangles=[list(t.vertices) for t in mesh.loop_triangles]
            digest=hashlib.sha256(canonical([D.value_of([v.co for v in mesh.vertices]),
                                              [list(p.vertices) for p in mesh.polygons]]).encode()).hexdigest()
        finally:ob.to_mesh_clear()
        if triangles:rows.append((proto,D.value_of(matrix),vertices,triangles,digest))
    require(bool(rows),'Instancer evaluates to no geometry: '+instancer.name)
    # Depsgraph iteration order is not part of the subject.
    rows.sort(key=lambda r:(r[0],r[1],r[4]))
    vertices=[];triangles=[];state=[]
    for proto,matrix,v,t,digest in rows:
        base=len(vertices);vertices.extend(v);triangles.extend([[base+i for i in face] for face in t])
        state.append([proto,matrix,digest])
    return {'vertices':vertices,'triangles':triangles},state
