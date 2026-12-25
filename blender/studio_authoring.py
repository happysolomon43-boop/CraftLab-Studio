"""Studio native viewport controls. Launch through production_studio.py blender-app."""
import sys
from pathlib import Path
import bpy
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from visual_asset_engine.modeling import native_blender as native
from reference_engine.common import read
from bpy.props import StringProperty, FloatProperty, FloatVectorProperty, EnumProperty


class StudioAuthoring(bpy.types.PropertyGroup):
    metadata: StringProperty(name='Metadata JSON',subtype='FILE_PATH')
    draft: StringProperty(name='Draft JSON',subtype='FILE_PATH')
    center: FloatVectorProperty(name='Object-space center',size=3)
    normal: FloatVectorProperty(name='Normal',size=3,default=(0,0,1))
    radius: FloatProperty(name='Radius',default=1,min=.001,max=1000)
    strength: FloatProperty(name='Signed strength',default=.5,min=-1,max=1)
    voxel: FloatProperty(name='Voxel size',default=.1,min=.001,max=100)
    symmetry: EnumProperty(name='Symmetry',items=[('none','None',''),('x','X',''),('y','Y',''),('z','Z','')])


class STUDIO_OT_author(bpy.types.Operator):
    bl_idname='studio.native_author';bl_label='Studio native authoring';bl_options={'REGISTER','UNDO'}
    operation: EnumProperty(items=[(x,x.replace('_',' ').title(),'') for x in ('begin','brush','voxel_remesh','dyntopo','commit')])
    def execute(self,context):
        s=context.scene.studio_authoring;obj=context.object
        try:
            if self.operation=='begin':native.begin(bpy,obj,read(bpy.path.abspath(s.metadata)),bpy.path.abspath(s.draft))
            elif self.operation=='brush':native.apply_brush(bpy,obj,{'center':list(s.center),'normal':list(s.normal),'radius':s.radius,'strength':s.strength,'symmetry':None if s.symmetry=='none' else s.symmetry})
            elif self.operation=='voxel_remesh':native.voxel_remesh(bpy,obj,s.voxel)
            elif self.operation=='dyntopo':native.toggle_dyntopo(bpy,obj)
            else:
                native.commit(bpy,obj,bpy.path.abspath(s.draft));self.report({'INFO'},'Immutable Studio asset published; Blender Undo cannot delete published revisions')
            return {'FINISHED'}
        except (ValueError,OSError,RuntimeError,KeyError,TypeError) as e:
            self.report({'ERROR'},str(e));return {'CANCELLED'}


class STUDIO_PT_author(bpy.types.Panel):
    bl_label='Studio Native Authoring';bl_idname='STUDIO_PT_native_author';bl_space_type='VIEW_3D';bl_region_type='UI';bl_category='Studio'
    def draw(self,context):
        s=context.scene.studio_authoring;l=self.layout
        l.prop(s,'metadata');l.prop(s,'draft');l.operator('studio.native_author',text='Capture Base Mesh').operation='begin'
        for key in ('center','normal','radius','strength','symmetry'):l.prop(s,key)
        l.operator('studio.native_author',text='Apply Object-space Brush').operation='brush';l.prop(s,'voxel');l.operator('studio.native_author',text='Voxel Remesh').operation='voxel_remesh'
        l.operator('studio.native_author',text='Toggle Dyntopo (Sculpt Mode)').operation='dyntopo';l.operator('studio.native_author',text='Publish Revision (Object Mode)').operation='commit'


classes=(StudioAuthoring,STUDIO_OT_author,STUDIO_PT_author)
def register():
    native.check(bpy)
    for c in classes:bpy.utils.register_class(c)
    bpy.types.Scene.studio_authoring=bpy.props.PointerProperty(type=StudioAuthoring)
def unregister():
    del bpy.types.Scene.studio_authoring
    for c in reversed(classes):bpy.utils.unregister_class(c)
if __name__=='__main__':register()
