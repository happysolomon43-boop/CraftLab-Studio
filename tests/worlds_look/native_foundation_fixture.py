import bpy, math, sys
from mathutils import Vector
from pathlib import Path
p=Path(sys.argv[sys.argv.index('--')+1]);bpy.ops.wm.read_factory_settings(use_empty=True)
# Continuous elongated skinned mesh with actual UVs, two weights, relative shape.
bpy.ops.mesh.primitive_uv_sphere_add(segments=24,ring_count=16,radius=1);o=bpy.context.object;o.name='Body';o.scale=(.6,.5,1.2);bpy.ops.object.transform_apply(location=False,rotation=False,scale=True)
for f in o.data.polygons:f.use_smooth=True
mat=bpy.data.materials.new('BodyMaterial');mat.diffuse_color=(.15,.4,.7,1);o.data.materials.append(mat)
bpy.ops.wm.save_as_mainfile(filepath=str(p/'unbound.blend'))
a=bpy.data.armatures.new('FixtureRig');arm=bpy.data.objects.new('FixtureRig',a);bpy.context.scene.collection.objects.link(arm);bpy.context.view_layer.objects.active=arm;arm.select_set(True);bpy.ops.object.mode_set(mode='EDIT');b=a.edit_bones.new('root');b.head=(0,0,-1.2);b.tail=(0,0,0);c=a.edit_bones.new('upper');c.head=b.tail;c.tail=(0,0,1.2);c.parent=b;bpy.ops.object.mode_set(mode='OBJECT')
root=o.vertex_groups.new(name='root');upper=o.vertex_groups.new(name='upper')
for v in o.data.vertices:
 w=max(0,min(1,(v.co.z+.4)/.8));
 if w<1:root.add([v.index],1-w,'REPLACE')
 if w>0:upper.add([v.index],w,'REPLACE')
mod=o.modifiers.new('Rig','ARMATURE');mod.object=arm;o.parent=arm
basis=o.shape_key_add(name='Basis');key=o.shape_key_add(name='Breath');
for v,k in zip(o.data.vertices,key.data):k.co.x+=v.co.x*.03
key.value=.25
pb=arm.pose.bones['upper'];pb.rotation_mode='XYZ';pb.rotation_euler.y=0;pb.keyframe_insert(data_path='rotation_euler',frame=1);pb.rotation_euler.y=.35;pb.keyframe_insert(data_path='rotation_euler',frame=12)
bpy.context.scene.frame_set(1);bpy.ops.wm.save_as_mainfile(filepath=str(p/'rig_source.blend'))
# Independent rest meshes on a shared skeletal assembly. The garment has
# its own surface and static corrective morph; the badge has a local transform.
bpy.ops.wm.open_mainfile(filepath=str(p/'unbound.blend'),load_ui=False,use_scripts=False)
body=bpy.data.objects['Body']
bpy.ops.mesh.primitive_uv_sphere_add(segments=24,ring_count=16,radius=1)
shirt=bpy.context.object;shirt.name='Garment';shirt.scale=(.66,.56,1.25);bpy.ops.object.transform_apply(location=False,rotation=False,scale=True)
shirt.shape_key_add(name='Basis');fit=shirt.shape_key_add(name='Fit')
for v,k in zip(shirt.data.vertices,fit.data):k.co.x+=v.co.x*.03
fit.value=.3
bpy.ops.mesh.primitive_cube_add(size=.16,location=(.48,0,.75));badge=bpy.context.object;badge.name='Badge'
for part in (body,shirt,badge):part.location+=Vector((1.2,.3,.4))
bpy.context.view_layer.update();bpy.context.scene.frame_set(1);bpy.ops.wm.save_as_mainfile(filepath=str(p/'assembly_source.blend'))
# Cloth drapes toward a solid platform; moving body with native animation.
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.mesh.primitive_cube_add(size=1,location=(0,0,-.5));body=bpy.context.object;body.name='Platform';body.scale=(4,4,1);bpy.ops.object.transform_apply(location=False,rotation=False,scale=True)
body.keyframe_insert(data_path='location',frame=1);body.location.z=-.45;body.keyframe_insert(data_path='location',frame=12)
N=12;verts=[(-.6+1.2*x/N,-.6+1.2*y/N,.35) for y in range(N+1) for x in range(N+1)];faces=[]
for y in range(N):
 for x in range(N):
  i=y*(N+1)+x;faces.extend(((i,i+1,i+N+2),(i,i+N+2,i+N+1)))
m=bpy.data.meshes.new('GarmentMesh');m.from_pydata(verts,[],faces);m.update();o=bpy.data.objects.new('Garment',m);bpy.context.scene.collection.objects.link(o);g=o.vertex_groups.new(name='Pins');g.add(list(range(N+1)),1,'REPLACE');uv=m.uv_layers.new(name='UVMap')
for l in m.loops:
 v=m.vertices[l.vertex_index].co;uv.data[l.index].uv=((v.x+.6)/1.2,(v.y+.6)/1.2)
bpy.context.scene.frame_set(1);bpy.ops.wm.save_as_mainfile(filepath=str(p/'cloth_source.blend'))
