"""Asset-space diagnostics and true 2D asset contact sheets (not rendered avatars)."""
from PIL import Image,ImageDraw,ImageOps
import numpy as np
from character_engine import faces,geometry
from .library import asset,validate_asset
from reference_engine.common import read

def inspect(name):
    d=asset(name);m=validate_asset(name);a=read(d/'avatar.json');result={'asset':name,'managed':bool(m),'geometry_parts':len(a['parts']),'components':[],'warnings':[]}
    for g in a['accessories']:
        p=a['parts'][g['part']];b=geometry.bounds(p);v=np.asarray(g['verts']);inside=np.ones(len(v),dtype=bool)
        for i,(lo,hi) in enumerate(b):inside&=(v[:,i]>lo+.025)&(v[:,i]<hi-.025)
        fraction=float(inside.mean());row={'id':g['id'],'name':g['name'],'category':g.get('category','legacy'),'part':g['part'],'vertices':len(v),'inside_attached_body_aabb_fraction':round(fraction,4)};result['components'].append(row)
        if fraction>.12 and g.get('category') in ('clothing','hair','accessory'):result['warnings'].append(f'{g["name"]}: possible rest-pose overlap with attached body (AABB only; visual check required)')
    result['limits']='Rest-pose AABB vertex check only; not a triangle collision or animated clothing test.'
    if a.get('atelier'):
        from .atelier import binding
        result['atelier']=a['atelier'];result['binding']=binding(name);result['diagnostic_geometry']='native_staging_proxy' if result['binding'] else 'native_body'
        if result['binding']:result['warnings'].append('Component fit must be reviewed against evaluated Starter Rig geometry, not these proxy measurements.')
    return result

def sheet(name,out):
    d=asset(name);validate_asset(name);a=read(d/'avatar.json');skin=tuple(round(x*255) for x in a['parts']['Head']['color']);img=Image.new('RGB',(1200,940),'#f3f3f3');dr=ImageDraw.Draw(img);dr.text((25,16),f'{name} | 2D asset inspection (not a 3D render)',fill='black');
    def paste(path,xy,size,label):
        im=Image.open(path).convert('RGBA');im.thumbnail(size);bg=Image.new('RGBA',size,skin+(255,));bg.alpha_composite(im,((size[0]-im.width)//2,(size[1]-im.height)//2));img.paste(bg.convert('RGB'),xy);dr.text((xy[0],xy[1]+size[1]+4),label,fill='black')
    paste(d/'body.png',(25,45),(750,375),'Body UV atlas');paste(d/'face.png',(800,45),(375,375),'Neutral face decal')
    if 'face_design' in a:
        for i,e in enumerate(('happy','sad','angry','fear','shock','cry','smug','sleep','worried','confused')):
            eye,mouth=faces.paths({'emotion':e,'strength':4,'gaze':0,'blink':2 if e=='sleep' else 0,'viseme':'rest'},(a.get('atelier') or {}).get('portrait'));im=Image.alpha_composite(Image.open(d/eye).convert('RGBA'),Image.open(d/mouth).convert('RGBA'));im.thumbnail((210,210));bg=Image.new('RGBA',(210,210),skin+(255,));bg.alpha_composite(im);x=25+(i%5)*232;y=465+(i//5)*235;img.paste(bg.convert('RGB'),(x,y));dr.text((x,y+212),e,fill='black')
    from pathlib import Path
    out=Path(out);out.parent.mkdir(parents=True,exist_ok=True);img.save(out);return out


def preview_assembled(name,out):
    """Three representative rendered views using the production renderer, not the proxy thumbnailer."""
    import tempfile,subprocess
    from pathlib import Path
    from reference_engine.common import ROOT,B,read,write,run
    from reference_engine.runtime import require_story_backend
    from roblox_adapter.rigging.starter_profile import render_report
    from rigging_engine.native_armature import bind
    from roblox_adapter.characters.atelier import binding,implicit,prepare_portraits
    from cinematic_engine import config
    import settings
    validate_asset(name);spec=binding(name)
    if not spec:raise ValueError('Assembled preview requires an Atelier Starter foundation')
    exe=settings.blender_exe(required=False)
    if not exe:raise ValueError('Blender unavailable; no actual character preview rendered')
    out=Path(out).resolve()
    if out.exists():raise ValueError('Choose an unused assembled preview directory')
    out.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.atelier-preview-',dir=out.parent) as td:
        stage=Path(td)/'result';stage.mkdir();frames=stage/'frames';frames.mkdir()
        p=require_story_backend();s=p.anim.Scene('atelier_preview',duration=1,set_name='baseplate');a=s.actor('subject',avatar=name)
        a.facial_keys=[{'at':0,'emotion':'neutral','blink':0},{'at':.33,'emotion':'happy','viseme':'a'},{'at':.66,'emotion':'sad','viseme':'rest'}]
        s.cut(0,tx=0,ty=0,tz=2.7,dist=12,az=0,el=6,fov=48);s.cut(.33,tx=0,ty=0,tz=2.7,dist=12,az=35,el=6,fov=48);s.cut(.66,tx=0,ty=0,tz=2.7,dist=12,az=-35,el=6,fov=48)
        from studio_core.io import write_json_atomic
        bind(s,implicit({'subject':a},{}));data=s.bake(30);data['cinematic']=config.resolve({'profile':'cinematic'});bake=stage/'bake.json';prepare_portraits(data,bake);write_json_atomic(bake,data)
        from blender_runtime import run_managed
        run_managed(ROOT/'roblox_adapter/render/blender_render.py', [bake, frames, '--res', '540x960', '--samples', '16', '--quality', 'preview', '--still-frames', '0,12,24'], project_dir=out.parent, job_id=f'atelier_preview_{name}', executable=exe, cwd=ROOT, log_path=stage/'render.log')
        r=read(stage/'cinematic_render_report.json');render_report(data,r)
        if r.get('still_frames')!=[0,12,24] or r.get('image_dependencies',{}).get('missing')!=[]:raise ValueError('Incomplete assembled preview evidence')
        names=['0001.png','0013.png','0025.png']
        if {p.name for p in frames.iterdir()}!=set(names):raise ValueError('Assembled preview frames incomplete')
        sheet=Image.new('RGB',(810,480))
        for i,f in enumerate(names):
            with Image.open(frames/f) as im:
                if im.size!=(540,960):raise ValueError('Wrong preview frame size')
                sheet.paste(im.convert('RGB').resize((270,480),Image.Resampling.LANCZOS),(270*i,0))
        sheet.save(stage/'preview.png');write(stage/'review.json',{'asset':name,'visual_review':'pending','private_only':True,'frames':[0,12,24]})
        if out.exists():raise ValueError('Preview destination appeared during rendering')
        stage.rename(out)
    return out/'preview.png'
