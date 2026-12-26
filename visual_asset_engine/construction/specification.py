"""Studio construction specification. Compatible Formcraft input can be imported; external approval records confer no Studio acceptance."""
from .contracts import *
from .recipe import compile_recipe
from .techniques import resolve,obligations,CATALOG

def normalize(raw):
    require(isinstance(raw,dict),'Expected construction specification')
    d=dict(raw)
    if d.get('schema')=='craft-project/1':
        require(d.pop('runs',None)==[] and d.pop('reviews',None)==[],'Legacy run/review authority cannot be imported')
        d['schema']='studio-construction-spec/v1'
    require(d.get('schema')=='studio-construction-spec/v1' and 'runs' not in d and 'reviews' not in d,'No independent construction approval history permitted')
    return d

def active_stages(d,c):
    return list(STAGES) if d['purpose']=='animation' or c['timeline']['end']-c['timeline']['start']>1 or any(CATALOG[k]['stage']=='performance' for s in d['sections'] for k in resolve(s['techniques'])) else [s for s in STAGES if s!='performance']


def design_hash(d):
    return canonical(d)


def validate(root,d):
    fields(d,('schema','title','purpose','policy','sources','sections','requirements','scene','inputs','geometry','render','limitations'),('host','export_glb','trusted_scripts'),'project');require(d['schema']=='studio-construction-spec/v1','Unknown project schema');text(d['title']);require(d['purpose'] in PURPOSES and d['policy'] in ('working','documented'),'Invalid purpose/policy');require(isinstance(d['limitations'],list),'Limitations list required');[text(v) for v in d['limitations']]
    require(type(d.get('export_glb',False))is bool and type(d.get('trusted_scripts',False))is bool,'Invalid authorization/export flags');src=rows(d['sources'],'sources');inputs={d['scene']};blockers=[]
    for k,s in src.items():
        fields(s,('id','kind','path','sha256','inspection','rights'),label='source');require(s['kind'] in ('reference','statement','design','donor'),'Unknown source kind');text(s['inspection']);text(s['rights']);require(sha(file(root,s['path']))==s['sha256'],'Source bytes changed '+k);inputs.add(s['path'])
    require(isinstance(d['inputs'],list),'Inputs list required');inputs.update(d['inputs']);
    if d.get('host'):inputs.add(d['host']);require(d['purpose']=='fit','Frozen host requires fit purpose')
    c=compile_recipe(root,read(file(root,d['scene'])));inputs.update(c['inputs']);comps=rows(c['source']['components'],'components');stages=active_stages(d,c)
    if any(x['kind']=='custom' for x in comps.values()):require(d.get('trusted_scripts',False),'Custom source is not authorized; review and enable trusted_scripts explicitly')
    for k in inputs:require(k not in ('project.json','specification.json') and not k.startswith(('runs/','construction_candidates/','unified_kernel/')),'Inputs must be outside run records');file(root,k)
    sec=rows(d['sections'],'sections');require(sec,'No planned sections');seen=set();assigned=set()
    for k,s in sec.items():
        fields(s,('id','domain','label','intent','components','depends_on','techniques'),label='section');require(s['domain'] in DOMAINS,'Invalid section domain');text(s['label']);text(s['intent']);require(isinstance(s['depends_on'],list) and len(set(s['depends_on']))==len(s['depends_on']) and set(s['depends_on'])<=seen,'Sections must follow dependency order');seen.add(k)
        require(isinstance(s['components'],list) and s['components'] and len(set(s['components']))==len(s['components']) and set(s['components'])<=set(comps) and not assigned.intersection(s['components']),'Every logical component belongs to one section');assigned.update(s['components']);selected=resolve(s['techniques'])
        for n in s['components']:
            kind=comps[n]['kind']
            if 'foundation' in comps[n]:require('sculpting' in selected,'Foundation editing requires sculpting technique')
            if kind=='fabrication':require({'exact-graphics','uv-workflow','texture-workflow'}<=set(selected),'Fabrication needs exact graphics, UV and texture techniques')
            if kind=='donor':require('donor-adaptation' in selected,'Donor section needs donor-adaptation technique')
            if kind=='span':require('complex-assembly' in selected,'Span section needs complex-assembly technique')
    require(assigned==set(comps),'Unassigned scene components');req=rows(d['requirements'],'requirements');require(req,'No evidence requirements')
    for k,r in req.items():
        fields(r,('id','section','component','stage','description','basis','sources','rationale','mandatory','test'),('disposition','identity_critical','assertions'),'requirement');require(r['section'] in sec and r['component'] in sec[r['section']]['components'],'Requirement target not in section');require(r['stage'] in stages and STAGES.index(r['stage'])>=STAGES.index(comps[r['component']].get('stage','structure')),'Requirement precedes component');text(r['description']);text(r['test']);text(r['rationale']);require(type(r['mandatory'])is bool and type(r.get('identity_critical',True))is bool,'Invalid requirement flags');require(r['basis'] in ('observed','stated','estimated','authored'),'Invalid evidence basis');require(isinstance(r['sources'],list) and all(s in src for s in r['sources']),'Unknown evidence source')
        if r['basis'] in ('observed','stated'):require(any(src[x]['kind']==('reference' if r['basis']=='observed' else 'statement') for x in r['sources']),'Missing real source for fact')
        else:
            require(r.get('disposition') in ('accepted','unresolved'),'Estimated or authored decisions need disposition')
            if r['mandatory'] and (r['disposition']=='unresolved' or d['policy']=='documented' and r['basis']=='estimated' and r.get('identity_critical',True)):blockers.append(k+': unresolved identity-critical decision')
        import visual_asset_engine.construction.assertions as assertions
        require(isinstance(r.get('assertions',[]),list) and len(r.get('assertions',[]))<=64,'Invalid assertions')
        for a in r.get('assertions',[]):
            assertions.validate(a,r['component'],c,root)
            if a['kind'] in ('rig','motion'):require(r['stage'] in ('performance','final'),'Rig assertions require performance/final')
            if a['kind']=='fabrication_text':require(STAGES.index(r['stage'])>=STAGES.index('surface'),'Fabricated wording requires surface evidence')
            if a['kind']=='image' and comps[r['component']].get('states'):require(r['stage'] in ('performance','final'),'Changing images require performance/final')
    require(all(any(r['component']==k and r['mandatory'] for r in req.values()) for k in comps),'Every component needs at least one mandatory requirement')
    for k,a in comps.items():
        for field in ('foundation','surface_fit','foundation_source'):
            if field in a:
                allowed=('donor',) if field=='foundation_source' else ('design','donor')
                require(any(v['kind'] in allowed and v['path']==a[field] for v in src.values()),'Edited foundation inputs require inspected source bytes and rights: '+k+'/'+field)
        if a['kind']=='fabrication':
            from .fabricated import validate as validate_fabrication
            _,files=validate_fabrication(root,a)
            require(set(files)<={v['path'] for v in src.values()},'Fabrication recipe and local resources must be source-registered')
            require(any(r['component']==k and r['mandatory'] and any(v['kind']=='fabrication' for v in r.get('assertions',[])) for r in req.values()),'Fabrication requires exact source assertion')
        if a['kind']=='donor':
            require(any(v['kind']=='donor' and v['path']==a['path'] for v in src.values()),'Donor must be registered with inspected source bytes and rights: '+k)
            require(any(r['component']==k and r['mandatory'] and any(v['kind']=='donor' for v in r.get('assertions',[])) for r in req.values()),'Donor requires independent fingerprint assertion: '+k)
        if a['kind']=='span':
            require(any(r['component']==k and r['mandatory'] and any(v['kind']=='span' for v in r.get('assertions',[])) for r in req.values()),'Measured span requires fit/contact assertion: '+k)
        if a['kind'] in ('text','panel'):
            mandatory=[r for r in req.values() if r['component']==k and r['mandatory']];require(any(STAGES.index(r['stage'])>=STAGES.index('surface') and any(a['kind']==('text' if comps[k]['kind']=='text' else 'image') for a in r.get('assertions',[])) for r in mandatory),'Authored content needs independent exact assertion and surface/final observation: '+k)
            if a['kind']=='panel' and a.get('states'):
                covered={b['frame'] for r in mandatory if r['stage'] in ('performance','final') for b in r.get('assertions',[]) if b['kind']=='image'};require({c['timeline']['start'],*[key['frame'] for key in a['states']]}<=covered,'Changing content needs assertion at initial state and every transition '+k)
    audio=c['timeline'].get('audio',{})
    if 'transcript' in audio:
        require({audio['path'],audio['transcript']}<={v['path'] for v in src.values()},'Register audio and supplied transcript in source ledger')
    camera_sources={v.get('source') for v in c['source']['cameras']};require(all(x is None or x in src and src[x]['kind']=='reference' for x in camera_sources),'Camera source not registered reference')
    if any(r['basis']=='observed' for r in req.values()):require(any(x is not None for x in camera_sources),'Observed work requires at least one source-associated camera')
    for r in req.values():
        if r['mandatory'] and r['basis']=='observed':require(any(x in camera_sources for x in r['sources']),'Observed requirement lacks associated comparison view '+r['id'])
    g=d['geometry'];fields(g,('contact_tolerance','max_verts','independent_islands','parts'),('channels','verify'),'geometry policy');num(g['contact_tolerance'],.000001,.1);require(type(g['max_verts'])is int and 100<=g['max_verts']<=2000000,'Invalid mesh audit limit');require(isinstance(g['independent_islands'],dict) and set(g['independent_islands'])<={x['group'] for x in comps.values()},'Unknown independent assembly group');[text(v,'Independent island rationale') for v in g['independent_islands'].values()];require(isinstance(g['parts'],dict),'Part specs required');allnames={n for v in c['logical'].values() for n in v}
    for n,p in g['parts'].items():
        require(n in allnames,'Unknown part '+n);fields(p,(),('dims','tol','attached_to'),'part');
        if 'dims' in p:require(isinstance(p['dims'],list) and len(p['dims'])==3,'Invalid dims');[num(x,.000001,10000) for x in p['dims'] if x is not None]
        if 'tol' in p:num(p['tol'],0,100)
        require(all(x in allnames and x!=n for x in p.get('attached_to',[])),'Unknown attachment')
    r=d['render'];fields(r,('engine','samples','diagnostic_resolution'),('sequence','movie','size','max_frames'),'render policy');require(r['engine'] in ('CYCLES','BLENDER_EEVEE','BLENDER_WORKBENCH'),'Unsupported engine');require(type(r['samples'])is int and 1<=r['samples']<=4096 and type(r['diagnostic_resolution'])is int and 128<=r['diagnostic_resolution']<=2048,'Render budget invalid')
    require(type(r.get('sequence',False))is bool and type(r.get('movie',False))is bool and (not r.get('movie') or r.get('sequence')),'Movie requires explicit sequence rendering')
    if r.get('sequence'):
        require(isinstance(r.get('size'),list) and len(r['size'])==2 and all(type(x)is int and 64<=x<=4096 and x%2==0 for x in r['size']),'Sequence requires even output dimensions');require(type(r.get('max_frames'))is int and 1<=r['max_frames']<=2000 and c['timeline']['end']-c['timeline']['start']<=r['max_frames'],'Sequence exceeds declared frame budget')
    return c,sorted(inputs),stages,blockers
