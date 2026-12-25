"""Compulsory intrinsic craftsmanship obligations for enrolled subjects.

This module does not replace native construction, scene adoption or artistic review.
It compiles supported specification facts into compulsory specialist work and binds
M0--M5 to actual, revision-specific construction evidence. Unsupported requirements
remain blockers. The instrument catalogue remains guidance, never acceptance.
"""
from pathlib import Path
import argparse
import copy
import json
import math
import hashlib

from reference_engine.common import digest, identifier, project, write
from . import kernel as K
from . import tool_selection
from visual_asset_engine.construction import service, techniques, specification
from visual_asset_engine.construction.contracts import STAGES, rows

SCHEMA = 'studio-craftsmanship/v1'
EVIDENCE_SCHEMA = 'studio-craft-evidence/v1'
CHECK = 'craftsmanship'
STAGE = {1:'structure', 2:'structure', 3:'detail', 4:'surface', 5:'final'}
INTRINSIC = {'identity','geometry','material','content','function'}
# Rules are deliberately based on typed data, not keywords in narrative prose.
DOMAIN = {'architecture':('measured-architecture',), 'environment':('environment-artist',),
          'object':('prop-artist',), 'character':('character-artist',),
          'surface':('materials',), 'existing':()}
COMPONENT = {'wall':('measured-architecture','procedural-modeling'),
             'span':('complex-assembly','procedural-modeling'),
             'donor':('donor-adaptation',), 'panel':('exact-graphics','uv-workflow','texture-workflow'),
             'fabrication':('exact-graphics','uv-workflow','texture-workflow','complex-assembly'), 'text':('exact-graphics',), 'lathe':('procedural-modeling',),
             'profile':('procedural-modeling',), 'tube':('procedural-modeling',),
             'instance':('scene-assembly',)}
AUTO = {'blender-director','blender-modeler','camera-cinematography','materials','lighting',
        'lookdev','rendering','qa-review','evidence-review','reference-camera','rigging',
        'deformation-audit','animation','scene-assembly','organic-construction','host-fit',
        'export-pipeline'} | {x for v in DOMAIN.values() for x in v} | {x for v in COMPONENT.values() for x in v}



# Native operations are bounded implementations, not the entire review catalogue.
OPERATIONS = {
    'box':('explicit dimensions','rectangular mesh'), 'sphere':('radius and optional scale','sphere mesh'),
    'cylinder':('radius, depth and segments','cylindrical mesh'),
    'lathe':('measured radial profile','rotational mesh'), 'profile':('planar profile and depth','extruded mesh'),
    'tube':('sampled path and radius','swept geometry'), 'mesh':('explicit vertices and faces','authored mesh'),
    'wall':('endpoints, thickness, height and apertures','partitioned wall assembly'),
    'text':('exact text and compatible font','physical lettering'),
    'panel':('physical dimensions, registered images and state schedule','UV-mapped content carrier'),
    'custom':('authorized trusted Python and declared outputs','authored native geometry'),
    'instance':('preceding compatible native prototype','instance preserving prototype material'),
    'donor':('registered static GLB, part mapping and fit','bounded adapted donor mesh'),
    'fabrication':('local source recipe and protected resources','welded native geometry and exact packed surface atlas'),
    'span':('two measured neighbours, cross-section and embed distances','measured spanning member'),
}


def operation_catalog():
    return {k:{'implementation':'visual_asset_engine.construction.native.build',
               'inputs':v[0],'output':v[1],'runtime':'configured supported Blender',
               'maturity':'M1-M5 according to component stage',
               'evidence':['stable component mapping','evaluated bounds','native report','reopened report','rendered views'],
               'limitations':'bounded construction recipe; no arbitrary representation compatibility claim'} for k,v in sorted(OPERATIONS.items())}


def catalog():
    """Every catalogue entry is accounted for; a method is not an executable algorithm."""
    entries = {}
    for name, row in sorted(techniques.CATALOG.items()):
        entries[name] = {'role':row['role'],'stage':row['stage'],'requires':row['requires'],
                         'trigger':'typed_rule_or_explicit' if name in AUTO else 'explicit_engineering_or_design_intent',
                         'method':row['method'],'review':row['review'],
                         'evidence_class':'specialist_review_methodology; native checks separately compiled'}
    return entries



def manifest():
    import settings
    runtime=settings.blender_exe(required=False)
    return {'schema':'studio-capability-manifest/e1',
            'runtime':{'blender':runtime,'status':'configured_unverified' if runtime else 'unavailable'},
            'techniques':catalog(),'construction_operations':operation_catalog(),
            'legacy_requirement_candidates':{k:[{'instrument':name,'prerequisites':list(inputs),'acceptance':'planning guidance only; native adapter required'} for name,inputs in v] for k,v in tool_selection.WORKFLOWS.items()},
            'legacy_capability_tags':{k:sorted(v) for k,v in tool_selection.CAPABILITIES.items()},
            'acceptance_scope':'Intrinsic M0–M5 for enrolled construction subjects; production controller verifies contextual and cinematic adoption, elevation and final acceptance. Publication is bounded to supported native collections for props, articulated actors and sets.'}


def instruments(requirement, facts, capability=None):
    """Return all eligible/missing candidates, not a first-eligible winner.

    Runtime and facts supplied here are planning inputs only. Actual proof is supplied
    by native candidate checks, never this catalogue response.
    """
    r = tool_selection.resolve_all(requirement, facts, capability=capability)
    candidates = r['candidates']
    return {'requirement':requirement,'capability':capability,'candidates':candidates,
            'eligible':[x['tool'] for x in candidates if x['status']=='eligible'],
            'selected':None,'selection_authority':'none; satisfy compiled obligations with compatible operations',
            'runtime_verified':False}


