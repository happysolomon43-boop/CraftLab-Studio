"""Real Blender native renderer acceptance, distinct from offline unit tests."""
import sys,subprocess,tempfile
from pathlib import Path
from blender_runtime import run_native
from reference_engine.common import ROOT,write,read
from studio_core.io import write_json_atomic
from . import library

def run_smoke(out,cpu=False):
    import settings
    from PIL import Image
    from cinematic_engine import config
    blender=settings.blender_exe(required=False)
    if not blender:raise RuntimeError('Blender unavailable; no actual render was run')
    out=Path(out).resolve();out.mkdir(parents=True,exist_ok=True);sys.path.insert(0,str(ROOT/'bounce'/'core'));import anim
    names=['characters_acceptance_v1','characters_acceptance_v1_coat'];created=[]
    try:
        if any((library.ASSETS/n).exists() for n in names):raise ValueError('Acceptance fixture name already in use; do not overwrite')
        with tempfile.TemporaryDirectory() as t:
            p=Path(t)/'recipe.json';write(p,{'kind':'identity','identity':'characters_acceptance','base':'ben','proportions':{'height':1.1,'width':.9,'head':1.1},'face':{'iris':'#49311f','lashes':True},'hair':[{'kind':'braids','color':'#d86f29'}],'outfit':{'top':{'style':'tee','color':'#f4f4f4'},'bottom':{'style':'jeans','color':'#2b563a'}},'fabric':{}});created.append(library.build(p));write(p,{'kind':'outfit','identity':'characters_acceptance','outfit_name':'coat','clothing':[{'kind':'coat','color':'#254b75'}],'accessories':[{'kind':'glasses','color':'#222222'}]});created.append(library.build(p))
        for n in names:
            S=anim.Scene('characters_smoke',duration=.3,set_name='baseplate');a=S.actor('hero',avatar=n);a.facial_keys=[{'at':0,'emotion':'happy','blink':0},{'at':.1,'emotion':'shock','blink':1,'viseme':'a'},{'at':.2,'emotion':'sad','blink':0,'viseme':'m'}];a.key(0,{'head.turn':0});a.key(.2,{'head.turn':20});S.cut(0,tx=0,ty=0,tz=3.3,dist=12,az=12,el=8,fov=48);b=S.bake(30);b['cinematic']=config.resolve({'profile':'cinematic',**({'backend':'cycles','device':'cpu'} if cpu else {})});d=out/n;d.mkdir(exist_ok=True);frames=d/'frames';frames.mkdir(exist_ok=True)
            for x in frames.glob('*.png'):x.unlink()
            write_json_atomic(d/'bake.json',b)
            cmd=[blender,'-b','--python-exit-code','1','--python',str(ROOT/'roblox_adapter'/'render'/'blender_render.py'),'--',str(d/'bake.json'),str(frames),'--res','270x480','--samples','8','--quality','preview']
            with (d/'render.log').open('w') as log:run_native(cmd,cwd=ROOT,stdout=log,stderr=subprocess.STDOUT,check=True)
            files=sorted(frames.glob('*.png'));assert len(files)==9
            for f in files:
                with Image.open(f) as im:assert im.size==(270,480);im.verify()
        write(out/'report.json',{'assets':names,'frames':18,'visual_review':'pending','rendered':True});print('Blender frames rendered; inspect face, clothing, grounding and camera. Visual approval pending.')
    finally:
        import shutil
        for p in created:shutil.rmtree(p)
