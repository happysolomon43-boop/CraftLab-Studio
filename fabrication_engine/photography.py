"""Author in-world photographs using registered cast and the native renderer.
A photograph is a rendered illustration, never source documentary evidence.
Publication is immutable and retains the exact recipe, cast/set revisions and render evidence.
"""
import math
import os
from contextvars import ContextVar
import shutil
import subprocess
from blender_runtime import run_native
import sys
import tempfile
from pathlib import Path
from reference_engine.common import ROOT,B,read,write,digest
from .contracts import *

LIB=ROOT/'assets'/'fabricated_photographs'
SCHEMA='studio-photograph/v1'
FILES={'recipe.json','image.png','render_report.json','bake.json'}
_CHECKING=ContextVar('photograph_dependency_stack',default=())


def spec(raw):
    fields(raw,('schema','asset','logical_id','revision','license','author','source','cast','set','camera','resolution'),('cinematic',),'photograph recipe')
    require(raw['schema']==SCHEMA,'Unsupported photograph recipe');logical=identifier(raw['logical_id']);rev=integer(raw['revision'],1,999999,'revision');require(identifier(raw['asset'])==f'{logical}_v{rev}','Use logical_id_vN photograph name')
    for key in ('license','author','source'):text(raw[key],key,1024)
    identifier(raw['set']);w,h=size(raw['resolution']);require(128<=min(w,h) and w*h<=4_194_304,'Photograph resolution exceeds still budget')
    cast=raw['cast'];require(isinstance(cast,dict) and 1<=len(cast)<=32,'Photograph requires 1–32 registered actors')
    for name,row in cast.items():
        identifier(name);fields(row,('identity','place'),('wardrobe','pose','facial'),'photograph actor');identifier(row['identity']);vector(row['place'],3,-360,360,'actor place')
        if 'wardrobe' in row:identifier(row['wardrobe'])
        pose=row.get('pose',{});require(isinstance(pose,dict) and len(pose)<=32,'Invalid still pose')
        for channel,value in pose.items():
            text(channel,'pose channel',64);number(value,0 if channel=='root.ground' else -180,1 if channel=='root.ground' else 180,'pose channel value')
        require(isinstance(row.get('facial',{}),dict) and 'at' not in row.get('facial',{}),'Facial still state cannot set its own clock')
    cam=fields(raw['camera'],('tx','ty','tz','dist','az','el','fov'),label='photograph camera')
    for k in ('tx','ty','tz'):number(cam[k],-360,360,'camera target')
    for k,lo,hi in [('dist',.5,500),('az',-360,360),('el',-80,80),('fov',15,100)]:number(cam[k],lo,hi,'camera '+k)
    from cinematic_engine.config import resolve
    cfg=resolve(raw.get('cinematic',{'profile':'cinematic','motion_blur':0}))
    require(not cfg['lighting']['hdri'] and not any('normal' in r or 'roughness_map' in r for r in cfg['materials']['rules']),'Photograph external material paths must first be published in the set or prop')
    require(cfg['motion_blur'] in (None,0),'Still photography does not use motion blur')
    return raw


def source_dependencies(raw,host=False):
    from director_engine.creative.requirements import revision
    from studio_core.types import token
    def character_revision(name):
        d=ROOT/'assets'/'avatars_classic'/identifier(name)
        require((d/'avatar.json').is_file() and not d.is_symlink(),'Missing photograph character')
        files={str(p.relative_to(d)):digest(p) for p in sorted(d.rglob('*')) if p.is_file()}
        if host:
            from character_engine.library import validate_asset
            validate_asset(name)
        return token(files)
    from character_engine.atelier import binding
    roles={}
    for name,row in sorted(raw['cast'].items()):
        base=row['identity'];avatar=row.get('wardrobe',base)
        if avatar!=base:
            # A wardrobe variant must be a managed identity, never a random stock actor.
            if host:
                from character_engine.library import consistent
                consistent(base,avatar)
            root=ROOT/'assets'/'avatars_classic';a=read(root/base/'character_manifest.json');b=read(root/avatar/'character_manifest.json')
            require(a['identity_hash']==b['identity_hash'] and a['identity_asset']==b['identity_asset'],'Photograph wardrobe identity mismatch')
        item={'identity':base,'identity_revision':character_revision(base),'avatar':avatar,'avatar_revision':character_revision(avatar)}
        foundation=binding(avatar)
        if foundation:item['foundation']=foundation['files']
        roles[name]=item
    return {'cast':roles,'set':raw['set'],'set_revision':revision('set',raw['set'])['revision']}


