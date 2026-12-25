"""Unified, local, review-gated production controller for references and original scripts."""
from contextlib import contextmanager, ExitStack
from pathlib import Path
import os
import shutil
import sys
import time
from reference_engine.common import ROOT,B,project,identifier,read,write,digest,run
from . import cache,evidence,review,audit,kernel


def need(ok,msg):
    if not ok: raise ValueError(msg)


@contextmanager
def lock(d):
    d=Path(d);p=d/'.production_lock'
    try: p.mkdir()
    except FileExistsError: raise ValueError(f'Project locked: {p}. Remove only after confirming no active production process.')
    try:
        write(p/'owner.json',{'pid':os.getpid(),'started_unix':time.time()});yield
    finally: shutil.rmtree(p)


def initialize(name,mode,source,reference=None,full=False,vlm=False,cuts=None):
    from .workspace import reservation
    d=project(name)
    names=[identifier(name)]
    if mode=='hybrid':names.append(identifier(name+'_visual'))
    with ExitStack() as stack:
        for n in sorted(names):stack.enter_context(reservation(d.parent/(".initialize_"+n)))
        paths=[project(n) for n in names]
        need(not any(p.exists() for p in paths),'Project or hybrid visual project already exists')
        try:return _initialize(name,mode,source,reference,full,vlm,cuts)
        except BaseException:
            # Only directories absent on entry and reserved by this initializer are cleaned.
            for p in paths:
                if p.is_dir() and not p.is_symlink():shutil.rmtree(p)
            raise

def _initialize(name,mode,source,reference=None,full=False,vlm=False,cuts=None):
    d=project(name);need(not d.exists(),'Project exists; choose a new name')
    source=Path(source).resolve(strict=True)
    need(mode in ('reference','script','hybrid'),'Invalid production mode')
    need((reference is not None)==(mode=='hybrid'),'Hybrid requires a separate visual reference; other modes do not')
    need(not (full or vlm or cuts) or mode!='script','Analysis options require a reference video')
    if mode=='reference':
        from reference_engine.analyze import analyze
        analyze(source,name,full,vlm,cuts);evidence.build(d)
        write(d/'production.json',{'schema':1,'mode':mode,'source_sha256':digest(source)})
        review.template(d)
    else:
        script=source.read_text(encoding='utf-8-sig');need(bool(script.strip()),'Script is empty')
        if mode=='hybrid':
            refname=identifier(name+'_visual')
            from reference_engine.analyze import analyze
            analyze(reference,refname,full,vlm,cuts);evidence.build(project(refname))
        run([sys.executable,ROOT/'make_video.py','new',name,'--script',source],cwd=ROOT)
        # The immutable original bytes are retained; the native engine uses normalized whitespace.
        shutil.copyfile(source,d/'original_script.txt')
        (d/'script.txt').write_text(' '.join(script.split()),encoding='utf8')
        # Native sentence splitter may drop punctuation-only spans; require the exact normalized script.
        p=read(d/'plan.json')
        if ' '.join(' '.join(b['text'].split()) for b in p['beats'])!=' '.join(script.split()):
            p['beats']=[{'text':' '.join(script.split()),'set':'baseplate','place':{},'do':[]}];write(d/'plan.json',p)
        cfg={'schema':1,'mode':mode,'source_sha256':digest(d/'original_script.txt')}
        if mode=='hybrid': cfg['visual_project']=refname;cfg['visual_sha256']=read(project(refname)/'reference.json')['sha256']
        write(d/'production.json',cfg)
    return d


def mode(d):
    d=Path(d)
    if (d/'production.json').is_file():
        doc=read(d/'production.json');need(doc.get('schema')==1 and doc.get('mode') in ('reference','script','hybrid'),'Invalid production metadata');return doc['mode']
    if (d/'reference.json').is_file(): return 'reference'
    if (d/'script.txt').is_file(): return 'script'
    raise ValueError('Not a recognized project')