def _add(target, names, reason):
    for name in names:target.setdefault(name,set()).add(reason)


def derive(ctx, *, trial_stage=None):
    """Pure deterministic compilation from validated construction request and kernel facts."""
    d, c, req = ctx['spec'], ctx['compiled'], ctx['request']
    graph = K.validate_contract(ctx['kernel']['contract']); subject = req['subject']
    comps = rows(c['source']['components'],'components')
    local = rows(d['requirements'],'requirements')
    mapped = req['requirement_map']; sections = {}; blockers=list(ctx['blockers'])
    intrinsic={r['id'] for r in graph['requirements'].values() if r.get('subject')==subject and r['mandatory'] and r['kind'] in INTRINSIC}
    def deferred(kind):
        return trial_stage is not None and STAGES.index(trial_stage)<STAGES.index({'material':'surface','content':'surface','function':'performance'}.get(kind,'structure'))
    future={rid for rid in intrinsic if deferred(graph['requirements'][rid]['kind'])}
    missing=intrinsic-set(mapped.values())-future
    if missing:blockers.append('Unmapped mandatory intrinsic requirements: '+', '.join(sorted(missing)))
    # The local mapping must not replace the mandatory meaning with an easier description.
    # Exact descriptive equality is conservative for typed requirement mapping.
    for lid,rid in sorted(mapped.items()):
        r=local[lid]; kr=graph['requirements'][rid]
        if r['description']!=kr['description']:
            blockers.append(lid+': mapped requirement description differs from protected kernel requirement')
        kinds={a['kind'] for a in r.get('assertions',[])}
        if kr['kind']=='content' and not deferred('content') and not kinds & {'text','image','fabrication_text'}:
            blockers.append(lid+': content requires exact text/image assertion; other native content routes not yet supported by this adapter')
        if kr['kind']=='function' and not deferred('function') and not kinds & {'rig','motion','relation','span','image'}:
            blockers.append(lid+': intrinsic function requires a supported evaluated assertion')
    for s in d['sections']:
        sid=s['id']; names=set(s['components']); sc=[comps[n] for n in s['components']]
        lr=[r for r in local.values() if r['component'] in names and r['mandatory']]
        kr=[graph['requirements'][mapped[r['id']]] for r in lr]
        required={}
        _add(required,('blender-director','blender-modeler','camera-cinematography','materials','lighting','lookdev','rendering','qa-review','evidence-review'),'intrinsic construction and native review')
        _add(required,DOMAIN[s['domain']],'section domain:'+s['domain'])
        if len(names)>1:_add(required,('scene-assembly',),'multi-component section')
        if d.get('host'):_add(required,('host-fit',),'protected host geometry')
        if d.get('export_glb'):_add(required,('export-pipeline',),'declared export')
        if any(r['basis']=='observed' for r in lr):_add(required,('reference-camera',),'observed source comparison')
        for x in sc:
            _add(required,COMPONENT.get(x['kind'],()),'component:'+x['id']+':'+x['kind'])
            if x['kind']=='panel' and x.get('states'):_add(required,('animation',),'dynamic display:'+x['id'])
            if s['domain']=='character' and x['kind'] in ('mesh','custom','lathe','tube'):
                _add(required,('organic-construction',),'review applicability of organic construction for character geometry:'+x['id'])
        for r in c['source'].get('rigs',[]):
            if r['mesh'] in names:
                _add(required,('rigging','deformation-audit','animation'),'deforming rig:'+r['id'])
                if not deferred('function') and not any(a['kind']=='rig' and a['id']==r['id'] for q in lr if q['component']==r['mesh'] for a in q.get('assertions',[])):
                    blockers.append(r['id']+': deforming mesh requires mandatory rig assertion')
        if any(a['kind']=='motion' for r in lr for a in r.get('assertions',[])):_add(required,('animation',),'motion assertion')
        if any(r['kind']=='content' for r in kr):_add(required,('exact-graphics',),'typed content requirement')
        # A transcript alone cannot establish which character speaks. Face-performance
        # is explicit design intent where no supported typed speaker/scene rule applies.
        # Explicit design methodology is binding when chosen; dependencies are automatic.
        declared=set(techniques.resolve(s['techniques']))
        ordered=techniques.resolve(sorted(set(s['techniques'])|set(required)))
        needed=set(ordered)-declared
        for name in ordered:
            if name not in required:required[name]={'explicit design or prerequisite'}
        critical=any(r['kind'] in ('identity','content','function') for r in kr) or any(r['basis']=='observed' and r.get('identity_critical',True) for r in lr) or any(x['kind']=='panel' and x.get('states') for x in sc) or any(r['mesh'] in names for r in c['source'].get('rigs',[]))
        sections[sid]={'domain':s['domain'],'components':sorted(names),'techniques':ordered,
                       'required_additions':sorted(needed),'reasons':{k:sorted(v) for k,v in sorted(required.items())},
                       'comparative_review_required':critical,
                       'catalogue_disposition':{k:('required' if k in ordered else 'not_triggered_by_current_typed_specification') for k in sorted(techniques.CATALOG)}}
        if needed:blockers.append(sid+': missing compulsory techniques: '+', '.join(sorted(needed)))
        for target in set(ordered)&{'godot-export','unity-export','unreal-export'}:
            blockers.append(sid+': '+target+' requires verified target runtime import; acceptance adapter not implemented')
    # Pin source, request, recipe, all registered inputs and actual compiler/catalogue code.
    root=ctx['root']; paths={ctx['request_path'],ctx['spec_path'],*ctx['inputs'].values()}
    fingerprints={n:digest(service.input_file(root,n)) for n in sorted(paths)}
    requirements={lid:{'kernel_requirement':rid,'description':local[lid]['description'],
                       'component':local[lid]['component'],'basis':local[lid]['basis'],
                       'sources':local[lid]['sources'],'assertions':local[lid].get('assertions',[])} for lid,rid in sorted(mapped.items())}
    return {'subject':subject,'request':ctx['request_path'],'input_sha256':fingerprints,**({'deferred_requirements':sorted(future)} if trial_stage is not None else {}),
            'specification_sha256':K.canonical(d),'compiler_sha256':compiler_hash(),
            'sections':sections,'requirements':requirements,
            'native_obligations':{
                'components':{k:{'operation':v['kind'],'stage':v.get('stage','structure'),'parts':c['logical'][k]} for k,v in sorted(comps.items())},
                'relations':{r['id']:{'a':r['a'],'b':r['b'],'kind':r['kind']} for r in c['source']['relations']},
                'rigs':{r['id']:{'component':r['mesh'],'samples':r['samples']} for r in c['source'].get('rigs',[])},
                'assertions':{r['id']:{'stage':r['stage'],'component':r['component'],'assertions':r.get('assertions',[])} for r in local.values() if r['mandatory']},
                'host_checks':sorted(k for k in ('channels','verify') if k in d['geometry'])},
            'blockers':sorted(set(blockers)),
            'unmapped_contextual_requirements':sorted(set(ctx['uncovered'])-intrinsic),
            'clock':ctx['clock'],'scope':'intrinsic construction only; M6/M7 and production release require contextual and cinematic evidence'}


