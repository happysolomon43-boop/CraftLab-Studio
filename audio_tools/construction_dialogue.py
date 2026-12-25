"""Authorized local transcription as source preparation for the scene clock.
No network, model download, TLS override, installation or automatic approval.
"""
import math, re
from pathlib import Path
from studio_core.io import safe_file, sha256_file as sha, write_json_atomic as write
from studio_core.types import need as require, nonempty_text as text


def _num(x, lo=-1e6, hi=1e6):
    require(type(x) in (int, float) and math.isfinite(x) and lo <= x <= hi, f'Number outside {lo}..{hi}: {x!r}')
    return float(x)


def rel(root, name):
    text(name, 'path')
    require('?' not in name and '#' not in name, f'Unsafe path {name!r}')
    return safe_file(root, name, must_exist=False)


def file(root, name):
    p = rel(root, name)
    require(p.is_file() and p.stat().st_size > 0, f'Missing/empty file: {name}')
    return p


num = _num


def prepare(root,project,audio,output,model,device,language,*,trusted_model=False,loader=None):
    """Produce a new local transcript. The caller must inspect/register it before use."""
    require(trusted_model is True,'Loading a checkpoint requires explicit trusted-model authorization')
    require(device in ('cpu','cuda'),'Choose cpu or cuda explicitly');require(language=='auto' or isinstance(language,str) and re.fullmatch('[a-z]{2,3}',language),'Use auto or a language code')
    src=file(root,audio);source_hash=sha(src);require(any(x['path']==audio and x['sha256']==source_hash and x['kind'] in ('reference','design','statement') and x['rights'].strip() for x in project['sources']),'Audio needs registered source bytes and rights before transcription')
    dest=rel(root,output);require(output not in ('project.json','specification.json') and not output.startswith(('runs/','construction_candidates/','unified_kernel/')) and dest.suffix.lower()=='.json' and not dest.exists(),'Choose a fresh local transcript JSON path outside run records');require(dest!=src,'Transcript cannot overwrite audio')
    ckpt=Path(model).expanduser().resolve();require(ckpt.is_file() and ckpt.stat().st_size>0,'Supply an existing trusted local Whisper checkpoint file (not a model name)');model_hash=sha(ckpt)
    if loader is None:
        try:import torch,whisper
        except ImportError as e:raise ValueError('Optional local transcription requires installed torch and openai-whisper; no installation is performed') from e
        require(device!='cuda' or torch.cuda.is_available(),'Requested CUDA unavailable; choose CPU explicitly or repair host setup')
        # Passing an actual file path avoids the named-model download path.
        try:engine=whisper.load_model(str(ckpt),device=device)
        except Exception as e:raise ValueError('Local Whisper checkpoint load failed: '+str(e)) from e
        version=getattr(whisper,'__version__','unknown')
    else:engine=loader(ckpt,device);version='test adapter'
    try:
        result=engine.transcribe(str(src),language=None if language=='auto' else language,fp16=device=='cuda',verbose=False)
    except Exception as e:raise ValueError('Local transcription failed: '+str(e)) from e
    require(sha(src)==source_hash and sha(ckpt)==model_hash,'Audio or checkpoint changed during transcription');segments=[];last=0.
    for s in result.get('segments',[]):
        a=num(s['start'],0,100000);b=num(s['end'],0,100000);require(last<=a<b,'Transcription returned invalid or overlapping timestamps; review rather than silently rewrite');last=b;segments.append({'start_seconds':a,'end_seconds':b,'text':text(s['text'].strip(),'transcribed text')})
    require(0<len(segments)<=10000,'No usable transcript segments or segment budget exceeded');doc={'schema':'craft-dialogue/1','audio_sha256':source_hash,'segments':segments,'provenance':{'engine':'whisper','version':str(version),'checkpoint_sha256':model_hash,'device':device,'language':str(result.get('language',language)),'review_required':True}}
    require(not dest.exists(),'Transcript destination appeared during execution');write(dest,doc);return {'output':output,'sha256':sha(dest),'segments':len(segments),'review_required':True}
