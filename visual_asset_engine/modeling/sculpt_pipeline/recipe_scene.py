"""Blender-only adapter to save the same evaluated mesh as editable native source."""
import json,sys
from pathlib import Path
import bpy
sys.path.insert(0,str(Path(__file__).resolve().parents[3]))
from blender_runtime import require_version
require_version(bpy.app.version)
source,output=sys.argv[sys.argv.index('--')+1:]
geometry=json.loads(Path(source).read_text())
bpy.ops.wm.read_factory_settings(use_empty=True)
mesh=bpy.data.meshes.new('StudioSculpt');mesh.from_pydata(geometry['vertices'],[],geometry['faces']);mesh.update()
if geometry['uvs'] is not None:
    layer=mesh.uv_layers.new(name='UVMap')
    for loop in mesh.loops:layer.data[loop.index].uv=geometry['uvs'][loop.vertex_index]
obj=bpy.data.objects.new('StudioSculpt',mesh);bpy.context.collection.objects.link(obj);bpy.context.view_layer.objects.active=obj;obj.select_set(True)
bpy.ops.wm.save_as_mainfile(filepath=str(Path(output).resolve()))
