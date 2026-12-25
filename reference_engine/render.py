"""Frame-accurate render orchestration and verified, lossless soundtrack reuse."""
import concurrent.futures
import os
import shutil
import subprocess
from pathlib import Path
from .common import *
from .runtime import load_clip,town
from .validate import validate,require
from cinematic_engine import config as cine_config
from cinematic_engine.post import vignette
from production_engine import cache

def audio_stream(info): return next((s for s in info['streams'] if s['codec_type']=='audio'),None)
def video_stream(info): return next(s for s in info['streams'] if s['codec_type']=='video' and not s.get('disposition',{}).get('attached_pic'))
def stream_start(stream): return float(stream.get('start_time') or 0)
def audio_hash(path):
    return run(['ffmpeg','-v','error','-i',path,'-map','0:a:0','-c:a','pcm_s32le','-f','hash','-hash','sha256','-'],capture_output=True,text=True).stdout.strip()

def mux(silent,source,out):
    silent,source,out=map(Path,(silent,source,out)); src=probe(source); base=probe(silent)
    audio=audio_stream(src); v=video_stream(src); newv=video_stream(base)
    temp=out.with_name(out.stem+'.partial'+out.suffix)
    try:
        if audio:
            offset=float(src['format'].get('start_time') or 0)-stream_start(v)
            run(['ffmpeg','-v','error','-y','-i',silent,'-itsoffset',f'{offset:.9f}','-i',source,'-map','0:v:0','-map','1:a:0','-c','copy','-movflags','+faststart',temp])
        else:
            run(['ffmpeg','-v','error','-y','-i',silent,'-map','0:v:0','-c','copy','-movflags','+faststart',temp])
        info=probe(temp); av=video_stream(info); aa=audio_stream(info)
        require(abs(float(av.get('duration') or 0)-float(newv.get('duration') or 0))<=1/FPS+1e-6,'Video duration changed during mux')
        report={'audio_present':bool(audio),'audio_mode':'stream-copy' if audio else 'no-source-audio','audio_hash':None,'offset_error_seconds':None}
        if audio:
            require(aa is not None,'Audio missing from output')
            require(audio['codec_name']==aa['codec_name'] and audio.get('sample_rate')==aa.get('sample_rate') and audio.get('channels')==aa.get('channels'),'Audio encoding changed')
            old,new=audio_hash(source),audio_hash(temp)
            require(old==new,'Decoded audio samples changed; output rejected')
            delta=abs((stream_start(audio)-stream_start(v))-(stream_start(aa)-stream_start(av)))
            require(delta<=1/FPS+1e-6,f'Audio start offset changed by {delta:.6f}s; output rejected')
            report.update(audio_hash=old,offset_error_seconds=delta)
        else: require(aa is None,'Unexpected audio in output')
        temp.replace(out); return report
    finally: temp.unlink(missing_ok=True)

