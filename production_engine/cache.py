"""Conservative, content-addressed shot checkpoints. No partially rendered shot is reusable."""
import hashlib
import json
import os
from pathlib import Path
from reference_engine.common import ROOT, B, digest, read, write


def fingerprint(paths, root=ROOT):
    h=hashlib.sha256()
    for f in sorted(set(map(Path,paths)),key=str):
        if f.is_file():
            name=str(f.relative_to(root)) if f.is_relative_to(root) else str(f)
            h.update(json.dumps([name,digest(f)],ensure_ascii=False).encode()+b'\n')
    return h.hexdigest()


def managed_inputs(plan):
    """All directly used immutable managed props and articulated rigs, including set placements.
    Unrecognized/non-declarative set sources keep the broad premium-library dependency.
    """
    from physics_engine import assets
    from rigging_engine import native_armature
    from bounce.core.propinfo import PROPS
    names=set();rigs=set();broad=False
    for beat in plan.get('beats',[]):
        names.update(p['prop'] for p in beat.get('props',[]) if p.get('prop') and p['prop'] not in PROPS)
        names.update(p['asset'] for p in beat.get('physics',{}).get('assets',[]))
        rigs.update(r['asset'] for r in beat.get('articulated',{}).values() if 'asset' in r and 'starter' not in r)
        base=beat.get('set','');base=base[:-6] if base.endswith('_night') and base!='baseplate_night' else base
        directory=B/'render/setlib';meta=directory/(base+'.json');source=directory/(base+'.py')
        if source.is_file():
            if meta.is_file() and 'reference_geometry' in read(meta) and source.read_text(encoding='utf8').startswith('# Generated declarative set;'):
                doc=read(meta);names.update(p['prop'] for p in doc['reference_geometry'] if p.get('kind')=='library' and p['prop'] not in PROPS)
                names.update(a['prop'] for slot in doc.get('architecture',{}).get('recipe',{}).get('dressing',[]) for a in slot['candidates'])
            else:broad=True
        # Native actions can carry an asset reference (for example held props).
        # Conservatively retain the registry for unfamiliar action extensions.
        for a in beat.get('do',[]):
            if any(isinstance(v,str) and (assets.LIB/v).is_dir() for k,v in a.items() if k in ('item','asset','prop')):broad=True
    from fabrication_engine import photography
    out=[]
    if broad:
        out.extend(p for p in assets.LIB.rglob('*') if p.is_file())
        out.extend(p for p in photography.LIB.rglob('*') if p.is_file())
    else:
        for name in sorted(names):
            d,m=assets.get(name);out.extend(d.iterdir())
            if 'fabrication_evidence.json' in m['files']:
                for photo in read(d/'fabrication_evidence.json').get('photographs',{}).values():
                    pd,_=photography.get(photo['asset']);out.extend(pd.iterdir())
    for name in sorted(rigs):
        d,_,_=native_armature.get(name);out.extend(d.iterdir())
    return out


def shared_inputs(plan=None):
    # Keep conservative dependencies for legacy/untyped plans. Typed productions
    # pin immutable managed geometry; do not invalidate them for unused new revisions.
    scoped=bool(plan and plan.get('requirement_bindings'))
    files=list((ROOT/'assets').rglob('*'))
    if scoped:
        from physics_engine import assets
        from rigging_engine import native_armature
        from fabrication_engine import photography
        files=[f for f in files if not f.is_relative_to(assets.LIB) and not f.is_relative_to(native_armature.LIB) and not f.is_relative_to(photography.LIB)]
        files.extend(managed_inputs(plan))
    for directory in (B/'core',B/'camera',B/'moves',B/'render',B/'tools',ROOT/'blender',ROOT/'audio_tools',
                      ROOT/'reference_engine',ROOT/'cinematic_engine',ROOT/'character_engine',ROOT/'motion_engine',
                      ROOT/'physics_engine',ROOT/'production_engine',ROOT/'visual_asset_engine',ROOT/'director_engine',ROOT/'rigging_engine',ROOT/'world_engine',ROOT/'fabrication_engine'):
        files.extend(f for f in directory.rglob('*') if f.suffix in ('.py','.json','.md','.blend','.png','.jpg','.obj','.mesh','.wav','.ttf') and '__pycache__' not in f.parts)
    native=ROOT/'vendor'/'forma'
    files.extend(f for f in native.rglob('*') if f.is_file() and 'target' not in f.parts)
    files.extend(ROOT/f for f in ('blender_runtime.py','settings.py','settings.json','make_video.py','recreate_video.py','production_studio.py','visual_asset_studio.py','studio_tools.py'))
    return files


def shared_signature(plan=None):
    return fingerprint(shared_inputs(plan))


def shot_key(shared,bake,quality,res,samples,renderer):
    return hashlib.sha256(json.dumps([shared,digest(bake),quality,res,samples,renderer],separators=(',',':')).encode()).hexdigest()


def renderer_identity(exe):
    p=Path(exe)
    if not p.is_file():
        raise ValueError('Resume requires a real configured Blender executable')
    # Include exact binary and environment toggles which affect the render.
    from blender_runtime import executable_identity
    return [str(p.resolve()),digest(p),executable_identity(p),{k:os.environ.get(k) for k in ('CUDA_VISIBLE_DEVICES','HIP_VISIBLE_DEVICES','ONEAPI_DEVICE_SELECTOR','BLENDER_USER_CONFIG','BLENDER_USER_SCRIPTS')}]


def _frames(directory,count):
    frames=list((Path(directory)/'frames').glob('*.png'))
    if any(not f.stem.isdigit() for f in frames): raise ValueError('Invalid frame filename')
    frames.sort(key=lambda f:int(f.stem))
    if [int(f.stem) for f in frames]!=list(range(1,count+1)): raise ValueError('Incomplete frame checkpoint')
    return frames


def seal(directory,key,count):
    directory=Path(directory); frames=_frames(directory,count)
    write(directory/'checkpoint.json',{'schema':1,'key':key,'count':count,'report':digest(directory/'cinematic_render_report.json'),
            'frames':{f.name:digest(f) for f in frames}})


def reusable(directory,key,count):
    directory=Path(directory)
    try:
        m=read(directory/'checkpoint.json'); frames=_frames(directory,count)
        return (m['schema']==1 and m['key']==key and m['count']==count and m['report']==digest(directory/'cinematic_render_report.json')
                and m['frames']=={f.name:digest(f) for f in frames})
    except (OSError,ValueError,KeyError,TypeError): return False


def cinematic_inputs(cfg):
    from cinematic_engine.config import asset_path
    paths=[]
    if cfg['lighting']['hdri']: paths.append(asset_path(cfg['lighting']['hdri']))
    for rule in cfg['materials']['rules']:
        for key in ('normal','roughness_map'):
            if key in rule: paths.append(asset_path(rule[key]))
    return paths
