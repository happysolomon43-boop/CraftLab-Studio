"""Typed film design, source-anchored coverage and generated production graph.
No inferred source facts or automatic artistic approval. A design is a plan, not a film.
"""
from pathlib import Path
import copy, math
from . import kernel as K
from reference_engine.common import digest, identifier, project

SCHEMA='studio-progressive-design/v1'
POLICY='studio-progressive-policy/v1'
CHECK='progressive'
INTRINSIC={'identity','geometry','material','content','function'}
KINDS={'prop','set','character','articulated_rig','effect'}
MAX_FRAMES=108000


def need(ok,msg):K.need(ok,msg)
def vec(v,n=3):
    need(isinstance(v,list) and len(v)==n and all(type(x) in (int,float) and math.isfinite(x) and abs(x)<=10000 for x in v),'Finite bounded vector required');return v

def interval(v,frames):
    need(isinstance(v,list) and len(v)==2,'Expected half-open interval');K.integer(v[0],0,frames-1,'interval start');K.integer(v[1],v[0]+1,frames,'interval end');return v

def covers(ranges,a,z):
    end=a
    for lo,hi in sorted(ranges):
        if hi<=end:continue
        if lo>end:return False
        end=max(end,hi)
        if end>=z:return True
    return end>=z

def keys(rows,a,z,kind):
    need(isinstance(rows,list) and 1<=len(rows)<=2048,'Bounded key track required')
    for r in rows:
        K.fields(r,('frame','position') if kind=='proxy' else ('frame','eye','target','fov'))
        K.integer(r['frame'],a,z-1,'key frame')
        if kind=='proxy':vec(r['position'])
        else:
            vec(r['eye']);vec(r['target']);need(math.dist(r['eye'],r['target'])>.001,'Camera has no direction');need(type(r['fov']) in (int,float) and 10<=r['fov']<=110,'Vertical FOV outside bounds')
    f=[r['frame'] for r in rows];need(f==sorted(set(f)) and f[0]==a and f[-1]==z-1,'Track must cover first and last frame exactly, in order')

