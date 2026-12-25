"""Run only inside Blender. Export selected evaluated rest meshes; do not execute source scripts."""
import bpy,sys,json
from pathlib import Path
from mathutils import Vector

def main():
    args=sys.argv[sys.argv.index('--')+1:];action,source,out=args[:3];p=Path(source);out=Path(out)
    if p.suffix.lower()=='.blend':bpy.ops.wm.open_mainfile(filepath=str(p),load_ui=False,use_scripts=False)
    else:
        bpy.ops.object.select_all(action='SELECT');bpy.ops.object.delete(use_global=False)
        if p.suffix.lower()=='.obj':bpy.ops.wm.obj_import(filepath=str(p))
        elif p.suffix.lower() in ('.gltf','.glb'):bpy.ops.import_scene.gltf(filepath=str(p))
        elif p.suffix.lower()=='.fbx':bpy.ops.import_scene.fbx(filepath=str(p))
        else:raise ValueError('Unsupported format')
    # Select rest pose, not a random active animation frame.
    for ob in bpy.context.scene.objects:
        if ob.type=='ARMATURE':ob.data.pose_position='REST'
    bpy.context.view_layer.update();dep=bpy.context.evaluated_depsgraph_get();objects={o.name:o for o in bpy.context.scene.objects if o.type=='MESH'}
    report={'source':p.name,'objects':[{'name':n,'vertices':len(o.data.vertices),'materials':[m.name if m else None for m in o.data.materials],'uv_layers':list(o.data.uv_layers.keys())} for n,o in sorted(objects.items())],'armatures':[o.name for o in bpy.context.scene.objects if o.type=='ARMATURE'],'animations':[a.name for a in bpy.data.actions],'limits':'Rest geometry only. Review imported model; no weights, animation or shader transfer.'}
    if action=='extract':
        mapping=json.loads(Path(args[3]).read_text());files={}
        for part,n in mapping.items():
            if n not in objects:raise ValueError('Mapped mesh not in scene: '+n)
            o=objects[n].evaluated_get(dep);m=o.to_mesh();
            try:
                m.calc_loop_triangles();uv=m.uv_layers.active;mat=o.matrix_world;nm=mat.to_3x3().inverted().transposed();flip=mat.to_3x3().determinant()<0;filename=part.lower().replace(' ','_')+'.obj';f=out/filename
                if not m.loop_triangles:raise ValueError('Empty part '+n)
                with f.open('w') as h:
                    index=1
                    # Per-corner vertices preserve UV seams and normal direction.
                    for tri in m.loop_triangles:
                        order=list(tri.loops);order=order[::-1] if flip else order
                        for loop in order:
                            v=m.vertices[m.loops[loop].vertex_index];pos=mat@v.co;normal=(nm@m.corner_normals[loop].vector).normalized();h.write('v %.9g %.9g %.9g\n'%tuple(pos));h.write('vn %.9g %.9g %.9g\n'%tuple(normal));
                            if uv:h.write('vt %.9g %.9g\n'%tuple(uv.data[loop].uv))
                        h.write('f '+' '.join(f'{k}/{k}/{k}' if uv else f'{k}//{k}' for k in range(index,index+3))+'\n');index+=3
                files[part]={'mesh':filename,'axes':'blender','source_object':n,'has_uv':bool(uv),'materials':[x.name if x else None for x in m.materials]}
            finally:o.to_mesh_clear()
        report['extracted']=files;report['coordinate_note']='World-space Blender coordinates. Use uniform/stretch fit or manually center/reposition before local fit. Supply a single baked texture or flat colour for each part.'
    (out/'inventory.json').write_text(json.dumps(report,indent=2)+'\n')
if __name__=='__main__':main()
