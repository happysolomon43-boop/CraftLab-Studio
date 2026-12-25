"""Source-bound empirical design trials, not manufacturing or publication authority."""
from pathlib import Path
from . import kernel as K
from reference_engine.common import digest, identifier


def identity(s, sid):
    from .design_selection import context
    p=s['contract']['progressive']; c=context(s)[sid]
    # Selection may change; the subject's intended identity and use may not.
    sub=c['subject']; semantic='actor' if sub['kind'] in ('character','articulated_rig') else sub['kind']
    return K.canonical({'source':p['source'],'subject':{'id':sid,'kind':semantic,'description':sub['description']},'facts':c['facts'],'instances':[x for x in p['design']['instances'] if x['subject']==sid],'beats':[p['design']['beats'][i] for i in c['beats']],'scope':p['design']['scope'],'rights':p['design']['rights'],'thesis':p['design']['thesis'],'art_direction':p['design'].get('art_direction')})


def required(s, sid):
    """Derive an exploration floor from typed facts and actual planned exposure.

    A proxy area is only a conservative screening signal, never a silhouette or
    occlusion measurement. Recurring or prominent actors merit a design trial; sets/props need
    it for visible prominence, recurring design, source-specific facts or use.
    Procedural effects have no construction publication route and are reviewed
    through the production's native cinematic candidate comparisons.
    """
    from .design_selection import context
    from . import progressive_previs as P
    p=s['contract']['progressive']; c=context(s)[sid]; sub=c['subject']; kind=sub['kind']
    if kind=='effect':return {'required':False,'reason':['procedural effect: native cinematic comparison'],'stage':None}
    facts=[v for k,v in c['facts'].items() if k.startswith('requirement:')]
    reasons=[]
    if sid in p['design'].get('reference_landmarks',{}):reasons.append('protected measured reference landmarks')
    if kind in ('character','articulated_rig') and len(c['beats'])>1:reasons.append('recurring actor identity and performance')
    if c['capabilities']:reasons.append('required native capabilities')
    if any(r['kind'] in ('identity','content','function','interaction','performance','material') for r in facts):reasons.append('specific identity, content, material or function')
    if any(r['basis'] in ('stated','observed') for r in facts):reasons.append('source-specific design')
    instances=[x for x in p['design']['instances'] if x['subject']==sid]
    if len(c['beats'])>1 and kind=='set':reasons.append('recurring location')
    if any(x.get('content') for x in instances):reasons.append('story-bearing content')
    # Sample shot and object key boundaries, midpoints, and camera keys. Do not
    # iterate every output frame merely to choose a diagnostic design depth.
    if kind in ('prop','character','articulated_rig') and not reasons:
        for b in p['design']['beats']:
            for sh in b['shots']:
                for x in instances:
                    a=max(sh['interval'][0],x['interval'][0]);z=min(sh['interval'][1],x['interval'][1])
                    if a>=z:continue
                    fs={a,(a+z-1)//2,z-1}|{k['frame'] for k in sh['camera']+x['keys'] if a<=k['frame']<z}
                    for f in fs:
                        project=P.camera_space(P.lerp(sh['camera'],f));_,corners=P.box(x,f);points=[v for v,_ in map(project,corners) if v is not None]
                        if points:
                            xs,ys=zip(*points);area=max(0,min(P.SIZE[0],max(xs))-max(0,min(xs)))*max(0,min(P.SIZE[1],max(ys))-max(0,min(ys)))/(P.SIZE[0]*P.SIZE[1])
                            if area>=(.03 if kind in ('character','articulated_rig') else .08):reasons.append('prominent planned screen exposure');break
                    if reasons:break
                if reasons:break
            if reasons:break
    stage='detail'
    if any(r['kind'] in ('content','material') for r in facts) or any(x.get('content') for x in instances):stage='surface'
    if any(r['kind'] in ('function','interaction','performance') for r in facts) or c['capabilities'] or kind in ('character','articulated_rig') and any(any(k['position']!=x['keys'][0]['position'] for k in x['keys'][1:]) for x in instances):stage='performance'
    return {'required':bool(reasons),'reason':reasons,'stage':stage if reasons else None}


def authorize(root,ctx,options,stage=None):
    from . import progressive as F
    from .design_selection import _asset, _text
    s=ctx['kernel']; K.fields(options,('generation','route','donor','hypothesis'));K._generation(s,options['generation']);K.need('progressive' in s['contract'],'Engineering trials require a registered progressive design');K.need(not (Path(root)/'release.json').exists(),'Released production is immutable')
    # Verified source/previs is required but engineering itself must not be required.
    g=K.validate_contract(s['contract']);K.need(K._view(root,s,g)['gates']['previsualize'],'Complete previsualization before engineering trials')
    sid=ctx['request']['subject'];sub=next(x for x in F.policy(s)['design']['subjects'] if x['id']==sid)
    from visual_asset_engine.construction.publication import kind_for
    kind_for(sub);K.need(options['route'] in ('adapt','construct'),'Unknown authored trial route');_text(options['hypothesis'],'trial hypothesis')
    donor=options['donor'];K.need((donor is not None)==(options['route']=='adapt'),'Adaptation requires an identified donor; original construction has no registry donor')
    if options['route']=='construct':
        K.need(any(x['kind'] not in ('donor','instance') for x in ctx['compiled']['source']['components']),'Original construction must author geometry, not only instance/import an existing model')
    if donor is not None:
        actual=_asset(donor,sub,donor=True);K.need(actual is not None,'Unsupported adaptation donor')
        # A donor identity is not enough: its registered bytes must actually enter
        # the authored geometry recipe. Native procedural donors without portable
        # files must be investigated as an original rebuild instead.
        hashes={x['sha256'] for x in ctx['spec']['sources'] if x['kind']=='donor'};used={digest(Path(ctx['root'])/ctx['inputs'][x['path'] if x['kind']=='donor' else x['foundation_source']]) for x in ctx['compiled']['source']['components'] if x['kind']=='donor' or 'foundation_source' in x}
        K.need(bool(hashes & used & set(actual['files'].values())),'Adaptation trial must consume an exact registered donor geometry file')
    from . import craftsmanship as C
    compiled=C.derive(ctx,trial_stage=stage);K.need(not compiled['blockers'],'Prepare a source-bound trial with all mandatory intrinsic requirements and techniques: '+'; '.join(compiled['blockers']))
    from . import methodology as M, art_direction as A
    A.validate(F.policy(s)['design'],F.policy(s)['source'],required=True)
    methods=M.planned(ctx);K.need(methods,'Engineering trial needs a structural foundation')
    prior=authorize_trial_progress(root,s,sid,stage,methods)
    return {'context_sha256':identity(s,sid),'route':options['route'],'donor':donor,'hypothesis':options['hypothesis'],'methods':methods,'prior_review':prior,'deferred_requirements':compiled['deferred_requirements']}


def trial_proof(root,s,sid,run,*,historical=False):
    from visual_asset_engine.construction import service as S
    from .craftsmanship import _pixel_hash
    from .design_selection import _asset, context
    root=Path(root);identifier(run);hits=[e for e in s['history'] if e.get('event')=='engineering_trial_recorded' and e.get('subject')==sid and e.get('run')==run];K.need(len(hits)==1,'Missing unique controller-registered engineering trial: '+sid+'/'+run);e=hits[0]
    K.need(e['status']=='construction_candidate','Engineering trial did not execute successfully: '+sid+'/'+run)
    v=S.verify(root,sid,run,_trial=True);K.need((historical or v['current']) and v['status']=='construction_candidate' and v['manifest_sha256']==e['manifest_sha256'],'Engineering trial changed or is stale: '+sid+'/'+run)
    path=Path(root)/S.TRIALS/sid/run;m=K.read(path/'manifest.json');x=m['exploration'];K.need(x==e['exploration'] and x['context_sha256']==identity(s,sid),'Trial belongs to another subject/design')
    K.need(m['toolkit_sha256']==S.toolkit_hash(),'Trial toolkit changed; repeat native investigation')
    if x['donor'] is not None:_asset(x['donor'],context(s)[sid]['subject'],donor=True)
    d=K.read(path/'inputs/specification.json');scene=K.read(K.safe_file(path/'inputs',d['scene']));native=K.read(path/'native_receipt.json');views=K.read(path/'views.json');K.need(bool(views),'Trial has no native views')
    pixels={k:_pixel_hash(K.safe_file(path,v['file'])) for k,v in views.items()};cameras={v['id']:v for v in scene['cameras']}
    from . import methodology as M
    methods=M.actual(scene,d,m,native,K.read(path/'reopened.json'));K.need(methods==x.get('methods'),'Executed structural methodology differs from trial authorization')
    return {'run':run,'manifest_sha256':v['manifest_sha256'],'current':v['current'],'methods':methods,'route':x['route'],'donor':x['donor'],'stage':m['stage'],'request':m['request_path'],'geometry_sha256':native['geometry_sha256'],'scene_sha256':native['scene_sha256'],'pixels':pixels,'cameras':cameras,'files':{(path/val['file']).relative_to(root).as_posix():m['files'][val['file']] for val in views.values()},'sequence':native.get('sequence'),'rigs':K.read(path/'reopened.json').get('rigs',{}),'motion':K.read(path/'reopened.json').get('motion',{}),'operations':{c['id']:c['kind'] for c in scene['components'] if c['id'] in native['state']['objects']}}


def compare_trials(a,b,*,geometry):
    K.need(a['run']!=b['run'],'Compare different trial runs');K.need(a['scene_sha256']!=b['scene_sha256'] or a['geometry_sha256']!=b['geometry_sha256'],'Trial inputs/results are not distinct')
    if geometry:K.need(a['geometry_sha256']!=b['geometry_sha256'],'Anatomical or structural exploration requires distinct evaluated geometry')
    common={k for k in a['pixels'].keys() & b['pixels'].keys() if a['cameras'][k]==b['cameras'][k]}
    K.need(any(a['pixels'][k]!=b['pixels'][k] for k in common),'Compare materially different decoded pixels with a shared camera configuration')


def _trial_reviews(s,sid,run=None):
    return [e for e in s['history'] if e.get('event')=='engineering_artistic_review' and e.get('subject')==sid and e.get('context_sha256')==identity(s,sid) and (run is None or e.get('run')==run)]


def review_proof(root,s,sid,p):
    events=_trial_reviews(s,sid,p['run']);K.need(len(events)==1,'Inspect and register the trial artistic review before proceeding: '+p['run'])
    e=events[0];path=K.safe_file(root,e['path']);K.need(digest(path)==e['sha256'],'Registered artistic review changed')
    data=K.read(path);K.need(data['manifest_sha256']==p['manifest_sha256'] and data['methods']==p['methods'] and data['context_sha256']==identity(s,sid),'Artistic review belongs to another trial/design')
    return {**data['review'],'review_sha256':e['sha256']}


def current_trial_events(root,s,sid):
    """Require current native evidence, while retaining immutable older diagnostics.

    A changed toolchain requires fresh trials. Superseded receipts cannot count
    toward selection or force a review that the current verifier cannot accept.
    Verify their manifest identity before excluding them.
    """
    from visual_asset_engine.construction import service as S
    context=identity(s,sid);toolkit=S.toolkit_hash();result=[]
    for e in s['history']:
        if e.get('event')!='engineering_trial_recorded' or e.get('subject')!=sid or e.get('status')!='construction_candidate' or e.get('exploration',{}).get('context_sha256')!=context:continue
        path=K.safe_file(root,f'{S.TRIALS}/{identifier(sid)}/{identifier(e["run"])}/manifest.json')
        K.need(digest(path)==e['manifest_sha256'],'Registered engineering trial manifest changed')
        m=K.read(path);K.need(m.get('subject')==sid and m.get('run')==e['run'] and m.get('exploration')==e['exploration'],'Registered engineering trial identity changed');K.sha(m['toolkit_sha256'])
        if m['toolkit_sha256']==toolkit:result.append(e)
    return result


def authorize_trial_progress(root,s,sid,stage,methods):
    from . import methodology as M
    from visual_asset_engine.construction.contracts import STAGES
    K.need(stage in STAGES,'Unknown engineering trial stage')
    events=current_trial_events(root,s,sid)
    prior=[]
    for e in events:
        reviews=_trial_reviews(s,sid,e['run']);K.need(len(reviews)==1,'Review the previous successful trial before further construction: '+e['run'])
        p=trial_proof(root,s,sid,e['run'],historical=True);prior.append((p,review_proof(root,s,sid,p)))
    same=[(p,r) for p,r in prior if not M.distinct(p['methods'],methods)]
    if same:
        previous,r=same[-1]
        K.need(r['disposition']!='reject','Rejected structural methodology requires a genuinely different approach')
        if r['disposition']=='refine':K.need(STAGES.index(stage)<=STAGES.index(previous['stage']),'Resolve the local artistic defect before deeper investment')
    if required(s,sid)['required'] and stage!='structure':
        K.need(any(r['disposition']=='viable' and p['stage']=='structure' and M.signature(p['methods'])==M.signature(methods) for p,r in same),'Review a viable structure-stage trial of this methodology before detailed or functional work')
    return same[-1][0]['run'] if same else None


def trial_review_template(root,sid,run):
    from . import art_direction as A
    s,_=K.load(root);p=trial_proof(root,s,sid,run,historical=True)
    return {'schema':'studio-engineering-artistic-review/v1','subject':sid,'run':run,'manifest_sha256':p['manifest_sha256'],'reviewer':'','disposition':'pending','criteria':{k:{'status':'pending','observation':''} for k in A.criteria(s,sid,p['stage'])},'views':list(p['files']),'defects':{},'progress':{},'context':A.criteria(s,sid,p['stage']),'methods':p['methods']}


def register_trial_review(root,sid,run,generation,r):
    from . import art_direction as A, progressive as F
    root=Path(root)
    with K.locked(root):
        s,_=K.load(root);K._generation(s,generation);K.need(not (root/'release.json').exists(),'Released production is immutable');p=trial_proof(root,s,sid,run,historical=True)
        K.need(not _trial_reviews(s,sid,run),'Artistic trial review is immutable; execute a new candidate')
        K.fields(r,('schema','subject','run','manifest_sha256','reviewer','disposition','criteria','views','defects','progress'),('context','methods'))
        K.need(r['schema']=='studio-engineering-artistic-review/v1' and r['subject']==sid and r['run']==run and r['manifest_sha256']==p['manifest_sha256'],'Wrong artistic review identity');K.text(r['reviewer'],'reviewer')
        deficits=A.assess(r['criteria'],A.criteria(s,sid,p['stage']),allow_deficit=True);K.need(isinstance(r['views'],list) and r['views'] and len(r['views'])==len(set(r['views'])) and set(r['views'])==set(p['files']),'Inspect every actual verified trial view')
        K.need(isinstance(r['defects'],dict) and set(r['defects'])==set(deficits),'Diagnose every deficient criterion')
        for k,v in r['defects'].items():
            K.fields(v,('level','cause','next_action'));K.need(v['level'] in ('local','foundation'),'Unknown defect level');A.observation(v['cause'],'defect cause');A.observation(v['next_action'],'next correction')
        disposition=r['disposition'];K.need(disposition in ('viable','refine','reject'),'Choose a definite artistic trial disposition')
        K.need((disposition=='viable')==(not bool(deficits)),'Only a trial without applicable artistic deficits is viable')
        if disposition=='refine':K.need(all(x['level']=='local' for x in r['defects'].values()),'A foundation defect requires methodological reconsideration')
        path=Path(root)/'engineering_trials'/sid/run/'manifest.json';prior=K.read(path)['exploration']['prior_review'];progress=r['progress'];K.need(isinstance(progress,dict),'Progress must be mapped to the previous trial defects')
        if prior:
            previous=trial_proof(root,s,sid,prior,historical=True);prev_review=review_proof(root,s,sid,previous)
            K.need(set(progress)==set(prev_review['defects']),'Account for every prior defect')
            if progress:
                compare_trials(previous,p,geometry=any(k in ('form','subject_identity','visual_identity') or k.startswith('requirement:') for k in progress))
                for k,x in progress.items():
                    K.fields(x,('status','observation'));A.observation(x['observation'],'progress observation');K.need(x['status'] in ('resolved','improved','unchanged'),'Unknown progress disposition');K.need((x['status']=='resolved')==(k not in deficits),'Resolution must agree with current artistic criterion')
                if disposition!='reject':K.need(all(x['status']!='unchanged' for x in progress.values()),'Persistent defect without demonstrated improvement requires methodological reconsideration')
        else:K.need(not progress,'No prior trial defects to resolve')
        data={'context_sha256':identity(s,sid),'manifest_sha256':p['manifest_sha256'],'methods':p['methods'],'review':{k:v for k,v in r.items() if k not in ('context','methods')}}
        return F._register(root,s,'engineering_artistic_review',F._dir(root,'progressive/engineering_reviews/'+sid)/(run+'.json'),data,subject=sid,run=run,context_sha256=data['context_sha256'])


def failed_method_proof(root,s,sid,run):
    """A completed native alternative that fails a protected mapped assertion.

    Crashes, timeouts, missing executables and unexecuted proposals do not qualify.
    This is evidence of a tested but unsuccessful alternative, not a claim that
    an entire family is impossible or a waiver of the winner's requirements.
    """
    from visual_asset_engine.construction import service as S, assertions, specification
    identifier(run);hits=[e for e in s['history'] if e.get('event')=='engineering_trial_recorded' and e.get('subject')==sid and e.get('run')==run]
    K.need(len(hits)==1 and hits[0]['status']=='failed','No registered failed methodology trial');e=hits[0];base=Path(root)/S.TRIALS/sid/run
    v=S.verify(root,sid,run,_trial=True);m=K.read(K.safe_file(base,'manifest.json'));K.need(v['manifest_sha256']==e['manifest_sha256'] and m['exploration']==e['exploration'] and m['exploration']['context_sha256']==identity(s,sid) and m['toolkit_sha256']==S.toolkit_hash(),'Failed trial evidence changed or is stale')
    K.need(m['runtime'] is not None and m['error'].startswith('Native assertion failed '),'Only a completed native trial with a failed mapped assertion can support a limited comparison')
    rid=m['error'].removeprefix('Native assertion failed ');d=K.read(K.safe_file(base,'inputs/specification.json'));r=next((q for q in d['requirements'] if q['id']==rid and q['mandatory']),None);K.need(r is not None and rid in m['requirement_map'],'Failed assertion must map to a mandatory protected requirement')
    kr=next((x for x in s['contract']['progressive']['design']['requirements'] if x['id']==m['requirement_map'][rid] and x.get('subject')==sid),None);K.need(kr is not None and kr['description']==r['description'],'Failed alternative does not test the protected design fact')
    c,_,_,_=specification.validate(base/'inputs',d);report=K.read(K.safe_file(base,'reopened.json'));native=K.read(K.safe_file(base,'native_receipt.json'))
    # Re-evaluate the native contract, including preceding integrity checks. Only
    # the exact assertion failure may be credited as a completed failed attempt.
    try:S.validate_native(base,m['stage'],d,c,m['runtime'])
    except ValueError as exc:K.need(str(exc)==m['error'],'Failed trial does not reproduce the registered native assertion')
    else:raise ValueError('Failed trial assertion unexpectedly passes')
    K.need(native['scene_sha256']==K.canonical(c['source']) and any(not assertions.check(a,r['component'],report) for a in r.get('assertions',[])),'No evaluated failed native assertion')
    from . import methodology as M
    methods=M.actual(c['source'],d,m,native,report);K.need(methods==e['exploration']['methods'],'Failed trial method lineage differs')
    return {'run':run,'methods':methods,'manifest_sha256':e['manifest_sha256'],'failed_requirement':kr['id'],'error':m['error'],'route':m['exploration']['route']}


def validate(root,s,sid,row):
    from visual_asset_engine.construction.contracts import STAGES
    from .design_selection import context, _asset
    from . import methodology as M, art_direction as A
    floor=required(s,sid);out={};routes=row['alternatives'];selection=row['selection'];sub=context(s)[sid]['subject']
    K.need(not routes['reuse'].get('trials') and all(routes[r].get('inspection') is None for r in ('adapt','construct')),'Trials belong to authored routes; registry inspections belong to reuse')
    for route in ('adapt','construct'):
        ids=routes[route].get('trials',[]);K.need(isinstance(ids,list) and len(ids)<=256 and all(isinstance(i,str) for i in ids) and len(ids)==len(set(ids)),'Trial list must contain distinct run IDs')
        proofs=[trial_proof(root,s,sid,i,historical=True) for i in ids];K.need(all(p['route']==route for p in proofs),'Trial route differs from comparison')
        if proofs:
            for p in proofs:
                # The registered trial review already binds every native view; do not
                # force duplicate image citations for an entire exploration history.
                p['artistic_review']=review_proof(root,s,sid,p)
            out[route]=proofs
    reuse=routes['reuse'];inspection=reuse.get('inspection');inspected=None
    if inspection is not None:
        K.need(reuse['asset'] is not None,'Inspection needs an exact reuse asset');inspected=inspection_proof(root,s,sid,inspection,reuse['asset']);K.need(any(v['kind']=='inspection' and v['path'] in inspected['files'] for v in reuse['views']),'Cite the actual registered reuse inspection view')
        dep=_asset(reuse['asset'],sub);inspected['methods']={'registry':M.registry_family(dep)};inspected['foundation']=dep.get('atelier',{}).get('starter')
        A.assess(row.get('reuse_artistic_review'),A.criteria(s,sid,'surface'),allow_deficit=selection!='reuse')
        inspected['artistic_review']=row['reuse_artistic_review']
    additional=[];extras=row.get('registry_alternatives',[]);K.need(isinstance(extras,list) and len(extras)<=12,'Bound additional registry comparisons')
    for extra in extras:
        K.fields(extra,('asset','inspection','assessment','comparison','reason'));K.need(extra['comparison'] in ('inferior','equivalent'),'Resolve stronger or unresolved registry alternatives before adoption');A.observation(extra['reason'],'registry comparison rationale')
        dep=_asset(extra['asset'],sub);p=inspection_proof(root,s,sid,extra['inspection'],extra['asset']);p['methods']={'registry':M.registry_family(dep)};p['foundation']=dep.get('atelier',{}).get('starter');A.assess(extra['assessment'],A.criteria(s,sid,'surface'),allow_deficit=extra['comparison']=='inferior');p['artistic_review']=extra['assessment'];p['asset']=extra['asset'];additional.append(p)
    registry=([inspected] if inspected else [])+additional
    K.need(len({x['run'] for x in registry})==len(registry),'Duplicate registry inspection')
    authored=[p for ps in out.values() for p in ps]
    if not floor['required']:
        if row.get('selected_trial') is not None:
            K.need(any(p['run']==row['selected_trial'] and p['current'] and p['artistic_review']['disposition']=='viable' and p['route']==selection and p['request']==sub.get('request') and p['donor']==routes[selection]['asset'] for p in authored),'Incidental trial adoption requires exact viable selected trial')
        return {'floor':floor,'trials':out,'inspection':inspected,'additional_inspections':additional,'selected_run':row.get('selected_trial')}
    candidates=authored+registry
    executed={e['run'] for e in current_trial_events(root,s,sid)}
    K.need(executed<={p['run'] for p in authored},'Account for all successful current-context authored trials before selection')
    K.need(len({p['run'] for p in candidates})==len(candidates),'Use distinct run IDs across authored and inspected alternatives')
    K.need(candidates,'Consequential subject requires successful authored or inspected specialist evidence: '+sid)
    if reuse['asset'] is not None and reuse['status']!='blocked':K.need(inspected is not None,'Consequential reuse comparison requires a native registry inspection: '+sid)
    if selection=='reuse':
        K.need(inspected is not None,'Consequential reuse requires a native registry inspection: '+sid);winner=inspected
    else:
        selected=[p for p in authored if p['route']==selection and p['request']==sub['request'] and p['donor']==routes[selection]['asset'] and p['current'] and p['artistic_review']['disposition']=='viable' and STAGES.index(p['stage'])>=STAGES.index(floor['stage'])]
        if floor['stage']=='performance' and sub['kind'] in ('character','articulated_rig'):selected=[p for p in selected if p['rigs'] or p['motion']]
        K.need(selected,'Selected authored design needs a current artistically viable trial of its exact request at '+floor['stage']+': '+sid)
        if row.get('selected_trial') is not None:selected=[p for p in selected if p['run']==row['selected_trial']]
        K.need(len(selected)==1,'Identify the exact winning authored trial');winner=selected[0]
        K.need(any(v['kind']=='inspection' and v['path'] in winner['files'] for v in routes[selection]['views']),'Cite an actual view of the winning authored trial')
    if routes['adapt']['asset'] is not None and routes['adapt']['status']!='blocked':K.need(any(p['route']=='adapt' for p in authored),'Viable adaptation donor requires an executed adaptation trial: '+sid)
    # Compare methodology, not cosmetic variation. A rejected early structure
    # study is evidence of investigation; it need not be rigged or rendered as a film.
    compared=[]
    for other in candidates:
        if other['run']==winner['run']:continue
        # Distinct calibrated anatomical foundations are meaningful comparisons,
        # unlike two wardrobe variants on the same underlying body.
        different_foundation=winner.get('foundation') and other.get('foundation') and winner['foundation']!=other['foundation']
        if not M.distinct(winner['methods'],other['methods']) and not different_foundation:continue
        if other in authored and winner in authored:
            try:compare_trials(winner,other,geometry=True)
            except ValueError:continue
        elif winner in registry and other in registry:
            common={k for k in winner['pixels'].keys() & other['pixels'].keys() if winner['cameras'].get(k)==other['cameras'].get(k) and k in winner['cameras']}
            if not any(winner['pixels'][k]!=other['pixels'][k] for k in common):continue
        elif set(winner['pixels'].values())==set(other['pixels'].values()):continue
        compared.append(other['run'])
    failed_ids=row.get('failed_method_trials',[]);K.need(isinstance(failed_ids,list) and len(failed_ids)<=32 and all(isinstance(i,str) for i in failed_ids) and len(set(failed_ids))==len(failed_ids),'Use distinct bounded failed methodology IDs')
    failed=[failed_method_proof(root,s,sid,i) for i in failed_ids]
    limited=[p['run'] for p in failed if M.distinct(winner['methods'],p['methods'])]
    K.need(compared or limited,'Consequential subject requires genuinely different executed structural methodologies or calibrated anatomical foundations, not parameter variants: '+sid)
    groups=M.discover(s,sid,include_foundations=False);method_review=M.review_discovery(row.get('methodology_review'),groups,candidates,failed=failed)
    if not compared:
        K.need(all(x['status']=='blocked' for name,x in routes.items() if name!=selection),'Limited comparison requires explicit blocked alternative routes, not an untested equivalent or inferior claim')
    from . import reference_landmarks as L
    landmarks=L.compare(root,s,sid,winner,row.get('landmark_review',{}))
    return {'floor':floor,'trials':out,'inspection':inspected,'additional_inspections':additional,'selected_run':winner['run'],'compared_runs':compared,'failed_methods':failed,'comparison_scope':'comparative' if compared else 'limited_by_demonstrated_native_failure','methodology_review':method_review,'reference_landmarks':landmarks}


def inspection_frames(count):
    K.integer(count,1,120,'inspection frame count')
    return sorted({0,(count-1)//2,count-1})


def registry_bake(s,sid,asset):
    """Inspect the exact reusable representation through the normal scene builder."""
    from .design_selection import _asset, context
    from reference_engine.runtime import town
    from character_engine.atelier import implicit
    from rigging_engine.native_armature import bind
    from physics_engine.assets import resolve
    from cinematic_engine import config
    from visual_asset_engine.construction.publication import native_metadata
    c=context(s)[sid];dep=_asset(asset,c['subject']);kind=asset['kind'];name=asset['id'];K.need(dep is not None,'Procedural effects are inspected in the native production candidate')
    fps=s['contract']['progressive']['source']['clock']['fps'];start=0;count=3
    if 'native_collection' in dep['capabilities']:
        _,_,receipt=native_metadata(kind,name);timing=receipt['timing']
        if timing['animated']:start=timing['interval'][0];fps=timing['fps'];count=min(3,timing['interval'][1]-start)
    if kind=='articulated_rig' and 'native_collection' not in dep['capabilities']:
        from rigging_engine.native_armature import get, verify_rebind_receipt
        directory,meta,doc=get(name);count=min(3,int(doc['frames'][-1]['time']*fps+1e-8))
        if 'rebind_receipt.json' in meta['files']:
            row=verify_rebind_receipt(K.read(directory/'rebind_receipt.json'),directory/'model.blend',doc,meta['collection'],meta['armature']);cache=row.get('cache')
            count=min(3,int(doc['frames'][-1]['time']*fps+1e-8)+1)
            if cache:
                K.need(fps==cache['fps'],'Wardrobe cache clock differs from production; reconstruct for the required frame rate')
                count=cache['last']-cache['first']+1
        K.need(count>=1,'Rig lacks a diagnostic frame')
    # Three controlled angles; short animated donors may only have one sample.
    # Camera target is a design envelope, not a claim of measured asset dimensions.
    scene=town().anim.Scene('design_inspection',duration=count/fps,set_name=name if kind=='set' else 'baseplate');scene.production_fps=fps;scene.production_frame_start=start
    instance=name if kind=='set' else 'subject';rigs={}
    if kind=='character':
        actor=scene.actor(instance,avatar=name);rigs=implicit({instance:actor},{})
        K.need(bool(rigs)==('atelier' in dep),'Pinned character foundation differs from its registered representation')
    elif kind=='articulated_rig':
        scene.actor(instance,avatar='ben');rigs={instance:{'asset':name}}
    elif kind=='prop':scene.props.append(resolve(name,instance,(0,0,0)))
    if rigs:bind(scene,rigs)
    sizes=[x['size'] for x in s['contract']['progressive']['design']['instances'] if x['subject']==sid];size=[max(v[i] for v in sizes) for i in range(3)];distance=max(3.,max(size)*2.8);target=max(.1,size[2]*.5)
    if kind=='set':
        import math
        shots=[sh for b in s['contract']['progressive']['design']['beats'] if b['index'] in c['beats'] for sh in b['shots']]
        for i in range(count):
            cam=shots[min(len(shots)-1,i*len(shots)//count)]['camera'][0];x,y,z=[a-b for a,b in zip(cam['eye'],cam['target'])];dist=math.sqrt(x*x+y*y+z*z);tx,ty,tz=cam['target'];scene.cut(i/fps,tx=tx,ty=ty,tz=tz,dist=dist,az=math.degrees(math.atan2(-x,y)),el=math.degrees(math.asin(z/dist)),fov=cam['fov'])
    else:
        for i,az in zip(inspection_frames(count),(0,45,-45)):scene.cut(i/fps,tx=0,ty=0,tz=target,dist=distance,az=az,el=10,fov=48)
    scene.requirement_frame_start=start;scene.requirement_bindings=[{'id':'design_inspection','kind':kind,'asset_id':name,'instance':instance,'dependency':dep,'spans':[{'beat':0,'start_frame':start,'end_frame':start+count,'placement':{}}]}]
    data=scene.bake(fps);data['cinematic']=config.resolve({'profile':'cinematic'});return data


def _verify_inspection_outputs(path,data,report):
    from director_engine.creative.requirements import verify_render
    from PIL import Image
    from .craftsmanship import _pixel_hash
    count=len(data['frames']);samples=inspection_frames(count);K.need(report.get('still_frames')==samples and report.get('image_dependencies',{}).get('missing')==[],'Incomplete native registry inspection')
    verify_render(data,report)
    # Require visibility observations for actual loaded subject geometry, not merely
    # a successful render of the empty diagnostic background.
    obs=report.get('required_camera_observations',[]);K.need(len(obs)==len(samples) and {x['local_frame'] for x in obs}==set(samples) and all(x['id']=='design_inspection' and x['mesh_count']>0 and x['sampled_vertices']>0 for x in obs) and (data['requirement_bindings'][0]['kind']=='set' or any(x['projected_inside']>0 for x in obs)),'Missing native geometry camera observations')
    expected={f'{i+1:04d}.png' for i in samples};K.need({p.name for p in (path/'frames').iterdir()}==expected,'Incomplete native inspection views')
    out={}
    for name in sorted(expected):
        p=K.safe_file(path,'frames/'+name)
        with Image.open(p) as im:K.need(im.size==(540,960),'Native inspection frame size differs')
        out['frames/'+name]=_pixel_hash(p)
    return out


def inspect_registry(root,sid,run,asset,generation,timeout=1800):
    from . import progressive as F, progressive_design as D, cache
    from .design_selection import _asset, context
    from visual_asset_engine.construction import service
    from character_engine.atelier import prepare_portraits
    from reference_engine.common import ROOT,B,write
    import settings, subprocess, tempfile
    from blender_runtime import run_native
    root=Path(root).resolve();identifier(sid);identifier(run);K.integer(timeout,1,86400,'inspection timeout')
    with K.locked(root):
        s,g=K.load(root);K._generation(s,generation);D.current_source(root,F.policy(s),native=True);K.need(not (root/'release.json').exists(),'Released production is immutable');K.need(K._view(root,s,g)['gates']['previsualize'],'Complete previsualization before inspection')
        dep=_asset(asset,context(s)[sid]['subject']);K.need(dep is not None,'Inspect procedural effects in native cinematic context');data=registry_bake(s,sid,asset)
        base=F._dir(root,'engineering_inspections/'+sid);dest=base/run;K.need(not dest.exists() and not dest.is_symlink(),'Inspection ID already used');exe=settings.blender_exe(required=False);K.need(exe,'Blender unavailable; no native registry inspection can be credited');runtime=cache.renderer_identity(exe)
        with tempfile.TemporaryDirectory(prefix='.inspection-',dir=base) as tmp:
            path=Path(tmp)/'result';path.mkdir();(path/'frames').mkdir();bake=path/'bake.json';prepare_portraits(data,bake);write(bake,data);before=service.scan(path)
            with (path/'render.log').open('wb') as log:
                run_native([exe,'-b','--disable-autoexec','--python-exit-code','1','--python',str(B/'render/blender_render.py'),'--',str(bake),str(path/'frames'),'--res','540x960','--samples','16','--quality','preview','--still-frames',','.join(map(str,inspection_frames(len(data['frames']))))],cwd=ROOT,stdout=log,stderr=subprocess.STDOUT,check=True,timeout=timeout)
            report=K.read(path/'cinematic_render_report.json');pixels=_verify_inspection_outputs(path,data,report);K.need(report['blender_runtime']['version']==runtime[2]['version'],'Inspection runtime differs');K.need(all(digest(K.safe_file(path,n))==h for n,h in before.items()),'Native inspection changed authored inputs')
            K.need(cache.renderer_identity(exe)==runtime and _asset(asset,context(s)[sid]['subject'])==dep,'Inspection asset or runtime changed during render');K.need(K.load(root)[0]['generation']==generation,'Production changed during inspection');D.current_source(root,F.policy(s),native=True)
            m={'schema':'studio-engineering-inspection/v1','subject':sid,'run':run,'context_sha256':identity(s,sid),'asset':asset,'dependency':dep,'runtime':runtime,'toolkit_sha256':inspection_toolkit(),'pixels':pixels,'files':service.scan(path),'production_accepted':False};write(path/'manifest.json',m);path.rename(dest)
        K._event(s,'engineering_inspection_recorded',subject=sid,run=run,path=(dest/'manifest.json').relative_to(root).as_posix(),sha256=digest(dest/'manifest.json'));K._save(root,s)
        return {'run':run,'path':dest.relative_to(root).as_posix(),'manifest_sha256':digest(dest/'manifest.json'),'generation':s['generation'],'production_accepted':False}


def inspection_toolkit():
    from reference_engine.common import ROOT
    from .cache import fingerprint
    # Renderer plus the authoring modules that assemble its diagnostic inputs.
    names=('bounce','character_engine','rigging_engine','physics_engine','cinematic_engine','fabrication_engine','visual_asset_engine','director_engine','world_engine')
    paths=[p for name in names for p in (ROOT/name).rglob('*.py') if 'vendor' not in p.parts]+[Path(__file__)]
    return fingerprint(paths)


def inspection_proof(root,s,sid,run,asset):
    from .design_selection import _asset, context
    from visual_asset_engine.construction import service
    root=Path(root);identifier(run);matches=[e for e in s['history'] if e.get('event')=='engineering_inspection_recorded' and e.get('subject')==sid and e.get('run')==run];K.need(len(matches)==1,'Missing controller-registered native reuse inspection: '+sid);e=matches[0];p=K.safe_file(root,e['path']);K.need(digest(p)==e['sha256'],'Registry inspection manifest changed');m=K.read(p);base=p.parent
    K.need(m['schema']=='studio-engineering-inspection/v1' and m['subject']==sid and m['run']==run and m['asset']==asset and m['context_sha256']==identity(s,sid) and m['production_accepted'] is False,'Registry inspection belongs to another candidate or design');K.need(m['dependency']==_asset(asset,context(s)[sid]['subject']),'Registry inspection asset revision changed');K.need(service.scan(base)==m['files'] and inspection_toolkit()==m['toolkit_sha256'],'Registry inspection files or toolkit changed')
    data=K.read(base/'bake.json');report=K.read(base/'cinematic_render_report.json');K.need(_verify_inspection_outputs(base,data,report)==m['pixels'],'Registry inspection decoded evidence changed');return {'run':run,'manifest_sha256':e['sha256'],'pixels':m['pixels'],'cameras':{f'frames/{i+1:04d}.png':data['frames'][i]['cam'] for i in inspection_frames(len(data['frames']))},'files':{(base/name).relative_to(root).as_posix():m['files'][name] for name in m['pixels']}}
