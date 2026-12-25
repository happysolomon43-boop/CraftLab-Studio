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
    elif job['operation']=='bridge':
        from visual_asset_engine.construction.bridge import extract_static
        extract_static(job)
    elif job['operation']=='publication':
        from visual_asset_engine.construction.native_publication import create
        create(job)
    else:raise ValueError('Unknown construction worker operation')
