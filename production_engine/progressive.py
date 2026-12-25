"""Production controller operations. One kernel, existing creative compiler and renderer.
Previsualization is a proxy, construction acceptance is intrinsic, and cinematic
candidate acceptance is not release. Review observations are authored judgments.
"""
from pathlib import Path
import argparse, copy, shutil, tempfile, uuid, subprocess
from contextlib import contextmanager
from contextvars import ContextVar
from reference_engine.common import project, identifier, digest, write
from . import kernel as K, progressive_design as D, progressive_previs as P, progressive_native as N, craftsmanship as C



# One evaluation of the authoritative status graph may consume identical evidence
# in many tasks. Reuse that verified result only within this single status view.
# Every new view, proof registration, verification and commit reads fresh artifacts.
_PROOF_SCOPE=ContextVar('progressive_proof_scope',default=None)

@contextmanager
def proof_scope():
    token=_PROOF_SCOPE.set({})
    try:yield
    finally:_PROOF_SCOPE.reset(token)


def _once(root,s,key,fn):
    scope=_PROOF_SCOPE.get()
    if scope is None:return fn()
    cache_key=(str(Path(root).resolve()),s['generation'],s['contract_sha256'],key)
    if cache_key not in scope:scope[cache_key]=fn()
    return scope[cache_key]


def policy(s):
    K.need('progressive' in s['contract'],'Project has no registered production design');return s['contract']['progressive']


def inspect_source(root,*,register_hybrid=False):
    root=Path(root);meta=K.read(K.safe_file(root,'production.json'))
    if register_hybrid and meta['mode']=='hybrid':
        with K.locked(root):
            K.need(not K.enrolled(root),'Protected hybrid source is already enrolled');visual=project(meta['visual_project']);r=K.read(K.safe_file(visual,'reference.json'));src=K.safe_file(visual,r['reference']);K.need(digest(src)==meta['visual_sha256']==r['sha256'],'Linked hybrid reference changed');target=_dir(root,'progressive_sources')/'visual_reference.mp4';K.need(not target.is_symlink(),'Linked hybrid source refused')
            if not target.exists():
                with tempfile.TemporaryDirectory(prefix='.visual-',dir=target.parent) as t:
                    q=Path(t)/target.name;shutil.copyfile(src,q);K.need(digest(q)==meta['visual_sha256'],'Hybrid copy changed');q.rename(target)
            K.need(digest(target)==meta['visual_sha256'],'Existing local hybrid reference differs; do not overwrite')
    return D.source(root)


def initialize(root,design):
    from . import art_direction as A
    root=Path(root);src=inspect_source(root,register_hybrid=True);A.validate(design,src,required=True)
    from fabrication_engine.production import verify_design
    design=copy.deepcopy(design);carriers=verify_design(design,src['clock'],strict=True)
    if carriers or 'carrier_contracts' in design:
        K.need(design.get('carrier_contracts',carriers)==carriers,'Authored carrier snapshot differs')
        design['carrier_contracts']=carriers
    doc=D.make_contract(design,src)
    for sub in design['subjects']:
        if sub['route']=='reuse' and sub['kind']!='effect':
            from director_engine.creative.requirements import revision
            K.need(revision(sub['kind'],sub['asset'])['revision']==sub['revision'],'Pinned reuse revision does not exist: '+sub['id'])
        if sub['route']=='construct':K.safe_file(root,sub['request'])
    return K.initialize(root,doc)


