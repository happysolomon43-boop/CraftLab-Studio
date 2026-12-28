#!/usr/bin/env python3
"""Build and inspect persistent cinematic R6 characters and wardrobes."""
from studio_core import extensions
import argparse,json,sys
library=extensions.lazy('character_library'); inspection=extensions.lazy('character_inspection')

def main():
    p=argparse.ArgumentParser(description=__doc__);s=p.add_subparsers(dest='cmd',required=True)
    q=s.add_parser('build');q.add_argument('recipe');q=s.add_parser('inspect');q.add_argument('asset');q=s.add_parser('sheet');q.add_argument('asset');q.add_argument('output');q=s.add_parser('preview');q.add_argument('asset');q.add_argument('--out');q=s.add_parser('mesh');q.add_argument('obj');q.add_argument('output');q.add_argument('--axes',choices=['blender','roblox'],default='blender');q=s.add_parser('visemes');q.add_argument('words');q.add_argument('output');q.add_argument('--duration',type=float,required=True);s.add_parser('list');q=s.add_parser('smoke');q.add_argument('--out',default='verification/characters_render');q.add_argument('--cpu',action='store_true')
    q=s.add_parser('face-list',help='List reviewed HD artwork by expression, style, feature or ID');q.add_argument('--query',default='');q.add_argument('--mood');q.add_argument('--style');q.add_argument('--intensity',type=int,choices=range(1,5));q.add_argument('--capability',choices=('whole_face','blink','gaze','lip_sync'));q=s.add_parser('face-inspect',help='Verify one original and its extracted feature regions');q.add_argument('id');q=s.add_parser('face-preview',help='Generate actual 2D Portrait Composer states');q.add_argument('id');q.add_argument('output');q.add_argument('--resolution',type=int,default=768);q=s.add_parser('face-audit',help='Verify all installed HD face mappings and source pixels');q.add_argument('--dynamic',action='store_true',help='Also generate and check every supported facial layer at 384 pixels')
    a=p.parse_args()
    if a.cmd=='build':print(library.build(a.recipe))
    elif a.cmd=='inspect':print(json.dumps(inspection.inspect(a.asset),indent=2))
    elif a.cmd=='sheet':print(inspection.sheet(a.asset,a.output))
    elif a.cmd=='list':print(json.dumps(library.catalog(),indent=2))
    elif a.cmd in ('face-list','face-inspect','face-preview','face-audit'):
        from character_engine import portrait_collection as hd
        if a.cmd=='face-list':print(json.dumps(hd.catalog(a.query,mood=a.mood,style=a.style,intensity=a.intensity,capability=a.capability),indent=2,ensure_ascii=False))
        elif a.cmd=='face-inspect':print(json.dumps(hd.artwork(a.id)[0],indent=2,ensure_ascii=False))
        elif a.cmd=='face-preview':print(hd.preview(a.id,a.output,a.resolution))
        else:print(json.dumps(hd.audit(dynamic=a.dynamic),indent=2))
    elif a.cmd=='mesh':
        from studio_core.obj_import import load_obj_mesh
        from reference_engine.common import write
        write(a.output,load_obj_mesh(a.obj,axis_map=a.axes));print('Attachment mesh saved; inspect fit in Blender before production.')
    elif a.cmd=='visemes':
        from character_engine.faces import estimate_visemes
        from reference_engine.common import read,write
        write(a.output,estimate_visemes(read(a.words),a.duration));print('Approximate mouth keys saved; review against the actual dialogue.')
    elif a.cmd=='preview':
        from reference_engine.common import ROOT,run
        library.validate_asset(a.asset)
        binding=extensions.attrs('atelier','binding')
        if binding(a.asset):print(inspection.preview_assembled(a.asset,a.out or ROOT/'bounce'/'out'/'atelier_previews'/a.asset))
        else:
            if a.out:raise ValueError('--out is supported for assembled Starter foundation previews only')
            from production_engine.inventory import ADAPTER_REGISTRY
            script_fn=ADAPTER_REGISTRY.get_hook('cast_picture_script')
            if not callable(script_fn):raise ValueError('Cast lineup preview requires an active avatar adapter (set STUDIO_ADAPTERS=roblox_adapter)')
            run([sys.executable,str(script_fn()),a.asset],cwd=ROOT)
    else:
        run_smoke=extensions.attrs('character_smoke','run_smoke')
        run_smoke(a.out,a.cpu)
if __name__=='__main__':
    print('DEPRECATED: Use `python3 production_studio.py character ...` (legacy shim retained until P12).',file=sys.stderr)
    try:main()
    except (ValueError,KeyError,RuntimeError,FileNotFoundError) as e:sys.exit(f'ERROR: {e}')
