"""Blender 5.2 native editing adapter. Import only inside Blender.
Shared by command-line authoring and the interactive authoring panel.
"""
import json, math, tempfile
from pathlib import Path
from visual_asset_engine.modeling.sculpt_pipeline.native_edit import geometry, publish, validate
from visual_asset_engine.modeling.sculpt_pipeline.recipe import brush
from reference_engine.common import read, write, digest


def check(bpy):
    from blender_runtime import require_version
    require_version(bpy.app.version)


def active_mesh(bpy, obj):
    check(bpy)
    if obj is None or obj.type!='MESH' or obj.mode!='OBJECT' or obj.library or obj.data.library or obj.data.users!=1:
        raise ValueError('Select a single local, single-user mesh in Object Mode')
    if obj.parent or obj.constraints or obj.modifiers or obj.vertex_groups or obj.data.shape_keys:
        raise ValueError('Rigid native edit cannot discard rig, modifiers, shape keys or attachments; use the articulated route')
    if any(abs(x-y)>1e-6 for x,y in zip(obj.scale,(1,1,1))) or any(abs(x)>1e-6 for x in obj.rotation_euler) or any(abs(x)>1e-6 for x in obj.location):
        raise ValueError('Apply object transforms before authoring; object origin must be zero')
    return obj


def snapshot(bpy,obj):
    active_mesh(bpy,obj);m=obj.data;m.calc_loop_triangles();uv=None
    if m.uv_layers.active:
        layer=m.uv_layers.active; uv=[None]*len(m.vertices)
        for loop in m.loops:
            value=list(layer.data[loop.index].uv);i=loop.vertex_index
            if uv[i] is not None and math.dist(uv[i],value)>1e-6:raise ValueError('Rigid publication requires vertex UVs without split seams')
            uv[i]=value
    return geometry({'vertices':[list(v.co) for v in m.vertices],'faces':[list(t.vertices) for t in m.loop_triangles],'uvs':uv})


def begin(bpy,obj,metadata,draft):
    if Path(draft).exists():raise ValueError('Draft already exists; choose another path')
    allowed={'asset','logical_id','revision','license','source','author','studs_per_unit','operation','base_asset'}
    if set(metadata)-allowed or set(allowed)-{'base_asset'}-set(metadata):raise ValueError('Invalid native authoring metadata')
    doc={**metadata,'before':snapshot(bpy,obj),'object':obj.name};write(draft,doc);return doc


def apply_brush(bpy,obj,stroke):
    old=snapshot(bpy,obj);new=brush(old['vertices'],**stroke)
    if new==old['vertices']:raise ValueError('Brush did not modify mesh')
    geometry({**old,'vertices':new})
    for v,p in zip(obj.data.vertices,new):v.co=p
    obj.data.update();return snapshot(bpy,obj)


def voxel_remesh(bpy,obj,size):
    active_mesh(bpy,obj)
    if type(size) not in (float,int) or not math.isfinite(size) or not .001<=size<=100:raise ValueError('Voxel size must be .001 to 100 object units')
    # Conservative upper bound on the number of grid cells.
    dims=obj.dimensions
    if math.prod(max(1,math.ceil(x/size)+3) for x in dims)>8_000_000:raise ValueError('Voxel remesh exceeds cell budget')
    bpy.context.view_layer.objects.active=obj;obj.select_set(True)
    obj.data.remesh_voxel_size=size
    if not bpy.ops.object.voxel_remesh.poll():raise ValueError('Native voxel remesh unavailable in this context')
    if 'FINISHED' not in bpy.ops.object.voxel_remesh():raise ValueError('Native voxel remesh failed')
    return snapshot(bpy,obj)


def toggle_dyntopo(bpy,obj):
    check(bpy)
    if bpy.app.background:raise ValueError('Dynamic topology is an interactive Sculpt Mode operation')
    if obj!=bpy.context.object or obj.type!='MESH' or obj.mode!='SCULPT':raise ValueError('Enter Sculpt Mode on the draft mesh first')
    if obj.parent or obj.constraints or obj.modifiers or obj.vertex_groups or obj.data.shape_keys:raise ValueError('Dyntopo cannot discard rigged data')
    if not bpy.ops.sculpt.dynamic_topology_toggle.poll():raise ValueError('Dynamic topology unavailable in this context')
    if 'FINISHED' not in bpy.ops.sculpt.dynamic_topology_toggle():raise ValueError('Dynamic topology toggle failed')


def verify_source(bpy,path,expected):
    """Reopen the exact library bytes and compare actual editable geometry."""
    loaded=[]
    try:
        with bpy.data.libraries.load(str(path),link=False) as (src,dst):
            if len(src.objects)!=1:raise ValueError('Native source is not isolated')
            dst.objects=list(src.objects)
        loaded=list(dst.objects)
        if len(loaded)!=1 or loaded[0] is None or snapshot(bpy,loaded[0])!=expected:raise ValueError('Saved Blender geometry differs from captured mesh')
        return True
    finally:
        for o in loaded:
            if o is not None:
                mesh=o.data;bpy.data.objects.remove(o,do_unlink=True)
                if mesh and mesh.users==0:bpy.data.meshes.remove(mesh)


def commit(bpy,obj,draft):
    doc=read(draft)
    if doc.pop('object')!=obj.name:raise ValueError('Draft object identity changed')
    doc['after']=snapshot(bpy,obj);validate(doc)
    # Save only the mesh object in an isolated library, not the user's entire scene.
    # Read back its actual geometry before publication; do not silently accept a mismatched source.
    with tempfile.TemporaryDirectory(prefix='studio-native-source-') as t:
        p=Path(t)/'source.blend';bpy.data.libraries.write(str(p),{obj},fake_user=True,compress=False)
        verify_source(bpy,p,doc['after'])
        return publish(doc,p)


def worker(bpy,recipe):
    check(bpy);doc=read(recipe)
    if set(doc)-{'metadata','object','strokes','voxel_size'} or not {'metadata','object'}<=set(doc):raise ValueError('Invalid native worker recipe')
    obj=bpy.data.objects.get(doc['object']);op=doc['metadata']['operation']
    with tempfile.TemporaryDirectory(prefix='studio-native-worker-') as t:
        draft=Path(t)/'draft.json';begin(bpy,obj,doc['metadata'],draft)
        if op=='brush':
            strokes=doc.get('strokes',[])
            if not 1<=len(strokes)<=256 or len(strokes)*len(obj.data.vertices)>10_000_000:raise ValueError('Native brush budget exceeded')
            for stroke in strokes:apply_brush(bpy,obj,stroke)
        elif op=='voxel_remesh':voxel_remesh(bpy,obj,doc['voxel_size'])
        else:raise ValueError('Interactive native operations require the viewport')
        return commit(bpy,obj,draft)