def revise(root,generation,design,reason,*,replace_foundations=(),_legacy_art_only=False):
    s,g=K.load(root);K._generation(s,generation);old=policy(s);D.current_source(root,old,native=True)
    from fabrication_engine.production import verify_design
    design=copy.deepcopy(design);carriers={} if _legacy_art_only else verify_design(design,old['source']['clock'],strict=True)
    if not _legacy_art_only and (carriers or 'carrier_contracts' in old['design'] or 'carrier_contracts' in design):
        K.need(design.get('carrier_contracts',carriers)==carriers,'Authored carrier snapshot differs')
        design['carrier_contracts']=carriers
    draft=D.make_contract(design,old['source']);K.need(draft['authority']==s['contract']['authority'],'Revision cannot change protected authority')
    from . import art_direction as A
    A.validate(design,old['source'],required=True);K.need('art_direction' not in old['design'] or design['art_direction']==old['design']['art_direction'],'Protected art direction cannot be changed by an ordinary revision; establish a separately authorized production')
    K.need(all(design.get('surface_studies',{}).get(k)==v for k,v in old['design'].get('surface_studies',{}).items()),'Cannot remove or weaken protected T13 surface studies')
    if 'carrier_contracts' in old['design']:
        K.need('carrier_contracts' in design,'Cannot remove protected carrier contract')
    if 'carrier_contracts' in design:
        from fabrication_engine.production import verify_design
        K.need(design['carrier_contracts']==verify_design(design,old['source']['clock'],strict=True),'Revised carrier snapshot differs from native registry')

    old_sub=K.rows(old['design']['subjects'],'previous subjects');new_sub=K.rows(design['subjects'],'subjects')
    K.need(all(k in new_sub and all(new_sub[k][f]==v[f] for f in ('id','description')) and (new_sub[k]['kind']==v['kind'] or {new_sub[k]['kind'],v['kind']}=={'character','articulated_rig'}) for k,v in old_sub.items()),'Cannot replace existing subject identity in a design amendment')
    switched={k for k,v in old_sub.items() if new_sub[k]!=v}
    replacements=set(replace_foundations);compiled=set(s['contract'].get('craftsmanship',{}).get('plans',{}))
    K.need(replacements==switched.intersection(compiled),'Explicit replacement authorization must name exactly the changed compiled subjects')
    if switched:
        K.need(not (Path(root)/'release.json').exists(),'Cannot replace existing subject in a released production')
        for k in switched:
            sub=new_sub[k]
            if sub['route']=='construct':K.safe_file(root,sub['request'])
            else:
                if sub['kind']!='effect':
                    from director_engine.creative.requirements import revision
                    actual=revision(sub['kind'],sub['asset']);K.need(actual['revision']==sub['revision'],'Cannot replace existing subject with an invalid pinned revision: '+k)
                    required={c for x in design['instances'] if x['subject']==k for c in x['capabilities']}
                    K.need(required<=set(actual['capabilities']),'Replacement lacks required native capabilities: '+k)
    old_inst=K.rows(old['design']['instances'],'previous instances');new_inst=K.rows(design['instances'],'instances');K.need(all(k in new_inst and all(new_inst[k][f]==v[f] for f in ('subject','interval')) and set(v['capabilities'])<=set(new_inst[k]['capabilities']) and (new_inst[k]['instance']==v['instance'] or v['subject'] in switched and old_sub[v['subject']]['kind']=='set') for k,v in old_inst.items()),'Cannot remove or weaken an existing instance binding')
    for k,v in old_inst.items():K.need(all(c in new_inst[k].get('content',[]) for c in v.get('content',[])),'Cannot remove or change existing exact content')
    old_if=K.rows(old['design']['interfaces'],'previous interfaces');new_if=K.rows(design['interfaces'],'interfaces');K.need(all(new_if.get(k)==v for k,v in old_if.items()),'Cannot silently remove or weaken an existing interaction contract')
    # A revision may add obligations and refine proxies/camera/creative notes, never erase
    # protected requirements. New engineering evidence is required before manufacture resumes.
    requests={x['id']:x['request'] for x in design['subjects'] if x['route']=='construct'}
    if 'craftsmanship' in s['contract']:
        draft=C.compile_contract(root,requests,draft,replacements=replacements)
    return K.amend(root,draft,generation,reason,_compiled_progressive=True,_compiled_craftsmanship=True,_replace_foundations=replacements)


def migration_template(root):
    from .art_direction import DIMENSIONS
    s,_=K.load(root);p=policy(s);K.need('art_direction' not in p['design'],'Artistic direction is already registered')
    return {'art_direction':{k:{'description':'','basis':'pending','source_ids':[]} for k in DIMENSIONS},'reference_landmarks':{},'protected_thesis':p['design']['thesis'],'sources':p['source']['sources']}


def migrate_art_direction(root,generation,document):
    s,_=K.load(root);K._generation(s,generation);old=policy(s)['design'];K.need('art_direction' not in old,'Artistic direction is already registered');K.fields(document,('art_direction',),('reference_landmarks','protected_thesis','sources'))
    if 'protected_thesis' in document:K.need(document['protected_thesis']==old['thesis'],'Migration thesis changed')
    if 'sources' in document:K.need(document['sources']==policy(s)['source']['sources'],'Migration source identity changed')
    design=copy.deepcopy(old);design['art_direction']=document['art_direction']
    if document.get('reference_landmarks'):design['reference_landmarks']=document['reference_landmarks']
    return revise(root,generation,design,'Register source-grounded artistic direction for legacy production; renew affected approval evidence',_legacy_art_only=True)


def _dir(root,name):
    root=Path(root);p=root
    for part in Path(name).parts:
        p=p/part;K.need(not p.is_symlink(),'Linked progressive directory refused: '+str(p));p.mkdir(exist_ok=True);K.need(p.is_dir(),'Progressive directory is not a directory')
    return p


def _register(root,s,event,path,data,**extra):
    path=Path(path);K.need(not path.is_symlink(),'Linked progressive record refused');write(path,data);K._event(s,event,path=path.relative_to(root).as_posix(),sha256=digest(path),**extra);K._save(root,s);return data