def source(root):
    from . import workflow
    from .coordination_worker import clock
    root=Path(root);meta=K.read(K.safe_file(root,'production.json'));mode=workflow.mode(root);c=clock(root,mode)
    need(c['total_frames']<=MAX_FRAMES and 1<=c['fps']<=120,'Production clock exceeds supported bounds')
    pp='reference_plan.json' if mode=='reference' else 'plan.json';p=K.read(K.safe_file(root,pp));need(len(p['beats'])==len(c['segments']),'Source beat count differs from native clock')
    if mode=='reference':
        r=K.read(K.safe_file(root,'reference.json'));primary=r['reference'];need(r['sha256']==digest(K.safe_file(root,primary))==meta['source_sha256'],'Reference source changed');beats=[]
        from reference_engine.common import probe
        streams=probe(K.safe_file(root,primary))['streams'];video=next((x for x in streams if x['codec_type']=='video'),None);need(video is not None and any(x['codec_type']=='audio' for x in streams)==r['has_audio'],'Reference source media differs from metadata');need(abs(float(video.get('duration') or r.get('source_duration',c['total_frames']/c['fps']))-c['total_frames']/c['fps'])<=1/c['fps']+1e-6,'Reference media duration differs from canonical clock')
        for b,s in zip(p['beats'],c['segments']):
            need(all(b[k]==s[k] for k in ('shot_id','start_frame','end_frame')),'Native reference shot changed');beats.append(dict(s))
        files={'production.json':digest(root/'production.json'),'reference.json':digest(root/'reference.json')}
        audio={'path':primary,'present':r['has_audio'],'kind':'reference'}
    else:
        primary='original_script.txt';orig=K.safe_file(root,primary);script=' '.join(orig.read_text(encoding='utf-8-sig').split());need(bool(script) and digest(orig)==meta['source_sha256'],'Original script changed')
        need(script==' '.join(K.safe_file(root,'script.txt').read_text(encoding='utf8').split())==' '.join(' '.join(b['text'].split()) for b in p['beats']),'Native narration changed')
        t=K.read(K.safe_file(root,'timings.json'));need(t['words']==script.split() and len(t['words'])==len(t['times']) and bool(t['times']),'Narration alignment differs from protected source')
        need(type(t['duration']) in (float,int) and math.isfinite(t['duration']) and t['duration']>0 and all(isinstance(x,list) and len(x)==2 and all(type(v) in (float,int) and math.isfinite(v) for v in x) and 0<=x[0]<=x[1]<=t['duration']+1e-6 for x in t['times']) and all(a[0]<=b[0] for a,b in zip(t['times'],t['times'][1:])),'Invalid narration timing')
        need(abs(t['duration']-c['total_frames']/c['fps'])<=1/c['fps']+1e-6,'Narration and native clock disagree')
        from reference_engine.common import probe
        wav=K.safe_file(root,'audio/vo.wav');info=probe(wav);streams=info['streams'];stream=next((x for x in streams if x['codec_type']=='audio'),None);need(stream is not None,'Narration is not decodable audio');need(abs(float(stream.get('duration') or info['format']['duration'])-t['duration'])<=1/c['fps']+1e-6,'Narration media duration differs from alignment')
        if t.get('alignment')=='final-word-alignment/v1' or (root/'word_alignment.json').exists():
            from audio_tools.word_alignment import native_timings
            need(t==native_timings(K.read(K.safe_file(root,'word_alignment.json')),wav,(root/'script.txt').read_text(encoding='utf8')),'Aligned narration evidence changed')
        beats=[{**s,'text':b['text']} for b,s in zip(p['beats'],c['segments'])]
        names=['production.json','original_script.txt','script.txt','timings.json','audio/vo.wav','story.py'];names+=['word_alignment.json'] if (root/'word_alignment.json').exists() else []
        files={n:digest(K.safe_file(root,n)) for n in names};audio={'path':'audio/vo.wav','present':True,'kind':'narration'}
    sources=[{'id':'primary','role':'primary','path':primary,'sha256':digest(K.safe_file(root,primary))}]
    if mode=='hybrid':
        visual=project(meta['visual_project']);m=K.read(K.safe_file(visual,'reference.json'));h=digest(K.safe_file(visual,m['reference']));need(h==meta['visual_sha256']==m['sha256'],'Hybrid reference changed')
        local='progressive_sources/visual_reference.mp4';need(digest(K.safe_file(root,local))==h,'Register exact project-local hybrid visual reference first');sources.append({'id':'visual_reference','role':'visual_reference','path':local,'sha256':h})
    evidence_root=root if mode=='reference' else visual if mode=='hybrid' else None
    evidence_files={}
    if evidence_root is not None:
        ep=K.safe_file(evidence_root,'production_evidence/evidence.json');ev=K.read(ep);rm=K.read(K.safe_file(evidence_root,'reference.json'));need(ev['reference_sha256']==digest(evidence_root/'reference.json') and ev['source_sha256']==rm['sha256'],'Reference evidence stale');evidence_files['production_evidence/evidence.json']=digest(ep)
        for name,h in ev['image_hashes'].items():need(digest(K.safe_file(evidence_root,name))==h,'Registered reference image changed: '+name);evidence_files[name]=h
    return {'mode':mode,'clock':c,'beats':beats,'sources':sources,'files':files,'audio':audio,'plan':pp,'reference_evidence':evidence_files}


def current_source(root,p,*,native=False):
    """Cheap per-receipt checks; recompute the actual native clock at execution boundaries."""
    src=p['source'];root=Path(root)
    for n,h in src['files'].items():need(digest(K.safe_file(root,n))==h,'Protected production timing/source changed: '+n)
    if src.get('reference_evidence'):
        evidence_root=root if src['mode']=='reference' else project(K.read(K.safe_file(root,'production.json'))['visual_project'])
        for n,h in src['reference_evidence'].items():need(digest(K.safe_file(evidence_root,n))==h,'Protected reference evidence changed: '+n)
    plan=K.read(K.safe_file(root,src['plan']));need(len(plan['beats'])==len(src['beats']),'Native source beat partition changed')
    for b,r in zip(plan['beats'],src['beats']):
        for k in ('text',) if src['mode']!='reference' else ('shot_id','start_frame','end_frame'):
            need(b.get(k)==r[k],'Protected native beat changed: '+k)
    if native:need(source(root)==src,'Native source or canonical clock changed')
    return True


