import sys,json
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
import bpy
from visual_asset_engine.modeling import construction_donors as D
from visual_asset_engine.modeling.native_donors import _snap
from reference_engine.common import digest
out=Path(sys.argv[sys.argv.index('--')+1]).resolve();out.mkdir(exist_ok=True)
bpy.ops.wm.read_factory_settings(use_empty=True)
scene=bpy.context.scene;scene.frame_start=1;scene.frame_end=5
coll=bpy.data.collections.new('DonorSource');scene.collection.children.link(coll)
bpy.ops.mesh.primitive_cube_add(size=1,location=(0,0,.5))
ob=bpy.context.object;ob.name='SourceMesh'
for c in list(ob.users_collection):c.objects.unlink(ob)
coll.objects.link(ob)
bpy.context.view_layer.objects.active=ob
bpy.ops.object.transform_apply(location=True,rotation=False,scale=False)
mat=bpy.data.materials.new('DonorFinish');mat.use_nodes=True
nt=mat.node_tree;group=bpy.data.node_groups.new('SurfaceMix','ShaderNodeTree')
group.interface.new_socket(name='Color',in_out='OUTPUT',socket_type='NodeSocketColor')
noise=group.nodes.new('ShaderNodeTexNoise');ramp=group.nodes.new('ShaderNodeValToRGB');go=group.nodes.new('NodeGroupOutput')
ramp.color_ramp.elements[0].color=(.12,.22,.38,1);ramp.color_ramp.elements[1].color=(.6,.78,.85,1)
group.links.new(noise.outputs['Fac'],ramp.inputs['Fac']);group.links.new(ramp.outputs['Color'],go.inputs['Color'])
g=nt.nodes.new('ShaderNodeGroup');g.node_tree=group;nt.links.new(g.outputs['Color'],nt.nodes.get('Principled BSDF').inputs['Base Color'])
ob.data.materials.append(mat)
armd=bpy.data.armatures.new('Skeleton');arm=bpy.data.objects.new('SourceRig',armd);coll.objects.link(arm)
bpy.context.view_layer.objects.active=arm;arm.select_set(True);ob.select_set(False)
bpy.ops.object.mode_set(mode='EDIT');bone=armd.edit_bones.new('Root');bone.head=(0,0,0);bone.tail=(0,0,1);bpy.ops.object.mode_set(mode='OBJECT')
vg=ob.vertex_groups.new(name='Root');vg.add(list(range(len(ob.data.vertices))),1,'REPLACE')
mod=ob.modifiers.new('Skin','ARMATURE');mod.object=arm
ob.shape_key_add(name='Basis');sk=ob.shape_key_add(name='Contour');sk.data[0].co.x-=.03;sk.value=.5
pb=arm.pose.bones['Root'];pb.rotation_mode='XYZ';pb.rotation_euler=(0,0,0);pb.keyframe_insert('rotation_euler',frame=1);pb.rotation_euler=(0,.4,0);pb.keyframe_insert('rotation_euler',frame=5)
scene.frame_set(1)
path=out/'donor.blend';bpy.ops.wm.save_as_mainfile(filepath=str(path))
bpy.ops.wm.read_factory_settings(use_empty=True);scene=bpy.context.scene;scene.frame_start=1;scene.frame_end=5
craft=bpy.data.collections.new('Craft');scene.collection.children.link(craft)
row={'id':'donor','kind':'donor','path':'donor.blend','parts':{'SourceMesh':'body'},'finish':'preserve','native':{'collection':'DonorSource','auxiliaries':{'SourceRig':'rig'},'anchor':'donor_anchor','frames':[1,2,3,4,5],'sha256':digest(path)},'fit':{'axis':2,'dimension':1.8,'tolerance':.0001},'position':[0,0,0]}
objects,record=D.build(out,row,{},craft)
def bounds():
    geo,_=_snap(bpy,[bpy.data.objects[n] for n in ('body','rig','donor_anchor')],[1]);vs=[p for m in geo[1].values() for p in m['vertices']];return [[min(v[i] for v in vs) for i in range(3)],[max(v[i] for v in vs) for i in range(3)]]
a=D.audit(row,record,bounds(),objects,out);assert a['pass'],a
assert record['rig_proofs']['rig']['maximum_displacement']>0
assert bpy.data.objects['body'].data.shape_keys.key_blocks['Contour'].value==.5
assert any(n.type=='GROUP' for n in bpy.data.objects['body'].data.materials[0].node_tree.nodes)
bpy.ops.wm.save_as_mainfile(filepath=str(out/'fitted.blend'))
bpy.ops.wm.open_mainfile(filepath=str(out/'fitted.blend'))
a=D.audit(row,record,bounds(),[bpy.data.objects['body']],out);assert a['pass'],a
(out/'receipt.json').write_text(json.dumps(a,indent=2))
print('NATIVE DONOR REOPEN VERIFIED',record['maximum_fit_residual'],record['rig_proofs'])
