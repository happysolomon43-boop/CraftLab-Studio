"""Native control benchmark. This diagnostic cannot authorize a production."""
import sys,math
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT),str(ROOT/'roblox_adapter'/'blender'),str(ROOT/'blender')]
import bpy,rbx_import
from mathutils import Vector,Matrix,Quaternion
from reference_engine.common import read,write,digest
from physics_engine import assets
from fabrication_engine import interaction,mechanisms,displays,production
from fabrication_engine.blender_backend import install_surfaces,display_updater
from roblox_adapter.rigging import contact_craft
from roblox_adapter.rigging.contact_blender import solve_contacts
out=Path(sys.argv[sys.argv.index('--')+1]).resolve()
assets.LIB=out/'registry'
d,m=assets.get('contact_console_v1')
e=read(d/'fabrication_evidence.json');mesh=read(d/'mesh.json')
bpy.ops.wm.read_factory_settings(use_empty=True)
scene=bpy.context.scene;scene.frame_start=1;scene.frame_end=24;scene.render.fps=24
scene.render.engine='CYCLES';scene.cycles.device='CPU';scene.cycles.samples=8;scene.cycles.use_denoising=True
scene.render.resolution_x=720;scene.render.resolution_y=1280;scene.render.resolution_percentage=100
scene.render.image_settings.file_format='PNG'
scene.world=bpy.data.worlds.new('Studio');scene.world.use_nodes=True
scene.world.node_tree.nodes.get('Background').inputs[0].default_value=(.10,.15,.22,1)
scene.world.node_tree.nodes.get('Background').inputs[1].default_value=.4
scene.view_settings.view_transform='AgX'
mat=rbx_import.accessory_material('Initial',str(d/'texture.png'),[1,1,1])
ob=rbx_import.make_mesh('console',mesh,mat,scene.collection);install_surfaces(bpy,rbx_import,ob,d,e,mesh)
tracks={k:v['keys'] for k,v in e['functional_tracks'].items()}
displays.validate_plan({'beats':[{'props':[{'name':'console','prop':'contact_console_v1','display_tracks':tracks}]}]},
 {'total_frames':24,'fps':24,'segments':[{'start_frame':0,'end_frame':24}]})
prop={'name':'console','asset':'contact_console_v1','kind':'premium'}
prop['display_timeline']=displays.slice_tracks(prop,tracks,0,24)
loaded={'console':('contact_console_v1',ob)}
update,display_receipts=display_updater(bpy,loaded,[prop],24)
# Invert the actual evaluated triangle UVs, rather than guessing a screen position.
control=e['interaction_contract']['controls']['start_button']
u,v,w,h=control['region'];uv_target=Vector((u+w/2,v+h/2))
mapping=e['mappings'][control['mapping']];target=None
for fi in mapping['triangles']:
    uv=[Vector(x) for x in interaction.local_uv(e,mesh,fi,mapping['surface'])]
    a,b,c=uv;ab=b-a;ac=c-a;q=uv_target-a
    det=ab.x*ac.y-ab.y*ac.x
    if abs(det)<1e-12:continue
    s=(q.x*ac.y-q.y*ac.x)/det;t=(ab.x*q.y-ab.y*q.x)/det
    if s>=-1e-6 and t>=-1e-6 and s+t<=1+1e-6:
        pts=[ob.matrix_world@ob.data.vertices[i].co for i in mesh['faces'][fi]]
        target=pts[0]*(1-s-t)+pts[1]*s+pts[2]*t;break
assert target is not None,'Control region does not map to any physical face'
target.y-=.002
pivot=target+Vector((0,-.86,0));length=(target-pivot).length
def empty(name):
    x=bpy.data.objects.new(name,None);scene.collection.objects.link(x);return x
root=empty('operator_root');anchor=empty('operator_anchor');anchor.parent=root
ar=bpy.data.armatures.new('OperatorArmature');arm=bpy.data.objects.new('Operator',ar);scene.collection.objects.link(arm);arm.parent=anchor
bpy.context.view_layer.objects.active=arm;arm.select_set(True);bpy.ops.object.mode_set(mode='EDIT')
bone=ar.edit_bones.new('probe');bone.head=pivot;bone.tail=target
bpy.ops.object.mode_set(mode='OBJECT');pb=arm.pose.bones['probe'];pb.rotation_mode='QUATERNION'
def solid(name,color,metal,rough):
    m=bpy.data.materials.new(name);m.diffuse_color=(*color,1);m.use_nodes=True
    bs=m.node_tree.nodes.get('Principled BSDF');bs.inputs['Base Color'].default_value=(*color,1);bs.inputs['Metallic'].default_value=metal;bs.inputs['Roughness'].default_value=rough;return m
metal=solid('Ceramic coated tool',(.16,.22,.29),.7,.32)
accent=solid('Warm tool detail',(.65,.31,.08),.5,.28)
rubber=solid('Contact tip',(.03,.035,.045),0,.55)
def bone_parent(o,ma):
    o.data.materials.append(ma);mw=o.matrix_world.copy();o.parent=arm;o.parent_type='BONE';o.parent_bone='probe';o.matrix_world=mw;return o