def build(raw):
    raw=spec(raw);deps=source_dependencies(raw,host=True)
    # Use the exact native Scene/Actor contracts and the normal Atelier bridge.
    sys.path.insert(0,str(B/'core')) if str(B/'core') not in sys.path else None
    import anim
    from character_engine.faces import validate_keys
    from character_engine.atelier import implicit
    from rigging_engine.native_armature import bind
    from rigging_engine.starter_profile import enable_faces
    from cinematic_engine.config import resolve
    scene=anim.Scene('photograph_'+raw['asset'],duration=1/24,set_name=raw['set']);actors={}
    for name,row in sorted(raw['cast'].items()):
        x,y,yaw=row['place'];a=scene.actor(name,avatar=deps['cast'][name]['avatar'],x=x,y=y,yaw=yaw);actors[name]=a
        pose=row.get('pose',{});require(set(pose)<=set(anim.ALL)-{'root.x','root.y','root.yaw'},'Unsupported still pose channel')
        for k in pose:a.spring[k]=None
        if pose:a.key(0,pose)
    art=implicit(actors,{})
    if art:enable_faces(actors,art)
    for name,row in raw['cast'].items():
        if 'facial' in row:
            a=actors[name];keys=[{'at':0,**row['facial']}];validate_keys(keys,scene.duration,(a.atelier or {}).get('portrait'));a.facial_keys=keys
    if art:bind(scene,art)
    scene.cut(0,**raw['camera']);data=scene.bake(24);require(len(data['frames'])==1,'Photograph must bake exactly one frame')
    data['cinematic']=resolve({**raw.get('cinematic',{'profile':'cinematic'}),'motion_blur':0});data['photograph_recipe']=raw;data['photograph_dependencies']=deps
    return data,deps


def inspect_recipe(path):
    raw=read(path);data,deps=build(raw)
    return {'asset':raw['asset'],'dependencies':deps,'resolution':raw['resolution'],'baked_frames':len(data['frames']),'published':False,'rendered':False}


def validate_report(raw,deps,data,report):
    from blender_runtime import MINIMUM
    # Renderer proves it saw the registered identities, not visual quality.
    require(report.get('photograph_dependencies')==deps,'Photograph renderer did not confirm source identity dependencies')
    require(report.get('resolution')==raw['resolution'] and report.get('still_frames')==[0] and report.get('image_dependencies',{}).get('missing')==[],'Photograph render evidence mismatch')
    version=report.get('blender_runtime',{}).get('version',[]);require(isinstance(version,list) and tuple(version)>=tuple(MINIMUM),'Photograph needs the supported Blender runtime')
    from character_engine.facial_animation import verify_render
    verify_render(data,report)
    from rigging_engine.starter_profile import render_report
    render_report(data,report)


def _world_camera(cam, width, height):
    """The recipe's orbit camera (``tx ty tz dist az el fov``) as a metric look-at camera.

    ``fov`` covers the longer image side, as in the recipe's own renderer.
    """
    az, el = math.radians(cam['az']), math.radians(cam['el'])
    target = [float(cam[k]) for k in ('tx', 'ty', 'tz')]
    reach = float(cam['dist'])
    position = [target[0] - reach * math.sin(az) * math.cos(el),
                target[1] + reach * math.cos(az) * math.cos(el),
                target[2] + reach * math.sin(el)]
    half = math.tan(math.radians(cam['fov']) / 2)
    short = min(width, height) / max(width, height)
    narrow = math.degrees(2 * math.atan(half * short))
    wide = float(cam['fov'])
    return {'position_m': position, 'target_m': target,
            'fov_h_deg': wide if width >= height else narrow, 'fov_v_deg': narrow if width >= height else wide}


def compile_photo_revision(raw, work):
    """Compile a 1-frame scene revision via scene_compiler.py (no raw bake.json bypass)."""
    from production_engine.runtime import scene_compiler
    w, h = raw['resolution']
    cam_id = f'CAM_PHOTO_{raw["asset"]}'
    world = None
    if raw.get('set'):
        from production_engine import world_library
        from world_engine import shot_world
        require(world_library.resolve_world(raw['set']) is not None,
                f"Photograph sets are published worlds; {raw['set']} is not one")
        world = shot_world.expand({'asset_id': raw['set'], 'camera': _world_camera(raw['camera'], w, h)})
    revision = scene_compiler.compile_scene_revision(
        work,
        f'photo_{raw["asset"]}',
        tier='production_native',
        fps='24/1',
        format_spec=f'{w}x{h}',
        frame_range=[0, 1],
        masters=[],
        world=world,
        cameras=[{'id': cam_id, 'kind': 'production', 'track_ref': None, 'active': True}],
        render_settings={
            'engine': 'CYCLES',
            'samples': 64,
            'denoiser': 'NONE',
            'chunk_frames': 1,
            'allow_cpu_fallback': False,
        },
        out_path=work / 'scene_revision.json',
    )
    return revision


