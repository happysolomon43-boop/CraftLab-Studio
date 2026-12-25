"""Apply an explicitly mapped quaternion action to an existing Blender armature."""
import bpy, json, sys, math
from mathutils import Quaternion

def main():
    source,armature,action,output,fps=sys.argv[sys.argv.index('--')+1:]
    if bpy.data.filepath!=source:bpy.ops.wm.open_mainfile(filepath=source)
    obj=bpy.data.objects.get(armature)
    if obj is None or obj.type!='ARMATURE':raise ValueError('Named armature not found')
    with open(action,encoding='utf8') as f:doc=json.load(f)
    if doc.get('schema')!='skeletal-action/v1':raise ValueError('Wrong action schema')
    fps=float(fps)
    if not math.isfinite(fps) or fps<=0:raise ValueError('Invalid fps')
    if any(f['missing_bones'] for f in doc['frames']):raise ValueError('Resolve missing bones before Blender export')
    for b in doc['rig']['bones']:
        bone=obj.data.bones.get(b['name'])
        if bone is None or (bone.parent.name if bone.parent else None)!=b.get('parent'):raise ValueError('Armature mapping differs from authored rig')
        # Rest matrices are armature-space orientations, not object/world transforms.
        R=bone.matrix_local.to_3x3().normalized()
        if max(abs(R[i][j]-b['rest_rotation'][i][j]) for i in range(3) for j in range(3))>1e-4:raise ValueError('Armature rest orientation differs from mapping')
    from pathlib import Path
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
    from rigging_engine.action_application import apply,verify_root_motion
    scene=bpy.context.scene;scene.render.fps=round(fps);scene.render.fps_base=round(fps)/fps
    apply(obj,doc,fps)
    proof=verify_root_motion(bpy,scene,obj,doc,fps)
    scene.frame_start=1;scene.frame_end=math.ceil(1+doc['frames'][-1]['time']*fps)
    bpy.ops.wm.save_as_mainfile(filepath=output)
    if proof is not None:
        bpy.ops.wm.open_mainfile(filepath=output,load_ui=False,use_scripts=False)
        reopened=verify_root_motion(bpy,bpy.context.scene,bpy.data.objects[armature],doc,fps)
        if reopened!=proof:raise ValueError('Saved root motion differs after reopening')

if __name__=='__main__':main()