def compiler_hash():
    return K.canonical({'compiler':digest(Path(__file__)), 'catalogue':K.canonical(techniques.CATALOG),
                        'selector':digest(Path(tool_selection.__file__))})


def base_contract(doc):
    result=copy.deepcopy(doc);result.pop('craftsmanship',None)
    for o in result['obligations']:o['checks']=[c for c in o['checks'] if c['kind']!=CHECK]
    K.validate_contract(result);return result


def plan(root,request,draft=None):return derive(service.load_request(root,request,_draft_contract=base_contract(draft) if draft is not None else None))



def prepare(root,request,generation,draft=None):
    # Only add derived specialist techniques. Never mutate a protected source.
    with K.locked(root):
        s,_=K.load(root);K._generation(s,generation);ctx=service.load_request(root,request,_draft_contract=base_contract(draft) if draft is not None else None);p=derive(ctx)
        name=ctx['spec_path'];K.need(name not in {x['path'] for x in s['contract']['authority']['sources']},'Cannot edit protected source as a construction specification')
        d=copy.deepcopy(ctx['spec']);changes={}
        for section in d['sections']:
            adds=p['sections'][section['id']]['required_additions']
            if adds:section['techniques']=sorted(set(section['techniques'])|set(adds));changes[section['id']]=adds
        if changes:
            before=digest(service.input_file(root,name));K.snapshot(root,name,before)
            specification.validate(service.input_file(root,name).parent,d)
            write(Path(root)/name,d);K._event(s,'craftsmanship_techniques_prepared',request=request,additions=changes,previous_sha256=before,sha256=digest(Path(root)/name));K._save(root,s)
    return {'additions':changes,'plan':plan(root,request,draft),'generation':K.status(root)['generation']}


def review_template(root,subject,run,maturity):
    K.integer(maturity,1,5,'maturity');p=current_plan(root,subject);v=service.verify(root,subject,run)
    K.need(v['current'] and v['status']=='construction_candidate','Review template requires current construction candidate')
    candidate=service.candidate_path(root,subject,run);m=K.read(candidate/'manifest.json');K.need(STAGES.index(m['stage'])>=STAGES.index(STAGE[maturity]),'Native candidate has insufficient construction depth')
    images=sorted(_visual_paths(candidate)&set(m['files']));refs=[*images,'reopened.json']
    if 'movie.mp4' in m['files']:refs.append('movie.mp4')
    elif 'sequence.json' in m['files']:refs.append('sequence.json')
    result={'schema':EVIDENCE_SCHEMA,'subject':subject,'maturity':maturity,'plan_sha256':K.canonical(p),'run':run,'manifest_sha256':v['manifest_sha256'],
            'review':{'reviewer':'','observation':'','evidence':refs,'checks':{k:'' for k in v['review_obligations']},'remaining':[],'manifest_sha256':v['manifest_sha256']},
            'verdicts':{k:{'verdict':'pending','evidence':refs,'observation':''} for k in v['review_obligations']}}
    state,_=K.load(root)
    if 'art_direction' in state['contract'].get('progressive',{}).get('design',{}):
        from . import art_direction as A
        result['artistic_criteria']={k:{'status':'pending','observation':''} for k in A.criteria(state,subject,STAGE[maturity])}
    if maturity==5:result['frontier']={sid:{'observation':'','evidence':images,'assessments':{k:{'observation':'','evidence':images,'opportunities':[]} for k in section['techniques']},'opportunities':[]} for sid,section in p['sections'].items()}
    return result


def plan_path(subject,m):return f'craftsmanship_evidence/{identifier(subject)}/m{m}.json'


def check_row(subject,m,p):
    return {'id':'compiled_craftsmanship','kind':CHECK,'path':plan_path(subject,m),
            'expected':{'subject':subject,'maturity':m,'plan_sha256':K.canonical(p)}}