def validate_design(d,src):
    from . import art_direction as A
    K.fields(d,('schema','scope','rights','thesis','subjects','requirements','instances','beats','interfaces'),('art_direction','reference_landmarks','surface_studies','carrier_contracts'),label='progressive design');A.validate(d,src);from . import reference_landmarks as L;L.validate_specs(d,src);need(d['schema']==SCHEMA,'Unsupported progressive design');[K.text(d[k],k) for k in ('scope','rights','thesis')];frames=src['clock']['total_frames'];subjects=K.rows(d['subjects'],'subjects',256);need(bool(subjects),'Production needs managed subjects')
    for sid,s in subjects.items():
        K.fields(s,('id','kind','description','route'),('request','asset','revision'));need(s['kind'] in KINDS,'Unsupported subject kind');K.text(s['description'],'subject description');need(not sid.startswith('pf_'),'Reserved subject prefix')
        if s['route']=='construct':need(set(s)=={'id','kind','description','route','request'},'Construct subject requires a request, not an unverified asset');K.relative(s['request'])
        else:need(s['route']=='reuse' and set(s)=={'id','kind','description','route','asset','revision'},'Reuse subject needs exact registry revision');identifier(s['asset']);K.sha(s['revision'])
    req=K.rows(d['requirements'],'requirements',2048);need(bool(req),'Explicit production requirements are mandatory')
    for rid,r in req.items():
        K.fields(r,('id','kind','description','basis','source_ids','interval'),('subject',));need(not rid.startswith('pf_'),'Reserved requirement prefix');need(r['kind'] in K.KINDS and r['basis'] in K.BASES,'Unknown requirement kind/basis');K.text(r['description'],'requirement');interval(r['interval'],frames)
        need(isinstance(r['source_ids'],list) and len(set(r['source_ids']))==len(r['source_ids']) and set(r['source_ids'])<={x['id'] for x in src['sources']},'Unknown/duplicate source IDs');need(r['basis'] not in ('observed','stated') or r['source_ids'],'Source evidence required')
        if 'subject' in r:need(r['subject'] in subjects,'Requirement references unknown subject')
        if r['kind'] in INTRINSIC:need('subject' in r,'Intrinsic requirement must name a subject')
    if src['mode']=='hybrid':need(any(r['basis']=='observed' and 'visual_reference' in r['source_ids'] for r in req.values()),'Hybrid must declare an observed visual-reference requirement')
    inst=K.rows(d['instances'],'instances',2048);need(bool(inst),'No planned scene instances')
    for iid,x in inst.items():
        K.fields(x,('id','subject','instance','interval','size','keys','capabilities'),('content',));need(not iid.startswith('pf_'),'Reserved binding prefix');need(x['subject'] in subjects,'Instance references unknown subject');identifier(x['instance']);a,z=interval(x['interval'],frames);vec(x['size']);need(all(0<v<=1000 for v in x['size']),'Positive proxy dimensions required');keys(x['keys'],a,z,'proxy');caps=x['capabilities'];need(isinstance(caps,list) and all(isinstance(v,str) and v for v in caps) and len(set(caps))==len(caps),'Invalid capability requirements')
        if 'content' in x:need(isinstance(x['content'],list) and x['content'],'Content assertion list required')
    instances=list(inst.values())
    for i,x in enumerate(instances):
        for y in instances[:i]:
            if subjects[x['subject']]['kind']==subjects[y['subject']]['kind'] and x['instance']==y['instance']:need(max(x['interval'][0],y['interval'][0])>=min(x['interval'][1],y['interval'][1]),'Overlapping bindings for same native instance')
    for sid in subjects:
        need(any(r.get('subject')==sid and r['kind'] in INTRINSIC for r in req.values()),'Subject lacks explicit intrinsic requirement: '+sid);need(any(x['subject']==sid for x in instances),'Unused managed subject: '+sid)
    for rid,r in req.items():
        if 'subject' in r:
            xs=[x for x in instances if x['subject']==r['subject'] and (r['kind']!='content' or x.get('content'))];need(covers([x['interval'] for x in xs],*r['interval']),'Subject/content interval not covered by planned instances: '+rid)
    need(isinstance(d['beats'],list) and len(d['beats'])==len(src['beats']),'Every source beat needs design coverage');used=set();shots=set()
    for i,(b,s) in enumerate(zip(d['beats'],src['beats'])):
        K.fields(b,('index','intent','performance','light','sound','requirements','shots'));need(type(b['index']) is int and b['index']==i,'Beat index differs from source');[K.text(b[k],k) for k in ('intent','performance','light','sound')];a,z=s['start_frame'],s['end_frame'];expected={rid for rid,r in req.items() if max(a,r['interval'][0])<min(z,r['interval'][1])};need(isinstance(b['requirements'],list) and set(b['requirements'])==expected and len(b['requirements'])==len(expected),'Beat requirements must exactly cover all intersecting requirements');need(any(req[k]['kind']=='narrative' for k in expected),'Beat lacks explicit narrative outcome');used|=expected
        need(isinstance(b['shots'],list) and b['shots'],'Beat needs preliminary shots');end=a
        for sh in b['shots']:
            K.fields(sh,('id','interval','camera','purpose'));identifier(sh['id']);need(sh['id'] not in shots,'Duplicate preliminary shot');shots.add(sh['id']);lo,hi=interval(sh['interval'],frames);need(lo==end and hi<=z,'Previsualization shots must cover source beat without gap/overlap');end=hi;K.text(sh['purpose'],'shot purpose');keys(sh['camera'],lo,hi,'camera')
        need(end==z,'Previsualization omits source frames');need(covers([x['interval'] for x in instances if subjects[x['subject']]['kind']=='set'],a,z),'Set coverage is required throughout each beat');need(covers([x['interval'] for x in instances if subjects[x['subject']]['kind']!='set'],a,z),'Visible subject coverage is required throughout each beat')
    need(len(inst)<=128,'Native creative binding limit is 128 instances')
    need(used==set(req),'Orphaned requirement');need(frames*len(inst)<=4_000_000,'Previsualization subject-frame budget exceeded')
    interfaces=K.rows(d['interfaces'],'engineering interfaces',2048)
    for i,r in interfaces.items():
        K.fields(r,('id','requirement','kind','a','b','interval','minimum','maximum'),('components',));need(r['requirement'] in req and req[r['requirement']]['kind']=='interaction','Interface must fulfill a typed interaction');need(r['kind'] in ('root_distance','proxy_clearance','mesh_surface_distance','mesh_clearance'),'Unsupported measured interface');need(r['a'] in inst and r['b'] in inst and r['a']!=r['b'],'Unknown or self interface');a,z=interval(r['interval'],frames);need(r['interval']==req[r['requirement']]['interval'] and all(inst[k]['interval'][0]<=a<z<=inst[k]['interval'][1] for k in ('a','b')),'Interface interval must match requirement and both participants');need(all(type(r[k]) in (float,int) and math.isfinite(r[k]) and 0<=r[k]<=10000 for k in ('minimum','maximum')) and r['minimum']<=r['maximum'],'Invalid interface tolerance')
        if r['kind'] in ('mesh_surface_distance','mesh_clearance'):
            K.fields(r.get('components'),('a','b'));[identifier(v) for v in r['components'].values()];need(r['kind']!='mesh_clearance' or r['minimum']>1e-8,'Closed solid clearance requires positive tolerance');need(all(subjects[inst[r[k]]['subject']]['kind']!='effect' for k in ('a','b')),'Mesh relation needs native geometry')
        else:
            need('components' not in r and all(subjects[inst[r[k]]['subject']]['kind'] in ('prop','character','articulated_rig') for k in ('a','b')),'Proxy/root interface requires movable or placed subject')
    need(sum(r['interval'][1]-r['interval'][0] for r in interfaces.values())<=2_000_000,'Engineering interface sample budget exceeded')
    need({r['requirement'] for r in interfaces.values()}=={k for k,r in req.items() if r['kind']=='interaction'},'Every interaction requires an explicit engineering interface (unsupported contact types remain blockers)')
    from . import surface_studies
    surface_studies.validate(d,src)
    if 'carrier_contracts' in d:
        need(isinstance(d['carrier_contracts'],dict),'Invalid protected carrier contract map')
        need(set(d['carrier_contracts'])<={i['id'] for i in instances},'Carrier contract references unknown instance')
        for key,row in d['carrier_contracts'].items():
            K.fields(row,('asset','revision','capabilities','programs','content_sha256'));K.sha(row['revision']);K.sha(row['content_sha256']);identifier(row['asset'])
    K.canonical(d);return subjects,req,inst,interfaces


