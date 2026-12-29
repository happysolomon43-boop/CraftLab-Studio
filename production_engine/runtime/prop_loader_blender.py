"""Load a registered prop into the current Blender scene. Import only in Blender.

Every managed asset enters a shot through :func:`premium_prop`: native
publications, modelled GLB assemblies and fabricated meshes. Physics only moves
what this module has loaded.
"""
import math

from physics_engine import assets
from reference_engine.common import read


def premium_prop(p,fps=24):
    import sys,bpy
    try:
        import rbx_import
    except ImportError:
        from production_engine.inventory import ADAPTER_REGISTRY
        bdir_fn=ADAPTER_REGISTRY.get_hook('blender_dir')
        if callable(bdir_fn):
            bdir=str(bdir_fn())
            if bdir not in sys.path:sys.path.insert(0,bdir)
        import rbx_import
    d,m=assets.get(p['asset'])
    from reference_engine.common import digest
    manifest_revision=digest(d/'manifest.json')
    if m.get('schema')==3:
        from visual_asset_engine.construction.publication import verify_directory
        from visual_asset_engine.construction.native_publication import load
        if p.get('components') or p.get('display_timeline') or p.get('display_tracks'):raise ValueError('Native authored motion/content cannot be replaced by legacy component tracks')
        _,receipt=verify_directory(d,p['asset'])
        root,_,measured=load(bpy,d,m,receipt,p['name'],position=p['pos'],yaw=p['yaw'],scale=p['scale'])
        root['studio_native_receipt_sha256']=measured['native_receipt_sha256']
        root['studio_native_evaluated_frames']=measured['evaluated_frames']
        return root
    if 'native_evidence.json' in m['files']:
        from visual_asset_engine.modeling.native_blender import verify_source
        verify_source(bpy,d/'sculpt_source.blend',read(d/'native_edit.json')['after'])
    if m['schema']==2:
        ob=modeled_prop(p,d,m,fps)
        ob['studio_asset_id']=p['asset'];ob['studio_asset_revision']=manifest_revision;ob['studio_asset_instance']=p['name']
        return ob
    mesh=read(d/'mesh.json');texture=d/'texture.png';mat=rbx_import.accessory_material('premium_'+p['name'],str(texture) if texture.is_file() else None,[1,1,1] if texture.is_file() else p['color']);ob=rbx_import.make_mesh(p['name'],mesh,mat,bpy.context.scene.collection);ob.location=p['pos'];ob.scale=(p['scale'],)*3;ob.rotation_euler=(0,0,math.radians(p['yaw']))
    if len(ob.data.vertices)!=len(mesh['verts']) or [list(p.vertices) for p in ob.data.polygons]!=mesh['faces'] or any(math.dist(v.co,rbx_import.conv(p))>1e-5 for v,p in zip(ob.data.vertices,mesh['verts'])):raise ValueError('Loaded managed geometry differs from registry')
    if 'fabrication_evidence.json' in m['files']:
        from fabrication_engine.blender_backend import install_surfaces
        install_surfaces(bpy,rbx_import,ob,d,read(d/'fabrication_evidence.json'),mesh)
    ob['studio_asset_id']=p['asset'];ob['studio_asset_revision']=manifest_revision;ob['studio_asset_instance']=p['name']
    return ob


def modeled_prop(p,d,m,fps):
    """Import the original hierarchical geometry and materials under one native prop root."""
    import bpy
    from mathutils import Matrix,Vector
    scene=bpy.context.scene;before=set(bpy.data.objects);root=None
    try:
        status=bpy.ops.import_scene.gltf(filepath=str(d/'model.glb'))
        if 'FINISHED' not in status:raise ValueError('GLB import failed')
        imported=set(bpy.data.objects)-before
        meshes=[o for o in imported if o.type=='MESH']
        if not meshes or any(o.type not in ('MESH','EMPTY') for o in imported):raise ValueError('Expected static production mesh assembly')
        def empty(name,parent=None):
            ob=bpy.data.objects.new(name,None);scene.collection.objects.link(ob);ob.parent=parent;return ob
        root=empty(p['name']);space=empty(p['name']+'_geometry',root)
        for ob in imported:
            if ob.parent not in imported:
                matrix=ob.matrix_world.copy();ob.parent=space;ob.matrix_parent_inverse=Matrix.Identity(4);ob.matrix_basis=matrix
        from visual_asset_engine.interoperability.coordinates import managed_glb
        coordinate=managed_glb(m['model']);ratio=coordinate['studs_per_unit'];space.scale=(ratio,)*3;space.location=Vector(coordinate['translation'])
        bpy.context.view_layer.update()
        corners=[ob.matrix_world@Vector(v) for ob in meshes for v in ob.bound_box]
        lo=[min(v[i] for v in corners) for i in range(3)];hi=[max(v[i] for v in corners) for i in range(3)]
        expected_lo=[-m['size'][0]/2,-m['size'][1]/2,0.];expected_hi=[m['size'][0]/2,m['size'][1]/2,m['size'][2]]
        # Object AABBs can overestimate rotated geometry; measure actual vertices for precise normalization.
        if any(abs(a-b)>max(.002,abs(b)*1e-5) for a,b in zip(lo+hi,expected_lo+expected_hi)):
            vertices=[ob.matrix_world@v.co for ob in meshes for v in ob.data.vertices]
            lo=[min(v[i] for v in vertices) for i in range(3)];hi=[max(v[i] for v in vertices) for i in range(3)]
            if any(abs(a-b)>max(.002,abs(b)*1e-5) for a,b in zip(lo+hi,expected_lo+expected_hi)):raise ValueError('GLB geometry and registered normalization disagree')
        joints=m['behavior']['joints'];tracks=p.get('components',{})
        for name,j in joints.items():
            found=[ob for ob in meshes if ob.get('studio_component_id')==j['node']]
            if len(found)!=1 or found[0].children:raise ValueError('Missing or ambiguous articulated component '+name)
            ob=found[0];world=ob.matrix_world.copy();pivot=empty(p['name']+'_'+name,root);pivot.location=j['pivot'];bpy.context.view_layer.update()
            ob.parent=pivot;ob.matrix_parent_inverse=Matrix.Identity(4);ob.matrix_basis=pivot.matrix_world.inverted()@world
            pivot.rotation_mode='AXIS_ANGLE'
            for t,angle in tracks.get(name,[]):
                pivot.rotation_axis_angle=(math.radians(angle),*j['axis']);pivot.keyframe_insert('rotation_axis_angle',frame=int(round(t*fps))+1)
            if name in tracks:
                action=pivot.animation_data.action
                try:curves=action.fcurves
                except AttributeError:curves=[fc for layer in action.layers for strip in layer.strips for bag in strip.channelbags for fc in bag.fcurves]
                for fc in curves:
                    for key in fc.keyframe_points:key.interpolation='LINEAR'
        root.location=p['pos'];root.scale=(p['scale'],)*3;root.rotation_euler=(0,0,math.radians(p['yaw']))
        return root
    except BaseException:
        for ob in set(bpy.data.objects)-before:bpy.data.objects.remove(ob,do_unlink=True)
        raise
