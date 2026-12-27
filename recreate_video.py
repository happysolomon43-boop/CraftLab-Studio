#!/usr/bin/env python3
"""Reference evidence and asset authoring helpers. Film production is controlled by production_studio.py."""
import argparse
import sys
from reference_engine.common import project

def main():
    ap=argparse.ArgumentParser(description=__doc__); sub=ap.add_subparsers(dest='cmd',required=True)
    a=sub.add_parser('analyze'); a.add_argument('video'); a.add_argument('name'); a.add_argument('--full',action='store_true'); a.add_argument('--vlm',action='store_true'); a.add_argument('--cuts',help='JSON with reviewed source-frame cut indices')
    w=sub.add_parser('character'); w.add_argument('recipe')
    w=sub.add_parser('set'); w.add_argument('recipe')
    w=sub.add_parser('frames'); w.add_argument('video'); w.add_argument('start',type=int); w.add_argument('end',type=int); w.add_argument('out'); w.add_argument('--step',type=int,default=1)
    x=sub.add_parser('validate');x.add_argument('name')
    sub.add_parser('doctor'); args=ap.parse_args()
    if args.cmd=='analyze':
        from reference_engine.analyze import analyze
        analyze(args.video,args.name,args.full,args.vlm,args.cuts)
    elif args.cmd=='character':
        from reference_engine.wardrobe import build_character
        build_character(args.recipe)
    elif args.cmd=='frames':
        from reference_engine.inspect_frames import inspect_frames
        inspect_frames(args.video,args.start,args.end,args.step,args.out)
    elif args.cmd=='set':
        from production_engine import world_library
        world_library.require_legacy_library('A declarative stud set').set_builder.create_set(args.recipe)
    elif args.cmd=='validate':
        from reference_engine.validate import validate
        print(validate(project(args.name)))
    else:
        import shutil, importlib.util,settings
        required=['numpy','scipy','cv2','PIL','yaml']; missing=[n for n in required if importlib.util.find_spec(n) is None]
        tools={n:shutil.which(n) for n in ('ffmpeg','ffprobe')}; tools['blender']=settings.blender_exe(required=False)
        for n,p in tools.items(): print(n,':',p or 'MISSING')
        print('Core Python modules missing:',missing or 'none')
        from reference_engine.common import add_rea
        add_rea()
        rea_ok = {n: importlib.util.find_spec(n) is not None for n in ('rea_video.media', 'rea_video.shots')}
        print('REA runtime modules:', rea_ok)
        if missing or not all(tools.values()) or not all(rea_ok.values()): sys.exit(1)
if __name__=='__main__':
    print('DEPRECATED: Use `python3 production_studio.py intake ...` (legacy shim retained until P12).',file=sys.stderr)
    try: main()
    except (ValueError,FileNotFoundError,RuntimeError,KeyError) as e: sys.exit(f'ERROR: {e}')
