"""Run ONLY using the supported configured Blender runtime; creates original test fixtures.
No private assets, external providers or third-party textures.
"""
import sys
from pathlib import Path
import bpy
from mathutils import Vector
sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from blender_runtime import require_version
from visual_asset_engine.interoperability.native import mesh_import
from reference_engine.common import read


def reset():bpy.ops.wm.read_factory_settings(use_empty=True)

def save(out):
    bpy.context.scene.frame_set(1)
    if 'FINISHED' not in bpy.ops.wm.save_as_mainfile(filepath=str(out),compress=False):raise RuntimeError('Fixture save failed')


def textured(out):
    reset();p=Path(__file__).with_name('corner_mesh.json');mesh_import(bpy,read(p),{'plate':'plate'})
    m=bpy.data.materials['paint'];n=m.node_tree.nodes.new('ShaderNodeTexImage')
    im=bpy.data.images.new('fixture_pattern',width=2,height=2,alpha=True);im.pixels[:]=[1,0,0,1,0,1,0,1,0,0,1,1,1,1,1,1]
    image_path=out.parent/'fixture_pattern.png';im.filepath_raw=str(image_path);im.file_format='PNG';im.save()
    # Reload as a FILE image, then pack actual bytes. Never rely on a generated image snapshot.
    loaded=bpy.data.images.load(str(image_path),check_existing=False);loaded.pack();n.image=loaded
    m.node_tree.links.new(n.outputs['Color'],m.node_tree.nodes.get('Principled BSDF').inputs['Base Color']);bpy.data.images.remove(im)
    save(out)


def rigged(out):
    reset();mesh_import(bpy,read(Path(__file__).with_name('corner_mesh.json')),{'plate':'plate'});mesh=bpy.data.objects['plate']
    data=bpy.data.armatures.new('fixture_armature');rig=bpy.data.objects.new('rig',data);bpy.context.scene.collection.objects.link(rig);bpy.context.view_layer.objects.active=rig;rig.select_set(True)
    bpy.ops.object.mode_set(mode='EDIT');bone=data.edit_bones.new('root');bone.head=(0,0,0);bone.tail=(0,0,1);bpy.ops.object.mode_set(mode='OBJECT')
    vg=mesh.vertex_groups.new(name='root');vg.add(list(range(len(mesh.data.vertices))),1.0,'REPLACE');mod=mesh.modifiers.new('Armature','ARMATURE');mod.object=rig
    mesh.shape_key_add(name='Basis');key=mesh.shape_key_add(name='detail');key.data[2].co.z=.25;key.value=0;key.keyframe_insert('value',frame=1);key.value=1;key.keyframe_insert('value',frame=12)
    pb=rig.pose.bones['root'];pb.rotation_mode='XYZ';pb.rotation_euler=(0,0,0);pb.keyframe_insert('rotation_euler',frame=1);pb.rotation_euler=(0,.35,0);pb.keyframe_insert('rotation_euler',frame=12)
    save(out)

if __name__=='__main__':
    require_version(bpy.app.version);out=Path(sys.argv[sys.argv.index('--')+1]);out.mkdir(parents=True,exist_ok=True);textured(out/'textured.blend');rigged(out/'rigged.blend')