bpy.ops.mesh.primitive_cylinder_add(vertices=32,radius=.055,depth=.66,location=pivot+Vector((0,.36,0)),rotation=(math.pi/2,0,0))
rod=bone_parent(bpy.context.object,metal);rod.name='Actuator shaft'
bpy.ops.mesh.primitive_uv_sphere_add(segments=24,ring_count=12,radius=.045,location=target+Vector((0,-.045,0)))
tip=bone_parent(bpy.context.object,rubber);tip.name='Soft contact tip'
bpy.ops.mesh.primitive_cylinder_add(vertices=32,radius=.075,depth=.11,location=pivot+Vector((0,.62,0)),rotation=(math.pi/2,0,0))
collar=bone_parent(bpy.context.object,accent);collar.name='Actuator collar'
# Authored approach and release. The contact solver corrects the physical tip.
for i in range(24):
    angle=.8 if i<2 else (.8-(i-2)*.175 if i<=6 else min(.8,.1+(i-6)*.16))
    pb.rotation_quaternion=Quaternion((0,0,1),angle);pb.keyframe_insert('rotation_quaternion',frame=i+1,group='probe')
frames=[{'actors':{'operator':{'starter_ground':{'root_z':0.,'weight':0.}}},'cut':0} for _ in range(24)]
grip={'bone':'probe','matrix':[list(row) for row in Matrix.Translation((0,length,0))],'chain':['probe']}
contacts=[{'id':'press','limb':'right_hand','tolerance':.008,'limit':30.,'root_shift':0.,'samples':[{'frame':6,'weight':1.,'target':list(target)}]}]
craft={'schema':contact_craft.SCHEMA,'frames':24,'fps':24,'actors':{'operator':{'contacts':contacts,'attachments':[],'anchors':{'right_hand':grip}}}}
bake={'frames':frames,'props':[prop],'fps':24,'contact_craft':craft}
solved,shifts,ground=solve_contacts(bpy,scene,arm,bake,'operator',{'right_hand':grip},contacts,anchor,root,[rod,tip,collar],1.,anchor.location.copy())
contact_report={'operator':{'contacts':solved,'attachments':[],'root_shifts':shifts,'ground':ground}}
contact_craft.validate_report(bake,{'contact_craft':contact_report})
hits=interaction.renderer(bpy,scene,bake,loaded,contact_report,set(range(24)))
measure=mechanisms.render_measurements(bpy,scene,bake,loaded,set(range(24)))
def aim(o,target):o.rotation_euler=(Vector(target)-o.location).to_track_quat('-Z','Y').to_euler()
def area(name,loc,power,size,color):
    data=bpy.data.lights.new(name,'AREA');data.energy=power;data.shape='DISK';data.size=size;data.color=color
    light=bpy.data.objects.new(name,data);scene.collection.objects.link(light);light.location=loc;aim(light,(0,0,1))
area('Soft key',(-4,-4,5),700,4,(.85,.94,1));area('Rim',(3,2,4),500,3,(.62,.78,1));area('Warm fill',(4,-3,2),250,2,(1,.86,.65))
bpy.ops.mesh.primitive_plane_add(size=200,location=(0,0,-.025))
floor=bpy.context.object;floor.data.materials.append(solid('Studio floor',(.045,.065,.08),.2,.5))
camdata=bpy.data.cameras.new('Camera');cam=bpy.data.objects.new('Camera',camdata);scene.collection.objects.link(cam);scene.camera=cam
camdata.lens=45
# The slight truck maintains the screen and lever in frame.
for i in range(24):
    t=i/23;cam.location=(2.6-.65*t,-10.6,3.25-.3*t);aim(cam,(.15,0,1.1))
    cam.keyframe_insert('location',frame=i+1);cam.keyframe_insert('rotation_euler',frame=i+1)
outframes=out/'frames';outframes.mkdir(exist_ok=True)
rendered=[]
for i in range(24):
    update(i);scene.frame_set(i+1);path=outframes/f'frame_{i:04d}.png'
    scene.render.filepath=str(path);bpy.ops.render.render(write_still=True)
    rendered.append({'frame':i,'file':path.relative_to(out).as_posix(),'sha256':digest(path)})
report={'fabricated_display_states':display_receipts,'fabricated_interactions':hits,'fabricated_mechanisms':measure,'contact_craft':contact_report,'rendered_frame_range':[0,24]}
production.verify_bake(bake,report)
write(out/'receipt.json',{'schema':'studio-native-control-diagnostic/v1','blender':bpy.app.version_string,'asset_revision':digest(d/'manifest.json'),'rendered':rendered,'report':report,'production_accepted':False})
write(out/'bake.json',bake)
for image in bpy.data.images:
    if image.source=='FILE':image.pack()
bpy.ops.wm.save_as_mainfile(filepath=str(out/'control_console.blend'))