def validate_policy(doc, graph):
    """Structural guard for the contract; current plans are recomputed at verification."""
    policy=doc.get('craftsmanship')
    actual=[(k,c) for k,o in graph['obligations'].items() for c in o['checks'] if c['kind']==CHECK]
    if policy is None:
        K.need(not actual,'Craftsmanship checks require compiled policy');return
    K.fields(policy,('schema','plans'),label='craftsmanship policy');K.need(policy['schema']==SCHEMA,'Unsupported craftsmanship policy')
    from .progressive_design import construction_subjects
    plans=policy['plans'];K.need(isinstance(plans,dict) and set(plans)==construction_subjects(doc) and bool(plans),'Every constructed managed subject requires a compiled craftsmanship plan')
    expected=[]
    for subject,p in plans.items():
        K.need(isinstance(p,dict) and p.get('subject')==subject and p.get('blockers')==[],'Invalid or blocked craftsmanship plan');K.relative(p['request']);K.sha(p['compiler_sha256']);K.need(isinstance(p['sections'],dict) and p['sections'],'Compiled plan has no sections')
        if 'progressive' in doc:
            from .progressive_design import subject as design_subject
            K.need(p['request']==design_subject(doc,subject)['request'],'Compiled construction request must match registered subject design')
        for m in range(6):
            ids=sorted(k for k,o in graph['obligations'].items() if o.get('maturity')==m and graph['requirements'][o['requirement']].get('subject')==subject)
            K.need(bool(ids),'Missing mandatory maturity obligation')
            expected.append((ids[0],check_row(subject,m,p)))
    K.need(sorted(actual,key=lambda x:(x[0],x[1]['path']))==sorted(expected,key=lambda x:(x[0],x[1]['path'])),'Compiled craftsmanship checks missing, duplicated, moved or altered')


def current_plan(root,subject,request=None):
    s,g=K.load(root);policy=s['contract'].get('craftsmanship');K.need(policy is not None,'No compiled craftsmanship policy')
    p=policy['plans'][subject]
    if request is not None:K.need(p['request']==request,'Construction request is not the compiled subject request')
    computed=plan(root,p['request']);K.need(computed==p and not computed['blockers'],'Compiled craftsmanship plan is stale or blocked; recompile before proceeding')
    return p


def preserve(old,new,*,replacements=()):
    """Scope-preserving recompile. Never permit an easier replacement of required facts."""
    replaced=set(replacements)
    K.need(set(old)-replaced<=set(new),'Cannot remove compiled subject')
    for subject,p in old.items():
        if subject in replaced:
            # Manufacturing assertions are bound to geometry; changing foundation is
            # not permission to drop an existing measured or functional obligation.
            previous=list(p['requirements'].values());n=new.get(subject)
            if n is None:
                native=p['native_obligations']
                K.need(not any(r['assertions'] for r in previous) and not any(r['assertions'] for r in native['assertions'].values()) and not native['relations'] and not native['rigs'] and not native['host_checks'],'Replacement reuse cannot retire protected native assertions; use a verified construction request retaining them')
                protected={x for section in p['sections'].values() for x in section['techniques'] if techniques.CATALOG[x]['role'] in ('style','genre','world','mood','target')}
                K.need(not protected,'Replacement reuse cannot retire protected visual or target methodology')
            else:
                for row in previous:
                    matches=[r for r in n['requirements'].values() if r['kernel_requirement']==row['kernel_requirement'] and r['description']==row['description'] and r['basis']==row['basis'] and r['sources']==row['sources']]
                    K.need(any(all(a in r['assertions'] for a in row['assertions']) for r in matches),'Replacement must retain the mapped protected construction assertion: '+row['kernel_requirement'])
                protected={x for section in p['sections'].values() for x in section['techniques'] if techniques.CATALOG[x]['role'] in ('style','genre','world','mood','target')}
                K.need(protected<={x for section in n['sections'].values() for x in section['techniques']},'Replacement must retain declared visual and target methodology')
            continue
        n=new[subject];K.need(p['request']==n['request'],'Cannot replace compiled request path during ordinary refinement; revise the production design')
        K.need(set(p['sections'])<=set(n['sections']),'Cannot remove a compiled construction section')
        for sid,section in p['sections'].items():
            revised=n['sections'][sid]
            K.need(section['domain']==revised['domain'],'Cannot silently change construction section domain')
            protected={x for x in section['techniques'] if techniques.CATALOG[x]['role'] in ('style','genre','world','mood','target')}
            K.need(protected<=set(revised['techniques']),'Cannot silently remove declared visual/target methodology: '+sid)
        for rid,row in p['requirements'].items():
            K.need(rid in n['requirements'],'Cannot remove mapped construction requirement: '+rid)
            nr=n['requirements'][rid]
            K.need(all(nr[k]==v for k,v in row.items() if k!='assertions'),'Cannot rewrite mapped construction requirement: '+rid)
            K.need(all(a in nr['assertions'] for a in row['assertions']),'Cannot remove protected construction assertion: '+rid)


