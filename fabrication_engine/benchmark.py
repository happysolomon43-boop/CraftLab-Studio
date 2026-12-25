"""Reproducible native fabrication diagnostics, independent of production acceptance."""
import os,sys,subprocess,json
from pathlib import Path
from .contracts import require
from reference_engine.common import ROOT,read,write,digest

RECIPES=('contact_console','field_guide','wayfinding_panel')

def _graphics(out):
    from physics_engine import assets
    from . import publication,composition,streaming
    for name in RECIPES:
        asset=name+'_v1';d,m=assets.get(asset)
        e=publication.inspect(asset,True)['evidence'];spec=read(d/'fabrication_recipe.json')
        if name=='contact_console':
            streaming.materialize(d,'display',12,out/'control_art.png')
        else:
            blobs=publication._unpack(d/'fabrication_inputs.zip',e['resource_hashes'])
            im,r=composition.compose(spec['artworks']['face'],spec['resources'],blobs)
            require(r==e['artworks']['face'],'Graphic replay differs')
            (out/(asset+'_art.png')).write_bytes(composition.png(im))

def encode(out):
    import shutil
    ffmpeg=shutil.which('ffmpeg');require(ffmpeg,'FFmpeg required')
    video=out/'native_control.mp4'
    require(not video.exists(),'Choose a fresh encoded benchmark path')
    subprocess.run([ffmpeg,'-nostdin','-v','error','-framerate','24','-i',str(out/'frames/frame_%04d.png'),'-frames:v','24','-c:v','libx264','-pix_fmt','yuv420p','-crf','18','-movflags','+faststart','-an',str(video)],check=True,timeout=120)
    return video

def verify(out):
    from physics_engine import assets
    from . import publication,production
    import cv2,shutil
    out=Path(out).resolve();prior=assets.LIB;assets.LIB=out/'registry'
    try:
        receipt=read(out/'receipt.json');bake=read(out/'bake.json')
        require(receipt['schema']=='studio-native-control-diagnostic/v1' and receipt['production_accepted'] is False,'Not a native diagnostic receipt')
        d,m=assets.get('contact_console_v1')
        require(receipt['asset_revision']==digest(d/'manifest.json'),'Control carrier revision changed')
        require([r['frame'] for r in receipt['rendered']]==list(range(24)),'Incomplete control render')
        for r in receipt['rendered']:
            p=out/r['file'];require(p.resolve().is_relative_to(out) and digest(p)==r['sha256'],'Native frame changed')
        production.verify_bake(bake,receipt['report'])
        gallery=read(out/'gallery_receipt.json')
        require(set(gallery)=={'field_guide_v1','wayfinding_panel_v1'},'Incomplete static native gallery')
        for asset,r in gallery.items():
            folder,m=assets.get(asset);e=publication.inspect(asset)['evidence']
            require(r['revision']==digest(folder/'manifest.json') and r['faces']==len(e['face_surfaces']) and set(r['native_materials'])==set(e['surfaces']),'Static native receipt differs')
            image=out/r['render'];require(image.resolve().is_relative_to(out) and digest(image)==r['sha256'],'Static render changed')
        video=out/'native_control.mp4';probe=shutil.which('ffprobe');require(probe,'FFprobe required')
        meta=json.loads(subprocess.check_output([probe,'-v','error','-count_frames','-show_streams','-of','json',str(video)],text=True,timeout=60))
        streams=meta['streams'];require(len(streams)==1 and streams[0]['codec_type']=='video','Unexpected diagnostic audio or streams')
        stream=streams[0];require((stream['width'],stream['height'],stream['r_frame_rate'],int(stream['nb_read_frames']))==(720,1280,'24/1',24),'Encoded benchmark clock/profile differs')
        cap=cv2.VideoCapture(str(video));count=0
        try:
            while True:
                ok,frame=cap.read()
                if not ok:break
                require(frame.shape[:2]==(1280,720),'Encoded frame size differs');count+=1
        finally:cap.release()
        require(count==24,'Incomplete diagnostic decode')
        return {'schema':'studio-fabrication-diagnostic/v1','native_blender':receipt['blender'],'rendered_frames':24,'size':[720,1280],'fps':24,'video_sha256':digest(video),'controls':receipt['report']['fabricated_interactions'],'mechanism_samples':len(receipt['report']['fabricated_mechanisms'][0]['samples']),'gallery':gallery,'production_accepted':False,'scope':'Native contact/graphics/physical/functional diagnostic; no artistic acceptance or full production gate certification'}
    finally:assets.LIB=prior

def run(output,timeout=1200):
    from physics_engine import assets
    from .publication import publish
    import settings
    from blender_runtime import run_native
    out=Path(output).resolve();require(not out.exists(),'Choose a fresh isolated diagnostic directory');out.mkdir(parents=True)
    exe=settings.blender_exe(required=True);prior=assets.LIB;assets.LIB=out/'registry'
    try:
        for name in RECIPES:publish(ROOT/'examples/fabrication'/(name+'.json'))
        _graphics(out)
    finally:assets.LIB=prior
    for worker in ('native_control_worker.py','native_gallery_worker.py'):
        with (out/(worker+'.log')).open('wb') as log:
            p=run_native([str(exe),'--background','--factory-startup','--disable-autoexec','--threads','6','--python-exit-code','1','--python',str(ROOT/'tests_fabrication'/worker),'--',str(out)],cwd=ROOT,stdout=log,stderr=subprocess.STDOUT,timeout=timeout)
        require(p.returncode==0,'Native diagnostic failed: '+worker)
    encode(out);result=verify(out);write(out/'benchmark.json',result);return result
