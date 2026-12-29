#!/usr/bin/env python3
"""Register licensed OBJ assets, inspect scene-local physics and run Blender acceptance."""
import argparse,json,sys
from pathlib import Path
from reference_engine.common import ROOT,read,write
from physics_engine import assets
from vfx_engine.recipe import BUILDERS,FIELD_SHAPES

def main():
    p=argparse.ArgumentParser(description=__doc__);s=p.add_subparsers(dest='cmd',required=True)
    s.add_parser('list');q=s.add_parser('register');q.add_argument('obj');q.add_argument('name');q.add_argument('--license',required=True);q.add_argument('--source',required=True);q.add_argument('--author',required=True);q.add_argument('--category',default='prop');q.add_argument('--scale',type=float,default=1.);q.add_argument('--texture')
    q=s.add_parser('inspect');q.add_argument('clip');q.add_argument('--mode',choices=['script','reference'],required=True);q.add_argument('--beat',type=int,default=0);q.add_argument('--fps',type=int,default=30);q.add_argument('--out',required=True)
    q=s.add_parser('smoke');q.add_argument('--out',default='verification/physics_render');q.add_argument('--cpu',action='store_true')
    a=p.parse_args()
    if a.cmd=='list':print(json.dumps({'vfx_builders':list(BUILDERS),'force_field_shapes':list(FIELD_SHAPES),'assets':[assets.get(d.name)[1] for d in sorted(assets.LIB.iterdir()) if d.is_dir() and not d.name.startswith('.')] if assets.LIB.exists() else []},indent=2))
    elif a.cmd=='register':print(json.dumps(assets.register(a.obj,a.name,a.license,a.source,a.author,a.category,a.scale,a.texture),indent=2))
    elif a.cmd=='inspect':
        from reference_engine.runtime import require_story_backend,load_clip
        if a.mode=='reference':fps,_,_,build=load_clip(Path(a.clip));scene=build(a.beat)
        else:
            if not 1<=a.fps<=120:raise ValueError('fps must be 1..120')
            p=require_story_backend();fps=a.fps;scene=p.build_beat(p.Plan(a.clip,fps=fps),a.beat)
        from studio_core.io import write_json_atomic
        data=scene.bake(fps);out=Path(a.out);write_json_atomic(out/'bake.json',data);write(out/'physics_report.json',data.get('physics_report',{'note':'No physics specified'}));print(json.dumps(data.get('physics_report'),indent=2))
    else:
        from physics_engine.smoke import run_smoke
        run_smoke(a.out,a.cpu)
if __name__=='__main__':
    print('DEPRECATED: Use `python3 production_studio.py physics ...` (legacy shim retained until P12).',file=sys.stderr)
    try:main()
    except (ValueError,KeyError,IndexError,RuntimeError,FileNotFoundError) as e:sys.exit(f'ERROR: {e}')
