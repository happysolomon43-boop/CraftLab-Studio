"""Source-bound comparative subject design, registered by the production controller.

Registry revisions and evidence files are verified; artistic judgments remain authored.
Engineering trials inform comparison but do not authorize manufacturing, publication, or release.
"""
from pathlib import Path
from . import kernel as K, progressive_design as D
from reference_engine.common import digest, identifier

SCHEMA = 'studio-design-selection/v1'
ROUTES = ('reuse', 'adapt', 'construct')
FIT = ('satisfies', 'deficit', 'unverified')
STATUSES = ('selected', 'alternative', 'blocked')
COMPARISONS = ('selected', 'equivalent', 'inferior', 'superior', 'unresolved', 'blocked')
MAX_IMAGE_BYTES = 32 * 1024 * 1024
MAX_IMAGE_PIXELS = 32_000_000


def _text(value, label):
    from .capability_utilization import _text as specific
    specific(value, label)
    K.need(value.strip().casefold() not in {'same', 'adequate', 'available', 'stock', 'generic', 'better', 'best', 'blocked', 'not required'}, 'Specific '+label+' required')


def _identity(s):
    p=s['contract']['progressive']
    return {'design_sha256':K.canonical(p['design']), 'source_sha256':K.canonical(p['source'])}


def context(s):
    """Every occurrence of the same subject shares a decision; all its facts remain visible."""
    p=s['contract']['progressive'];d=p['design'];out={}
    for sub in d['subjects']:
        sid=sub['id'];instances={x['id']:x for x in d['instances'] if x['subject']==sid}
        req={r['id']:r for r in d['requirements'] if r.get('subject')==sid}
        interfaces={r['id']:r for r in d['interfaces'] if r['a'] in instances or r['b'] in instances}
        all_req={r['id']:r for r in d['requirements']}
        for i in interfaces.values():req[i['requirement']]=all_req[i['requirement']]
        beats=[b['index'] for b in d['beats'] if any(max(x['interval'][0],p['source']['beats'][b['index']]['start_frame'])<min(x['interval'][1],p['source']['beats'][b['index']]['end_frame']) for x in instances.values())]
        facts={'design':sub['description']}
        if 'art_direction' in d:facts['art_direction']=d['art_direction']
        if sid in d.get('reference_landmarks',{}):facts['reference_landmarks']=d['reference_landmarks'][sid]
        facts.update({'requirement:'+k:r for k,r in req.items()})
        facts.update({'instance:'+k:{f:x[f] for f in ('instance','interval','size','capabilities','content') if f in x} for k,x in instances.items()})
        facts.update({'interface:'+k:v for k,v in interfaces.items()})
        out[sid]={'subject':sub,'facts':facts,'beats':beats,'capabilities':sorted({c for x in instances.values() for c in x['capabilities']}),'beat_context':[{'source':p['source']['beats'][i],'intent':d['beats'][i]['intent'],'performance':d['beats'][i]['performance'],'shots':d['beats'][i]['shots']} for i in beats]}
    return out


def template(root):
    from . import design_exploration as X, methodology as M, art_direction as A, reference_landmarks as L
    s,_=K.load(root);ctx=context(s);groups={sid:M.discover(s,sid) for sid in ctx}
    return {'schema':SCHEMA,**_identity(s),'reviewer':'','subjects':{
        sid:{'queries':[],'discovery':'','selection':'pending','decision':'','methodology_review':M.template(groups[sid]),'registry_alternatives':[],'selected_trial':None,'landmark_review':L.template(s['contract']['progressive']['design'],sid),'failed_method_trials':[],'reuse_artistic_review':{k:{'status':'pending','observation':''} for k in A.criteria(s,sid,'surface')} if 'art_direction' in s['contract']['progressive']['design'] else {},'alternatives':{
            route:{'status':'pending','comparison':'unresolved','blocker':None,'proposal':'','asset':None,'fit':{k:{'status':'unverified','observation':''} for k in c['facts']},'gain':'','cost_risk':'','reason':'','views':[],'trials':[],'inspection':None}
            for route in ROUTES}} for sid,c in ctx.items()},'context':ctx,'exploration':{sid:{**X.required(s,sid),'methodologies':groups[sid]} for sid in ctx}}


def _asset(row, sub, *, donor=False):
    from director_engine.creative.requirements import revision
    K.fields(row,('kind','id','revision'),label='candidate registry identity');identifier(row['id']);K.sha(row['revision'])
    compatible={'character':{'character','articulated_rig'},'articulated_rig':{'character','articulated_rig'}}.get(sub['kind'],{sub['kind']})
    K.need(row['kind'] in (D.KINDS if donor else compatible),'Candidate representation is incompatible with subject kind')
    if row['kind']=='effect':
        K.need(row['id']=='raincloud','No supported exact effect binding for '+row['id']);return None
    actual=revision(row['kind'],row['id']);K.need(actual['revision']==row['revision'],'Candidate registry revision changed: '+row['id']);return actual


