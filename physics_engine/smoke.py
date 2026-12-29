"""Real Blender acceptance harness (does not mark visual review complete)."""
import subprocess
from pathlib import Path
from blender_runtime import run_native
from reference_engine.common import ROOT,write,read
from studio_core.io import write_json_atomic
from motion_engine.smoke import fixture as motion_fixture
from cinematic_engine import config
from .runtime import bind

def effect_brief():
    """A cache-free effect: drawn strokes from a point and the light they cast, over the 36-frame shot."""
    return {'schema':'vfx-brief/v1','id':'smoke_burst','driver':'a floor impact throwing streaks and light','style_profile':'stylized_npr',
            'scale_m':1.0,'seed':29,'time_span':{'start_frame':0,'end_frame':36,'fps_num':30,'fps_den':1},
            'phases':{'bounds':[3,9,15,24,30,33]},
            'light_role':{'casts_shadows':True,'peak_kelvin_or_rgb':{'kelvin':4200},'spill_radius_m':8,'exposure_ev':1.0},
            'layers':{'3':{'builder':'npr','scale_m':1.0,'speed_mps':1.5,'params':{'mode':'burst','origin_m':[2,3,0.4],'radius_m':1.2,'strokes':16,'width_m':0.05,'color':'#fff2c4'}},
                      '6':{'builder':'light','scale_m':0.3,'params':{'origin_m':[2,3,1.0]}}}}

def fixture():
    S=motion_fixture();bind(S,{'vfx':[{'brief':effect_brief()}],'wind':[{'wind':[1,0,0],'until':1.2}],'secondary':[{'actor':'hero','component':'p2_hair_00_00','until':1.2,'amplitude':.15}],'rigid':[{'prop':'mug','at':.9,'velocity':[2,0,0],'restitution':.2}],'assets':[{'asset':'planter_v1','name':'planter','pos':[5,-1,0],'color':[.32,.19,.12]}]});return S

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
    report=read(out/'cinematic_render_report.json');assert [e['id'] for e in report['physics']['vfx']]==['smoke_burst'] and len(report['physics']['vfx'][0]['objects'])==2 and len(report['physics']['secondary_objects'])==1
    write(out/'report.json',{'frames':len(files),'rendered':True,'visual_review':'pending','physics':report['physics']});print('Blender frames rendered; inspect burst strokes, its light, hair fit, prop release and character continuity.')