def script_check(d,run_native=True):
    d=Path(d);p=read(d/'plan.json');script=' '.join((d/'script.txt').read_text(encoding='utf8').split())
    need(bool(script) and bool(p['beats']),'Empty script or plan')
    if (d/'production.json').exists():
        cfg=read(d/'production.json');original=d/'original_script.txt';need(digest(original)==cfg['source_sha256'],'Original script changed')
        need(script==' '.join(original.read_text(encoding='utf-8-sig').split()),'Script differs from original')
        if cfg['mode']=='hybrid':
            ref=project(cfg['visual_project']);m=read(ref/'reference.json');need(m['sha256']==cfg['visual_sha256']==digest(ref/m['reference']),'Hybrid visual reference changed')
    need(' '.join(' '.join(b['text'].split()) for b in p['beats'])==script,'Plan narration differs from script (including punctuation)')
    need(all(b['text'].strip() and b.get('set') and b.get('shots') and b.get('review',{}).get('visual') is True and str(b['review'].get('notes','')).strip() for b in p['beats']), 'Each script beat needs explicit staging, camera and reviewed direction')
    for b in p['beats']:
        need(isinstance(b.get('place'),dict) and ('do' in b or 'motion' in b),'Each beat needs explicit placement and action')
    tm=read(d/'timings.json');need((d/'audio/vo.wav').is_file(),'Prepare narration first');words=tm['words'];times=tm['times']
    need(len(words)==len(times)>0 and all(isinstance(t,list) and len(t)==2 and 0<=t[0]<=t[1]<=tm['duration']+1e-6 for t in times) and all(x[0]<=y[0] for x,y in zip(times,times[1:])), 'Invalid voice timing')
    need(words==script.split(),'Narration word timing does not match original script; inspect and correct alignment')
    if tm.get('alignment')=='final-word-alignment/v1' or (d/'word_alignment.json').exists():
        from audio_tools.word_alignment import native_timings
        need(tm==native_timings(read(d/'word_alignment.json'),d/'audio/vo.wav',(d/'script.txt').read_text(encoding='utf8')),'Aligned narration evidence changed')
    if run_native: run([sys.executable,ROOT/'make_video.py','check',str(d.resolve()),'--strict','--general'],cwd=ROOT)
    return p


def script_signature(d):
    d=Path(d);files=[d/f for f in ('production.json','original_script.txt','script.txt','plan.json','story.py','timings.json','cinematic.json','captions.json','dialogue_performance.json','word_alignment.json','creative_direction.json','editorial_policy.json')]
    files.extend(f for f in (d/'editorial_media').rglob('*') if f.is_file())
    files.extend(f for f in (d/'audio').glob('*') if f.name.startswith(('vo','music','dialogue')))
    if mode(d)=='hybrid':
        ref=project(read(d/'production.json')['visual_project']);files.extend([ref/'reference.json',ref/'production_evidence/evidence.json'])
        files.extend(f for folder in ('evidence','overview','production_evidence') for f in (ref/folder).rglob('*') if f.is_file())
    from cinematic_engine import config
    doc=config.load_document(d/'cinematic.json')
    for cfg in [config.resolve(doc.get('defaults',{}),override) for override in [{}]+list(doc.get('shots',{}).values())]:files.extend(cache.cinematic_inputs(cfg))
    files.extend(cache.shared_inputs(read(d/'plan.json') if (d/'plan.json').is_file() else None));return cache.fingerprint(files)


def validate(d):
    d=Path(d)
    if kernel.enrolled(d):return kernel.status(d)
    return {'project':d.name,'mode':mode(d),'stage':'understand','blocker':'Compile the production design before advancing','release_authorized':False}


def _validate_native(d):
    if (d/'creative_direction.json').is_file():
        from director_engine.creative.atelier import verify as verify_creative
        verify_creative(d)
    if mode(d)=='reference':
        review.validate(d)
        from reference_engine.validate import validate as native
        return native(d)
    p=script_check(d);return {'passed':True,'beats':len(p['beats']),'signature':script_signature(d)}


def disk_budget(d,frames,width,height):
    # Estimate conservatively for two raw RGB PNG copies; compression varies, not a guarantee.
    need(frames>0 and width>0 and height>0,'Invalid disk estimate')
    estimate=frames*width*height*6
    free=shutil.disk_usage(d).free
    return {'uncompressed_estimate_bytes':estimate,'free_bytes':free,'warning':free<estimate}