def _views(root,views):
    from PIL import Image
    K.need(isinstance(views,list) and len(views)<=12,'At most twelve reviewed candidate views')
    result={}
    for v in views:
        K.fields(v,('path','kind','observation'),label='candidate view');K.need(v['kind'] in ('inspection','design'),'Distinguish inspected geometry from a design study');_text(v['observation'],'view observation')
        p=K.safe_file(root,v['path']);K.need(v['path'] not in result and p.stat().st_size<=MAX_IMAGE_BYTES,'Duplicate or oversized candidate view')
        with Image.open(p) as im:
            K.need(im.format in ('PNG','JPEG','WEBP') and im.width>0 and im.height>0 and im.width*im.height<=MAX_IMAGE_PIXELS,'Candidate view must be a bounded decoded image');im.load()
        result[v['path']]=digest(p)
    return result


def validate(root,s,r,*,compiled_plans=None):
    from . import craftsmanship as C
    K.fields(r,('schema','design_sha256','source_sha256','reviewer','subjects'),('context','exploration'));K.need(r['schema']==SCHEMA and all(r[k]==v for k,v in _identity(s).items()),'Design comparison is stale or belongs to another source/design')
    _text(r['reviewer'],'design reviewer');ctx=context(s);K.need(isinstance(r['subjects'],dict) and set(r['subjects'])==set(ctx),'Compare every managed subject')
    # Registry discovery is executed at registration; the exact search results are
    # retained in the receipt. Current candidate revisions, not unrelated inventory
    # changes, determine continuing validity.
    dependencies={}
    for sid,c in ctx.items():
        sub=c['subject'];row=r['subjects'][sid];K.fields(row,('queries','discovery','selection','decision','alternatives'),('methodology_review','reuse_artistic_review','registry_alternatives','selected_trial','landmark_review','failed_method_trials'),label='subject '+sid)
        queries=row['queries'];K.need(isinstance(queries,list) and 1<=len(queries)<=8 and all(isinstance(q,str) and 1<=len(q.strip())<=120 for q in queries) and len({q.strip().casefold() for q in queries})==len(queries),'Supply distinct, relevant inventory search terms: '+sid)
        _text(row['discovery'],'discovery findings');_text(row['decision'],'comparative selection rationale')
        selection=row['selection'];K.need(selection in ROUTES and (selection=='reuse')==(sub['route']=='reuse'),'Selected design route differs from registered subject: '+sid)
        routes=row['alternatives'];K.need(isinstance(routes,dict) and set(routes)==set(ROUTES),'Review reuse, adaptation and original construction: '+sid)
        proposals=set();deps={}
        for route,x in routes.items():
            K.fields(x,('status','comparison','blocker','proposal','asset','fit','gain','cost_risk','reason','views'),('trials','inspection'),label=sid+'/'+route)
            K.need(x['status'] in STATUSES and (x['status']=='selected')==(route==selection),'Exactly one selected route required: '+sid)
            K.need(x['comparison'] in COMPARISONS,'Unknown comparative result: '+sid+'/'+route)
            K.need(x['comparison'] not in ('superior','unresolved'),'Resolve a superior or unresolved alternative before adoption: '+sid+'/'+route)
            K.need(x['comparison'] in {'selected':('selected',),'alternative':('equivalent','inferior'),'blocked':('blocked',)}[x['status']],'Comparison disagrees with route disposition: '+sid+'/'+route)
            K.need(x['blocker'] in ('rights','missing_input','unsupported','incompatible','resource_limit') if x['status']=='blocked' else x['blocker'] is None,'Blocked routes must identify a concrete prerequisite category: '+sid+'/'+route)
            for field in ('proposal','gain','cost_risk','reason'):_text(x[field],sid+'/'+route+' '+field)
            normalized=' '.join(x['proposal'].casefold().split());K.need(normalized not in proposals,'Alternatives must describe distinct designs: '+sid);proposals.add(normalized)
            K.need(isinstance(x['fit'],dict) and set(x['fit'])==set(c['facts']),'Assess every requirement, instance and interface: '+sid+'/'+route)
            for fact,y in x['fit'].items():
                K.fields(y,('status','observation'));K.need(y['status'] in FIT,'Unknown design fit');_text(y['observation'],sid+'/'+route+' '+fact)
                if route==selection:K.need(y['status']=='satisfies','Selected route has unresolved mandatory fit: '+sid+'/'+fact)
            if x['status']=='blocked':K.need(any(y['status']!='satisfies' for y in x['fit'].values()),'Blocked route must identify an actual unresolved design fact: '+sid+'/'+route)
            views=_views(root,x['views']);fits={y['status'] for y in x['fit'].values()}
            if x['comparison']=='equivalent':K.need(fits=={'satisfies'},'Equivalent alternative must account for all mandatory design facts: '+sid+'/'+route)
            if x['comparison']=='inferior':K.need('deficit' in fits or fits=={'satisfies'} and views,'Inferior alternative needs a concrete deficit or comparative visual study: '+sid+'/'+route)
            actual=None
            if x['asset'] is not None:actual=_asset(x['asset'],sub,donor=route!='reuse')
            if route==selection and route=='reuse' and actual and actual.get('fabrication_art_direction_sha256'):
                from fabrication_engine.publication import token
                K.need(actual['fabrication_art_direction_sha256']==token(c['facts'].get('art_direction')),'Fabricated carrier conflicts with protected artistic direction: '+sid)
            if route=='reuse' and x['status']!='blocked':
                K.need(x['asset'] is not None,'An available reuse alternative requires an exact registry revision: '+sid)
                K.need(any(v['kind']=='inspection' for v in x['views']),'Inspect actual reused geometry before comparing it: '+sid)
            if route=='reuse' and x['asset'] is not None and x['status']=='blocked' and actual is not None and set(c['capabilities'])<=set(actual['capabilities']):
                # A capability-compatible installed candidate is not visually inferior
                # merely because it was labelled blocked. Inspect it unless rights or
                # a genuine nonvisual prerequisite prevents inspection.
                K.need(any(v['kind']=='inspection' for v in x['views']) or x['blocker'] in ('rights','missing_input','unsupported','resource_limit'),'Blocked compatible reuse needs inspected geometry or a nonvisual prerequisite: '+sid)
            if route=='reuse' and x['comparison']=='equivalent' and actual is not None:K.need(set(c['capabilities'])<=set(actual['capabilities']),'Equivalent reuse candidate lacks mandatory native capabilities: '+sid)
            if route=='reuse' and route==selection:
                K.need(x['asset']=={'kind':sub['kind'],'id':sub['asset'],'revision':sub['revision']},'Reuse decision must bind the selected revision: '+sid)
                if actual is not None:K.need(set(c['capabilities'])<=set(actual['capabilities']),'Selected reused asset lacks required native capabilities: '+sid)
            if route!='reuse' and x['asset'] is not None and x['status']!='blocked':K.need(any(v['kind']=='inspection' for v in x['views']),'Inspect the identified construction donor: '+sid)
            if route==selection and route!='reuse':
                from visual_asset_engine.construction.publication import kind_for
                kind_for(sub)
                # A selected manufacture/adaptation is a real, compiled design proposal;
                # the native build and staged acceptance remain subsequent gates.
                if compiled_plans is not None:
                    deps['construction']=compiled_plans[sid]
                else:
                    plan=C.plan(root,sub['request']);K.need(plan['subject']==sid and not plan['blockers'],'Selected authored design has unresolved construction obligations: '+sid)
                    deps['construction']=K.canonical(plan)
            deps[route]={'asset':x['asset'],'registry':actual,'views':views}
        from . import design_exploration as X
        deps['exploration']=X.validate(root,s,sid,row)
        dependencies[sid]=deps
    return dependencies