def compile_contract(root, requests, draft=None, *, replacements=()):
    s,_=K.load(root);doc=base_contract(s['contract'] if draft is None else draft);g=K.validate_contract(doc)
    K.need(doc['authority']==s['contract']['authority'],'Draft cannot change protected authority')
    from .progressive_design import construction_subjects
    K.need(isinstance(requests,dict) and set(requests)==construction_subjects(doc) and (requests or replacements),'Provide exactly one construction request per constructed managed subject')
    plans={subject:plan(root,path,doc) for subject,path in sorted(requests.items())}
    for subject,p in plans.items():K.need(p['subject']==subject and not p['blockers'],subject+': '+'; '.join(p['blockers']) if p['blockers'] else 'Request subject mismatch')
    if 'craftsmanship' in s['contract']:preserve(s['contract']['craftsmanship']['plans'],plans,replacements=replacements)
    if not plans:return doc
    doc['craftsmanship']={'schema':SCHEMA,'plans':plans}
    for o in doc['obligations']:o['checks']=[c for c in o['checks'] if c['kind']!=CHECK]
    by_id={o['id']:o for o in doc['obligations']}
    for subject,p in plans.items():
        for m in range(6):
            ids=sorted(k for k,o in g['obligations'].items() if o.get('maturity')==m and g['requirements'][o['requirement']].get('subject')==subject)
            by_id[ids[0]]['checks'].append(check_row(subject,m,p))
    K.validate_contract(doc);return doc


def enroll(root,requests,generation,reason,draft=None):
    doc=compile_contract(root,requests,draft)
    return K.amend(root,doc,generation,reason,_compiled_craftsmanship=True)


def _visual_paths(candidate):
    views=K.read(K.safe_file(candidate,'views.json'))
    return {x['file'] for x in views.values()}|{'clay_sheet.png','shaded_sheet.png'}


def _citations(candidate,manifest,names,*,visual=False):
    K.need(isinstance(names,list) and names and len(names)==len(set(names)) and all(isinstance(n,str) and n in manifest['files'] for n in names),'Review evidence must cite distinct actual candidate artifacts')
    if visual:K.need(bool(set(names)&_visual_paths(candidate)),'Visual judgment must cite actual rendered views')
    return {n:digest(K.safe_file(candidate,n)) for n in names}


def _contract_of(s,sha):
    docs=[s['contract']]+[e['previous_contract'] for e in s['history'] if e.get('event')=='amend' and 'previous_contract' in e]
    return next((d for d in docs if K.canonical(d)==sha),None)


def compatible_contract(s,old_sha,subject):
    # Allow unchanged intrinsic plans to survive unrelated project amendments.
    old=_contract_of(s,old_sha);new=s['contract']
    if not old or old.get('authority')!=new.get('authority'):return False
    def local(d):
        return (next((x for x in d['subjects'] if x['id']==subject),None),
                sorted((x for x in d['requirements'] if x.get('subject')==subject),key=lambda x:x['id']),
                d.get('craftsmanship',{}).get('plans',{}).get(subject))
    return local(old)==local(new) and local(new)[2] is not None


def _pixel_hash(path):
    # Byte differences from metadata/compression do not prove a visual trial.
    try:from PIL import Image
    except ImportError as exc:raise ValueError('Pillow required for comparative image verification') from exc
    with Image.open(path) as im:
        K.need(im.format=='PNG' and 0<im.width*im.height<=16777216,'Unsupported comparative image')
        return hashlib.sha256(str(im.size).encode()+im.convert('RGBA').tobytes()).hexdigest()




def registered_candidate(root,subject,run,manifest_sha256):
    state,_=K.load(root)
    hits=[e for e in state['history'] if e.get('event')=='construction_candidate_recorded' and e.get('subject')==subject and e.get('run')==run]
    K.need(len(hits)==1 and hits[0]['status']=='construction_candidate' and hits[0]['manifest_sha256']==manifest_sha256,'Candidate lacks matching Studio execution provenance')
    event=hits[0];manifest=K.read(service.candidate_path(root,subject,run)/'manifest.json');doc=_contract_of(state,manifest['contract_sha256'])
    K.need(doc is not None and subject in doc.get('craftsmanship',{}).get('plans',{}) and event['plan_sha256']==K.canonical(doc['craftsmanship']['plans'][subject]),'Candidate provenance has no matching compiled contract')
    return event


def _comparison(root,subject,run,manifest,candidate,record):
    K.fields(record,('run','manifest_sha256','view','observation'),label='comparative evidence')
    other=identifier(record['run']);K.need(other!=run,'A candidate cannot be compared to itself');K.text(record['observation'],'comparative observation')
    v=service.verify(root,subject,other);K.need(v['status']=='construction_candidate' and v['manifest_sha256']==record['manifest_sha256'],'Comparison candidate is failed or mismatched');registered_candidate(root,subject,other,v['manifest_sha256'])
    path=service.candidate_path(root,subject,other);m=K.read(path/'manifest.json')
    K.need(m['stage']=='final','Comparative candidate needs final intrinsic evidence')
    s,_=K.load(root);old=_contract_of(s,m['contract_sha256']);K.need(old is not None and old['authority']==s['contract']['authority'],'Comparison does not belong to current protected authority')
    K.need(m['requirement_map']==manifest['requirement_map'],'Comparison has different mapped requirements')
    def mandatory_facts(q):
        d=K.read(q/'inputs/specification.json');return {r['id']:{k:r.get(k) for k in ('description','component','basis','sources','assertions')} for r in d['requirements'] if r['mandatory']}
    K.need(mandatory_facts(path)==mandatory_facts(candidate),'Comparison has different mandatory construction facts')
    ar=K.read(candidate/'native_receipt.json');br=K.read(path/'native_receipt.json')
    K.need(ar['geometry_sha256']!=br['geometry_sha256'] or ar['scene_sha256']!=br['scene_sha256'] or {k:v for k,v in manifest['snapshot_files'].items() if k!='specification.json'}!={k:v for k,v in m['snapshot_files'].items() if k!='specification.json'},'Comparative candidates have no distinct construction state')
    # Compare the same named camera configuration, not arbitrary unrelated stills.
    view=record['view'];a=K.read(candidate/'views.json');b=K.read(path/'views.json')
    K.need(view in a and view in b,'Comparison needs a shared named view')
    def camera(p):
        d=K.read(p/'inputs/specification.json');scene=K.read(K.safe_file(p/'inputs',d['scene']));return next(x for x in scene['cameras'] if x['id']==view)
    K.need(camera(candidate)==camera(path),'Comparative views use different authored cameras')
    current_image=K.safe_file(candidate,a[view]['file']);other_image=K.safe_file(path,b[view]['file']);ah=digest(current_image);bh=digest(other_image)
    ap,bp=_pixel_hash(current_image),_pixel_hash(other_image)
    K.need(ap!=bp,'Comparative evidence contains identical rendered pixels; no distinct result demonstrated')
    return {'run':other,'manifest_sha256':v['manifest_sha256'],'view':view,'current_view_sha256':ah,'comparison_view_sha256':bh,'current_pixel_sha256':ap,'comparison_pixel_sha256':bp}



