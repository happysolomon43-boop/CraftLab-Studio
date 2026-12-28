"""Real Blender acceptance harness (does not mark visual review complete)."""
import subprocess
from pathlib import Path
from blender_runtime import run_native
from reference_engine.common import ROOT,write,read
from studio_core.io import write_json_atomic
from motion_engine.smoke import fixture as motion_fixture
from cinematic_engine import config
from .runtime import bind

def fixture():
    S=motion_fixture();bind(S,{'effects':[{'kind':'rain','count':100,'pos':[0,0,6],'size':[18,16,12],'until':1.2,'wind':[1,0,0]},{'kind':'fog','pos':[0,-2,3],'size':[25,10,6],'density':.015,'until':1.2},{'kind':'lightning','at':.5,'until':.8,'pos':[2,4,10]},{'kind':'wind','wind':[1,0,0],'until':1.2},{'kind':'splash','at':.9,'until':1.2,'pos':[2,3,.1],'count':32}],'secondary':[{'actor':'hero','component':'p2_hair_00_00','until':1.2,'amplitude':.15}],'rigid':[{'prop':'mug','at':.9,'velocity':[2,0,0],'restitution':.2}],'assets':[{'asset':'planter_v1','name':'planter','pos':[5,-1,0],'color':[.32,.19,.12]}]});return S

def run_smoke(out,cpu=False):
    import settings
    from PIL import Image
    exe=settings.blender_exe(required=False)
    if not exe:raise RuntimeError('Blender unavailable; no actual render was run')
    out=Path(out).resolve();out.mkdir(parents=True,exist_ok=True);frames=out/'frames';frames.mkdir(exist_ok=True)
    for p in frames.glob('*.png'):p.unlink()
    data=fixture().bake(30);data['cinematic']=config.resolve({'profile':'cinematic',**({'backend':'cycles','device':'cpu'} if cpu else {})});write_json_atomic(out/'bake.json',data)
    cmd=[exe,'-b','--python-exit-code','1','--python',str(ROOT/'roblox_adapter'/'render'/'blender_render.py'),'--',str(out/'bake.json'),str(frames),'--res','270x480','--samples','8','--quality','preview']
    with (out/'render.log').open('w') as log:run_native(cmd,cwd=ROOT,stdout=log,stderr=subprocess.STDOUT,check=True)
    files=sorted(frames.glob('*.png'))
    if [int(f.stem) for f in files]!=list(range(1,len(data['frames'])+1)):raise RuntimeError('Incomplete render')
    for f in files:
        with Image.open(f) as im:
            if im.size!=(270,480):raise RuntimeError('Wrong frame dimensions')
            im.verify()
    report=read(out/'cinematic_render_report.json');assert report['physics']['particle_layers']==2 and report['physics']['volume_layers']==1 and report['physics']['flash_lights']==1 and len(report['physics']['secondary_objects'])==1
    write(out/'report.json',{'frames':len(files),'rendered':True,'visual_review':'pending','physics':report['physics']});print('Blender frames rendered; inspect particle shapes, fog, hair fit, prop release and character continuity.')