def publish(path):
    import settings
    from PIL import Image
    from production_engine.runtime import native_scene_blender
    from production_engine.workspace import reservation
    raw=spec(read(path));data,deps=build(raw);exe=settings.blender_exe(required=True)
    LIB.mkdir(parents=True,exist_ok=True);dest=LIB/raw['asset'];require(not dest.exists(),'Photograph already exists; choose a new immutable revision')
    with tempfile.TemporaryDirectory(prefix='.photograph-',dir=LIB) as tmp:
        work=Path(tmp);stage=work/'publication';stage.mkdir();frames=work/'frames';frames.mkdir()
        revision=compile_photo_revision(raw,work)
        build_receipt=native_scene_blender.build_scene(work,revision,executable=exe)
        render_result=native_scene_blender.render_scene(
            work,
            revision,
            build_receipt['blend_path'],
            out_dir=frames,
            frame_range=[0,1],
            executable=exe,
        )
        receipt=render_result['receipt']
        written=list(receipt.get('frames_written') or [])
        require(len(written)==1,'Expected one native photograph frame')
        image=Path(written[0])
        if not image.is_absolute():image=frames/image.name
        require(image.is_file() and list(frames.iterdir())==[image],'Expected one native photograph frame')
        from blender_runtime import probe_blender
        bl_info=probe_blender(exe)
        report={
            **receipt,
            'scene_revision_sha256':revision.to_dict().get('revision_sha256'),
            'photograph_dependencies':deps,
            'resolution':raw['resolution'],
            'still_frames':[0],
            'image_dependencies':receipt.get('image_dependencies',{'missing':[]}),
            'blender_runtime':receipt.get('blender_runtime') or {'version':list(bl_info['version']),'executable':str(bl_info['executable'])},
        }
        validate_report(raw,deps,data,report)
        require(source_dependencies(raw)==deps,'Photograph dependencies changed during rendering')
        with Image.open(image) as im:require(list(im.size)==raw['resolution'] and im.format=='PNG','Photograph image differs from recipe');im.verify()
        from studio_core.io import write_json_atomic
        shutil.copyfile(image,stage/'image.png');write(stage/'recipe.json',raw);write_json_atomic(stage/'bake.json',data);write(stage/'render_report.json',report)
        manifest={'schema':SCHEMA,'asset':raw['asset'],'license':raw['license'],'author':raw['author'],'source':raw['source'],'dependencies':deps,'resolution':raw['resolution'],'files':{n:digest(stage/n) for n in sorted(FILES)},'origin':'native_rendered_illustration','visual_review':'pending'}
        write(stage/'manifest.json',manifest);_check(stage,raw['asset'])
        with reservation(LIB/('.'+raw['asset']+'.photo_lock')):
            require(not dest.exists(),'Photograph already exists');os.rename(stage,dest)
    return inspect(raw['asset'])


def _check(d,name):
    m=read(d/'manifest.json');require(m['schema']==SCHEMA and m['asset']==name and m['origin']=='native_rendered_illustration' and m['visual_review']=='pending','Invalid photograph manifest')
    require({p.name for p in d.iterdir()}==FILES|{'manifest.json'} and all(p.is_file() and not p.is_symlink() for p in d.iterdir()),'Unexpected photograph files')
    require(m['files']=={n:digest(d/n) for n in sorted(FILES)},'Photograph files changed')
    raw=spec(read(d/'recipe.json'));require(raw['asset']==name and all(raw[k]==m[k] for k in ('license','author','source','resolution')),'Photograph recipe/manifest mismatch')
    require(source_dependencies(raw)==m['dependencies'],'Photograph source identity or set revision is stale')
    data=read(d/'bake.json');require(data['photograph_recipe']==raw and data['photograph_dependencies']==m['dependencies'],'Photograph native bake mismatch');validate_report(raw,m['dependencies'],data,read(d/'render_report.json'))
    return m


def get(name):
    d=LIB/identifier(name);require(d.is_dir() and not d.is_symlink(),'Missing registered photograph')
    stack=_CHECKING.get();require(name not in stack and len(stack)<16,'Cyclic or excessively deep photograph dependencies');mark=_CHECKING.set((*stack,name))
    try:return d,_check(d,name)
    finally:_CHECKING.reset(mark)


def inspect(name):
    d,m=get(name);return {'asset':name,'revision':digest(d/'manifest.json'),'image_sha256':m['files']['image.png'],'resolution':m['resolution'],'dependencies':m['dependencies'],'license':m['license'],'author':m['author'],'source':m['source'],'origin':m['origin'],'visual_review':'pending','published':True}


def resource(row):
    d,m=get(row['photograph']);rev=digest(d/'manifest.json');require(row['revision']==rev,'Photograph revision mismatch')
    require(all(row[k]==m[k] for k in ('license','author','source')),'Photograph rights declaration differs from publication');return d/'image.png',{'asset':row['photograph'],'revision':rev,'image_sha256':m['files']['image.png'],'dependencies':m['dependencies']}


def dependencies(resources,blobs=None,hashes=None):
    import hashlib
    result={}
    for name,row in resources.items():
        if 'photograph' in row:
            path,dep=resource(row);actual=hashlib.sha256(blobs[name]).hexdigest() if blobs is not None else hashes[name]
            require(actual==dep['image_sha256'],'Photograph resource snapshot mismatch');result[name]=dep
    return result
