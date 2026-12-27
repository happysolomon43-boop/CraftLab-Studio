"""Render authored architectural finishes using the same native set builders."""
from .legacy_studs import validate


def material(S, name, finish):
    m=S.mat(name,finish['color'],finish['roughness'],emit=finish['emission'])
    m['studio_architectural_finish']=True
    tree=m.node_tree;bs=tree.nodes['Principled BSDF']
    for key,value in (('Metallic',finish['metallic']),('Transmission Weight',finish['transmission']),('IOR',finish['ior'])):
        bs.inputs[key].default_value=value
    if finish['transmission'] and hasattr(m,'use_raytrace_refraction'):m.use_raytrace_refraction=True
    if finish['bump']:
        coord=tree.nodes.new('ShaderNodeTexCoord');noise=tree.nodes.new('ShaderNodeTexNoise');noise.inputs['Scale'].default_value=finish['scale'];noise.inputs['Detail'].default_value=2
        bump=tree.nodes.new('ShaderNodeBump');bump.inputs['Strength'].default_value=.3;bump.inputs['Distance'].default_value=finish['bump'];tree.links.new(coord.outputs['Object'],noise.inputs['Vector']);tree.links.new(noise.outputs['Fac'],bump.inputs['Height']);tree.links.new(bump.outputs['Normal'],bs.inputs['Normal'])
    return m


def build(S, meta):
    evidence=validate(meta,meta['reference_geometry'],check_routes=False)
    from physics_engine.assets import resolve
    prefix=meta['architecture']['recipe']['name'];materials={}
    for o in meta['reference_geometry']:
        name=prefix+'_'+o['id'];kind=o['kind']
        if kind in ('box','plane','mesh'):
            f=o['finish']
            if f not in materials:materials[f]=material(S,prefix+'_'+f,evidence['materials'][f])
            m=materials[f]
            if kind=='box':ob=S.box(name,tuple(o['pos']),tuple(o['size']),m,o['yaw'],bevel=o['bevel'])
            elif kind=='plane':ob=S.plane(name,*o['bounds'],o['z'],m)
            else:
                mesh=S.bpy.data.meshes.new(name);mesh.from_pydata(o['vertices'],[],o['triangles']);mesh.update();mesh.materials.append(m);ob=S._link(S.bpy.data.objects.new(name,mesh))
        elif kind=='point':ob=S.point(tuple(o['pos']),o['color'],o['energy'],o['radius'])
        else:
            ob=S.prop(resolve(o['prop'],name,o['pos'],o['yaw'],o['scale']))
            if ob.get('studio_asset_revision')!=o['revision']:raise ValueError('Mounted asset revision changed while loading')
        if ob is None:raise ValueError('Architectural component not instantiated: '+o['id'])
        ob['studio_architecture_set']=prefix;ob['studio_architecture_component']=o['id'];ob['studio_architecture_geometry']=evidence['geometry_sha256']