def make_contract(d,src):
    subs,req,inst,interfaces=validate_design(d,src);clock=src['clock'];doc={'schema':K.SCHEMA,'authority':{'mode':src['mode'],'sources':copy.deepcopy(src['sources']),'scope':d['scope'],'rights':d['rights'],'clock':{'fps_num':clock['fps'],'fps_den':1,'frames':clock['total_frames']}},'subjects':[{k:s[k] for k in ('id','kind','description')} for s in subs.values()],'requirements':[{**copy.deepcopy(r),'mandatory':True} for r in req.values()],'obligations':[],'progressive':{'schema':POLICY,'design':copy.deepcopy(d),'source':copy.deepcopy(src)}}
    def req_add(rid,desc,subject=None):
        r={'id':rid,'kind':'technical','description':desc,'basis':'authored','source_ids':[],'mandatory':True}
        if subject:r['subject']=subject
        doc['requirements'].append(r)
    def task(t,r,p,deps=(),m=None,subject=None):
        c={'id':'progressive_proof','kind':CHECK,'path':'progressive/evidence/'+t+'.json','expected':{'task':t,'pass':p,'subject':subject,'maturity':m,'requirement':r}}
        row={'id':t,'requirement':r,'pass':p,'depends_on':[{'producer':k,'kind':'constraint','interface':'production dependency'} for k in sorted(set(deps))],'inputs':[],'checks':[c]}
        if m is not None:row['maturity']=m
        doc['obligations'].append(row)
    for p in ('understand','previsualize','engineer','integrate','realize','elevate','accept'):req_add('pf_'+p,'Production-wide '+p+' obligation')
    task('pf_understand','pf_understand','understand');task('pf_previsualize','pf_previsualize','previsualize',['pf_understand']);task('pf_engineer','pf_engineer','engineer',['pf_previsualize'])
    def mtask(s,m):return 'pf_m'+str(m)+'_'+s
    for sid in subs:
        rid='pf_subject_'+sid;identifier(rid);req_add(rid,'Progressive maturity of '+sid,sid)
        for m in range(8):
            deps=[mtask(sid,m-1)] if m else ['pf_engineer']
            if m==6:deps+=['pf_integrate']
            if m==7:deps+=['pf_realize']
            task(mtask(sid,m),rid,K.MATURITY_PASS[m],deps,m,sid)
    task('pf_integrate','pf_integrate','integrate',[mtask(s,5) for s in subs]);task('pf_realize','pf_realize','realize',[mtask(s,6) for s in subs])
    for rid,r in req.items():
        sid=r.get('subject');kind=r['kind'];p='manufacture' if kind in INTRINSIC else 'integrate' if kind in ('interaction','performance') else 'realize';m=5 if p=='manufacture' else 6 if p=='integrate' else 7;deps=[mtask(sid,m)] if sid else ['pf_'+p];task('pf_r_'+rid,rid,p,deps,subject=sid)
    task('pf_elevate','pf_elevate','elevate',[o['id'] for o in doc['obligations'] if o['pass']=='realize']);task('pf_accept','pf_accept','accept',['pf_elevate'])
    return doc


def validate_policy(doc,graph):
    p=K.fields(doc['progressive'],('schema','design','source'));need(p['schema']==POLICY,'Unsupported progressive policy');expected=make_contract(p['design'],p['source']);actual=copy.deepcopy(doc);actual.pop('craftsmanship',None)
    for o in actual['obligations']:o['checks']=[c for c in o['checks'] if c['kind']!='craftsmanship']
    need(actual==expected,'Progressive graph must be generated from the protected design; generic amendments cannot weaken its gates')
    return True


def construction_subjects(doc):
    if 'progressive' not in doc:return {s['id'] for s in doc['subjects']}
    return {s['id'] for s in doc['progressive']['design']['subjects'] if s['route']=='construct'}


def subject(doc,sid):return next(s for s in doc['progressive']['design']['subjects'] if s['id']==sid)