def script_clock(d):
    import json
    code='import make_video,sys,json; s=make_video._story(sys.argv[1]); print(json.dumps([s.FPS,[list(s.frames_of(t0,t1)) for _,t0,t1,*_ in s.SEGMENTS]]))'
    fps,bounds=json.loads(run([sys.executable,'-c',code,str(d)],cwd=ROOT,capture_output=True,text=True).stdout.splitlines()[-1])
    need(bounds and bounds[0][0]==0 and all(a<z for a,z in bounds) and all(z==a for (_,z),(a,_) in zip(bounds,bounds[1:])),'Script beat frame clock has gaps or empty beats')
    return fps,[{'shot_id':i,'start_frame':a,'end_frame':z} for i,(a,z) in enumerate(bounds)]


def script_flags(d,quality,expected_sha256=None):
    fps,segs=script_clock(d);path=d/('preview.mp4' if quality=='preview' else 'out.mp4')
    return audit.visual_flags_for_video(path,segs,fps,d/f'script_{quality}_visual_flags.json',expected_sha256)


def render(d,quality,jobs=1,resume=False):
    from . import progressive, acceptance
    d=Path(d);need(quality in ('preview','final'),'Invalid quality');need(type(jobs) is int and 1<=jobs<=8,'Jobs must be 1..8')
    with lock(d):
        s=progressive.authorize_preview(d) if quality=='preview' else acceptance.authorize_final(d)
        runtime=acceptance.runtime_identity();_validate_native(d)
        m=mode(d)
        need(not (d/'release.json').exists(),'Released production is immutable; prepare a revised production')
        if m=='reference':
            from reference_engine.render import _render_native as native
            with acceptance.worker_permit(d,quality,s) as token:path=native(d,quality,jobs,resume=resume,_token=token)
            need(runtime==acceptance.runtime_identity(),'Native runtime changed during execution');result=audit.reference(d,quality);flags=audit.visual_flags(d,quality,result['sha256'])
            if (d/'creative_direction.json').is_file():
                from director_engine.creative.review import capture
                capture(d,quality,d/'creative_review'/quality,_native_capture=True)
            r={'output':str(path),'audit':result,'visual_flags':len(flags)}
            r['production']=progressive.register_preview_locked(d,result,flags,runtime) if quality=='preview' else acceptance.register_final_locked(d,result,flags,runtime)
            r['progressive']=r['production']
            return r
        need(not resume,'Shot-resume is currently reference-mode only')
        sig=script_signature(d)
        out=d/f'.script_{quality}_candidate.mp4'; out.unlink(missing_ok=True)
        (d/f'script_{quality}_manifest.json').unlink(missing_ok=True)
        res,samples=('720x1280',8) if quality=='preview' else ('1080x1920',24)
        with acceptance.worker_permit(d,quality,s) as token:
            run([sys.executable,B/'tools/story_render.py',d,'--res',res,'--samples',samples,'--quality',quality,'--jobs',jobs,'--output',out],cwd=ROOT,env={**os.environ,acceptance.ENV:token})
        need(runtime==acceptance.runtime_identity(),'Native runtime changed during execution');need(sig==script_signature(d),'Script production inputs changed during rendering')
        path=d/'preview.mp4' if quality=='preview' else d/'out.mp4'
        editorial=None
        if (d/'creative_direction.json').is_file():
            from director_engine.creative.atelier import verify as verify_creative
            from director_engine.creative.editorial import finish
            creative=verify_creative(d);editorial=finish(out,creative['clock'],creative['transitions'],quality,d)
        report=audit.video_report(out)
        # Native renderer can use a different FPS and duration; derive its own clock in an isolated process.
        fps,segments=script_clock(d);frames=segments[-1]['end_frame']
        need(report['fps']==str(fps) and report['frames']==frames,'Native encoded frame clock mismatch')
        from cinematic_engine import config
        expected=config.production_resolution(config.load(d/'cinematic.json'),quality)
        need(report['size']==list(map(int,expected.split('x'))) and report['audio_present'],'Native output resolution/audio mismatch')
        need(digest(out)==report['sha256'] and sig==script_signature(d),'Script output or inputs changed during audit')
        native_plan=read(d/'plan.json');feature_fields={}
        if native_plan.get('requirement_bindings'):
            from director_engine.creative.render_evidence import verify_receipts
            reports=[read(d/'segs'/str(i)/'cinematic_render_report.json') for i in range(len(native_plan['beats']))]
            feature_fields={'cinematic_reports':reports,'feature_receipt_sha256':verify_receipts(native_plan,reports)}
        out.replace(path)
        write(d/f'script_{quality}_manifest.json',{**feature_fields,'signature':sig,'output_sha256':digest(path),'audit':report,'quality':quality,'visual_review':'pending',**({'editorial':editorial} if editorial else {})})
        if (d/'creative_direction.json').is_file():
            from director_engine.creative.review import capture
            capture(d,quality,d/'creative_review'/quality,_native_capture=True)
        flags=script_flags(d,quality,report['sha256']);r={'output':str(path),'audit':report,'visual_flags':len(flags)}
        r['production']=progressive.register_preview_locked(d,report,flags,runtime) if quality=='preview' else acceptance.register_final_locked(d,report,flags,runtime)
        r['progressive']=r['production']
        return r