def _artifact(root,s,event,**match):
    e=N.last_event(s,event,**match);K.need(e is not None,'Missing controller-registered '+event);p=K.safe_file(root,e['path']);K.need(digest(p)==e['sha256'],'Registered '+event+' changed');return K.read(p),e


def _review_rows(rows,expected,label):
    K.need(isinstance(rows,dict) and set(rows)==set(expected),'Incomplete '+label+' coverage')
    for key,r in rows.items():
        K.fields(r,('observation','frames'),label=label+' '+key);K.text(r['observation'],label+' observation');K.need(r['frames']==expected[key],label+' must cite exact required frames: '+key)


def _frames(a,z):return sorted({a,(a+z-1)//2,z-1})


def _base_review(r,extra):
    K.fields(r,('reviewer','remaining',*extra));K.text(r['reviewer'],'reviewer');K.need(r['remaining']==[],'Unresolved review findings; correct before advancing')


def understanding(root,generation,r):
    root=Path(root)
    with K.locked(root):
        s,g=K.load(root);K._generation(s,generation);p=policy(s);D.current_source(root,p,native=True);_base_review(r,('beats','art_direction') if 'art_direction' in p['design'] else ('beats',));
        if 'art_direction' in p['design']:
            from . import art_direction as A
            A.assess(r['art_direction'],p['design']['art_direction'])
        K.need(isinstance(r['beats'],list) and len(r['beats'])==len(p['design']['beats']),'Review every source beat')
        for b,x in zip(p['design']['beats'],r['beats']):
            K.fields(x,('index','requirements','observation'));K.need(x['index']==b['index'] and x['requirements']==b['requirements'],'Review must reconcile each exact source beat and its requirements');K.text(x['observation'],'source coverage observation')
        return _register(root,s,'progressive_understanding',_dir(root,'progressive/reviews')/'understanding.json',{'design_sha256':K.canonical(p['design']),'source_sha256':K.canonical(p['source']),'review':r,'scope':'authored source coverage review, not independent semantic proof'})


def _previs(root,s):
    e=N.last_event(s,'progressive_previs');K.need(e is not None,'No controller-registered previsualization');out=K.safe_file(root,e['path']+'/report.json').parent;K.need(digest(out/'report.json')==e['report_sha256'],'Previsualization report changed');r=P.verify(root,policy(s),out);return r,e


def previsualize(root,run,generation):
    root=Path(root);identifier(run)
    with K.locked(root):
        s,g=K.load(root);K._generation(s,generation);p=policy(s);K.need(K._view(root,s,g)['gates']['understand'],'Understanding gate must pass');base=_dir(root,'progressive/previs');target=base/run;K.need(not target.exists() and not target.is_symlink(),'Run ID already exists')
        with tempfile.TemporaryDirectory(prefix='.previs-',dir=base) as t:
            stage=Path(t)/'run';stage.mkdir();r=P.render(root,p,stage);P.verify(root,p,stage,decode=True);stage.rename(target)
        K._event(s,'progressive_previs',path=target.relative_to(root).as_posix(),report_sha256=digest(target/'report.json'));K._save(root,s)
    return {'report':r,'path':str(target),'generation':s['generation'],'production_accepted':False}


def review_previs(root,generation,r):
    root=Path(root)
    with K.locked(root):
        s,g=K.load(root);K._generation(s,generation);p=policy(s);data,e=_previs(root,s);_base_review(r,('report_sha256','shots','audio_review','art_direction') if 'art_direction' in p['design'] else ('report_sha256','shots','audio_review'));
        if 'art_direction' in p['design']:
            from . import art_direction as A
            A.assess(r['art_direction'],{k:p['design']['art_direction'][k] for k in ('visual_identity','form','cinematic','performance')})
        K.need(r['report_sha256']==e['report_sha256'],'Review is for another animatic');K.need(r['audio_review']==('verified_by_listening' if p['source']['audio']['present'] else 'no_source_audio'),'Review actual animatic audio')
        _review_rows(r['shots'],{sh['id']:_frames(*sh['interval']) for b in p['design']['beats'] for sh in b['shots']},'previsualization shots')
        for x in p['design']['instances']:
            if D.subject(s['contract'],x['subject'])['kind']!='set':K.need(data['visibility'][x['id']]['in_frame']>0,'Proxy never in frame: '+x['id'])
        return _register(root,s,'progressive_previs_review',_dir(root,'progressive/reviews')/'previs.json',r)


def enroll_craft(root,generation):
    s,g=K.load(root);K._generation(s,generation);p=policy(s);K.need(K._view(root,s,g)['gates']['previsualize'],'Previsualization must pass before manufacturing engineering');requests={x['id']:x['request'] for x in p['design']['subjects'] if x['route']=='construct'}
    if not requests:return K.status(root)
    for name in requests.values():generation=C.prepare(root,name,generation)['generation']
    return C.enroll(root,requests,generation,'Compile mandatory progressive construction obligations')


def _engineer(root,s):
    p=policy(s);from . import art_direction as A
    A.validate(p['design'],p['source'],required=True);data,e=_previs(root,s);K.need(all(x['passed'] or x.get('status')=='deferred_native_geometry' and x['kind'] in ('mesh_surface_distance','mesh_clearance') for x in data['interfaces'].values()),'Unresolved proxy engineering interfaces')
    from fabrication_engine.production import verify_design
    if 'carrier_contracts' in p['design']:
        K.need(verify_design(p['design'],p['source']['clock'],strict=True)==p['design']['carrier_contracts'],'Engineered carrier dependencies changed')
    plans={};reused={}
    for sid,sub in N.subject_map(s).items():
        if sub['route']=='construct':
            K.need('craftsmanship' in s['contract'],'Compile all mandatory construction plans before engineering acceptance');plan=C.current_plan(root,sid);K.need(plan['request']==sub['request'],'Construction request changed');plans[sid]=K.canonical(plan)
        else:reused[sid]=N.adoption(root,s,sid)
    from . import capability_utilization as U
    _,capability_event=U.plan_proof(root,s)
    from . import design_selection as S
    selection_sha256=S.proof(root,s,compiled_plans=plans)
    return {'previs':e['report_sha256'],'interfaces':data['interfaces'],'construction_plans':plans,'reused_revisions':reused,'capability_plan_sha256':capability_event['sha256'],'design_selection_sha256':selection_sha256}


def review_direction(root,generation,r):
    root=Path(root)
    with K.locked(root):
        s,g=K.load(root);K._generation(s,generation);N.constructed_ready(root,s,g);p=policy(s);doc,plan,bound=N.current_plan(root,s);_base_review(r,('direction_sha256','beats')+ (('timeline_observation','source_review') if p['source']['mode']=='reference' else ()));K.need(r['direction_sha256']==digest(root/'creative_direction.json'),'Review native direction first');K.need(isinstance(r['beats'],list) and len(r['beats'])==len(plan['beats']),'Review every compiled beat')
        for i,(b,x) in enumerate(zip(plan['beats'],r['beats'])):
            K.fields(x,('index','observation'));K.need(x['index']==i,'Native direction review order differs');K.text(x['observation'],'staging observation');b['review']={'visual':True,'notes':x['observation']}
        # Reference reviews must validate against the *new* staged plan. Both files
        # are rolled back on failure. Evidence observations still come from the reviewer.
        plan_path=root/p['source']['plan'];previous=plan_path.read_bytes();ref_path=root/'production_review.json';prev_ref=ref_path.read_bytes() if ref_path.is_file() else None
        try:
            if p['source']['mode']=='reference':
                K.text(r['timeline_observation'],'source cut review');plan['timeline_review']={'approved':True,'notes':r['timeline_observation']}
            write(plan_path,plan)
            if p['source']['mode']=='reference':
                from .review import validate
                source_review=copy.deepcopy(r['source_review']);K.need(source_review.get('plan_sha256') in ('pending',digest(plan_path)),'Reference observations belong to another plan');source_review['plan_sha256']=digest(plan_path);write(ref_path,source_review);validate(root)
            N.current_plan(root,s)
        except BaseException:
            plan_path.write_bytes(previous)
            if prev_ref is None:ref_path.unlink(missing_ok=True)
            else:ref_path.write_bytes(prev_ref)
            raise
        return _register(root,s,'progressive_direction_review',_dir(root,'progressive/reviews')/'direction.json',{'review':r,'plan_sha256':digest(root/p['source']['plan']),'direction_sha256':digest(root/'creative_direction.json')})


def _direction(root,s):
    r,e=_artifact(root,s,'progressive_direction_review');K.need(r['plan_sha256']==digest(K.safe_file(root,policy(s)['source']['plan'])) and r['direction_sha256']==digest(K.safe_file(root,'creative_direction.json')),'Native direction review stale');return r,e


def rehearse(root,run,generation):
    root=Path(root);identifier(run)
    with K.locked(root):
        s,g=K.load(root);K._generation(s,generation);N.constructed_ready(root,s,g);_direction(root,s);base=_dir(root,'progressive/rehearsal');target=base/run;K.need(not target.exists() and not target.is_symlink(),'Run ID already exists')
        with tempfile.TemporaryDirectory(prefix='.rehearsal-',dir=base) as t:
            stage=Path(t)/'run';stage.mkdir();r=N.rehearse(root,s,stage);stage.rename(target)
        K._event(s,'progressive_rehearsal',path=target.relative_to(root).as_posix(),report_sha256=digest(target/'report.json'));K._save(root,s)
    return {'report':r,'path':str(target),'generation':s['generation'],'production_accepted':False}


def authorize_preview(root):
    s,g=K.load(root);p=policy(s);K.need(s['active'] is None,'Interrupted kernel task; recover before rendering');from . import elevation as E;K.need(not E.pending_attempts(root,s),'Review or resolve the previous relevant cinematic experiment before rendering again');N.constructed_ready(root,s,g);_direction(root,s);D.current_source(root,p,native=True);N.verify_rehearsal(root,s,full=True);return s


def register_preview_locked(root,audit,flags,runtime):
    root=Path(root);s=authorize_preview(root);p=policy(s);fp=N.preview_fingerprint(root,s);K.need(audit['sha256']==fp['video_sha256'],'Preview audit mismatch');base=_dir(root,'progressive/native_previews');target=base/uuid.uuid4().hex;target.mkdir();samples=N.capture_required_samples(root,s,target/'samples');r={'schema':'studio-progressive-preview/v1','fingerprint':fp,'audit':audit,'runtime':runtime,'samples':samples,'creative_review_sha256':digest(K.safe_file(root,'creative_review/preview/report.json')),'flags':flags,'scope':'native rendered candidate; no release approval'};write(target/'report.json',r);K.need(fp==N.preview_fingerprint(root,s),'Preview changed during inspection');K._event(s,'progressive_preview',report=(target/'report.json').relative_to(root).as_posix(),report_sha256=digest(target/'report.json'));K._save(root,s);return {'report':str(target/'report.json'),'generation':s['generation'],'production_accepted':False}


def preview(root,jobs=1,resume=False):
    from .workflow import render
    return render(root,'preview',jobs,resume)


def review_preview(root,generation,r):
    root=Path(root)
    with K.locked(root):
        s,g=K.load(root);K._generation(s,generation);p=policy(s);data,e=N.verify_preview(root,s);N.verify_rehearsal(root,s,full=True);_base_review(r,('report_sha256','audio_review','requirements','instances','reuse','flag_reviews','shots','continuous_playback_review')+(('art_direction',) if 'art_direction' in p['design'] else ())+(('surface_studies',) if p['design'].get('surface_studies') else ()));K.need(r['report_sha256']==e['report_sha256'],'Review is not for current native preview');K.need(r['audio_review']==('verified_by_listening' if data['audit']['audio_present'] else 'no_source_audio'),'Listen to actual native preview');K.need(set(r['flag_reviews'])=={str(f['frame']) for f in data['flags']},'Review every suspicious native frame');[K.text(x,'flag observation') for x in r['flag_reviews'].values()]
        if 'art_direction' in p['design']:
            from . import art_direction as A
            A.assess(r['art_direction'],p['design']['art_direction'])
        from . import surface_studies as T13
        T13.assess(root,s,data,r.get('surface_studies',{}))
        K.text(r['continuous_playback_review'],'continuous playback observation');_shot_review(root,r,data['audit']['size'])
        _review_rows(r['requirements'],{x['id']:_frames(*x['interval']) for x in p['design']['requirements']},'requirements');_review_rows(r['instances'],{x['id']:_frames(*x['interval']) for x in p['design']['instances']},'instances')
        subs=N.subject_map(s);reused={sid for sid,x in subs.items() if x['route']=='reuse'};K.need(isinstance(r['reuse'],dict) and set(r['reuse'])==reused,'Review every reused subject');
        for sid in reused:
            frames=sorted({f for x in p['design']['instances'] if x['subject']==sid for f in _frames(*x['interval'])});_review_rows(r['reuse'][sid],{k:frames for k in ('foundation','structure','refinement','surface','function')},'reuse '+sid)
        for x in p['design']['requirements']:
            if x['kind']=='function' and x.get('subject') in reused:K.need(all(i['capabilities'] for i in p['design']['instances'] if i['subject']==x['subject']),'Reused functional asset needs verified native capabilities; subjective review is insufficient')
        return _register(root,s,'progressive_preview_review',_dir(root,'progressive/reviews')/'preview.json',r)


def _shot_review(root,r,size):
    from director_engine.creative import review
    folder=Path(root)/'creative_review/preview';report=review.verified_report(root,'preview',folder,_verified_media_size=size)
    K.need(set(r['shots'])=={x['id'] for x in report['shots']},'Review every native creative shot')
    for sh in report['shots']:
        K.need(set(sh['samples'])<=set(r['shots'][sh['id']]['frames']),'Native shot review must cite every required sample: '+sh['id'])
    review.accept(root,'preview',folder,r['shots'],_verified_media_size=size)


def _native_review(root,s):
    r,e=_artifact(root,s,'progressive_preview_review');data,event=N.verify_preview(root,s);K.need(r['report_sha256']==event['report_sha256'],'Native preview review stale');K.need(data['creative_review_sha256']==digest(K.safe_file(root,'creative_review/preview/report.json')),'Native creative review artifacts changed');_shot_review(root,r,data['audit']['size']);
    if 'art_direction' in policy(s)['design']:
        from . import art_direction as A
        A.assess(r.get('art_direction'),policy(s)['design']['art_direction'])
    from . import surface_studies as T13
    T13.assess(root,s,data,r.get('surface_studies',{}))
    return r,e,event


def _craft(root,s,sid,m):
    K.need('craftsmanship' in s['contract'] and sid in s['contract']['craftsmanship']['plans'],'Mandatory craftsmanship plan missing');p=C.current_plan(root,sid);check=C.check_row(sid,m,p);value=C.verify_check(root,check,K.safe_file(root,check['path']));return value


def proof(root,s,e):
    p=policy(s);_once(root,s,'source',lambda:D.current_source(root,p));task=e['task'];sid=e['subject'];m=e['maturity'];r=e['requirement'];base={'design_sha256':K.canonical(p['design']),'source_sha256':K.canonical(p['source'])}
    if 'carrier_contracts' in p['design']:
        from fabrication_engine.production import verify_design
        K.need(_once(root,s,'carrier_design',lambda:verify_design(p['design'],p['source']['clock'],strict=True))==p['design']['carrier_contracts'],'Protected carrier dependency changed')
    if task=='pf_understand':
        data,ev=_artifact(root,s,'progressive_understanding');K.need(data['design_sha256']==base['design_sha256'] and data['source_sha256']==base['source_sha256'],'Understanding stale');value={'review':ev['sha256']}
    elif task=='pf_previsualize':
        data,ev=_once(root,s,'previs',lambda:_previs(root,s));review,re=_artifact(root,s,'progressive_previs_review');K.need(review['report_sha256']==ev['report_sha256'],'Animatic review stale');value={'animatic':ev['report_sha256'],'review':re['sha256']}
    elif task=='pf_engineer':value=_once(root,s,'engineer',lambda:_engineer(root,s))
    elif m is not None and m<=5:
        sub=N.subject_map(s)[sid]
        if sub['route']=='construct':value={'craftsmanship_sha256':K.canonical(_once(root,s,('craft',sid,m),lambda:_craft(root,s,sid,m)))}
        elif m==0:value={'adoption':_once(root,s,('adoption',sid),lambda:N.adoption(root,s,sid)),'engineering':_once(root,s,'engineer',lambda:_engineer(root,s))['previs']}
        else:
            review,re,pr=_once(root,s,'native_review',lambda:_native_review(root,s));k=('foundation','structure','refinement','surface','function')[m-1];value={'adoption':_once(root,s,('adoption',sid),lambda:N.adoption(root,s,sid)),'review':re['sha256'],'preview':pr['report_sha256'],'observation':review['reuse'][sid][k],'scope':'existing native asset and rendered inspection, not new manufacturing certification'}
    elif task in ('pf_integrate','pf_realize') or m in (6,7):
        data,ev=_once(root,s,'rehearsal',lambda:N.verify_rehearsal(root,s));review,re,pr=_once(root,s,'native_review',lambda:_native_review(root,s));value={'rehearsal':ev['report_sha256'],'preview':pr['report_sha256'],'review':re['sha256']}
        if sid:value['adoption']=_once(root,s,('adoption',sid),lambda:N.adoption(root,s,sid));value['instances']={x['id']:review['instances'][x['id']] for x in p['design']['instances'] if x['subject']==sid}
    elif task.startswith('pf_r_'):
        req=next(x for x in p['design']['requirements'] if x['id']==r);sub=N.subject_map(s).get(sid)
        if req['kind'] in D.INTRINSIC and sub['route']=='construct':
            cp=C.current_plan(root,sid);K.need(any(x['kernel_requirement']==r for x in cp['requirements'].values()),'Intrinsic requirement missing from compiled construction evidence: '+r);value={'craftsmanship_sha256':K.canonical(_once(root,s,('craft',sid,5),lambda:_craft(root,s,sid,5))),'requirement':r}
        else:
            review,re,pr=_once(root,s,'native_review',lambda:_native_review(root,s));value={'review':re['sha256'],'preview':pr['report_sha256'],'observation':review['requirements'][r]}
            if req['kind']=='interaction':data,ev=_once(root,s,'rehearsal',lambda:N.verify_rehearsal(root,s));value['interfaces']={x['id']:data['interfaces'][x['id']] for x in p['design']['interfaces'] if x['requirement']==r}
    elif task=='pf_elevate':
        from .elevation import proof as elevation_proof
        from . import capability_utilization as U
        value={**_once(root,s,'elevation',lambda:elevation_proof(root,s)),'capability_utilization':_once(root,s,'capability_utilization',lambda:U.proof(root,s))}
    elif task=='pf_accept':
        from .acceptance import proof as final_proof
        value=_once(root,s,'acceptance',lambda:final_proof(root,s))
    else:raise ValueError('Unknown production obligation: '+task)
    return {**base,'result':value}


def verify_check(root,check,record_path):
    s,g=K.load(root);e=check['expected'];event=N.last_event(s,'progressive_proof_recorded',task=e['task']);K.need(event is not None and event['sha256']==digest(record_path),'Progressive proof not registered or changed');expected={'schema':'studio-progressive-proof/v1','task':e['task'],'proof':proof(root,s,e)};K.need(K.read(record_path)==expected,'Progressive proof is stale');return expected['proof']


def verify_task(root,task,generation):
    root=Path(root);identifier(task)
    with K.locked(root):
        s,g=K.load(root);K._generation(s,generation);policy(s);K.need(task in K._view(root,s,g)['ready'],'Progressive task not ready: '+task);check=next(c for c in g['obligations'][task]['checks'] if c['kind']==D.CHECK);e=check['expected'];r={'schema':'studio-progressive-proof/v1','task':task,'proof':proof(root,s,e)};_register(root,s,'progressive_proof_recorded',_dir(root,'progressive/evidence')/(task+'.json'),r,task=task)
    return K.verify_task(root,task,s['generation'])


def advance(root,generation):
    s,g=K.load(root);K._generation(s,generation);policy(s);completed=[];unready={}
    while True:
        v=K.status(root);changed=False
        for task in v['ready']:
            if not task.startswith('pf_'):continue
            try:verify_task(root,task,v['generation']);completed.append(task);changed=True;break
            except (ValueError,OSError,KeyError,TypeError,IndexError,RuntimeError,subprocess.SubprocessError) as exc:
                unready[task]=str(exc);v=K.status(root)
        if not changed:break
    return {'verified':completed,'missing_evidence':unready,'kernel':K.status(root)}


def template(root,kind):
    """Return incomplete review input, never silently approve a candidate."""
    s,g=K.load(root);p=policy(s);d=p['design'];base={'reviewer':'','remaining':['PENDING ACTUAL INSPECTION']}
    def rows(items):return {k:{'observation':'','frames':frames} for k,frames in items}
    if kind=='design-selection':
        from . import design_selection as S
        return S.template(root)
    if kind=='understanding':return {**base,**({'art_direction':{k:{'status':'pending','observation':''} for k in d['art_direction']}} if 'art_direction' in d else {}),'beats':[{'index':b['index'],'requirements':b['requirements'],'observation':''} for b in d['beats']]}
    if kind=='previs':
        _,e=_previs(root,s);return {**base,**({'art_direction':{k:{'status':'pending','observation':''} for k in ('visual_identity','form','cinematic','performance')}} if 'art_direction' in d else {}),'report_sha256':e['report_sha256'],'audio_review':'pending','shots':rows((sh['id'],_frames(*sh['interval'])) for b in d['beats'] for sh in b['shots'])}
    if kind=='direction':
        doc,plan,bound=N.current_plan(root,s);r={**base,'direction_sha256':digest(Path(root)/'creative_direction.json'),'beats':[{'index':i,'observation':''} for i in range(len(plan['beats']))]}
        if p['source']['mode']=='reference':
            from .review import template as source_template
            source_review=K.read(source_template(root));source_review['plan_sha256']='pending';r.update(timeline_observation='',source_review=source_review)
        return r
    if kind=='preview':
        data,e=N.verify_preview(root,s);reuse={}
        for sub in d['subjects']:
            if sub['route']=='reuse':
                sid=sub['id'];frames=sorted({f for x in d['instances'] if x['subject']==sid for f in _frames(*x['interval'])});reuse[sid]=rows((k,frames) for k in ('foundation','structure','refinement','surface','function'))
        from director_engine.creative import review
        shots=review.template(review.verified_report(root,'preview',Path(root)/'creative_review/preview',_verified_media_size=data['audit']['size']))
        from . import surface_studies as T13
        return {**base,**({'surface_studies':T13.template(d)} if d.get('surface_studies') else {}),**({'art_direction':{k:{'status':'pending','observation':''} for k in d['art_direction']}} if 'art_direction' in d else {}),'report_sha256':e['report_sha256'],'audio_review':'pending','shots':shots,'continuous_playback_review':'','requirements':rows((x['id'],_frames(*x['interval'])) for x in d['requirements']),'instances':rows((x['id'],_frames(*x['interval'])) for x in d['instances']),'reuse':reuse,'flag_reviews':{str(f['frame']):'' for f in data['flags']}}
    raise ValueError('Unknown review template')


def main(argv=None):
    import json
    a=argparse.ArgumentParser(prog='production_studio.py');sub=a.add_subparsers(dest='op',required=True)
    for op in ('source','template','init','revise','art-direction-template','migrate-art-direction','status','understanding','previsualize','review-previs','design-selection','enroll-craft','verify-task','advance','bindings','apply','review-direction','rehearse','preview','review-preview','publish','candidate','restore-candidate','critique','review-attempt','resolve','refinement-status','final','review-final','release'):
        p=sub.add_parser(op);p.add_argument('project')
        if op in ('init','revise','migrate-art-direction','understanding','review-previs','design-selection','apply','review-direction','review-preview','critique','review-attempt','resolve','review-final'):p.add_argument('input',type=Path)
        if op in ('previsualize','rehearse'):p.add_argument('run')
        if op=='verify-task':p.add_argument('task')
        if op=='source':p.add_argument('--register-hybrid',action='store_true')
        if op=='template':
            p.add_argument('kind',choices=('understanding','previs','design-selection','direction','preview','critique','final'));p.add_argument('--candidate')
        if op in ('candidate','restore-candidate'):p.add_argument('candidate')
        if op=='revise':
            p.add_argument('--reason',required=True);p.add_argument('--replace-foundations',nargs='+',default=[],metavar='SUBJECT')
        if op=='publish':p.add_argument('subject');p.add_argument('asset');p.add_argument('rights',type=Path);p.add_argument('--timeout',type=int,default=1800)
        if op not in ('source','template','art-direction-template','init','status','bindings','apply','preview','final','refinement-status'):p.add_argument('--generation',type=int,required=True)
        if op in ('preview','final'):p.add_argument('--jobs',type=int,default=1);p.add_argument('--resume',action='store_true')
        if op=='apply':p.add_argument('--revise',type=int,nargs='+')
    x=a.parse_args(argv);root=project(x.project);op=x.op
    try:
        if op=='source':r=inspect_source(root,register_hybrid=x.register_hybrid)
        elif op=='template':
            if x.kind=='critique':
                from . import elevation
                K.need(x.candidate is not None,'Critique template requires --candidate');r=elevation.template(root,x.candidate)
            elif x.kind=='final':
                from . import acceptance
                r=acceptance.template(root)
            else:r=template(root,x.kind)
        elif op=='design-selection':
            from . import design_selection as S
            r=S.register(root,x.generation,K.read(x.input))
        elif op=='art-direction-template':r=migration_template(root)
        elif op=='migrate-art-direction':r=migrate_art_direction(root,x.generation,K.read(x.input))
        elif op=='init':r=initialize(root,K.read(x.input))
        elif op=='revise':r=revise(root,x.generation,K.read(x.input),x.reason,replace_foundations=x.replace_foundations)
        elif op=='status':r=K.status(root)
        elif op=='bindings':r=N.bindings(root,K.load(root)[0])
        elif op=='apply':r=N.apply(root,K.read(x.input),x.revise)
        elif op in ('preview','final'):
            from . import workflow
            r=workflow.render(root,op,x.jobs,x.resume)
        elif op in ('candidate','restore-candidate','critique','review-attempt','resolve','refinement-status'):
            from . import elevation
            if op=='candidate':r=elevation.capture(root,x.candidate,x.generation)
            elif op=='restore-candidate':r=elevation.restore(root,x.candidate,x.generation)
            elif op=='refinement-status':r=elevation.status(root)
            else:r=getattr(elevation,op.replace('-','_'))(root,x.generation,K.read(x.input))
        elif op in ('review-final','release'):
            from . import acceptance
            r=acceptance.review_final(root,x.generation,K.read(x.input)) if op=='review-final' else acceptance.release(root,x.generation)
        elif op=='publish':r=N.publish(root,x.subject,x.asset,K.read(x.rights),x.generation,x.timeout)
        elif op in ('previsualize','rehearse'):r=globals()[op](root,x.run,x.generation)
        elif op=='verify-task':r=verify_task(root,x.task,x.generation)
        elif op in ('enroll-craft','advance'):r=globals()[op.replace('-','_')](root,x.generation)
        else:r=globals()[op.replace('-','_')](root,x.generation,K.read(x.input))
        print(json.dumps(r,indent=2));return 0
    except (ValueError,OSError,KeyError,TypeError,IndexError,RuntimeError,subprocess.SubprocessError) as exc:a.exit(1,str(exc)+'\n')
