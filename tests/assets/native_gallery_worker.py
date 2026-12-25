"""Render original printed carriers using the production native loader."""
import sys,math
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT),str(ROOT/'roblox_adapter'/'blender'),str(ROOT/'blender')]
import bpy,rbx_import
from mathutils import Vector
from physics_engine import assets
from reference_engine.common import read,write,digest
from fabrication_engine.blender_backend import install_surfaces
out=Path(sys.argv[sys.argv.index('--')+1]).resolve();assets.LIB=out/'registry'
result={}
for asset in ('field_guide_v1','wayfinding_panel_v1'):
    d,m=assets.get(asset);e=read(d/'fabrication_evidence.json');mesh=read(d/'mesh.json')
    bpy.ops.wm.read_factory_settings(use_empty=True);sc=bpy.context.scene
    sc.render.engine='CYCLES';sc.cycles.samples=16;sc.cycles.use_denoising=True
    sc.render.resolution_x=1080;sc.render.resolution_y=1080;sc.render.resolution_percentage=100
    sc.render.image_settings.file_format='PNG'
    sc.world=bpy.data.worlds.new('Studio');sc.world.use_nodes=True
    sc.world.node_tree.nodes['Background'].inputs[0].default_value=(.15,.18,.22,1)
    sc.world.node_tree.nodes['Background'].inputs[1].default_value=.45
    sc.view_settings.view_transform='AgX'
    initial=rbx_import.accessory_material('Initial',str(d/'texture.png'),[1,1,1])
    obj=rbx_import.make_mesh(asset,mesh,initial,sc.collection);install_surfaces(bpy,rbx_import,obj,d,e,mesh)
    center=Vector((0,0,(max(v.co.z for v in obj.data.vertices)+min(v.co.z for v in obj.data.vertices))/2))
    def aim(o):o.rotation_euler=(center-o.location).to_track_quat('-Z','Y').to_euler()
    for name,loc,power,size,color in [('Key',(-3,-5,7),850,5,(1,.92,.8)),('Rim',(3,3,6),650,3,(.65,.82,1)),('Fill',(4,-4,3),320,3,(.8,.95,1))]:
        l=bpy.data.lights.new(name,'AREA');l.energy=power;l.shape='DISK';l.size=size;l.color=color
        ob=bpy.data.objects.new(name,l);sc.collection.objects.link(ob);ob.location=loc;aim(ob)
    camdata=bpy.data.cameras.new('Camera');cam=bpy.data.objects.new('Camera',camdata);sc.collection.objects.link(cam);sc.camera=cam
    cam.location=(2.2,-10.4,center.z+2.1);camdata.lens=65;aim(cam)
    bpy.ops.mesh.primitive_plane_add(size=2000,location=(0,0,-.012));floor=bpy.context.object
    mat=bpy.data.materials.new('Matte floor');mat.diffuse_color=(.10,.13,.14,1);floor.data.materials.append(mat)
    file=out/(asset+'.png');sc.render.filepath=str(file);bpy.ops.render.render(write_still=True)
    for im in bpy.data.images:
        if im.source=='FILE':im.pack()
    bpy.ops.wm.save_as_mainfile(filepath=str(out/(asset+'.blend')))
    result[asset]={'revision':digest(d/'manifest.json'),'render':file.name,'sha256':digest(file),'faces':len(obj.data.polygons),'native_materials':sorted(m['studio_surface_id'] for m in obj.data.materials if m and 'studio_surface_id' in m),'assembly':e.get('assembly_contract',{}),'production_accepted':False}
write(out/'gallery_receipt.json',result)
