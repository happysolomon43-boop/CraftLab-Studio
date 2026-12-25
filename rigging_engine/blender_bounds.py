"""Measure the evaluated registered character using the same installer as native rendering."""
import sys, math
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
import bpy
from reference_engine.common import write
from rigging_engine.native_armature import get,install
from rigging_engine.bounds import validate


def main():
    asset,head_bone,fps,output,*anchor_specs=sys.argv[sys.argv.index('--')+1:];fps=int(fps);out=Path(output)
    from rigging_engine.anchors import mapping
    anchors=mapping(anchor_specs)
    if out.exists() or not 1<=fps<=120:raise ValueError('Choose unused output and valid FPS')
    _,manifest,action=get(asset)
    if manifest.get('schema')==3:raise ValueError('Native collection already has evaluated pose bounds and an explicit head landmark; legacy skeletal-action measurement does not apply')
    duration=action['frames'][-1]['time']
    n=math.ceil(duration*fps)
    if n+1>20000:raise ValueError('Rig bounds sample limit exceeded')
    bpy.ops.wm.read_factory_settings(use_empty=True);scene=bpy.context.scene;scene.render.fps=fps
    root=bpy.data.objects.new('MeasurementRoot',None);scene.collection.objects.link(root)
    proxy=bpy.data.collections.new('MeasurementProxy');scene.collection.children.link(proxy)
    update=install(bpy,scene,{'subject':{'root':root,'collection':proxy}},{'fps':fps,'articulated':{'subject':{'asset':asset,'scale':1.,'files':manifest['files']}}})
    objects=list(root.children_recursive);arms=[o for o in objects if o.type=='ARMATURE' and head_bone in o.pose.bones]
    if len(arms)!=1:raise ValueError('Explicit head bone must identify a single armature')
    arm=arms[0]
    if any(s['bone'] not in arm.pose.bones for s in anchors.values()):raise ValueError('Measured anchor bone missing')
    meshes=[o for o in objects if o.type=='MESH'];samples=[]
    for i in range(n+1):
        t=min(i/fps,duration);frame=1+t*fps;whole=int(frame);scene.frame_set(whole,subframe=frame-whole);update({'actors':{'subject':{'vis':True}}});dg=bpy.context.evaluated_depsgraph_get();lo=[math.inf]*3;hi=[-math.inf]*3
        for ob in meshes:
            e=ob.evaluated_get(dg);mesh=e.to_mesh()
            try:
                for vertex in mesh.vertices:
                    p=e.matrix_world@vertex.co
                    for a in range(3):lo[a]=min(lo[a],p[a]);hi[a]=max(hi[a],p[a])
            finally:e.to_mesh_clear()
        e=arm.evaluated_get(dg);bone=e.pose.bones[head_bone];head=list(e.matrix_world@((bone.head+bone.tail)*.5))
        samples.append({'time':t,'min':lo,'max':hi,'head':head,**({'anchors':{n:list(e.matrix_world@getattr(e.pose.bones[s['bone']],s['point'])) for n,s in anchors.items()}} if anchors else {})})
    if get(asset)[1]['files']!=manifest['files']:raise ValueError('Registered rig changed during measurement')
    report={'schema':'articulated-bounds/v1','asset':asset,'files':manifest['files'],'fps':fps,'samples':samples,'head_bone':head_bone,**({'anchors':anchors} if anchors else {}),'blender':bpy.app.version_string,'requires_review':True,'limits':'Evaluated sampled mesh bounds; adjacent unions between samples are approximate. Optional authored bone endpoints are sampled, not inferred; no continuous contact or grasp validation.'};validate(report,asset,manifest['files'],duration);write(out,report)

if __name__=='__main__':main()
