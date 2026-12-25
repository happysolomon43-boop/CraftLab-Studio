#!/usr/bin/env python3
"""Roblox Reference Studio cinematic engine: configure, inspect, match and test cinematic production."""
import argparse,json,sys
from pathlib import Path
from cinematic_engine import config
from reference_engine.common import project,write

def main():
    ap=argparse.ArgumentParser(description=__doc__); sub=ap.add_subparsers(dest='command',required=True)
    p=sub.add_parser('configure',help='Create a per-project configuration without overwriting existing work'); p.add_argument('name'); p.add_argument('--profile',choices=config.PROFILES,default='cinematic'); p.add_argument('--grade',choices=config.GRADES); p.add_argument('--backend',choices=('auto','eevee','cycles'),default='auto'); p.add_argument('--device',choices=('auto','gpu','cpu'),default='auto')
    p=sub.add_parser('inspect');p.add_argument('name');p.add_argument('--shot');p.add_argument('--quality',choices=('preview','final'),default='final')
    p=sub.add_parser('match-grade');p.add_argument('name')
    p=sub.add_parser('smoke');p.add_argument('--out',default='bounce/out/cinematic_smoke');p.add_argument('--profile',choices=config.PROFILES,action='append');p.add_argument('--cpu',action='store_true',help='test Cycles CPU rather than GPU/EEVEE; not equivalent to default profiles')
    sub.add_parser('doctor'); a=ap.parse_args()
    if a.command=='doctor':
        import settings,shutil
        from blender_runtime import executable_identity
        blender=settings.blender_exe(required=False)
        print('Blender:',blender or 'MISSING'); print('FFmpeg:',shutil.which('ffmpeg') or 'MISSING'); print('FFprobe:',shutil.which('ffprobe') or 'MISSING')
        if not blender: return 1
        print(json.dumps(executable_identity(blender))); return 0
    if a.command=='smoke':
        from cinematic_engine.smoke import run_smoke
        run_smoke(a.out,a.profile or config.PROFILES,a.cpu);return 0
    d=project(a.name)
    if not d.is_dir(): raise ValueError(f'Project not found: {d}; create or analyze it first')
    p=d/'cinematic.json'
    if a.command=='configure':
        if p.exists(): raise ValueError('cinematic.json exists; edit it instead of overwriting settings')
        patch=dict(profile=a.profile,backend=a.backend,device=a.device)
        if a.grade: patch['grade']=a.grade
        config.plan(config.resolve(patch),'final',64,.5);write(p,dict(version=1,defaults=patch,shots={})); print(p)
    elif a.command=='inspect':
        cfg=config.load(p,a.shot);print(json.dumps(dict(settings=cfg,render=config.plan(cfg,a.quality,64,.5)),indent=2))
    elif a.command=='match-grade':
        from cinematic_engine.match import propose
        print('Review suggested settings before replacing cinematic.json:',propose(d))
    return 0
if __name__=='__main__':
    print('DEPRECATED: Use `python3 production_studio.py plan/render/verify ...` (legacy shim retained until P12).',file=sys.stderr)
    try: sys.exit(main())
    except (ValueError,RuntimeError,KeyError,FileNotFoundError) as e: sys.exit(f'ERROR: {e}')
