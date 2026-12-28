"""Run the real Blender renderer on a small integrated motion engine fixture."""
import subprocess
from pathlib import Path
from blender_runtime import run_native
from reference_engine.common import ROOT,write,read
from studio_core.io import write_json_atomic
from reference_engine.runtime import require_story_backend
from cinematic_engine import config
from .runtime import bind
from .kinematics import endpoint


def fixture():
    p=require_story_backend();S=p.anim.Scene('motion_acceptance',duration=1.2,set_name='baseplate')
    a=S.actor('hero','cinema_hero_v1',x=-2);b=S.actor('friend','ben',x=2)
    a.key(0,{'root.yaw':0});b.key(0,{'root.yaw':0})
    hand=endpoint(a,a.sample(0),'right_hand');S.props.append(dict(kind='lib',prop='mug',name='mug',pos=tuple(float(v) for v in hand),size=(.9,.7,.9),scale=.7,yaw=0))
    S.props.append(dict(kind='turkey',name='rusty',style='dog:#985d34:#f4efdf:none:chest',pos=(0,3,0),yaw=0,scale=.65,size=(1.04,2.86,1.885),path=[(0,0,3,0,0,0),(1.2,0,3,0,0,0)],vis=[[0,True]]))
    bind(S,{'tracks':[{'actor':'hero','clip':'talk','at':.2,'until':1.2,'fade_in':.15,'fade_out':.2},{'actor':'friend','clip':'wave','at':0,'until':1.2,'fade_in':.1,'fade_out':.15}],'attachments':[{'actor':'hero','limb':'right_hand','prop':'mug','at':0,'until':.9}],'gaze':[{'actor':'hero','target':{'actor':'friend','point':'head'},'at':0,'until':1.2,'fade_in':.15,'fade_out':.15}],'animals':[{'animal':'rusty','action':'wag','at':0,'until':.6,'cycles':2},{'animal':'rusty','action':'lie','at':.6,'until':1.2,'fade_in':.2,'fade_out':0}],'dialogue':[{'actor':'hero','phonemes':[{'start':.3,'end':.42,'phoneme':'M'},{'start':.42,'end':.6,'phoneme':'AY1'},{'start':.65,'end':.85,'phoneme':'OW1'}]}]})
    S.cut(0,tx=0,ty=0,tz=2.8,dist=18,az=0,el=10,fov=48)
    return S


def run_smoke(out,cpu=False):
    import settings
    from PIL import Image
    blender=settings.blender_exe(required=False)
    if not blender:raise RuntimeError('Blender unavailable; no actual render was run')
    out=Path(out).resolve();out.mkdir(parents=True,exist_ok=True);frames=out/'frames';frames.mkdir(exist_ok=True)
    for p in frames.glob('*.png'):p.unlink()
    data=fixture().bake(30)
    if not data['motion_report']['passed']:raise RuntimeError('Fixture motion QC failed: '+str(data['motion_report']))
    data['cinematic']=config.resolve({'profile':'cinematic',**({'backend':'cycles','device':'cpu'} if cpu else {})});write_json_atomic(out/'bake.json',data)
    cmd=[blender,'-b','--python-exit-code','1','--python',str(ROOT/'roblox_adapter'/'render'/'blender_render.py'),'--',str(out/'bake.json'),str(frames),'--res','270x480','--samples','8','--quality','preview']
    with (out/'render.log').open('w') as log:run_native(cmd,cwd=ROOT,stdout=log,stderr=subprocess.STDOUT,check=True)
    files=sorted(frames.glob('*.png'))
    if len(files)!=len(data['frames']):raise RuntimeError('Incomplete render')
    for f in files:
        with Image.open(f) as im:
            if im.size!=(270,480):raise RuntimeError('Wrong frame dimensions')
            im.verify()
    write(out/'report.json',{'frames':len(files),'rendered':True,'visual_review':'pending','motion':data['motion_report']});print('Blender frames rendered; visual review of dog joints, prop grip, faces, contact and motion is still required.')