def registered_findings(state,subject):
    return {e['finding']['id']:e['finding'] for e in state['history'] if e.get('event')=='craftsmanship_finding' and e['subject']==subject}


def open_finding(root,subject,generation,finding):
    K.fields(finding,('id','section','discipline','description','kind','candidate','manifest_sha256','evidence'),label='refinement finding')
    identifier(finding['id']);identifier(finding['candidate']);K.text(finding['description'],'finding description');K.need(finding['kind'] in ('defect','opportunity'),'Finding kind must be defect or opportunity')
    with K.locked(root):
        s,_=K.load(root);K._generation(s,generation);p=current_plan(root,subject)
        K.need(finding['id'] not in registered_findings(s,subject),'Finding ID already exists')
        section=p['sections'][finding['section']];K.need(finding['discipline'] in section['techniques'],'Finding discipline is not compiled')
        v=service.verify(root,subject,finding['candidate']);K.need(v['status']=='construction_candidate' and v['current'] and v['manifest_sha256']==finding['manifest_sha256'],'Finding requires current construction evidence');registered_candidate(root,subject,finding['candidate'],v['manifest_sha256'])
        candidate=service.candidate_path(root,subject,finding['candidate']);manifest=K.read(candidate/'manifest.json');K.need(manifest['stage']=='final','Refinement frontier currently records final intrinsic candidates');hashes=_citations(candidate,manifest,finding['evidence'],visual=True)
        K._event(s,'craftsmanship_finding',subject=subject,finding=copy.deepcopy(finding),artifact_sha256=hashes);K._save(root,s)
    return {'finding':finding['id'],'kernel':K.status(root)}


def _frontier(root,p,run,candidate,manifest,frontier):
    K.need(isinstance(frontier,dict) and set(frontier)==set(p['sections']),'Saturation requires a refinement scan for every compiled section')
    state,_=K.load(root);known=registered_findings(state,p['subject']);resolved=set();seen=set();result={}
    for sid,section in p['sections'].items():
        r=K.fields(frontier[sid],('observation','evidence','assessments','opportunities'),label='section refinement scan')
        K.text(r['observation'],'refinement scan');hashes=_citations(candidate,manifest,r['evidence'],visual=True)
        ops=K.rows(r['opportunities'],'refinement opportunities',512);comparisons=[]
        assessment=r['assessments'];K.need(isinstance(assessment,dict) and set(assessment)==set(section['techniques']),'Every compiled discipline requires a saturation assessment: '+sid)
        covered=set()
        for name,a in assessment.items():
            K.fields(a,('observation','evidence','opportunities'),label='discipline saturation assessment');K.text(a['observation'],'discipline assessment');_citations(candidate,manifest,a['evidence'],visual=True)
            ids=a['opportunities'];K.need(isinstance(ids,list) and len(ids)==len(set(ids)) and all(x in ops and ops[x]['discipline']==name for x in ids),'Discipline assessment refers to an unknown opportunity');covered.update(ids)
        K.need(covered==set(ops),'Refinement opportunity not covered by a discipline assessment')
        for op in ops.values():
            K.fields(op,('id','discipline','description','outcome','comparison'),label='refinement opportunity')
            K.need(op['id'] not in seen,'Duplicate refinement opportunity across sections');seen.add(op['id'])
            K.need(op['discipline'] in section['techniques'],'Opportunity must name applicable specialist discipline');K.text(op['description'],'material opportunity')
            if op['id'] in known:
                f=known[op['id']];K.need((sid,op['discipline'],op['description'])==(f['section'],f['discipline'],f['description']),'Registered finding was rewritten')
                K.need(op['comparison']['run']==f['candidate'] and op['comparison']['manifest_sha256']==f['manifest_sha256'],'Registered finding requires comparison to its original evidence');K.need(f['kind']!='defect' or op['outcome']=='improved','Registered defect requires corrective improvement, not a rejected trial');resolved.add(op['id'])
            K.need(op['outcome'] in ('improved','no_gain','regression_rejected'),'Unresolved, blocked or deferred refinement cannot establish saturation')
            comparisons.append(_comparison(root,p['subject'],run,manifest,candidate,op['comparison']))
        K.need(not section['comparative_review_required'] or bool(comparisons),'High-consequence section requires actual comparative refinement evidence: '+sid)
        result[sid]={'evidence':hashes,'comparisons':comparisons}
    K.need(resolved==set(known),'Registered refinement findings remain unresolved: '+', '.join(sorted(set(known)-resolved)))
    return result


