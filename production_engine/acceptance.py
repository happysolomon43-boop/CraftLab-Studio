"""The single production acceptance authority. Native workers cannot promote outputs.
Final rendering is permitted only after verified elevation; release additionally
requires final-profile inspection and the exact current kernel acceptance receipt.
"""
from pathlib import Path
from contextlib import contextmanager
import os,secrets
from . import kernel as K, progressive_native as N, elevation as E, capability_utilization as U
from reference_engine.common import digest,write

PERMIT='native_render_permit.json'
ENV='STUDIO_NATIVE_RENDER_TOKEN'


def runtime_identity():
    import settings
    from .cache import renderer_identity
    exe=settings.blender_exe(required=False);K.need(exe is not None,'Blender unavailable; no native render authorized');return renderer_identity(exe)

@contextmanager
def worker_permit(root,quality,s):
    """Transient, process-bound authorization. Not a sandbox against arbitrary code."""
    root=Path(root);K.need(quality in ('preview','final'),'Invalid render quality');from . import progressive as F
    current=F.authorize_preview(root) if quality=='preview' else authorize_final(root);K.need(current['generation']==s['generation'] and current['contract_sha256']==s['contract_sha256'],'Stale native transaction');lock=root/'.production_lock';owner=K.read(K.safe_file(lock,'owner.json'));K.need(owner['pid']==os.getpid(),'Native rendering requires the controller lock');p=lock/PERMIT;K.need(not p.exists() and not p.is_symlink(),'Native worker already authorized');token=secrets.token_hex(32);doc={'token':token,'project':str(root.resolve()),'quality':quality,'generation':s['generation'],'contract_sha256':s['contract_sha256'],'pid':os.getpid()};write(p,doc)
    try:yield token
    finally:p.unlink(missing_ok=True)


def require_worker(root,quality,token,*,child=False):
    root=Path(root);lock=root/'.production_lock';K.need(isinstance(token,str) and len(token)==64,'Native render worker requires controller authorization');r=K.read(K.safe_file(lock,PERMIT));o=K.read(K.safe_file(lock,'owner.json'));s,g=K.load(root);K.need('progressive' in s['contract'],'Unified production contract required');K.need(r=={'token':token,'project':str(root.resolve()),'quality':quality,'generation':s['generation'],'contract_sha256':s['contract_sha256'],'pid':os.getppid() if child else os.getpid()} and o['pid']==r['pid'],'Native render permit is stale or belongs to another transaction')
    return True


def authorize_final(root):
    from . import progressive as F
    s,g=K.load(root);p=F.policy(s);K.need(K._view(root,s,g)['gates']['elevate'],'Creative elevation and all preceding gates must pass before final rendering');F.authorize_preview(root);data,ev=N.verify_preview(root,s);K.need(data.get('runtime')==runtime_identity(),'Blender runtime changed or preview runtime unverified; render and inspect a new preview');E.proof(root,s);U.proof(root,s);return s


def _final_manifest(root,s):
    return 'final_manifest.json' if s['contract']['authority']['mode']=='reference' else 'script_final_manifest.json'


def final_fingerprint(root,s):return N.render_fingerprint(root,s,'final')


def register_final_locked(root,report,flags,runtime):
    from . import progressive as F
    root=Path(root);s=authorize_final(root);e=E.proof(root,s);fp=final_fingerprint(root,s);K.need(report['sha256']==fp['video_sha256'],'Final output audit mismatch');K.need(runtime==runtime_identity(),'Render runtime changed during final execution');target=F._dir(root,'progressive/final_candidates')/secrets.token_hex(16);target.mkdir();samples=N.capture_required_samples(root,s,target/'samples',quality='final');r={'schema':'studio-final-candidate/v1','elevation':e,'capability_utilization':U.proof(root,s),'fingerprint':fp,'audit':report,'flags':flags,'runtime':runtime,'samples':samples,'creative_review_sha256':digest(K.safe_file(root,'creative_review/final/report.json'))};write(target/'report.json',r);K.need(fp==final_fingerprint(root,s),'Final candidate changed during registration');K._event(s,'production_final_candidate',report=(target/'report.json').relative_to(root).as_posix(),report_sha256=digest(target/'report.json'));K._save(root,s);return {'report':str(target/'report.json'),'generation':s['generation'],'production_accepted':False}


