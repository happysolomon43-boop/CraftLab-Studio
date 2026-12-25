"""Native weighted root-motion diagnostic; not a humanoid performance approval."""
import sys, math
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
import bpy
from mathutils import Vector,Quaternion
from rigging_engine.action_application import apply,verify_root_motion
from reference_engine.common import write,digest
out=Path(sys.argv[sys.argv.index('--')+1]).resolve()
bpy.ops.wm.read_factory_settings(use_empty=True)
scene=bpy.context.scene;scene.render.fps=24
ad=bpy.data.armatures.new('TargetSkeleton');arm=bpy.data.objects.new('Target',ad);scene.collection.objects.link(arm)
bpy.context.view_layer.objects.active=arm;arm.select_set(True)
bpy.ops.object.mode_set(mode='EDIT')
root=ad.edit_bones.new('pelvis');root.head=(0,0,0);root.tail=(.12,.04,.7);root.roll=.3
child=ad.edit_bones.new('torso');child.head=root.tail;child.tail=(.08,.15,1.3);child.parent=root;child.use_connect=True
bpy.ops.object.mode_set(mode='OBJECT')
bpy.ops.mesh.primitive_cube_add(size=.3,location=(0,0,.25));ob=bpy.context.object
bpy.ops.object.transform_apply(location=True,rotation=False,scale=False)
group=ob.vertex_groups.new(name='pelvis');group.add(list(range(len(ob.data.vertices))),1,'REPLACE')
mod=ob.modifiers.new('Native skin','ARMATURE');mod.object=arm
rig={'bones':[{'name':b.name,'parent':b.parent.name if b.parent else None,'rest_rotation':[list(r) for r in b.matrix_local.to_3x3().normalized()]} for b in ad.bones]}
times=[i/24 for i in range(12)]
doc={'schema':'skeletal-action/v1','rig':rig,'frames':[{'time':t,'missing_bones':[],'rotation_quaternions':{'pelvis':[1,0,0,0],'torso':list(Quaternion((0,1,0),.25*i/11))}} for i,t in enumerate(times)],'root_motion':{'bone':'pelvis','space':'armature_rest_delta','keys':[[t,[.03*i,-.014*i,.007*i]] for i,t in enumerate(times)]}}
apply(arm,doc,24);proof=verify_root_motion(bpy,scene,arm,doc,24)
def verts(f):
    scene.frame_set(f);bpy.context.view_layer.update();ev=ob.evaluated_get(bpy.context.evaluated_depsgraph_get());m=ev.to_mesh()
    try:return [list(ev.matrix_world@v.co) for v in m.vertices]
    finally:ev.to_mesh_clear()
a,b=verts(1),verts(12);delta=Vector(doc['root_motion']['keys'][-1][1])
res=max(((Vector(y)-Vector(x))-delta).length for x,y in zip(a,b))
assert res<1e-5,res
model=out/'root_motion.blend';bpy.ops.wm.save_as_mainfile(filepath=str(model))
bpy.ops.wm.open_mainfile(filepath=str(model),load_ui=False,use_scripts=False)
again=verify_root_motion(bpy,bpy.context.scene,bpy.data.objects['Target'],doc,24)
assert proof==again
write(out/'root_motion_receipt.json',{'runtime':bpy.app.version_string,'root_motion':proof,'weighted_mesh_translation_residual':res,'model_sha256':digest(model),'reopened':True,'production_accepted':False})
