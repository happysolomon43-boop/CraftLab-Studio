"""Render representative native frames into separate, evidence-bound inspection artifacts."""
from pathlib import Path
import os
import shutil
import tempfile
from PIL import Image, ImageDraw, ImageOps
from reference_engine.common import ROOT,B,read,write,digest,run
from cinematic_engine import config
from cinematic_engine.preflight import sample_frames
from . import workflow,cache


def render(d,output,quality='preview',budget=12):
    import settings
    d=Path(d).resolve();output=Path(output).resolve()
    if output.exists() or output.is_relative_to(d) or quality not in ('preview','final') or type(budget) is not int or not 3<=budget<=120:raise ValueError('Choose unused output outside the project and valid still settings')
    exe=settings.blender_exe(required=False)
    if not exe:raise ValueError('Blender unavailable; no stills rendered')
    with workflow.lock(d):
        mode=workflow.mode(d);workflow.validate(d)
        if mode=='reference':
            from reference_engine.runtime import load_clip
            from reference_engine.render import signature
            fps,segments,frames_of,build=load_clip(d);ids=[b['shot_id'] for b in read(d/'reference_plan.json')['beats']];base_samples=16 if quality=='preview' else 64
        else:
            import make_video
            story=make_video._story(d);fps,segments,frames_of,build=story.FPS,story.SEGMENTS,story.frames_of,story.build;ids=list(range(len(segments)));base_samples=8 if quality=='preview' else 24;signature=workflow.script_signature
        initial=signature(d);identity=cache.renderer_identity(exe)
        res=config.production_resolution(config.load(d/'cinematic.json'),quality)
        if len(segments)*budget>2400:raise ValueError('Reduce still budget or partition production (2400 frame maximum)')
        output.parent.mkdir(parents=True,exist_ok=True)
        with tempfile.TemporaryDirectory(prefix='.still-preflight-',dir=output.parent) as tmp:
            tmp=Path(tmp);work=tmp/'result';work.mkdir();rows=[]
            for i,(_,t0,t1,*_) in enumerate(segments):
                a,z=frames_of(t0,t1);data=build(i).bake(fps)
                if len(data['frames'])!=z-a:raise ValueError('Preflight bake clock mismatch')
                data['cinematic']=config.load(d/'cinematic.json',ids[i]);sample=sample_frames(data,budget);sd=work/f'segment_{i:04d}';sd.mkdir();bake=sd/'bake.json'
                from character_engine.atelier import prepare_portraits
                prepare_portraits(data,bake);write(bake,data)
                frames=sd/'frames';frames.mkdir();indices=[x['frame'] for x in sample['frames']]
                cmd=[exe,'-b','--disable-autoexec','--python-exit-code','1','--python',B/'render/blender_render.py','--',bake,frames,'--res',res,'--samples',base_samples,'--quality',quality,'--still-frames',','.join(map(str,indices))]
                if mode!='reference':cmd+=['--blur','0']
                with (sd/'render.log').open('wb') as log:run(cmd,cwd=ROOT,stdout=log,stderr=__import__('subprocess').STDOUT)
                rp=sd/'cinematic_render_report.json';r=read(rp);size=list(map(int,res.split('x')));job=config.plan(data['cinematic'],quality,base_samples,.5 if mode=='reference' else 0.)
                if r.get('still_frames')!=indices or r.get('resolution')!=size or r.get('fps')!=fps or r.get('quality')!=quality or r.get('backend')!=job['backend'] or r.get('samples')!=job['samples'] or r.get('profile')!=data['cinematic']['profile'] or r.get('image_dependencies',{}).get('missing')!=[]:raise ValueError('Incomplete or inconsistent still renderer evidence')
                from rigging_engine.starter_profile import render_report
                render_report(data,r)
                from director_engine.creative.requirements import verify_render
                verify_render(data,r)
                expected={f'{j+1:04d}.png' for j in indices}
                if {p.name for p in frames.iterdir()}!=expected:raise ValueError('Still frame set differs from requested frames')
                cols=min(4,len(indices));thumbw=150;thumbh=267;sheet=Image.new('RGB',(cols*thumbw,((len(indices)+cols-1)//cols)*(thumbh+24)),(25,25,25));draw=ImageDraw.Draw(sheet)
                for k,(j,row) in enumerate(zip(indices,sample['frames'])):
                    f=frames/f'{j+1:04d}.png'
                    with Image.open(f) as im:
                        if im.size!=tuple(size):raise ValueError('Wrong still resolution')
                        thumb=ImageOps.contain(im.convert('RGB'),(thumbw,thumbh));x=(k%cols)*thumbw;y=(k//cols)*(thumbh+24);sheet.paste(thumb,(x,y));draw.text((x+4,y+thumbh+3),f'Frame {a+j}',fill='white')
                    row.update(global_frame=a+j,path=f.relative_to(work).as_posix(),sha256=digest(f))
                sheet.save(sd/'contact_sheet.jpg',quality=92)
                rows.append({'segment':ids[i],**sample,'bake_sha256':digest(bake),'renderer_report_sha256':digest(rp),'sheet':(sd/'contact_sheet.jpg').relative_to(work).as_posix(),'sheet_sha256':digest(sd/'contact_sheet.jpg')})
            if signature(d)!=initial or cache.renderer_identity(exe)!=identity:raise ValueError('Production inputs changed during still rendering')
            report={'schema':'native-still-preflight/v1','quality':quality,'fps':fps,'resolution':res,'source_signature':initial,'renderer':identity,'segments':rows,'requires_review':True,'limits':'Sampled stills are pre-post-processing native imagery; no motion or final visual acceptance.'};write(work/'report.json',report)
            if output.exists():raise ValueError('Still output appeared during render')
            work.rename(output)
    return report
