"""Create a self-contained skinned Blender collection from a validated mesh and joint graph."""
import sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
import bpy
from reference_engine.common import read,write
from rigging_engine.weights import recipe


def main():
    src,out,rigout=sys.argv[sys.argv.index('--')+1:];out=Path(out);rigout=Path(rigout)
    if out.exists() or rigout.exists():raise ValueError('Choose unused output paths')
    data=recipe(read(src));bpy.ops.wm.read_factory_settings(use_empty=True)
    scene=bpy.context.scene;coll=bpy.data.collections.new('Character');scene.collection.children.link(coll)
    armdata=bpy.data.armatures.new('Skeleton');arm=bpy.data.objects.new('Armature',armdata);coll.objects.link(arm);bpy.context.view_layer.objects.active=arm;arm.select_set(True)
    bpy.ops.object.mode_set(mode='EDIT')
    for b in data['bones']:
        e=armdata.edit_bones.new(b['name']);e.head=b['head'];e.tail=b['tail']
        if b.get('parent'):e.parent=armdata.edit_bones[b['parent']]
    bpy.ops.object.mode_set(mode='OBJECT')
    mesh=bpy.data.meshes.new('CharacterMesh');mesh.from_pydata(data['vertices'],[],data['faces']);mesh.update();obj=bpy.data.objects.new('Body',mesh);coll.objects.link(obj);obj.parent=arm
    groups={b['name']:obj.vertex_groups.new(name=b['name']) for b in data['bones']}
    for i,row in enumerate(data['weights']):
        for n,w in row.items():groups[n].add([i],w,'REPLACE')
    mod=obj.modifiers.new('Skin','ARMATURE');mod.object=arm
    rig={'bones':[{**{k:b[k] for k in ('name','from','to')},'parent':b.get('parent'),'rest_rotation':[list(row) for row in armdata.bones[b['name']].matrix_local.to_3x3().normalized()]} for b in data['bones']]}
    bpy.ops.wm.save_as_mainfile(filepath=str(out));write(rigout,rig)

if __name__=='__main__':main()