def discover(r,ctx):
    from . import inventory
    rows=inventory.catalog();result={}
    for sid,c in ctx.items():
        row=r['subjects'][sid];matches={}
        for q in row['queries']:
            hits=[{'kind':a['kind'],'id':a['id']} for a in rows if q.strip().casefold() in str(a).casefold()]
            matches[q]=hits
        # A search hit is a lead, not proof of suitability. Where actual matching
        # registry types exist, evaluate at least one concrete reuse candidate,
        # even if it is rejected without rendering for a real incompatibility.
        kinds={'character','articulated_rig'} if c['subject']['kind'] in ('character','articulated_rig') else {c['subject']['kind']}
        candidates={(a['kind'],a['id']) for hits in matches.values() for a in hits if a['kind'] in kinds}
        candidate=row['alternatives']['reuse']['asset']
        if candidate is not None and candidate['kind']!='effect':
            matches['exact:'+candidate['id']]=[{'kind':a['kind'],'id':a['id']} for a in rows if (a['kind'],a['id'])==(candidate['kind'],candidate['id'])]
            K.need(matches['exact:'+candidate['id']],'Candidate is absent from the current installed inventory: '+sid)
            candidates.add((candidate['kind'],candidate['id']))
        if candidates:K.need(candidate is not None and (candidate['kind'],candidate['id']) in candidates,'Inspect or explicitly reject a discovered registry candidate: '+sid)
        result[sid]=matches
    return result


def register(root,generation,r):
    from . import progressive as F
    root=Path(root)
    with K.locked(root):
        s,_=K.load(root);K._generation(s,generation);D.current_source(root,F.policy(s),native=True);K.need(not (root/'release.json').exists(),'Released production is immutable')
        deps=validate(root,s,r);search=discover(r,context(s));review={k:v for k,v in r.items() if k not in ('context','exploration')}
        record={'review':review,'dependencies':deps,'inventory_results':search,'scope':'Authored comparative design judgment; verified registry identities, native trial receipts and cited image bytes; artistic judgment remains authored; consequential reuse inspection requires native load evidence.'}
        return F._register(root,s,'design_selection',F._dir(root,'progressive/design_selection')/f'comparison_{generation+1}.json',record)


def proof(root,s,*,compiled_plans=None):
    from . import progressive as F
    record,event=F._artifact(root,s,'design_selection');K.need(validate(root,s,record['review'],compiled_plans=compiled_plans)==record['dependencies'],'Comparative design dependencies changed; inspect again')
    return event['sha256']