def verify_final(root,s,*,decode=False):
    from . import workflow
    root=Path(root);e=N.last_event(s,'production_final_candidate');K.need(e is not None,'No registered final render candidate');p=K.safe_file(root,e['report']);K.need(digest(p)==e['report_sha256'],'Final candidate record changed');r=K.read(p);K.need(r['schema']=='studio-final-candidate/v1' and r['elevation']==E.proof(root,s),'Final render does not match current elevated production');K.need(r.get('capability_utilization')==U.proof(root,s),'Final capability utilization evidence changed');K.need(r['fingerprint']==final_fingerprint(root,s),'Final native artifact or production dependencies changed');clock=s['contract']['progressive']['source']['clock'];K.need(r['audit']['sha256']==r['fingerprint']['video_sha256'] and r['audit']['decode_ok'] is True and r['audit']['frames']==clock['total_frames'] and r['audit']['fps']==str(clock['fps']) and r['audit']['size']==[1080,1920],'Final output does not satisfy clock, decoding or Full-HD profile');K.need(r['runtime']==N.verify_preview(root,s)[0]['runtime'],'Final runtime differs from approved preview');K.need(digest(K.safe_file(root,'creative_review/final/report.json'))==r['creative_review_sha256'],'Final shot evidence changed');
    for frame,row in r['samples'].items():K.need(digest(K.safe_file(root,row['file']))==row['sha256'],'Final sample changed: '+frame)
    if decode:K.need(workflow._verify_native(root,'final')==r['audit'],'Final decode audit changed')
    return r,e


def _review(root,s,r,data,event):
    from . import progressive as F
    from director_engine.creative import review
    p=F.policy(s);F._base_review(r,('report_sha256','audio_review','shots','requirements','instances','flag_reviews','continuous_playback_review','quality_axes')+(('art_direction',) if 'art_direction' in p['design'] else ())+(('surface_studies',) if p['design'].get('surface_studies') else ()));K.need(r['report_sha256']==event['report_sha256'],'Final review refers to another output');K.need(r['audio_review']==('verified_by_listening' if data['audit']['audio_present'] else 'no_source_audio'),'Review final audio by listening');K.text(r['continuous_playback_review'],'actual final playback observation');K.need(set(r['flag_reviews'])=={str(x['frame']) for x in data['flags']},'Review every final flagged frame');[K.text(x,'flag observation') for x in r['flag_reviews'].values()]
    if 'art_direction' in p['design']:
        from . import art_direction as A
        A.assess(r['art_direction'],p['design']['art_direction'])
    from . import surface_studies as T13
    T13.assess(root,s,data,r.get('surface_studies',{}))
    folder=Path(root)/'creative_review/final';report=review.verified_report(root,'final',folder,_verified_media_size=data['audit']['size']);K.need(set(r['shots'])=={x['id'] for x in report['shots']},'Review every final shot');
    for sh in report['shots']:K.need(set(sh['samples'])<=set(r['shots'][sh['id']]['frames']),'Final review must cover every sampled frame: '+sh['id'])
    review.accept(root,'final',folder,r['shots'],_verified_media_size=data['audit']['size']);F._review_rows(r['requirements'],{x['id']:F._frames(*x['interval']) for x in p['design']['requirements']},'final requirements');F._review_rows(r['instances'],{x['id']:F._frames(*x['interval']) for x in p['design']['instances']},'final instances');crit=E._read(root,N.last_event(s,'elevation_critique'));axes=r['quality_axes'];K.need(isinstance(axes,dict) and set(axes)==set(crit['scores']),'Reassess all final beats')
    for b in p['design']['beats']:
        key=str(b['index']);a,z=b['shots'][0]['interval'][0],b['shots'][-1]['interval'][1];K.need(set(axes[key])==set(E.AXES),'Reassess all twelve final quality axes')
        for axis,x in axes[key].items():K.fields(x,('score','frames','observation'));K.need(type(x['score']) is int and crit['scores'][key][axis]['score']<=x['score']<=4,'Final quality regresses from elevated candidate: '+axis);E._frames(x,a,z);K.text(x['observation'],'final quality observation')
    return True


