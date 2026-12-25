"""Background native interoperability worker. Called through the configured Studio runtime."""
import sys
from pathlib import Path
import bpy
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from reference_engine.common import read,write
from blender_runtime import require_version
from visual_asset_engine.interoperability import native as n,contracts as c
from visual_asset_engine.interoperability.coordinates import point,direction,require


def open_blend(path):
    require('FINISHED' in bpy.ops.wm.open_mainfile(filepath=str(path),load_ui=False,use_scripts=False),'Native open failed')


def run(job):
    require_version(bpy.app.version);kind=job['operation'];source=Path(job['source']);frames=job['frames'];interfaces=job['interfaces']
    if kind=='capture':
        if job['kind']=='blend':open_blend(source)
        else:
            bpy.ops.wm.read_factory_settings(use_empty=True)
            if job['kind']=='mesh':n.mesh_import(bpy,read(source),job['components'])
            else:require('FINISHED' in bpy.ops.import_scene.gltf(filepath=str(source)),'GLB import failed')
        n.assign_ids(bpy,job['components']);bpy.context.scene.frame_set(frames[0]);bpy.context.view_layer.update()
        source_snapshot=n.snapshot(bpy,frames,interfaces)
        n.transform_static(bpy,job['coordinates'])
        interfaces={k:{**v,'point':point(job['coordinates'],v['point']),'direction':direction(job['coordinates'],v['direction'])} for k,v in interfaces.items()}
        before=None
    else:
        open_blend(source)
        before=n.snapshot(bpy,frames,interfaces)
        require(before==job['expected'],'Native input differs from parent measured snapshot')
        if kind=='recheck':return {'schema':'studio-native-worker/v1','runtime':list(bpy.app.version),'snapshot':before,'reopened':True}
        require(kind=='refine','Unknown native operation');n.refine(bpy,job['refinement']['component'],job['refinement']['strokes'],job['refinement'].get('normal_policy','preserve'))
    after=n.snapshot(bpy,frames,interfaces)
    if kind=='refine':c.compare_refine(before,after,job['refinement']['component'],job['refinement'].get('normal_policy','preserve'))
    else:c.compare_conversion(source_snapshot,after,job['coordinates'])
    if job.get('expected_bounds'):
        vertices=[v for s in after['samples'][:1] for row in s['components'].values() if row['mesh'] for v in row['mesh']['vertices']]
        bounds=[[min(v[i] for v in vertices) for i in range(3)],[max(v[i] for v in vertices) for i in range(3)]]
        require(all(abs(a-b)<=max(.002,abs(b)*1e-5) for ar,br in zip(bounds,job['expected_bounds']) for a,b in zip(ar,br)),'Managed GLB normalization differs from registered bounds')
    out=Path(job['output']);require(not out.exists(),'Native destination exists')
    require('FINISHED' in bpy.ops.wm.save_as_mainfile(filepath=str(out),compress=False),'Native save failed')
    open_blend(out);reopened=n.snapshot(bpy,frames,interfaces);require(after==reopened,'Reopened native snapshot differs from saved state')
    result={'schema':'studio-native-worker/v1','runtime':list(bpy.app.version),'snapshot':reopened,'reopened':True}
    if kind=='capture':result['source_snapshot']=source_snapshot
    return result


if __name__=='__main__':
    job,receipt=sys.argv[sys.argv.index('--')+1:];write(receipt,run(read(job)))