def signature(d):
    p=read(d/'reference_plan.json'); files=[d/'reference_plan.json',d/'reference.json',d/'cinematic.json',d/'production_review.json',d/'production_evidence/evidence.json',d/'creative_direction.json',d/'editorial_policy.json']
    files.extend(f for f in (d/'editorial_media').rglob('*') if f.is_file())
    files.extend(sorted((ROOT/'cinematic_engine').glob('*.py'))); files.extend(sorted((ROOT/'character_engine').glob('*.py'))); files.extend(sorted((ROOT/'motion_engine').glob('*.py')))
    files.extend(sorted((ROOT/'physics_engine').glob('*.py')))
    from physics_engine.assets import get as get_premium_asset
    from bounce.core.propinfo import PROPS
    for beat in p['beats']:
        for prop in beat.get('props',[]):
            if prop.get('prop') and prop['prop'] not in PROPS:
                asset_dir,_=get_premium_asset(prop['prop']);files.extend(sorted(asset_dir.iterdir()))
        for entry in beat.get('physics',{}).get('assets',[]):
            asset_dir, _ = get_premium_asset(entry['asset']); files.extend(sorted(asset_dir.iterdir()))
    for shot in read(d/'reference.json')['shots']:
        files.extend(d/e['path'] for e in shot['evidence'])
    for beat in p['beats']:
        cine=cine_config.load(d/'cinematic.json',beat['shot_id'])
        if cine['lighting']['hdri']: files.append(cine_config.asset_path(cine['lighting']['hdri']))
        for rule in cine['materials']['rules']:
            for k in ('normal','roughness_map'):
                if k in rule: files.append(cine_config.asset_path(rule[k]))
    for name in sorted(set(p['cast'].values()) | {a for c in p['characters'].values() for a in c.get('wardrobe',{}).values()}): files.extend(sorted((ROOT/'assets'/'avatars_classic'/name).rglob('*')))
    files.extend(sorted((B/'render'/'setlib').glob('*.*')))
    files.extend(sorted(f for root in (B/'core',B/'moves',B/'camera',B/'render',ROOT/'reference_engine',ROOT/'blender') for f in root.glob('*.py')))
    files.extend([B/'tools'/'plan_story.py',ROOT/'settings.py',ROOT/'recreate_video.py']); h=hashlib.sha256()
    for f in files:
        if f.is_file(): h.update(str(f.relative_to(ROOT) if f.is_relative_to(ROOT) else f.name).encode()); h.update(digest(f).encode())
    h.update(cache.shared_signature(p).encode())
    return h.hexdigest()

def approve(d,review,expected_sha256=None):
    from production_engine.workflow import approve as submit_review
    if expected_sha256 is not None:require(digest(Path(d)/'preview.mp4')==expected_sha256,'Preview changed')
    return submit_review(d,review)


def render(d,quality='preview',jobs=1,resume=False):
    from production_engine.workflow import render as produce
    return produce(d,quality,jobs,resume)