def _native_obligations(p,candidate,manifest):
    from visual_asset_engine.construction import assertions
    stage=STAGES.index(manifest['stage']);ob=p['native_obligations'];receipt=K.read(candidate/'native_receipt.json');report=K.read(candidate/'reopened.json')
    result={}
    for cid,component in ob['components'].items():
        if STAGES.index(component['stage'])>stage:continue
        K.need(receipt['state']['objects'].get(cid)==component['parts'],'Compiled native component mapping missing: '+cid)
        box=report['boxes'].get(cid);K.need(isinstance(box,list) and len(box)==2 and all(isinstance(v,list) and len(v)==3 and all(type(x) in (int,float) and math.isfinite(x) for x in v) for v in box) and all(a<=b for a,b in zip(*box)),'Missing or invalid evaluated bounds: '+cid)
        K.need(all(n in receipt['state']['component_ids'] for n in component['parts']),'Missing stable native part: '+cid)
        result['component:'+cid]={'operation':component['operation'],'bounds':box,'parts':component['parts']}
    for cid,edited in report.get('edited',{}).items():
        if edited.get('pass') is True:
            result['edited:'+cid]=edited
    for rid,r in ob['relations'].items():
        if all('component:'+x in result for x in (r['a'],r['b'])):
            K.need(report['relations'].get(rid,{}).get('pass') is True,'Compiled relation failed: '+rid);result['relation:'+rid]=True
    for rid,r in ob['rigs'].items():
        if stage>=STAGES.index('performance'):
            proof=report['rigs'].get(rid,{});K.need(proof.get('errors')==[] and set(proof.get('samples',{}))=={str(x) for x in r['samples']},'Compiled rig sample obligation failed: '+rid);result['rig:'+rid]=True
    for rid,r in ob['assertions'].items():
        if STAGES.index(r['stage'])<=stage:
            K.need(all(assertions.check(a,r['component'],report) for a in r['assertions']),'Compiled assertion failed: '+rid);result['assertion:'+rid]=len(r['assertions'])
    if manifest['stage']=='final':
        for k in ob['host_checks']:
            K.need(isinstance(report.get(k),dict) and report[k].get('errors')==[],'Compiled host check failed: '+k);result['host:'+k]=True
    return result


def verify_check(root,check,record_path,*,_registered=True):
    """Kernel verifier: validates current plan, native receipt consistency and review.

    Artistic judgments remain explicitly agent/reviewer-authored, not inferred from
    hashes. Candidate authenticity against a fully privileged writer is not guaranteed.
    """
    e=check['expected'];subject=e['subject'];m=e['maturity'];p=current_plan(root,subject)
    K.need(K.canonical(p)==e['plan_sha256'],'Plan revision differs from compiled check')
    r=K.read(record_path)
    if _registered:
        state,_=K.load(root)
        events=[e for e in state['history'] if e.get('event')=='craftsmanship_evidence_recorded' and e.get('subject')==subject and e.get('maturity')==m]
        K.need(bool(events) and events[-1]['evidence_sha256']==digest(record_path),'Evidence input was not registered through Studio or has changed')
    base=('schema','subject','maturity','plan_sha256')
    required=base if m==0 else base+('run','manifest_sha256','review','verdicts')+(('frontier',) if m==5 else ())
    state,_=K.load(root);direction='art_direction' in state['contract'].get('progressive',{}).get('design',{})
    if m and direction:required+=('artistic_criteria',)
    K.fields(r,required,label='craftsmanship evidence');K.need(r['schema']==EVIDENCE_SCHEMA and r['subject']==subject and type(r['maturity']) is int and r['maturity']==m and r['plan_sha256']==e['plan_sha256'],'Craftsmanship evidence belongs to different subject, stage or plan')
    if m==0:return {'plan_sha256':e['plan_sha256'],'scope':'compiled specification'}
    run=identifier(r['run']);v=service.verify(root,subject,run)
    K.need(v['status']=='construction_candidate' and v['current'] and v['manifest_sha256']==r['manifest_sha256'],'Native construction candidate is failed, stale or mismatched')
    registered_candidate(root,subject,run,v['manifest_sha256'])
    candidate=service.candidate_path(root,subject,run);manifest=K.read(candidate/'manifest.json')
    K.need(manifest['request_path']==p['request'] and manifest['originals']==p['input_sha256'],'Native candidate does not use compiled specification inputs')
    K.need(STAGES.index(manifest['stage'])>=STAGES.index(STAGE[m]),'Native candidate has insufficient construction depth')
    # Construction verification rechecks all authored assertions, snapshot fingerprints,
    # native output and exact review coverage. No structural-only substitute is accepted.
    service.review_evidence(root,subject,run,r['review']);K.need(r['review']['remaining']==[],'Unresolved construction review findings')
    K.need(isinstance(r['verdicts'],dict) and set(r['verdicts'])==set(manifest['review_obligations']),'Missing compiled specialist review verdicts')
    reviewed={}
    for key,verdict in r['verdicts'].items():
        K.fields(verdict,('verdict','evidence','observation'),label='specialist verdict');K.need(verdict['verdict']=='pass','Specialist obligation failed or remains blocked: '+key)
        K.text(verdict['observation'],'specialist observation');reviewed[key]=_citations(candidate,manifest,verdict['evidence'],visual=True)
        if (key in p['native_obligations']['assertions'] and p['native_obligations']['assertions'][key]['assertions']) or key.split(':')[-1] in ('blender-modeler','measured-architecture','complex-assembly','donor-adaptation','deformation-audit','rigging','exact-graphics','host-fit'):
            K.need('reopened.json' in reviewed[key],'Mechanical specialist review must cite evaluated native report: '+key)
        t=techniques.CATALOG.get(key.split(':')[-1]);a=p['native_obligations']['assertions'].get(key,{})
        if (t and t['stage']=='surface') or any(x['kind'] in ('text','image','fabrication_text') for x in a.get('assertions',[])):
            K.need(bool(set(reviewed[key])&(_visual_paths(candidate)-{'clay_sheet.png'})),'Surface/content review needs actual shaded or named view: '+key)
    result={'plan_sha256':e['plan_sha256'],'candidate':run,'manifest_sha256':v['manifest_sha256'],
            'model_sha256':digest(K.safe_file(candidate,'model.blend')),'review_sha256':K.canonical(r['review']),
            'reviewed_artifacts':reviewed,'native_obligations':_native_obligations(p,candidate,manifest),'scope':'intrinsic native receipt consistency and recorded review; not independent artistic certification'}
    if direction:
        from . import art_direction as A
        A.assess(r['artistic_criteria'],A.criteria(state,subject,STAGE[m]));result['artistic_criteria_sha256']=K.canonical(r['artistic_criteria'])
    if m==5:result['refinement_frontier']=_frontier(root,p,run,candidate,manifest,r['frontier'])
    return result


