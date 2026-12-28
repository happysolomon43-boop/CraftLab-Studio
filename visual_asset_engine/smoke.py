"""Actual Blender acceptance for a projected outfit and a supplied rigid model."""
from studio_core import extensions
import shutil,tempfile
from pathlib import Path
from reference_engine.common import ROOT,read,write
from . import images,projection,models,turnaround
library=extensions.lazy('character_library')

def run_smoke(output,cpu=False):
    import settings
    if not settings.blender_exe(required=False):raise ValueError('Blender unavailable; no visual asset engine acceptance renders run')
    out=Path(output).resolve()
    if out.exists():raise ValueError('Choose a new output directory for visual asset engine acceptance')
    out.parent.mkdir(parents=True,exist_ok=True);D=ROOT/'examples/visual_assets';ref=None;built=[]
    ref_name='visual_assets_acceptance_design';identity='visual_assets_acceptance_model';outfit_name='visual_assets_acceptance'
    if (images.LIB/ref_name).exists() or any((library.ASSETS/x).exists() for x in ('cinema_hero_v1_'+outfit_name,identity+'_v1')):raise ValueError('Acceptance asset name already in use; do not overwrite')
    with tempfile.TemporaryDirectory(dir=out.parent) as t:
        d=Path(t);stage=d/'rendered';stage.mkdir()
        try:
            r=read(D/'register_images.json');r['name']=ref_name
            for i in r['images']:i['file']=str(D/i['file'])
            write(d/'refs.json',r);ref=images.register(d/'refs.json');r=read(D/'project_outfit.json');r.update(reference_set=ref_name,outfit_name=outfit_name);write(d/'projection.json',r);p=projection.build(d/'projection.json',d/'projected');built.append(projection.publish(p/'outfit.json'));shutil.copy2(p/'projection_report.json',stage/'projection_report.json')
            r=read(D/'import_character.json');r['identity']=identity
            for item in r['parts'].values():
                for k in ('mesh','texture'):
                    if k in item:item[k]=str(D/item[k])
            write(d/'model.json',r);built.append(models.build(d/'model.json'));shutil.copy2(built[-1]/'import_report.json',stage/'import_report.json')
            for a in built:turnaround.render(a.name,stage/a.name,cpu)
            write(stage/'report.json',{'rendered':True,'assets':[a.name for a in built],'views':8,'visual_review':'pending','note':'Inspect all eight rendered images. External GLB/FBX/BLEND extraction requires a separate source-model acceptance test.'});stage.rename(out)
        finally:
            for a in built:shutil.rmtree(a)
            if ref:shutil.rmtree(ref)
    return out
