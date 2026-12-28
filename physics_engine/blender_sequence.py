"""Blender entry point: export evaluated, triangulated world-space mesh frames.
Run only with a trusted, prepared .blend file; external caches must be available.
"""
import hashlib,json,math,os,sys
from pathlib import Path
import bpy

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from physics_engine.metric import clock,fps_value


def main():
    output,recipe=sys.argv[sys.argv.index('--')+1:];out=Path(output);spec=json.loads(Path(recipe).read_text(encoding='utf8'));scene=bpy.context.scene
    start=spec['start'];end=spec['end'];names=spec['objects'];fps=spec['fps']
    if type(start) is not int or type(end) is not int or not scene.frame_start<=start<=end<=scene.frame_end or end-start>=3600 or abs(scene.render.fps/scene.render.fps_base-clock(fps).fps)>1e-5 or not isinstance(names,list) or not 1<=len(names)<=64 or len(set(names))!=len(names):raise ValueError('Invalid mesh export timeline or object selection')
    if out.exists():raise ValueError('Choose unused output directory')
    objects=[]
    for n in names:
        ob=scene.objects.get(n)
        if ob is None or ob.type!='MESH':raise ValueError('Selected mesh object missing: '+n)
        objects.append(ob)
    out.mkdir(parents=True);records=[];total=0
    try:
        # Step every preceding frame for stateful simulations. Baked caches remain recommended/required where Blender needs them.
        for frame in range(scene.frame_start,end+1):
            scene.frame_set(frame);dg=bpy.context.evaluated_depsgraph_get()
            if frame<start:continue
            vertices=[];triangles=[]
            for ob in objects:
                e=ob.evaluated_get(dg)
                if e.hide_render:continue
                mesh=e.to_mesh()
                try:
                    mesh.calc_loop_triangles();offset=len(vertices);vertices.extend([list(e.matrix_world@v.co) for v in mesh.vertices]);triangles.extend([[offset+i for i in tri.vertices] for tri in mesh.loop_triangles])
                finally:e.to_mesh_clear()
            if len(vertices)>150000 or len(triangles)>300000 or any(not math.isfinite(x) for v in vertices for x in v):raise ValueError('Evaluated frame exceeds geometry limits')
            # Isolated vertices are not useful for a triangle surface. Empty surfaces are valid for fluid appearance/disappearance.
            if not triangles:vertices=[]
            data=json.dumps({'vertices':vertices,'triangles':triangles},separators=(',',':'),allow_nan=False).encode();total+=len(data)
            if total>512*1024*1024:raise ValueError('Export exceeds 512 MiB budget')
            name=f'{frame-start+1:06d}.json';(out/name).write_bytes(data);records.append({'file':name,'sha256':hashlib.sha256(data).hexdigest()})
        evidence={'blend_sha256':hashlib.sha256(Path(bpy.data.filepath).read_bytes()).hexdigest(),'objects':names,'source_start':start,'source_end':end,'blender':bpy.app.version_string,'review_required':True,'limits':'Evaluated geometry only. Author must verify simulation/cache, topology, and materials. No guarantee source simulation was physically valid.'}
        (out/'sequence.json').write_text(json.dumps({'schema':'evaluated-mesh-sequence/v1','fps':fps_value(fps),'frames':records,'source_evidence':evidence},indent=2),encoding='utf8')
    except BaseException:
        import shutil;shutil.rmtree(out);raise

if __name__=='__main__':main()