def record(root,subject,maturity,generation,evidence=None):
    """Write a verified evidence input atomically; kernel task still requires verification."""
    identifier(subject);K.integer(maturity,0,5,'maturity')
    with K.locked(root):
        s,g=K.load(root);K._generation(s,generation);p=current_plan(root,subject);c=check_row(subject,maturity,p)
        data={'schema':EVIDENCE_SCHEMA,'subject':subject,'maturity':maturity,'plan_sha256':K.canonical(p)} if maturity==0 else evidence
        K.need(isinstance(data,dict),'Candidate review evidence is required')
        path=Path(root)/c['path']
        for q in (path.parent.parent,path.parent,path):K.need(not q.is_symlink(),'Linked craftsmanship evidence refused')
        # Validate before replacing current input; kernel receipts retain the old content-addressed snapshot.
        import tempfile
        with tempfile.TemporaryDirectory(prefix='.craft-review-',dir=root) as temp:
            q=Path(temp)/'record.json';write(q,data);result=verify_check(root,c,q,_registered=False)
        write(path,data)
        K._event(s,'craftsmanship_evidence_recorded',subject=subject,maturity=maturity,evidence_sha256=digest(path));K._save(root,s)
    return {'path':c['path'],'evidence':result,'kernel':K.status(root)}


def status(root):
    s,g=K.load(root);policy=s['contract'].get('craftsmanship');v=K.status(root)
    out={'enforced':bool(policy),'foundation_only':True,'release_authorized':False,'subjects':{}}
    if policy:
        for sid,p in policy['plans'].items():
            try:current_plan(root,sid);current=True;error=None
            except (ValueError,OSError,KeyError,TypeError) as exc:current=False;error=str(exc)
            out['subjects'][sid]={'current':current,'error':error,'maturity':v['subject_maturity'][sid],
                'required_techniques':{k:x['techniques'] for k,x in p['sections'].items()},
                'contextual_requirements_pending_native_integration':p['unmapped_contextual_requirements'],
                'registered_findings':registered_findings(s,sid)}
    return out


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__);sub=p.add_subparsers(dest='action',required=True)
    sub.add_parser('catalog');sub.add_parser('operations');sub.add_parser('manifest');q=sub.add_parser('instruments');q.add_argument('requirement');q.add_argument('facts',nargs='*');q.add_argument('--capability')
    q=sub.add_parser('plan');q.add_argument('project');q.add_argument('request');q.add_argument('--contract')
    q=sub.add_parser('prepare');q.add_argument('project');q.add_argument('request');q.add_argument('--generation',type=int,required=True);q.add_argument('--contract')
    q=sub.add_parser('review-template');q.add_argument('project');q.add_argument('subject');q.add_argument('run');q.add_argument('maturity',type=int)
    q=sub.add_parser('enroll');q.add_argument('project');q.add_argument('requests');q.add_argument('--generation',type=int,required=True);q.add_argument('--reason',required=True);q.add_argument('--contract')
    q=sub.add_parser('status');q.add_argument('project')
    q=sub.add_parser('finding');q.add_argument('project');q.add_argument('subject');q.add_argument('record');q.add_argument('--generation',type=int,required=True)
    q=sub.add_parser('record');q.add_argument('project');q.add_argument('subject');q.add_argument('maturity',type=int);q.add_argument('--generation',type=int,required=True);q.add_argument('--evidence')
    a=p.parse_args(argv)
    if a.action=='catalog':result=catalog()
    elif a.action=='operations':result=operation_catalog()
    elif a.action=='manifest':result=manifest()
    elif a.action=='instruments':result=instruments(a.requirement,a.facts,a.capability)
    else:
        root=project(a.project);draft=K.read(a.contract) if getattr(a,'contract',None) else None
        if a.action=='plan':result=plan(root,a.request,draft)
        elif a.action=='prepare':result=prepare(root,a.request,a.generation,draft)
        elif a.action=='review-template':result=review_template(root,a.subject,a.run,a.maturity)
        elif a.action=='enroll':result=enroll(root,K.read(a.requests),a.generation,a.reason,draft)
        elif a.action=='finding':result=open_finding(root,a.subject,a.generation,K.read(a.record))
        elif a.action=='record':result=record(root,a.subject,a.maturity,a.generation,K.read(a.evidence) if a.evidence else None)
        else:result=status(root)
    print(json.dumps(result,indent=2,ensure_ascii=False));return 2 if result.get('blockers') or result.get('plan',{}).get('blockers') else 0
