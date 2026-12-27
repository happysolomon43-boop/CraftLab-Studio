"""Generate an actual editable skinned sculpt with a measured action in Blender."""
import tempfile
from pathlib import Path
from reference_engine.common import read, write
from visual_asset_engine.modeling.sculpt_pipeline.rig_contract import evaluate_recipe, validate_receipt, verify_loaded, validate_base


def author(bpy,recipe):
    from blender_runtime import require_version
    from mathutils import Quaternion
    from rigging_engine.native_armature import register
    require_version(bpy.app.version);spec=read(recipe);g,e=evaluate_recipe(spec);validate_base(spec)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene=bpy.context.scene;coll=bpy.data.collections.new('StudioSculptRig');scene.collection.children.link(coll)
    mesh=bpy.data.meshes.new('StudioSculptMesh');mesh.from_pydata(g['vertices'],[],g['faces']);mesh.update()
    layer=mesh.uv_layers.new(name='UVMap')
    for loop in mesh.loops:layer.data[loop.index].uv=g['uvs'][loop.vertex_index]
    obj=bpy.data.objects.new('StudioSculptMesh',mesh);coll.objects.link(obj)
    mat=bpy.data.materials.new('StudioSculptMaterial');mat.diffuse_color=(*spec['color'],1);mat.use_nodes=True;mat.node_tree.nodes.get('Principled BSDF').inputs['Base Color'].default_value=(*spec['color'],1);mesh.materials.append(mat)
    data=bpy.data.armatures.new('StudioSculptSkeleton');arm=bpy.data.objects.new('StudioSculptArmature',data);coll.objects.link(arm);bpy.context.view_layer.objects.active=arm;arm.select_set(True)
    bpy.ops.object.mode_set(mode='EDIT')
    for row in spec['bones']:
        b=data.edit_bones.new(row['name']);b.head=row['head'];b.tail=row['tail'];b.roll=0
        if row['parent']:b.parent=data.edit_bones[row['parent']]
    bpy.ops.object.mode_set(mode='OBJECT');groups={b['name']:obj.vertex_groups.new(name=b['name']) for b in spec['bones']}
    for i,w in enumerate(spec['weights']):
        for name,value in w.items():groups[name].add([i],value,'REPLACE')
    mod=obj.modifiers.new('StudioSkin','ARMATURE');mod.object=arm;obj.parent=arm
    if spec['shapes']:
        obj.shape_key_add(name='Basis')
        for name,delta in spec['shapes'].items():
            key=obj.shape_key_add(name=name)
            for v,p,d in zip(key.data,g['vertices'],delta):v.co=[p[i]+d[i] for i in range(3)]
    for name,a in spec['attachments'].items():
        ob=bpy.data.objects.new('attachment_'+name,None);coll.objects.link(ob);ob['studio_attachment']=name;ob.parent=arm;ob.parent_type='BONE';ob.parent_bone=a['bone'];ob.location=a['position']
    action={'schema':'skeletal-action/v1','rig':{'bones':[{'name':b['name'],'parent':b['parent'],'rest_rotation':[list(r) for r in data.bones[b['name']].matrix_local.to_3x3().normalized()]} for b in spec['bones']]},'frames':[{'time':p['time'],'rotation_quaternions':p['rotations'],'missing_bones':[]} for p in spec['poses']], 'shape_tracks':[{'object':obj.name,'shape':n,'keys':[[p['time'],p['shapes'][n]] for p in spec['poses']]} for n in spec['shapes']]}
    samples=[]
    for p in spec['poses']:
        for n,q in p['rotations'].items():
            bone=arm.pose.bones[n];bone.rotation_mode='QUATERNION';bone.rotation_quaternion=Quaternion(q)
        for n,v in p['shapes'].items():mesh.shape_keys.key_blocks[n].value=v
        bpy.context.view_layer.update();ev=obj.evaluated_get(bpy.context.evaluated_depsgraph_get());m=ev.to_mesh()
        try:samples.append({'time':p['time'],'vertices':[list(v.co) for v in m.vertices]})
        finally:ev.to_mesh_clear()
    for b in arm.pose.bones:b.matrix_basis.identity()
    for n in spec['shapes']:mesh.shape_keys.key_blocks[n].value=0
    receipt={'recipe':spec,'evidence':e,'samples':samples};validate_receipt(receipt,spec['asset'],action);verify_loaded(bpy,list(coll.all_objects),arm,receipt)
    with tempfile.TemporaryDirectory(prefix='studio-sculpt-rig-') as t:
        d=Path(t);blend=d/'model.blend';bpy.ops.wm.save_as_mainfile(filepath=str(blend),compress=False);write(d/'action.json',action);write(d/'sculpt_rig.json',receipt)
        s=spec['sculpt'];return register(spec['asset'],blend,d/'action.json',coll.name,arm.name,s['license'],s['author'],s['source'],sculpt_receipt=d/'sculpt_rig.json')