def approve(d,review_path):
    from . import progressive
    s,g=kernel.require_production(d)
    return progressive.review_preview(d,s['generation'],read(review_path) if not isinstance(review_path,dict) else review_path)


def verify(d,quality='final'):
    from . import progressive_native,acceptance
    s,g=kernel.require_production(d)
    if quality=='preview':progressive_native.verify_preview(d,s)
    elif quality=='final':acceptance.verify_final(d,s)
    else:raise ValueError('Invalid quality')
    return _verify_native(d,quality)


def _verify_native(d,quality):
    d=Path(d)
    creative=None
    if (d/'creative_direction.json').is_file():
        from director_engine.creative.atelier import verify as verify_creative
        creative=verify_creative(d)
    if mode(d)=='reference':
        review.validate(d);r=audit.reference(d,quality)
        if creative and creative['transitions']:
            e=read(d/f'{quality}_manifest.json').get('editorial',{});need(e.get('output_sha256')==r['sha256'] and e.get('transitions')==creative['transitions'] and e.get('frames')==creative['clock']['total_frames'],'Creative editorial evidence stale')
        return r
    script_check(d,run_native=False)
    m=read(d/f'script_{quality}_manifest.json');p=d/('preview.mp4' if quality=='preview' else 'out.mp4')
    need(m['signature']==script_signature(d) and m['output_sha256']==digest(p),'Script output or inputs changed')
    from director_engine.creative.render_evidence import manifest_digest
    manifest_digest(read(d/'plan.json'),m)
    r=audit.video_report(p);need(r==m['audit'],'Script output audit mismatch')
    from cinematic_engine import config
    need(r['size']==list(map(int,config.production_resolution(config.load(d/'cinematic.json'),quality).split('x'))),'Production output is not the required HD resolution; re-render')
    if creative and creative['transitions']:
        e=m.get('editorial',{});need(e.get('output_sha256')==r['sha256'] and e.get('transitions')==creative['transitions'] and e.get('frames')==creative['clock']['total_frames'],'Creative editorial evidence stale')
        from reference_engine.render import audio_hash
        need(e.get('audio_sha256')==audio_hash(p),'Creative editorial audio evidence changed')
    return r


def release(d,path=None):
    from . import acceptance
    s,g=kernel.require_production(d)
    if path is not None:
        acceptance.review_final(d,s['generation'],read(path))
    return acceptance.release(d)


def status(d):
    d=Path(d)
    if not kernel.enrolled(d):return {'project':d.name,'mode':mode(d),'stage':'understand','release_authorized':False,'blocker':'Compile production design'}
    ks=kernel.status(d);return {'project':d.name,'mode':mode(d),'stage':'released' if ks['released'] else ks['current_pass'] or 'release_ready','kernel':ks}


def batch(names,quality,jobs=1,resume=False):
    """Sequential batch with explicit names, stop on first failure; never approves or releases."""
    need(bool(names) and len(set(names))==len(names),'Batch needs unique project names')
    completed=[]
    for name in names:
        d=project(name);need(d.is_dir(),f'Missing project: {name}')
        completed.append({'project':name,'result':render(d,quality,jobs,resume and mode(d)=='reference')})
    return completed