def review_final(root,generation,r):
    from . import progressive as F
    root=Path(root)
    with K.locked(root):
        s,g=K.load(root);K._generation(s,generation);K.need(K._view(root,s,g)['gates']['elevate'],'Elevation must pass');data,event=verify_final(root,s,decode=True);_review(root,s,r,data,event);return F._register(root,s,'production_final_review',F._dir(root,'progressive/reviews')/'final.json',r)


def proof(root,s):
    from . import progressive as F
    data,event=verify_final(root,s);r,re=F._artifact(root,s,'production_final_review');_review(root,s,r,data,event);return {'final_sha256':data['fingerprint']['video_sha256'],'final_report_sha256':event['report_sha256'],'final_review_sha256':re['sha256'],'elevation':data['elevation'],'capability_utilization':data['capability_utilization']}


def release(root,generation=None):
    from . import progressive as F
    root=Path(root);s,g=K.load(root)
    if generation is not None:K._generation(s,generation)
    v=K._view(root,s,g)
    if v.get('released'):return {'path':str(root/'release.json'),'output':str(root/'out.mp4'),'sha256':digest(root/'out.mp4'),'accepted':True,'generation':s['generation']}
    if not v['gates']['accept']:F.verify_task(root,'pf_accept',s['generation'])
    with K.locked(root):
        s,g=K.load(root);v=K._view(root,s,g);K.need(all(v['gates'].values()),'Production acceptance gates incomplete');data,event=verify_final(root,s,decode=True);p=proof(root,s);K.need(p['final_sha256']==data['audit']['sha256'],'Final output changed');K.snapshot(root,'out.mp4',p['final_sha256']);r={'schema':'studio-production-release/v1','contract_sha256':s['contract_sha256'],'acceptance_receipt_sha256':K.canonical(s['receipts']['pf_accept']),'proof':p,'audit':data['audit'],'quality_limitations':p['elevation']['resource_limited'],'output':'out.mp4'};target=root/'release.json';K.need(not target.exists(),'Release record already exists; inspect current production state');write(target,r);h=digest(target);K.snapshot(root,'release.json',h);K._event(s,'production_release',path='release.json',sha256=h);K._save(root,s);return {'path':str(target),'output':str(root/'out.mp4'),'sha256':p['final_sha256'],'accepted':True,'generation':s['generation']}


def released(root,s):
    """Called only after all gates were independently recomputed; no recursive view."""
    e=N.last_event(s,'production_release')
    if e is None:return False
    try:
        p=K.safe_file(root,e['path']);K.need(e['path']=='release.json' and digest(p)==e['sha256'],'Release record changed');r=K.read(p);return r['schema']=='studio-production-release/v1' and r['contract_sha256']==s['contract_sha256'] and r['acceptance_receipt_sha256']==K.canonical(s['receipts']['pf_accept']) and r['proof']['final_sha256']==digest(K.safe_file(root,'out.mp4'))
    except (ValueError,OSError,KeyError,TypeError):return False


def template(root):
    from . import progressive as F
    from director_engine.creative import review
    from . import surface_studies as T13
    s,g=K.load(root);data,event=verify_final(root,s);d=F.policy(s)['design'];cr=review.verified_report(root,'final',Path(root)/'creative_review/final',_verified_media_size=data['audit']['size']);rows=lambda v:{x['id']:{'observation':'','frames':F._frames(*x['interval'])} for x in v};return {**({'surface_studies':T13.template(d)} if d.get('surface_studies') else {}),**({'art_direction':{k:{'status':'pending','observation':''} for k in d['art_direction']}} if 'art_direction' in d else {}),'reviewer':'','remaining':['PENDING ACTUAL FINAL INSPECTION'],'report_sha256':event['report_sha256'],'audio_review':'pending','continuous_playback_review':'','shots':review.template(cr),'requirements':rows(d['requirements']),'instances':rows(d['instances']),'flag_reviews':{str(f['frame']):'' for f in data['flags']},'quality_axes':{str(b['index']):{a:{'score':0,'frames':F._frames(b['shots'][0]['interval'][0],b['shots'][-1]['interval'][1]),'observation':''} for a in E.AXES} for b in d['beats']}}
