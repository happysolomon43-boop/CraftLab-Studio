"""Native measured articulated-system diagnostic."""
import sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT),str(ROOT/'roblox_adapter'/'blender'),str(ROOT/'blender')]
import bpy,rbx_import
from physics_engine import assets
from fabrication_engine import mechanisms,displays,production
from fabrication_engine.blender_backend import install_surfaces,display_updater
from reference_engine.common import read,write,digest
from mathutils import Vector
out=Path(sys.argv[sys.argv.index('--')+1]).resolve();assets.LIB=out/'registry'
d,m=assets.get('linked_console_v1');e=read(d/'fabrication_evidence.json');mesh=read(d/'mesh.json')
bpy.ops.wm.read_factory_settings(use_empty=True);scene=bpy.context.scene
scene.frame_start=1;scene.frame_end=24;scene.render.fps=24
mat=rbx_import.accessory_material('Initial',str(d/'texture.png'),[1,1,1])
ob=rbx_import.make_mesh('console',mesh,mat,scene.collection);install_surfaces(bpy,rbx_import,ob,d,e,mesh)
prop={'kind':'premium','asset':m['asset'],'name':'console'};track={k:v['keys'] for k,v in e['functional_tracks'].items()}
prop['display_timeline']=displays.slice_tracks(prop,track,0,24)
loaded={'console':(m['asset'],ob)};update,receipts=display_updater(bpy,loaded,[prop],24)
bake={'props':[prop],'fps':24,'frames':[None]*24}
measured=mechanisms.render_measurements(bpy,scene,bake,loaded,set(range(24)))
for i in range(24):update(i)
report={'fabricated_mechanisms':measured,'fabricated_display_states':receipts,'rendered_frame_range':[0,24]}
production.verify_bake(bake,report)
# Save actual diagnostic picture from the linked assembly.
scene.render.engine='CYCLES';scene.cycles.samples=12;scene.cycles.use_denoising=True
scene.render.resolution_x=960;scene.render.resolution_y=640;scene.render.resolution_percentage=100;scene.render.image_settings.file_format='PNG'
scene.world=bpy.data.worlds.new('Studio');scene.world.use_nodes=True;scene.world.node_tree.nodes['Background'].inputs[1].default_value=.35
def aim(o,at):o.rotation_euler=(Vector(at)-o.location).to_track_quat('-Z','Y').to_euler()
for name,loc,energy,size in [('key',(-3,-4,5),500,4),('rim',(3,2,5),450,3),('fill',(4,-4,2),180,3)]:
    l=bpy.data.lights.new(name,'AREA');l.energy=energy;l.size=size
    a=bpy.data.objects.new(name,l);scene.collection.objects.link(a);a.location=loc;aim(a,(0,0,1))
cam=bpy.data.objects.new('Camera',bpy.data.cameras.new('Camera'));scene.collection.objects.link(cam);cam.location=(2.6,-9.2,3.2);cam.data.lens=52;aim(cam,(0,0,1.1));scene.camera=cam
renders=[]
for i in (0,23):
    update(i);scene.frame_set(i+1);path=out/f'linked_{i}.png';scene.render.filepath=str(path);bpy.ops.render.render(write_still=True);renders.append({'frame':i,'sha256':digest(path),'file':path.name})
write(out/'receipt.json',{'schema':'studio-linkage-native-diagnostic/v1','blender':bpy.app.version_string,'revision':digest(d/'manifest.json'),'rendered':renders,'evaluation_report':report,'evaluation_scope':'all canonical and intervening substep geometry samples; only listed endpoint pictures rendered','system':{'clearances':e['mechanism_system']['clearances'],'maximum_interpolation_error':e['mechanism_system']['maximum_interpolation_error']},'production_accepted':False})
