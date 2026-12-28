"""Render genuine multi-angle inspection using the existing renderer, not synthetic images."""
from studio_core import extensions
import subprocess,sys,tempfile,math
from pathlib import Path
from blender_runtime import run_native
from PIL import Image,ImageDraw
from reference_engine.common import ROOT,write,digest
from studio_core.io import write_json_atomic
library=extensions.lazy('character_library')
from cinematic_engine import config

def render(asset,output,cpu=False):
    import settings
    library.validate_asset(asset);exe=settings.blender_exe(required=False)
    if not exe:raise ValueError('Blender unavailable; no turnaround rendered')
    out=Path(output).resolve();
    if out.exists():raise ValueError('Choose unused output directory')
    out.parent.mkdir(parents=True,exist_ok=True);sys.path.insert(0,str(ROOT/'bounce'/'core'));import anim
    with tempfile.TemporaryDirectory(dir=out.parent) as t:
        stage=Path(t)/'work';stage.mkdir();sheet=Image.new('RGB',(1080,520),'#eeeeee');draw=ImageDraw.Draw(sheet);rows=[]
        for i,(name,az) in enumerate((('front',0),('left',90),('back',180),('right',270))):
            S=anim.Scene('visual_asset_turnaround',duration=1/30,set_name='baseplate');actor=S.actor('hero',avatar=asset);S.prepare();bounds=actor.bounds(0);lo,hi=bounds['min'],bounds['max'];center=[(a+b)/2 for a,b in zip(lo,hi)];width=max(hi[0]-lo[0],hi[1]-lo[1]);height=hi[2]-lo[2];dist=max(8,1.25*max(height,width/(270/480))/(2*math.tan(math.radians(24)))+width/2);S.cut(0,tx=center[0],ty=center[1],tz=center[2],dist=dist,az=az,el=0,fov=48);b=S.bake(30);b['cinematic']=config.resolve({'profile':'cinematic',**({'backend':'cycles','device':'cpu'} if cpu else {})});d=stage/name;d.mkdir();f=d/'frames';f.mkdir();write_json_atomic(d/'bake.json',b)
            with (d/'render.log').open('w') as log:run_native([exe,'-b','--python-exit-code','1','--python',str(ROOT/'roblox_adapter/render/blender_render.py'),'--',str(d/'bake.json'),str(f),'--res','270x480','--samples','16','--quality','preview'],cwd=ROOT,stdout=log,stderr=subprocess.STDOUT,check=True)
            frames=list(f.glob('*.png'))
            if len(frames)!=1:raise ValueError('Expected exactly one turnaround frame')
            with Image.open(frames[0]) as im:
                if im.size!=(270,480):raise ValueError('Wrong turnaround frame size')
                sheet.paste(im.convert('RGB'),(i*270,0))
            draw.text((i*270+10,490),f'{name} ({az} deg)',fill='black');rows.append({'view':name,'azimuth':az,'file':str(frames[0].relative_to(stage)),'sha256':digest(frames[0])})
        sheet.save(stage/'turnaround.png');write(stage/'report.json',{'asset':asset,'views':rows,'visual_review':'pending','limits':'Review actual orientation, scale, clothing, contacts and fit; no automatic approval.'});stage.rename(out)
    return out