def _render_native(d,quality,jobs=1,resume=False,*,_token=None):
    import settings
    from production_engine.acceptance import require_worker
    require_worker(d,quality,_token)
    from PIL import Image, ImageDraw, ImageOps
    d=Path(d); m=read(d/'reference.json'); p=read(d/'reference_plan.json'); validate(d); sig=signature(d)
    blender=settings.blender_exe(required=False); require(blender is not None,'Blender is not installed/configured; see REFERENCE_README.md')
    require(type(jobs) is int and 1<=jobs<=8,'jobs must be 1..8')
    require(quality in ('preview','final'),'Invalid quality')
    renderer=cache.renderer_identity(blender) if resume else None
    shared=cache.shared_signature(read(d/'reference_plan.json')) if resume else None
    (d/f'{quality}_manifest.json').unlink(missing_ok=True)
    fps,segs,frames_of,build=load_clip(d); native=town(); res,samples=('720x1280',16) if quality=='preview' else ('1080x1920',64)
    res=cine_config.production_resolution(cine_config.load(d/'cinematic.json'),quality)
    out=d/quality; out.mkdir(exist_ok=True); all_frames=out/'frames'; all_frames.mkdir(exist_ok=True); tasks=[]
    for i,(_,t0,t1,_,_) in enumerate(segs):
        a,z=frames_of(t0,t1); sd=out/f'shot_{i+1:03d}'; sd.mkdir(exist_ok=True)
        data=build(i).bake(fps); data['cinematic']=cine_config.load(d/'cinematic.json',p['beats'][i]['shot_id']); require(len(data['frames'])==z-a,'Bake frame count mismatch')
        native.anim.save(data,str(sd/'bake.json')); tasks.append((sd,a,z))
    def render_one(task):
        sd,a,z=task; frames=sd/'frames'; frames.mkdir(exist_ok=True)
        key=cache.shot_key(shared+cache.fingerprint(cache.cinematic_inputs(cine_config.resolve(read(sd/'bake.json').get('cinematic')))),sd/'bake.json',quality,res,samples,renderer) if resume else None
        reused=bool(resume and cache.reusable(sd,key,z-a))
        if not reused:
            (sd/'checkpoint.json').unlink(missing_ok=True)
            (sd/'cinematic_render_report.json').unlink(missing_ok=True)
            for f in frames.glob('*.png'): f.unlink()
            env=dict(os.environ); env.pop('PAINTED',None)
            with (sd/'render.log').open('w',encoding='utf8') as log:
                from blender_runtime import run_native
                run_native([blender,'-b','--disable-autoexec','--python-exit-code','1','--python',B/'render'/'blender_render.py','--',sd/'bake.json',frames,'--res',res,'--samples',samples,'--quality',quality],cwd=ROOT,env=env,stdout=log,stderr=subprocess.STDOUT,check=True)
        report=read(sd/'cinematic_render_report.json')
        baked=read(sd/'bake.json')
        from character_engine.facial_animation import verify_render
        verify_render(baked,report)
        cfg=cine_config.resolve(baked.get('cinematic')); job=cine_config.plan(cfg,quality,samples,.5)
        require(report.get('profile')==cfg['profile'] and report.get('backend')==job['backend'] and report.get('samples')==job['samples'] and report.get('resolution')==list(map(int,res.split('x'))) and report.get('fps')==fps and report.get('quality')==quality, f'{sd.name}: renderer report does not match requested configuration')
        if baked.get('physics'):
            from physics_engine.effects import WEATHER,BURSTS,VOLUMES
            e=baked['physics']['effects'];pr=report.get('physics',{})
            require(pr.get('effects')==len(e) and pr.get('particle_layers')==sum(x['kind'] in set(WEATHER)|BURSTS|{'raincloud'} for x in e) and pr.get('volume_layers')==sum(x['kind'] in VOLUMES for x in e) and pr.get('flash_lights')==sum(x['kind']=='lightning' for x in e) and len(pr.get('secondary_objects',[]))==len(baked['physics']['secondary']) and pr.get('bake')==baked['physics_report'],f'{sd.name}: physics renderer report missing or mismatched')
        from director_engine.creative.requirements import verify_render
        verify_render(baked,report)
        actual=sorted(frames.glob('*.png'),key=lambda f:int(f.stem))
        if baked.get('articulated'): require(report.get('articulated')==sorted(baked['articulated']),f'{sd.name}: articulated renderer report missing')
        from rigging_engine.starter_profile import render_report
        render_report(baked,report)
        if baked.get('physics',{}).get('cloth'): require(len(report.get('physics',{}).get('cloth_objects',[]))==len(baked['physics']['cloth']),f'{sd.name}: cloth renderer report missing')
        if baked.get('physics',{}).get('mesh_caches'): require(report.get('physics',{}).get('mesh_cache_objects')==[c['name'] for c in baked['physics']['mesh_caches']],f'{sd.name}: simulation cache renderer report missing')
        require([int(f.stem) for f in actual]==list(range(1,z-a+1)),f'{sd.name}: incomplete Blender frame sequence; see render.log')
        for i,f in enumerate(actual):
            with Image.open(f) as im: require(im.size==tuple(map(int,res.split('x'))),f'{f}: wrong resolution'); im.verify()
            dest=all_frames/f'{a+i+1:08d}.png'; shutil.copyfile(f,dest); vignette(dest,report.get('vignette',0.))
        if resume and not reused: cache.seal(sd,key,z-a)
        print(f'{sd.name}: {len(actual)} frames '+('reused' if reused else 'complete'),flush=True)
        return reused
    for f in all_frames.glob('*.png'): f.unlink()
    with concurrent.futures.ThreadPoolExecutor(max_workers=jobs) as ex: reused=list(ex.map(render_one,tasks))
    require(len(list(all_frames.glob('*.png')))==m['total_frames'],'Joined sequence incomplete')
    for b,r in zip(p['beats'],m['shots']):
        mode=b.get('transition_policy')
        if mode not in ('fade_black','fade_white'): continue
        tr=r['source'].get('transition') or {}; length=max(2,round(tr.get('duration',.2)*FPS)); n=b['start_frame']; color='black' if mode=='fade_black' else 'white'
        for k in range(max(0,n-length//2),min(m['total_frames'],n+length//2)):
            f=all_frames/f'{k+1:08d}.png'; im=Image.open(f).convert('RGB'); alpha=max(0,1-abs(k-n)/max(1,length/2)); Image.blend(im,Image.new('RGB',im.size,color),alpha).save(f)
    if p.get('captions'):
        import post
        post.captions(str(all_frames),dict(fps=fps,captions=p['captions'],effects=[]))
    silent=out/'silent.mp4'; run(['ffmpeg','-v','error','-y','-framerate',fps,'-i',all_frames/'%08d.png','-frames:v',m['total_frames'],'-c:v','libx264','-pix_fmt','yuv420p','-crf','16' if quality=='final' else '20','-preset','medium',silent])
    filename=d/('preview.mp4' if quality=='preview' else 'out.mp4'); candidate=out/'candidate.mp4'; audio=mux(silent,d/m['reference'],candidate)
    editorial=None
    if (d/'creative_direction.json').is_file():
        from director_engine.creative.atelier import verify as verify_creative
        from director_engine.creative.editorial import finish
        creative=verify_creative(d);editorial=finish(candidate,creative['clock'],creative['transitions'],quality,d)
    video=video_stream(probe(candidate)); require(int(video.get('nb_frames') or 0)==m['total_frames'],'Encoded frame count mismatch'); require([video['width'],video['height']]==list(map(int,res.split('x'))),'Encoded size mismatch')
    edited_frames={}
    if editorial:
        import cv2
        wanted={min(b['end_frame']-1,max(b['start_frame'],round(e['seconds']*fps))) for b,r in zip(p['beats'],m['shots']) for e in r['evidence']}
        cap=cv2.VideoCapture(str(candidate));index=0
        try:
            while wanted:
                ok,im=cap.read();require(ok,'Cannot decode edited reference comparison frame')
                if index in wanted:
                    edited_frames[index]=ImageOps.contain(Image.fromarray(cv2.cvtColor(im,cv2.COLOR_BGR2RGB)),(240,426))
                    wanted.remove(index)
                index+=1
        finally:cap.release()
    for b,r in zip(p['beats'],m['shots']):
        refs=r['evidence']; w,h=240,426; canvas=Image.new('RGB',(w*len(refs),2*h+44),'#101620'); draw=ImageDraw.Draw(canvas)
        for i,e in enumerate(refs):
            k=min(b['end_frame']-1,max(b['start_frame'],round(e['seconds']*fps))); ref=Image.open(d/e['path']).convert('RGB'); actual=edited_frames[k] if editorial else Image.open(all_frames/f'{k+1:08d}.png').convert('RGB')
            canvas.paste(ImageOps.contain(ref,(w,h)),(i*w,20)); canvas.paste(ImageOps.contain(actual,(w,h)),(i*w,h+42)); draw.text((i*w+4,4),f'REF {e["seconds"]:.3f}s',fill='white'); draw.text((i*w+4,h+25),f'RENDER f{k}',fill='white')
        canvas.save(out/f'{b["shot_id"]}_comparison.jpg',quality=92)
    require(signature(d)==sig and digest(d/m['reference'])==m['sha256'],'Production inputs changed during render; candidate rejected')
    reports=[read(sd/'cinematic_render_report.json') for sd,_,_ in tasks]
    from director_engine.creative.render_evidence import verify_receipts
    receipt=verify_receipts(p,reports)
    candidate.replace(filename)
    write(d/f'{quality}_manifest.json',dict(signature=sig,output_sha256=digest(filename),quality=quality,reused_shots=sum(reused),cinematic_reports=reports,**({'feature_receipt_sha256':receipt} if receipt else {}),frames=m['total_frames'],fps=fps,resolution=res,audio=audio,visual_review='pending',**({'editorial':editorial} if editorial else {})))
    print(f'{quality} complete: {filename}; comparison sheets ready. Visual quality is not certified until inspected.'); return filename
