"""Native worker reached only through the configured Studio runtime."""
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import bpy
from blender_runtime import require_version
from reference_engine.common import read
from visual_asset_engine.construction import native

if __name__=='__main__':
    require_version(bpy.app.version)
    job=read(sys.argv[sys.argv.index('--')+1])
    if job['operation']=='build':native.execute(job['snapshot'],job['output'],job['stage'])
    elif job['operation']=='verify_candidate':
        from visual_asset_engine.construction.check_geometry import run as check
        from reference_engine.common import write
        bpy.ops.wm.open_mainfile(filepath=job['model'],load_ui=False,use_scripts=False)
        report=check(spec={'units':'m','ground':False,'max_verts':job['max_verts']},collection='Craft',verbose=False)
        write(Path(job['output']),{'geometry_sha256':report['geometry_sha256']})
    elif job['operation']=='bridge':
        from visual_asset_engine.construction.bridge import extract_static
        extract_static(job)
    elif job['operation']=='publication':
        from visual_asset_engine.construction.native_publication import create
        create(job)
    else:raise ValueError('Unknown construction worker operation')
