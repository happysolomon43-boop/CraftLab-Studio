#!/usr/bin/env python3
"""motion engine performance tools: motion library, phonemes, audio diagnostics, native bake and Blender acceptance."""
import argparse,json,sys
from pathlib import Path
from reference_engine.common import read,write,ROOT
from motion_engine import clips,dog,dialogue


def main():
    p=argparse.ArgumentParser(description=__doc__);s=p.add_subparsers(dest='cmd',required=True)
    s.add_parser('list');q=s.add_parser('phonemes');q.add_argument('input');q.add_argument('output');q.add_argument('--duration',type=float,required=True)
    q=s.add_parser('audio-energy');q.add_argument('source');q.add_argument('output');q.add_argument('--start',type=float,required=True);q.add_argument('--end',type=float,required=True);q.add_argument('--fps',type=int,default=30);q.add_argument('--threshold-db',type=float,default=-36.)
    q=s.add_parser('inspect');q.add_argument('clip');q.add_argument('--mode',choices=['script','reference'],required=True);q.add_argument('--beat',type=int,default=0);q.add_argument('--out',required=True);q.add_argument('--fps',type=int,default=30);q.add_argument('--strict',action='store_true')
    q=s.add_parser('smoke');q.add_argument('--out',default='verification/motion_render');q.add_argument('--cpu',action='store_true')
    a=p.parse_args()
    if a.cmd=='list':print(json.dumps({'human_clips':sorted(clips.LIBRARY),'dog_actions':dog.ACTIONS},indent=2))
    elif a.cmd=='phonemes':write(a.output,dialogue.schedule(read(a.input),a.duration));print('Reviewed phoneme/viseme schedule saved.')
    elif a.cmd=='audio-energy':
        from motion_engine.audio import analyze
        write(a.output,analyze(a.source,a.start,a.end,a.fps,a.threshold_db));print('Energy-based candidate keys saved; not phoneme recognition.')
    elif a.cmd=='inspect':
        from reference_engine.runtime import require_story_backend,load_clip
        d=Path(a.clip).resolve();p=require_story_backend()
        if a.mode=='reference':fps,_,_,build=load_clip(d);scene=build(a.beat)
        else:
            if not 1<=a.fps<=120:raise ValueError('fps must be 1..120')
            fps=a.fps;scene=p.build_beat(p.Plan(str(d),fps=fps),a.beat)
        from studio_core.io import write_json_atomic
        out=Path(a.out);out.mkdir(parents=True,exist_ok=True);data=scene.bake(fps);write_json_atomic(out/'bake.json',data);report=data.get('motion_report',{'metrics':[],'issues':[],'passed':True,'note':'No motion engine motion tracks'});write(out/'motion_report.json',report);print(json.dumps(report,indent=2))
        if a.strict and not report['passed']:raise RuntimeError('Motion validation failed; see motion_report.json')
    else:
        from motion_engine.smoke import run_smoke
        run_smoke(a.out,a.cpu)

if __name__=='__main__':
    print('DEPRECATED: Use `python3 production_studio.py motion ...` (legacy shim retained until P12).',file=sys.stderr)
    try:main()
    except (ValueError,KeyError,IndexError,RuntimeError,FileNotFoundError) as e:sys.exit(f'ERROR: {e}')
