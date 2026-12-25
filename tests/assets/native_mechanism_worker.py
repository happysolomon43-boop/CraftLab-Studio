"""Render the managed functional carrier in Blender using the production material and display adapters."""
import sys, json, hashlib, math
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
sys.path.insert(0,str(ROOT/'roblox_adapter'/'blender'))
sys.path.insert(0,str(ROOT/'blender'))
import bpy, rbx_import
from mathutils import Vector
from physics_engine import assets
from fabrication_engine.blender_backend import install_surfaces,display_updater
from fabrication_engine.displays import validate_plan,slice_tracks,verify_render
from reference_engine.common import read,digest,write
out=Path(sys.argv[sys.argv.index('--')+1]).resolve();assets.LIB=out/'registry'
d,m=assets.get('instrument_console_v1');e=read(d/'fabrication_evidence.json');mesh=read(d/'mesh.json')
bpy.ops.wm.read_factory_settings(use_empty=True)
scene=bpy.context.scene
scene.render.engine='CYCLES';scene.cycles.device='CPU';scene.cycles.samples=16
scene.cycles.use_denoising=True
scene.render.resolution_x=720;scene.render.resolution_y=480;scene.render.resolution_percentage=100
scene.render.image_settings.file_format='PNG';scene.render.film_transparent=False
scene.world=bpy.data.worlds.new('Studio');scene.world.use_nodes=True
scene.world.node_tree.nodes.get('Background').inputs[0].default_value=(.12,.15,.2,1)
scene.world.node_tree.nodes.get('Background').inputs[1].default_value=.35
scene.view_settings.view_transform='AgX'
mat=rbx_import.accessory_material('Initial',str(d/'texture.png'),[1,1,1])
ob=rbx_import.make_mesh('console',mesh,mat,scene.collection)
install_surfaces(bpy,rbx_import,ob,d,e,mesh)
tracks={k:v['keys'] for k,v in e['functional_tracks'].items()}
validate_plan({'beats':[{'props':[{'name':'console','prop':'instrument_console_v1','display_tracks':tracks}]}]},{'total_frames':24,'fps':24})
prop={'name':'console','asset':'instrument_console_v1','kind':'premium'}
prop['display_timeline']=slice_tracks(prop,tracks,0,24)
update,receipts=display_updater(bpy,{'console':('instrument_console_v1',ob)},[prop],24)
def aim(o,target):o.rotation_euler=(Vector(target)-o.location).to_track_quat('-Z','Y').to_euler()
def area(name,loc,power,size,color):
    data=bpy.data.lights.new(name,'AREA');data.energy=power;data.shape='DISK';data.size=size;data.color=color
    light=bpy.data.objects.new(name,data);scene.collection.objects.link(light);light.location=loc;aim(light,(0,0,1));return light
area('Key',(-4,-4,5),520,4,(.86,.94,1));area('Rim',(3,2,4),420,3,(.62,.78,1));area('Fill',(4,-3,2),160,2,(1,.90,.8))
data=bpy.data.cameras.new('Camera');cam=bpy.data.objects.new('Camera',data);scene.collection.objects.link(cam)
cam.location=(2.5,-9,3.2);cam.data.lens=58;aim(cam,(0,0,1.1));scene.camera=cam
bpy.ops.mesh.primitive_plane_add(size=200,location=(0,0,-.02));floor=bpy.context.object
floor_mat=bpy.data.materials.new('Surface');floor_mat.diffuse_color=(.06,.075,.09,1);floor.data.materials.append(floor_mat)
shader={}
for mat in ob.data.materials:
    bs=mat.node_tree.nodes.get('Principled BSDF')
    shader[mat['studio_surface_id']]={key:float(bs.inputs[socket].default_value) for key,socket in [('ior','IOR'),('coat','Coat Weight'),('coat_roughness','Coat Roughness'),('anisotropy','Anisotropic'),('transmission','Transmission Weight')]}
renders=[]
for i,frame in enumerate((21,0,12,3,12)):
    update(frame);scene.frame_set(frame+1)
    path=out/f'view_{i}_frame_{frame:02d}.png';scene.render.filepath=str(path);bpy.ops.render.render(write_still=True)
    renders.append({'frame':frame,'file':path.name,'sha256':digest(path)})
verify_render({'props':[prop],'frames':[None]*24},{'fabricated_display_states':receipts,'still_frames':[21,0,12,3]})
from fabrication_engine import mechanisms
bake={'props':[prop],'frames':[None]*24};report={'fabricated_mechanisms':mechanisms.render_measurements(bpy,scene,bake,{'console':('instrument_console_v1',ob)},set(range(24)))}
mechanisms.verify_render(bake,report)
write(out/'mechanism_receipt.json',report)
for image in bpy.data.images:
    if image.source=='FILE':image.pack()
bpy.ops.wm.save_as_mainfile(filepath=str(out/'instrument_console.blend'))
write(out/'native_receipt.json',{'blender':bpy.app.version_string,'asset':m['asset'],'revision':digest(d/'manifest.json'),'rendered':renders,'materials':shader,'triangle_count':len(ob.data.polygons),'display_receipts':receipts,'actual_native_render':True})
