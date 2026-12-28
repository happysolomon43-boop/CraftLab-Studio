"""Host-only Blender application launch and native authoring worker commands."""
from studio_core import extensions
import subprocess,tempfile
from blender_runtime import run_native
from pathlib import Path
from reference_engine.common import ROOT, read


def command(blend=None):
    import settings
    args=[settings.blender_exe(),'--factory-startup','--disable-autoexec']
    if blend:
        p=Path(blend).resolve(strict=True)
        if not p.is_file() or p.suffix.lower()!='.blend':raise ValueError('Expected a Blender document')
        args.append(str(p))
    return args


def launch(blend=None):
    return subprocess.run(command(blend)+['--python',str(ROOT/'blender/studio_authoring.py')],check=True).returncode


def author(blend,recipe):
    p=Path(recipe).resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix='studio-native-receipt-') as t:
        out=Path(t)/'receipt.json';args=command(blend);args.insert(1,'--background')
        run_native(args+['--python-exit-code','1','--python',str(ROOT/'blender/studio_native_worker.py'),'--',str(p),str(out)],check=True,timeout=600)
        return read(out)


def author_rig(recipe):
    from visual_asset_engine.modeling.sculpt_pipeline.rig_contract import evaluate_recipe
    p=Path(recipe).resolve(strict=True);evaluate_recipe(read(p))
    with tempfile.TemporaryDirectory(prefix='studio-rig-receipt-') as t:
        out=Path(t)/'receipt.json';args=command();args.insert(1,'--background')
        run_native(args+['--python-exit-code','1','--python',str(ROOT/'blender/studio_rig_worker.py'),'--',str(p),str(out)],check=True,timeout=600)
        return read(out)


def foundation_native(action, source, output, *, starter=None, edits=None, meshes=None):
    """Run in a fresh Blender process; publish only successfully verified outputs."""
    from reference_engine.common import digest,write
    from studio_core.types import token
    from rigging_engine.foundation_native import validate_edits
    import os
    if action not in ('inspect','edit','retopo','garment-bake','rebind'):raise ValueError('Unknown native foundation action')
    if starter:
        asset=extensions.attrs('starter_library','asset')
        source,_=asset('rigs',starter)
    source=Path(source).resolve(strict=True);dest=Path(output).resolve();before=digest(source)
    if source.suffix.lower()!='.blend' or dest.exists() or dest==source:raise ValueError('Choose a native Blender source and unused output')
    if action!='inspect':
        if action=='edit':validate_edits(edits)
        elif action=='retopo':
            from rigging_engine.native_reconstruction import validate
            validate(edits)
        elif action=='rebind':
            from rigging_engine.native_rebind import validate
            validate(edits)
            if starter:raise ValueError('Starter rigs already have native armatures; use native retopology or explicit migration')
        else:
            from rigging_engine.native_garment import validate
            validate(edits)
            if starter:raise ValueError('Garment bake requires an authored native scene')
        if edits['source_sha256']!=before or dest.suffix.lower()!='.blend':raise ValueError('Native foundation edit requires exact source and new .blend output')
    elif dest.suffix.lower()!='.json':raise ValueError('Inspection output must be JSON')
    dest.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.foundation-',dir=dest.parent) as t:
        tmp=Path(t);req=tmp/'request.json';receipt=tmp/'receipt.json';candidate=tmp/'candidate.blend'
        write(req,{'action':action,'source':str(source),'source_sha256':before,'starter':starter,'edits':edits,'meshes':meshes,'output':str(candidate),'adapters':extensions.active_adapters()})
        args=command();args.insert(1,'--background');runtime=digest(Path(args[0]).resolve())
        run_native(args+['--python-exit-code','1','--python',str(ROOT/'blender/studio_foundation_worker.py'),'--',str(req),str(receipt)],check=True,timeout=600)
        report=read(receipt)
        if digest(source)!=before or report.get('source_sha256')!=before or digest(Path(args[0]).resolve())!=runtime:raise ValueError('Native source or executable changed')
        report['blender_binary_sha256']=runtime
        if action!='inspect':
            if report.get('reopened') is not True or digest(candidate)!=report.get('output_sha256'):raise ValueError('Missing verified reopened candidate')
            extra=dest.with_suffix('.action.json') if action=='rebind' or action=='garment-bake' and 'actor' in edits else None
            if action in ('retopo','rebind','garment-bake'):
                values=list(report.get('meshes',{}).values())
                if len(values)!=1 or values[0].get('recipe_sha256')!=token(edits):raise ValueError('Native operation receipt differs from exact recipe')
                if extra:
                    from rigging_engine.native_armature import validate_action
                    action_row=values[0] if action=='rebind' else values[0]['rig_adoption']
                    action_doc=validate_action(action_row['action'])
                    if token(action_doc)!=action_row['action_sha256']:raise ValueError('Native action fingerprint differs')
            if dest.exists() or dest.with_suffix('.receipt.json').exists() or (extra and extra.exists()):raise ValueError('Output already exists')
            # All outputs are prepared in the same filesystem and no previous result is replaced.
            write(receipt,report);published=[]
            try:
                os.link(candidate,dest);published.append(dest)
                side=dest.with_suffix('.receipt.json');os.link(receipt,side);published.append(side)
                if extra:
                    act=tmp/'action.json';write(act,action_doc);os.link(act,extra);published.append(extra)
            except BaseException:
                for f in reversed(published):f.unlink(missing_ok=True)
                raise
        else:
            if dest.exists():raise ValueError('Output already exists')
            write(receipt,report);os.link(receipt,dest)
        return {'output':str(dest),'source_sha256':before,'native_executed':True,'production_approved':False,**({'receipt':str(dest.with_suffix('.receipt.json'))} if action!='inspect' else {}),**({'action':str(dest.with_suffix('.action.json'))} if action=='rebind' or action=='garment-bake' and 'actor' in edits else {})}
