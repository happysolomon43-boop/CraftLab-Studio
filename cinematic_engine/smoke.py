"""Real Blender acceptance harness: native actors, camera, lighting, materials, and both backends."""
import json, subprocess, sys, shutil
from pathlib import Path
from . import config

def run_smoke(out,profiles=('standard','cinematic','ultra'),cpu=False):
    import settings
    from PIL import Image
    from .post import vignette
    root=config.ROOT; out=Path(out).resolve(); out.mkdir(parents=True,exist_ok=True)
    blender=settings.blender_exe(required=False)
    if not blender: raise RuntimeError('Blender not found. Install Blender 5.x or configure BLENDER; no render tests were run.')
    sys.path.insert(0,str(root/'bounce'/'core')); import anim
    summary=[]
    for profile in profiles:
        for quality in ('preview','final'):
            folder=out/f'{profile}_{quality}'; folder.mkdir(exist_ok=True); fdir=folder/'frames'; fdir.mkdir(exist_ok=True)
            for f in fdir.glob('*.png'): f.unlink()
            scene=anim.Scene('cinematic_smoke',duration=.25,set_name='baseplate'); scene.actor('hero',avatar='ben',x=0,y=0,yaw=0)
            c=scene.cut(0,tx=0,ty=0,tz=3.8,dist=16,az=0,el=4,roll=0,fov=44,sx=0,sy=0); c.key(.2,dist=15,az=5,ease='linear')
            scene.props.extend([dict(kind='box',name='cine_glass',material_name='cine_glass',pos=(-3,0,0),size=(1.5,1,4),color='#b4d7eb'),dict(kind='box',name='cine_water',material_name='cine_water',pos=(3,0,0),size=(3,3,.2),color='#4bbfd9')])
            data=scene.bake(24); overrides={'profile':profile}
            if profile!='standard': overrides.update(preview_samples=8,final_samples=8,lighting={'rig':'portrait','volume_density':.005,'volume_bounds':{'center':[0,0,3],'size':[16,16,8]}},camera={'focus_mode':'actor','focus_actor':'hero','aperture':4.,'smooth_frames':2,'frame_subjects':['hero']},materials={'rules':[{'match':'cine_glass*','kind':'glass'},{'match':'cine_water*','kind':'water'}]})
            if cpu: overrides.update(backend='cycles',device='cpu')
            data['cinematic']=config.resolve(overrides); bake=folder/'bake.json'; anim.save(data,str(bake))
            cmd=[blender,'-b','--python-exit-code','1','--python',str(root/'bounce'/'render'/'blender_render.py'),'--',str(bake),str(fdir),'--res','180x320','--samples','8','--quality',quality,'--frames','1-2']
            with (folder/'render.log').open('w',encoding='utf8') as log: subprocess.run(cmd,cwd=root,stdout=log,stderr=subprocess.STDOUT,check=True)
            report=json.loads((folder/'cinematic_render_report.json').read_text()); files=sorted(fdir.glob('*.png'))
            if [int(f.stem) for f in files]!=[1,2]: raise RuntimeError(f'{folder}: unexpected frame sequence')
            for f in files:
                with Image.open(f) as image:
                    if image.size!=(180,320): raise RuntimeError('Unexpected render dimensions')
                    image.verify()
                vignette(f,report.get('vignette',0))
            if profile!='standard' and not {'glass','water'}<=set(x['kind'] for x in report['materials']): raise RuntimeError('Expected material rules did not match')
            summary.append(dict(profile=profile,quality=quality,frames=2,report=report,visual_review='pending'))
            print(f'{profile} {quality}: rendered two frames; inspect {folder}',flush=True)
    (out/'smoke_report.json').write_text(json.dumps(summary,indent=2)); return summary
