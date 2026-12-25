"""Native geometry, registry, articulation and genuine Blender-render acceptance."""
import shutil
import subprocess
import tempfile
import uuid
from pathlib import Path
from blender_runtime import run_native
from PIL import Image
from reference_engine.common import ROOT, write, digest
from studio_core.io import write_json_atomic
from reference_engine.runtime import require_story_backend
from physics_engine import assets
from cinematic_engine import config
from .backend import LIBRARY
from .publication import publish


def render(output, cpu=False):
    import settings
    exe = settings.blender_exe(required=False)
    if not LIBRARY.is_file():
        raise ValueError('Build native geometry with visual model-build before acceptance')
    if not exe:
        raise ValueError('Blender unavailable; no modeling acceptance render performed')
    out = Path(output).resolve()
    if out.exists():
        raise ValueError('Choose an unused output directory')
    out.parent.mkdir(parents=True, exist_ok=True)
    name = 'model_smoke_' + uuid.uuid4().hex
    recipe = {
        'asset': name, 'script': 'body = box(2,2,2) | mat("body_paint",color=(0.2,0.4,0.7))\ndoor = box(1.8,0.15,1.8) | move(0,1.1,0) | mat("door_paint",color=(0.8,0.4,0.1))',
        'license': 'CC0-1.0', 'source': 'Original synthetic acceptance assembly',
        'author': 'Studio', 'studs_per_unit': 1,
        'behavior': {'joints': {'hinge': {'node': 'door', 'pivot': [-.9,1.0125,.1], 'axis': [0,0,1], 'limits': [-90,90]}}}
    }
    published = False
    try:
        with tempfile.TemporaryDirectory(dir=out.parent) as tmp:
            d = Path(tmp); stage = d/'result'; stage.mkdir(); frames = stage/'frames'; frames.mkdir()
            write(d/'recipe.json', recipe); manifest = publish(d/'recipe.json'); published = True
            s = require_story_backend().anim.Scene('model_acceptance', duration=4/30, set_name='baseplate')
            p = assets.resolve(name, 'assembly', [0,0,0]); p['components'] = assets.joint_tracks(p, {'hinge': [[0,0],[3/30,90]]}, float, 4/30); s.props.append(p)
            s.cut(0, tx=0, ty=0, tz=1, dist=9, az=35, el=12, fov=48)
            bake = s.bake(30); bake['cinematic'] = config.resolve({'profile':'cinematic', **({'backend':'cycles','device':'cpu'} if cpu else {})})
            write_json_atomic(stage/'bake.json', bake)
            try:
                with (stage/'render.log').open('w') as log:
                    run_native([exe,'-b','--python-exit-code','1','--python',str(ROOT/'bounce/render/blender_render.py'),'--',str(stage/'bake.json'),str(frames),'--res','270x480','--samples','16','--quality','preview'],cwd=ROOT,stdout=log,stderr=subprocess.STDOUT,check=True,timeout=600)
            except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
                with (stage/'render.log').open('rb') as log:
                    log.seek(max(0, log.seek(0, 2) - 8192))
                    detail = log.read().decode('utf-8', errors='replace').strip()
                raise RuntimeError(f'Blender modeling render failed: {exc}\n{detail}') from exc
            paths = sorted(frames.glob('*.png'))
            if [p.name for p in paths] != [f'{i:04d}.png' for i in range(1,5)]:
                raise ValueError('Modeling acceptance requires four genuine rendered frames')
            hashes = []
            for path in paths:
                with Image.open(path) as im:
                    if im.size != (270,480): raise ValueError('Unexpected modeling frame dimensions')
                    im.verify()
                hashes.append(digest(path))
            if hashes[0] == hashes[-1]: raise ValueError('Articulated assembly render did not change')
            shutil.copytree(assets.LIB/name,stage/'asset')
            write(stage/'report.json',{'asset':manifest['asset'],'frames':dict(zip([p.name for p in paths],hashes)),'visual_review':'pending','limits':'Inspect joint alignment, geometry, materials and actual rendered motion.'})
            stage.rename(out)
    finally:
        if published: shutil.rmtree(assets.LIB/name)
    return {'output':str(out),'visual_review':'pending'}
