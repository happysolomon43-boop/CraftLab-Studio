"""Authoritative evidence-backed Studio production kernel."""
from pathlib import Path, PurePosixPath
import argparse
import copy
import hashlib
import json
import math
import os
import re
import shutil
import tempfile
from reference_engine.common import identifier, write, digest, project
from . import kernel_graph

SCHEMA='studio-unified-contract/v1'
STATE_SCHEMA='studio-unified-state/v1'
PASSES=('understand','previsualize','engineer','manufacture','integrate','realize','elevate','accept')
MATURITY_PASS={0:'engineer',1:'manufacture',2:'manufacture',3:'manufacture',4:'manufacture',5:'manufacture',6:'integrate',7:'realize'}
KINDS=('narrative','identity','geometry','material','content','function','interaction','performance','camera','lighting','audio','editorial','continuity','technical','review')
INTERFACES=('dimension','transform','geometry','material','content','attachment','timing','visibility','deformation','continuity','artifact','constraint')
BASES=('observed','stated','estimated','authored')
CHECKS=('nonempty_file','sha256_equals','json_equals','json_range','craftsmanship','progressive')
SHA=re.compile(r'[0-9a-f]{64}\Z')
STORE='unified_kernel'


def need(ok,msg):
    if not ok:raise ValueError(msg)


def fields(obj,required,optional=(),label='record'):
    need(isinstance(obj,dict),f'{label}: expected object')
    need(set(required)<=set(obj)<=set(required)|set(optional),f'{label}: missing {sorted(set(required)-set(obj))}; unknown {sorted(set(obj)-set(required)-set(optional))}')
    return obj


def text(v,label):
    need(isinstance(v,str) and 0<len(v.strip())<=32768,f'{label}: nonempty text required');return v


def sha(v):
    need(isinstance(v,str) and SHA.fullmatch(v),'Invalid SHA-256');return v


def integer(v,lo,hi,label):
    need(type(v) is int and lo<=v<=hi,f'{label}: integer outside {lo}..{hi}');return v


def canonical(v):
    return hashlib.sha256(json.dumps(v,sort_keys=True,separators=(',',':'),ensure_ascii=False,allow_nan=False).encode()).hexdigest()


def read(path):
    def pairs(values):
        result={}
        for k,v in values:
            need(k not in result,f'Duplicate JSON key: {k}');result[k]=v
        return result
    return json.loads(Path(path).read_text(encoding='utf-8-sig'),object_pairs_hook=pairs,parse_constant=lambda v: (_ for _ in ()).throw(ValueError(f'Nonfinite JSON: {v}')))


def rows(v,label,limit=50000):
    need(isinstance(v,list) and len(v)<=limit,f'{label}: invalid array');result={}
    for row in v:
        need(isinstance(row,dict),f'{label}: invalid row');k=identifier(row.get('id'));need(k not in result,f'{label}: duplicate {k}');result[k]=row
    return result


def relative(v):
    text(v,'path');p=PurePosixPath(v)
    need(not p.is_absolute() and not any(c in v for c in '\\:\x00') and all(s not in ('','.','..') for s in v.split('/')) and p.parts[0]!=STORE,'Unsafe or reserved artifact path: '+v);return v


def safe_file(root,name):
    relative(name);root=Path(root);p=root
    for part in name.split('/'):
        p=p/part;need(not p.is_symlink(),'Linked artifact refused: '+name)
    need(p.is_file() and p.stat().st_size>0,'Missing/empty artifact: '+name);return p


def store(root):
    root=Path(root);need(root.is_dir() and not root.is_symlink(),'Invalid project directory')
    p=root/STORE;need(not p.is_symlink(),'Linked kernel store refused');return p


def state_path(root):return store(root)/'state.json'


def enrolled(root):return store(root).exists()


def validate_contract(doc):
    fields(doc,('schema','authority','subjects','requirements','obligations'),('craftsmanship','progressive'),label='contract');need(doc['schema']==SCHEMA,'Unsupported unified contract')
    a=fields(doc['authority'],('mode','sources','scope','rights','clock'),label='authority');need(a['mode'] in ('script','reference','hybrid'),'Invalid source mode');text(a['scope'],'scope');text(a['rights'],'rights')
    sources=rows(a['sources'],'sources');need(bool(sources),'Source authority required');roles=[];paths=set()
    for s in sources.values():
        fields(s,('id','role','path','sha256'));need(s['role'] in ('primary','visual_reference','supporting'),'Invalid source role');roles.append(s['role']);relative(s['path']);sha(s['sha256']);need(s['path'] not in paths,'Duplicate source path');paths.add(s['path'])
    need(roles.count('primary')==1 and roles.count('visual_reference')==(1 if a['mode']=='hybrid' else 0),'Invalid primary/hybrid source authority')
    clock=fields(a['clock'],('fps_num','fps_den','frames'));integer(clock['fps_num'],1,100000,'fps numerator');integer(clock['fps_den'],1,100000,'fps denominator');integer(clock['frames'],1,10000000,'frames')
    subjects=rows(doc['subjects'],'subjects')
    for s in subjects.values():fields(s,('id','kind','description'));text(s['kind'],'subject kind');text(s['description'],'subject description')
    req=rows(doc['requirements'],'requirements');need(bool(req),'Requirements cannot be empty')
    for r in req.values():
        fields(r,('id','kind','description','mandatory','basis','source_ids'),('subject','interval'));need(r['kind'] in KINDS,'Invalid requirement kind');text(r['description'],'requirement description');need(type(r['mandatory']) is bool,'Mandatory must be boolean');need(r['basis'] in BASES,'Invalid evidence basis')
        refs=r['source_ids'];need(isinstance(refs,list) and all(isinstance(x,str) and x in sources for x in refs) and len(set(refs))==len(refs),'Invalid evidence references');need(r['basis'] not in ('observed','stated') or bool(refs),'Observed/stated requirement needs source')
        if 'subject' in r:need(r['subject'] in subjects,'Unknown subject')
        if 'interval' in r:
            b=r['interval'];need(isinstance(b,list) and len(b)==2,'Interval must be [start,end)');integer(b[0],0,clock['frames']-1,'start frame');integer(b[1],b[0]+1,clock['frames'],'end frame')
    obs=rows(doc['obligations'],'obligations');need(bool(obs),'Obligations cannot be empty');deps={}; output_paths={}; subject_stages={s:{} for s in subjects};by_req={k:[] for k in req}
    for k,o in obs.items():
        fields(o,('id','requirement','pass','depends_on','inputs','checks'),('maturity',));need(o['requirement'] in req,'Unknown requirement');r=req[o['requirement']];by_req[r['id']].append(k);need(o['pass'] in PASSES,'Unknown production pass')
        if 'maturity' in o:
            m=integer(o['maturity'],0,7,'maturity');need('subject' in r and o['pass']==MATURITY_PASS[m],'Invalid maturity/pass mapping');subject_stages[r['subject']].setdefault(m,[]).append(k)
        inputs=o['inputs'];need(isinstance(inputs,list) and all(isinstance(x,str) for x in inputs),'Invalid input array');need(len(set(inputs))==len(inputs),'Duplicate input');[relative(x) for x in inputs]
        checks=rows(o['checks'],'checks',256);need(bool(checks),'Every obligation requires executable evidence checks')
        for c in checks.values():
            fields(c,('id','kind','path'),('expected','key','minimum','maximum'));need(c['kind'] in CHECKS,'Unknown verifier');p=relative(c['path']);need(p not in paths,'Protected source cannot be obligation output')
            # An artifact has one producer. Multiple checks by the same producer are fine.
            need(p not in output_paths or output_paths[p]==k,'Multiple producers for artifact: '+p);output_paths[p]=k
            extras=set(c)-{'id','kind','path'}
            if c['kind']=='nonempty_file':need(not extras,'Unexpected verifier fields')
            elif c['kind']=='sha256_equals':need(extras=={'expected'},'SHA verifier needs expected');sha(c['expected'])
            elif c['kind']=='craftsmanship':
                need(extras=={'expected'},'Craftsmanship verifier needs compiled expectation')
                e=fields(c['expected'],('subject','maturity','plan_sha256'));identifier(e['subject']);integer(e['maturity'],0,5,'craftsmanship maturity');sha(e['plan_sha256'])
            elif c['kind']=='progressive':
                need(extras=={'expected'},'Progressive verifier requires compiled expectation')
                e=fields(c['expected'],('task','pass','subject','maturity','requirement'));identifier(e['task']);identifier(e['requirement']);need(e['pass'] in PASSES,'Invalid progressive phase');need(e['subject'] is None or isinstance(e['subject'],str),'Invalid progressive subject');need(e['maturity'] is None or type(e['maturity']) is int and 0<=e['maturity']<=7,'Invalid progressive maturity')
            else:
                expected={'key','expected'} if c['kind']=='json_equals' else {'key','minimum','maximum'};need(extras==expected,'Invalid JSON verifier fields');need(isinstance(c['key'],list) and all((isinstance(x,str) and x) or (type(x) is int and x>=0) for x in c['key']),'Invalid JSON key path')
                if c['kind']=='json_range':need(all(type(c[f]) in (int,float) and math.isfinite(c[f]) for f in ('minimum','maximum')) and c['minimum']<=c['maximum'],'Invalid numeric range')
        edges=o['depends_on'];need(isinstance(edges,list),'Invalid dependencies');producer_ids=[];edge_keys=set()
        for e in edges:
            fields(e,('producer','kind','interface'),('check','expected','tolerance'));p=e['producer'];need(p in obs and p!=k,'Unknown or self dependency');need(e['kind'] in INTERFACES,'Unknown interface type');text(e['interface'],'interface');ek=(p,e['kind'],e['interface']);need(ek not in edge_keys,'Duplicate interface edge');edge_keys.add(ek)
            check_ids={c['id'] for c in obs[p]['checks']}
            need(e['kind']=='constraint' or 'check' in e,'Typed interface must bind a producer check')
            if 'check' in e:need(e['check'] in check_ids,'Interface binds unknown producer check')
            if 'expected' in e:need('check' in e,'Expected interface value requires producer check')
            if 'tolerance' in e:need('expected' in e and type(e['expected']) in (int,float) and math.isfinite(e['expected']) and type(e['tolerance']) in (int,float) and math.isfinite(e['tolerance']) and e['tolerance']>=0,'Invalid tolerance')
            need(PASSES.index(obs[p]['pass'])<=PASSES.index(o['pass']),'Dependency points to a later pass')
            if p not in producer_ids:producer_ids.append(p)
        deps[k]=producer_ids
    sorted_ids=kernel_graph.order(deps)
    for k,o in obs.items():
        for p in o['inputs']:
            if p in output_paths:need(output_paths[p] in deps[k],'Produced input requires explicit producer dependency: '+p)
    mandatory={k for k,o in obs.items() if req[o['requirement']]['mandatory']}
    for r in req.values():need(not r['mandatory'] or bool(by_req[r['id']]),'Mandatory requirement has no obligation: '+r['id'])
    # Dependencies of mandatory obligations become mandatory even if their own requirement is optional.
    for k in reversed(sorted_ids):
        if k in mandatory:mandatory.update(deps[k])
    for stage in PASSES:need(any(obs[k]['pass']==stage for k in mandatory),'No mandatory obligation for pass: '+stage)
    # One or more explicit maturity obligations per stage for every managed subject.
    for s,stages in subject_stages.items():
        need(set(stages)==set(range(8)),'Subject lacks full maturity coverage: '+s)
        for m,ids in stages.items():
            need(all(k in mandatory for k in ids),'Subject maturity obligation must be mandatory: '+s)
            if m:
                for k in ids:
                    need(set(stages[m-1])<=set(deps[k]),f'{k}: missing preceding maturity dependency')
    canonical(doc)
    graph={'requirements':req,'subjects':subjects,'obligations':obs,'dependencies':deps,'mandatory':mandatory,'order':sorted_ids}
    if 'craftsmanship' in doc or any(c['kind']=='craftsmanship' for o in obs.values() for c in o['checks']):
        from .craftsmanship import validate_policy
        validate_policy(doc,graph)
    if 'progressive' in doc or any(c['kind']=='progressive' for o in obs.values() for c in o['checks']):
        need('progressive' in doc,'Progressive check requires generated policy')
        from .progressive_design import validate_policy as validate_progressive
        validate_progressive(doc,graph)
    return graph


def authority_current(root,doc,native_metadata_sha256=None,native_reference_sha256=None,*,_legacy_migration=False):
    a=doc['authority'];sources=a['sources'];primary=next(s for s in sources if s['role']=='primary')
    for s in sources:need(digest(safe_file(root,s['path']))==s['sha256'],'Protected source changed: '+s['path'])
    meta=Path(root)/'production.json'
    if native_metadata_sha256 is not None:
        need(digest(safe_file(root,'production.json'))==native_metadata_sha256,'Prepared Studio metadata changed')
    if meta.exists():
        p=read(safe_file(root,'production.json'));need(p.get('schema')==1 and p.get('mode')==a['mode'] and p.get('source_sha256')==primary['sha256'],'Authority does not match existing Studio production')
        if a['mode']=='reference':
            reference_meta=safe_file(root,'reference.json')
            if native_reference_sha256 is not None:need(digest(reference_meta)==native_reference_sha256,'Protected reference analysis metadata changed')
            m=read(reference_meta);need(m['sha256']==primary['sha256'] and digest(safe_file(root,m['reference']))==primary['sha256'],'Actual native reference changed')
            c=a['clock'];need(c['fps_num']==m['fps']*c['fps_den'] and c['frames']==m['total_frames'],'Reference clock differs from native canonical clock')
        else:
            original=safe_file(root,'original_script.txt');need(digest(original)==primary['sha256'],'Actual native original script changed')
            normalized=safe_file(root,'script.txt').read_text(encoding='utf-8');need(' '.join(normalized.split())==' '.join(original.read_text(encoding='utf-8-sig').split()),'Native script differs from protected original')
        if a['mode']=='hybrid':
            expected=next(s['sha256'] for s in sources if s['role']=='visual_reference');need(p.get('visual_sha256')==expected,'Hybrid reference differs from Studio authority')
            # Also verify the actual linked visual project, not only a registered copy.
            visual=project(p['visual_project']);reference_meta=safe_file(visual,'reference.json')
            if native_reference_sha256 is not None:need(digest(reference_meta)==native_reference_sha256,'Protected hybrid reference analysis metadata changed')
            m=read(reference_meta);need(m['sha256']==expected and digest(safe_file(visual,m['reference']))==expected,'Linked hybrid visual source changed')
    if 'progressive' in doc:
        from .progressive_design import current_source
        from . import art_direction as A
        A.validate(doc['progressive']['design'],doc['progressive']['source'],required=not _legacy_migration)
        current_source(root,doc['progressive'])
    return True


def locked(root):
    from .workflow import lock
    return lock(root)


def _save(root,s):
    p=state_path(root);need(not p.is_symlink(),'Linked state refused');write(p,s)


def _event(s,event,**data):
    s['generation']+=1;s['history'].append({'generation':s['generation'],'event':event,**data})


def load(root):
    p=state_path(root);need(not p.is_symlink() and p.is_file(),'No enrolled kernel state');s=read(p)
    fields(s,('schema','generation','contract','contract_sha256','native_metadata_sha256','native_reference_sha256','receipts','blockers','failures','active','history'));
    if s['native_metadata_sha256'] is not None:sha(s['native_metadata_sha256'])
    if s['native_reference_sha256'] is not None:sha(s['native_reference_sha256'])
    need(s['schema']==STATE_SCHEMA,'Unknown kernel state schema');integer(s['generation'],0,2**53-1,'generation');need(canonical(s['contract'])==s['contract_sha256'],'Contract fingerprint mismatch');g=validate_contract(s['contract'])
    need(all(isinstance(s[k],dict) and set(s[k])<=set(g['obligations']) for k in ('receipts','blockers','failures')),'Invalid task state');need(isinstance(s['history'],list) and len(s['history'])==s['generation'] and all(isinstance(x,dict) and x.get('generation')==i for i,x in enumerate(s['history'],1)),'Invalid state history')
    if s['active'] is not None:need(isinstance(s['active'],str) and s['active'] in g['obligations'],'Unknown active task')
    return s,g


def initialize(root,doc):
    root=Path(root);validate_contract(doc);authority_current(root,doc)
    if 'progressive' in doc:
        from .progressive_design import current_source
        current_source(root,doc['progressive'],native=True)
    with locked(root):
        need(not enrolled(root),'Kernel already enrolled; cannot overwrite');authority_current(root,doc)
        native_meta=None;native_ref=None
        if (root/'production.json').exists():
            native_meta=digest(safe_file(root,'production.json'))
            if doc['authority']['mode']=='reference':native_ref=digest(safe_file(root,'reference.json'))
            elif doc['authority']['mode']=='hybrid':native_ref=digest(safe_file(project(read(safe_file(root,'production.json'))['visual_project']),'reference.json'))
        authority_current(root,doc,native_meta,native_ref)
        s={'schema':STATE_SCHEMA,'generation':0,'contract':copy.deepcopy(doc),'contract_sha256':canonical(doc),'native_metadata_sha256':native_meta,'native_reference_sha256':native_ref,'receipts':{},'blockers':{},'failures':{},'active':None,'history':[]}
        _event(s,'initialize',contract_sha256=s['contract_sha256'])
        # Publish the initial store in one rename; a failed initial write does not enroll the project.
        with tempfile.TemporaryDirectory(prefix='.kernel_init_',dir=root) as tmp:
            stage=Path(tmp)/STORE;stage.mkdir();write(stage/'state.json',s);stage.rename(store(root))
    return status(root)


def _json_value(doc,key):
    for part in key:
        if type(part) is int:need(isinstance(doc,list) and part<len(doc),'Missing JSON array element');doc=doc[part]
        else:need(isinstance(doc,dict) and part in doc,'Missing JSON field: '+part);doc=doc[part]
    return doc


def evaluate(root,o):
    """Run only fixed structural verifiers; never accept user-provided receipts."""
    inputs={p:digest(safe_file(root,p)) for p in o['inputs']}; artifacts={};results={}
    for c in o['checks']:
        p=safe_file(root,c['path']);h=digest(p);artifacts[c['path']]=h;k=c['kind'];value=None
        if k=='sha256_equals':need(h==c['expected'],'Digest mismatch: '+c['path'])
        elif k=='craftsmanship':
            from .craftsmanship import verify_check
            value=verify_check(root,c,p)
        elif k=='progressive':
            from .progressive import verify_check
            value=verify_check(root,c,p)
        elif k in ('json_equals','json_range'):
            value=_json_value(read(p),c['key'])
            if k=='json_equals':need(canonical(value)==canonical(c['expected']),'JSON value mismatch: '+c['path'])
            else:need(type(value) in (int,float) and math.isfinite(value) and c['minimum']<=value<=c['maximum'],'JSON value outside range: '+c['path'])
        need(digest(p)==h,'Artifact changed during verification: '+c['path']);results[c['id']]={'kind':k,'path':c['path'],'sha256':h,'value':value}
    need(all(digest(safe_file(root,p))==h for p,h in {**inputs,**artifacts}.items()),'Artifact or input changed during verification')
    return {'inputs':inputs,'artifacts':artifacts,'checks':results}


def snapshot(root,name,h):
    """Content-addressed evidence snapshot; previous candidates remain recoverable."""
    src=safe_file(root,name);base=store(root)/'artifacts';need(not base.is_symlink(),'Linked artifact store refused');base.mkdir(exist_ok=True);dest=base/sha(h);need(not dest.is_symlink(),'Linked snapshot refused')
    if dest.exists():need(dest.is_file() and digest(dest)==h,'Corrupt evidence snapshot');return
    fd,tmp=tempfile.mkstemp(prefix='.candidate-',dir=base);os.close(fd)
    try:
        shutil.copyfile(src,tmp);need(digest(Path(tmp))==h and digest(src)==h,'Artifact changed during snapshot')
        with open(tmp,'rb') as f:os.fsync(f.fileno())
        os.replace(tmp,dest)
    finally:Path(tmp).unlink(missing_ok=True)


def _receipt(root,o,producer_receipts):
    e=evaluate(root,o);interfaces=[]
    for edge in o['depends_on']:
        if 'check' not in edge:continue
        result=producer_receipts[edge['producer']]['checks'][edge['check']]
        value=result['sha256'] if result['kind'] in ('nonempty_file','sha256_equals') else result['value']
        if 'expected' in edge:
            if 'tolerance' in edge:need(type(value) in (int,float) and abs(value-edge['expected'])<=edge['tolerance'],'Interface outside tolerance: '+edge['interface'])
            else:need(canonical(value)==canonical(edge['expected']),'Interface value mismatch: '+edge['interface'])
        interfaces.append({'producer':edge['producer'],'check':edge['check'],'interface':edge['interface'],'kind':edge['kind'],'value':value})
    return {'obligation_sha256':canonical(o),'producers':{k:canonical(v) for k,v in producer_receipts.items()},'interfaces':interfaces,**e}


def _view(root,s,g):
    if 'progressive' in s['contract']:
        from .progressive import proof_scope
        with proof_scope():return _view_impl(root,s,g)
    return _view_impl(root,s,g)


def _view_impl(root,s,g):
    states={};reasons={};valid={};obs=g['obligations'];deps=g['dependencies'];authority_error=None
    try:authority_current(root,s['contract'],s['native_metadata_sha256'],s['native_reference_sha256'])
    except (ValueError,OSError,KeyError,TypeError) as exc:authority_error=str(exc)
    for k in g['order']:
        if authority_error:states[k]='blocked';reasons[k]=authority_error;continue
        if 'craftsmanship' in s['contract'] and 'progressive' not in s['contract'] and PASSES.index(obs[k]['pass'])>=PASSES.index('integrate'):
            states[k]='blocked';reasons[k]='Contextual and cinematic acceptance require the registered production design; intrinsic evidence alone is insufficient';continue
        if k in s['blockers']:states[k]='blocked';reasons[k]=s['blockers'][k];continue
        if any(states[d]!='verified' for d in deps[k]):states[k]='stale' if k in s['receipts'] else 'pending';reasons[k]='Unresolved dependencies';continue
        if k not in s['receipts']:
            states[k]='failed' if k in s['failures'] else 'ready';continue
        try:
            current=_receipt(root,obs[k],{d:valid[d] for d in deps[k]});need(current==s['receipts'][k],'Receipt or dependency changed')
            for h in {**current['inputs'],**current['artifacts']}.values():
                p=store(root)/'artifacts'/h;need(not p.parent.is_symlink() and not p.is_symlink() and p.is_file() and digest(p)==h,'Evidence snapshot missing or corrupt')
            valid[k]=current;states[k]='verified'
        except (ValueError,OSError,KeyError,TypeError,IndexError) as exc:states[k]='stale';reasons[k]=str(exc)
    gates={};prior=True
    for p in PASSES:
        required=[k for k in g['mandatory'] if obs[k]['pass']==p];ok=prior and not authority_error and all(states[k]=='verified' for k in required);gates[p]=bool(ok);prior=ok
    current=next((p for p in PASSES if not gates[p]),None)
    # Later-pass tasks are pending even if their local prerequisites are ready.
    if current is not None:
        for k in g['order']:
            if states[k]=='ready' and PASSES.index(obs[k]['pass'])>PASSES.index(current):states[k]='pending';reasons[k]='Waiting for earlier production gates'
    # Gates constrain execution, but earlier optional work can be performed after a pass if needed.
    ready=[k for k in g['order'] if states[k] in ('ready','failed','stale') and all(states[d]=='verified' for d in deps[k]) and (current is None or PASSES.index(obs[k]['pass'])<=PASSES.index(current)) and not authority_error and s['active'] is None]
    maturities={}
    for subject in g['subjects']:
        result=-1
        for m in range(8):
            keys=[k for k,o in obs.items() if o.get('maturity')==m and g['requirements'][o['requirement']].get('subject')==subject]
            if not keys or not all(states[k]=='verified' for k in keys) or any(not gates[p] for p in PASSES[:PASSES.index(MATURITY_PASS[m])]):break
            result=m
        maturities[subject]=result
    authorized=bool('progressive' in s['contract'] and all(gates.values()))
    released=False
    if authorized:
        from .acceptance import released as release_current
        released=release_current(root,s)
    return {'generation':s['generation'],'contract_sha256':s['contract_sha256'],'foundation_only':'progressive' not in s['contract'],'progressive_workflow':'progressive' in s['contract'],'craftsmanship_enforced':'craftsmanship' in s['contract'],'release_authorized':authorized,'released':released,'authority_error':authority_error,'active':s['active'],'current_pass':current,'gates':gates,'subject_maturity':maturities,'tasks':states,'reasons':reasons,'failures':s['failures'],'ready':ready,'foundation_contract_verified':all(gates.values())}


def status(root):
    s,g=load(root);return _view(root,s,g)


def _generation(s,expected):
    integer(expected,0,2**53-1,'expected generation');need(s['generation']==expected,'Stale generation; reload kernel status');need(s['active'] is None,'Interrupted task; recover first')


def verify_task(root,task,generation):
    with locked(root):
        s,g=load(root);_generation(s,generation);view=_view(root,s,g);need(task in view['ready'],'Task is not ready for execution: '+task)
        o=g['obligations'][task];previous=s['receipts'].pop(task,None);s['active']=task;_event(s,'begin',task=task,previous_receipt=previous);_save(root,s)
        try:
            receipt=_receipt(root,o,{k:s['receipts'][k] for k in g['dependencies'][task]})
            for name,h in {**receipt['inputs'],**receipt['artifacts']}.items():snapshot(root,name,h)
            authority_current(root,s['contract'],s['native_metadata_sha256'],s['native_reference_sha256'])
            need(receipt==_receipt(root,o,{k:s['receipts'][k] for k in g['dependencies'][task]}),'Evidence changed before commit')
            fresh=_view(root,s,g)
            need(not fresh['authority_error'] and all(fresh['tasks'][p]=='verified' for p in g['dependencies'][task]),'Producer evidence changed before commit')
            need(all(fresh['gates'][p] for p in PASSES[:PASSES.index(o['pass'])]),'Earlier gate became invalid before commit')
            s['receipts'][task]=receipt;s['failures'].pop(task,None);s['active']=None;_event(s,'verified',task=task,receipt_sha256=canonical(receipt));_save(root,s)
        except Exception as exc:
            s['receipts'].pop(task,None);s['active']=None;s['failures'][task]=str(exc);_event(s,'failed',task=task,reason=str(exc));_save(root,s);raise ValueError(f'{task}: {exc}') from exc
    return status(root)


def block(root,task,generation,reason):
    text(reason,'blocker reason')
    with locked(root):
        s,g=load(root);_generation(s,generation);need(task in g['obligations'],'Unknown task');old=s['receipts'].pop(task,None);s['blockers'][task]=reason;_event(s,'blocked',task=task,reason=reason,previous_receipt=old);_save(root,s)
    return status(root)


def unblock(root,task,generation,reason):
    text(reason,'unblock reason')
    with locked(root):
        s,g=load(root);_generation(s,generation);need(task in s['blockers'],'Task has no blocker');old=s['blockers'].pop(task);_event(s,'unblocked',task=task,reason=reason,previous_blocker=old);_save(root,s)
    return status(root)


def amend(root,doc,generation,reason,*,_compiled_craftsmanship=False,_compiled_progressive=False,_replace_foundations=()):
    text(reason,'amendment reason');new=validate_contract(doc)
    with locked(root):
        s,old=load(root);_generation(s,generation);need(not (Path(root)/'release.json').exists(),'Released production is immutable');need(s['active'] is None,'Cannot amend during an active kernel task')
        legacy=s['contract'].get('progressive',{}).get('design',{});replacement=doc.get('progressive',{}).get('design',{})
        migrate=bool(legacy and 'art_direction' not in legacy and 'art_direction' in replacement and _compiled_progressive)
        if migrate:need({k:v for k,v in replacement.items() if k not in ('art_direction','reference_landmarks')}==legacy,'Legacy artistic migration may only add artistic direction and reference landmarks')
        authority_current(root,s['contract'],s['native_metadata_sha256'],s['native_reference_sha256'],_legacy_migration=migrate);authority_current(root,doc,s['native_metadata_sha256'],s['native_reference_sha256']);need(doc['authority']==s['contract']['authority'],'Protected authority cannot change within the registered contract')
        old_f=s['contract'].get('progressive');new_f=doc.get('progressive')
        if old_f is not None:need(new_f is not None,'Cannot remove progressive production policy')
        if old_f!=new_f:need(_compiled_progressive is True,'Progressive design changes require the generated workflow compiler')
        if old_f and 'art_direction' in old_f['design']:need(new_f['design'].get('art_direction')==old_f['design']['art_direction'],'Protected artistic direction cannot be rewritten')
        if old_f and old_f['design'].get('reference_landmarks'):need(all(new_f['design'].get('reference_landmarks',{}).get(k)==v for k,v in old_f['design']['reference_landmarks'].items()),'Protected reference landmarks cannot be rewritten or removed')
        previous_policy=s['contract'].get('craftsmanship');next_policy=doc.get('craftsmanship')
        replacements=set(_replace_foundations)
        if replacements:
            need(_compiled_progressive and _compiled_craftsmanship and old_f and new_f and previous_policy and not migrate,'Foundation replacement requires the registered progressive compiler')
            old_sub=rows(old_f['design']['subjects'],'previous subjects');new_sub=rows(new_f['design']['subjects'],'replacement subjects')
            changed={k for k in previous_policy['plans'] if k in new_sub and old_sub[k]!=new_sub[k]}
            need(replacements==changed,'Foundation replacement scope differs from the changed compiled subjects')
            need(all(k in new_sub and old_sub[k]['description']==new_sub[k]['description'] and (old_sub[k]['kind']==new_sub[k]['kind'] or {old_sub[k]['kind'],new_sub[k]['kind']}=={'character','articulated_rig'}) for k in replacements),'Replacement cannot change semantic subject identity')
        if previous_policy is not None:need(next_policy is not None or replacements==set(previous_policy['plans']),'Cannot remove compiled craftsmanship policy')
        if previous_policy!=next_policy:
            need(_compiled_craftsmanship is True,'Craftsmanship policy changes must use the capability compiler')
            if previous_policy is not None:
                from .craftsmanship import preserve
                preserve(previous_policy['plans'],(next_policy or {}).get('plans',{}),replacements=replacements)
        # Protect native craftsmanship checks against a generic contract amendment.
        if previous_policy is not None and not _compiled_craftsmanship:
            old_checks={k:[c for c in o['checks'] if c['kind']=='craftsmanship'] for k,o in old['obligations'].items() if any(c['kind']=='craftsmanship' for c in o['checks'])}
            new_checks={k:[c for c in o['checks'] if c['kind']=='craftsmanship'] for k,o in new['obligations'].items() if any(c['kind']=='craftsmanship' for c in o['checks'])}
            need(old_checks==new_checks,'Cannot weaken or move compiled craftsmanship checks')
        need(set(old['subjects'])<=set(new['subjects']),'Cannot remove managed subject')
        for k,r in old['requirements'].items():
            if r['mandatory']:need(k in new['requirements'] and new['requirements'][k]['mandatory'] and new['requirements'][k]==r,'Cannot remove or rewrite mandatory requirement: '+k)
        need(old['mandatory']<=new['mandatory'],'Cannot remove mandatory obligation')
        for k in old['mandatory']:need(new['obligations'][k]['requirement']==old['obligations'][k]['requirement'],'Cannot reassign mandatory obligation: '+k)
        changed_subjects={k for k,v in new['subjects'].items() if old['subjects'].get(k)!=v}|replacements
        changed_req={k for k,v in new['requirements'].items() if old['requirements'].get(k)!=v or v.get('subject') in changed_subjects}
        seeds={k for k,o in new['obligations'].items() if old['obligations'].get(k)!=o or o['requirement'] in changed_req};invalid=kernel_graph.descendants(new['dependencies'],seeds)|(set(old['obligations'])-set(new['obligations']))
        if migrate:invalid|=set(new['obligations'])
        if old_f and new_f and old_f['design'].get('carrier_contracts')!=new_f['design'].get('carrier_contracts'):
            invalid|=kernel_graph.descendants(new['dependencies'],{'pf_understand'})
        if replacements:invalid|=kernel_graph.descendants(new['dependencies'],{'pf_engineer'})
        archived={k:v for k,v in s['receipts'].items() if k in invalid};s['receipts']={k:v for k,v in s['receipts'].items() if k not in invalid};s['blockers']={k:v for k,v in s['blockers'].items() if k not in invalid};s['failures']={k:v for k,v in s['failures'].items() if k not in invalid}
        old_doc=s['contract'];s['contract']=copy.deepcopy(doc);s['contract_sha256']=canonical(doc);_event(s,'amend',reason=reason,previous_contract=old_doc,invalidated=sorted(invalid),previous_receipts=archived,**({'replaced_foundations':sorted(replacements)} if replacements else {}));_save(root,s)
    return status(root)


def recover(root,generation,confirmed=False):
    need(confirmed is True,'Confirm that no worker is active before recovery')
    # A stale Studio directory lock must be investigated and removed using the existing Studio lock policy.
    with locked(root):
        s,g=load(root);need(s['generation']==generation,'Stale generation');need(s['active'] is not None,'No interrupted kernel operation');task=s['active'];s['active']=None;s['receipts'].pop(task,None);s['failures'][task]='Interrupted operation; re-verification required';_event(s,'recovered',task=task);_save(root,s)
    return status(root)


def require_production(root):
    s,g=load(root);need('progressive' in s['contract'],'A compiled production design is required before rendering or acceptance');return s,g


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__);sub=p.add_subparsers(dest='command',required=True)
    a=sub.add_parser('init');a.add_argument('project');a.add_argument('contract')
    a=sub.add_parser('status');a.add_argument('project')
    a=sub.add_parser('check-contract');a.add_argument('contract')
    for cmd in ('verify-task','block','unblock','amend','recover'):
        a=sub.add_parser(cmd);a.add_argument('project');a.add_argument('--generation',type=int,required=True)
        if cmd in ('verify-task','block','unblock'):a.add_argument('task')
        if cmd=='amend':a.add_argument('contract')
        if cmd in ('block','unblock','amend'):a.add_argument('--reason',required=True)
        if cmd=='recover':a.add_argument('--confirm-no-worker',action='store_true')
    a=p.parse_args(argv);cmd=a.command
    if cmd=='check-contract':
        g=validate_contract(read(a.contract));result={'valid':True,'foundation_only':True,'obligations':len(g['obligations']),'mandatory':len(g['mandatory'])}
    else:
        d=project(a.project);need(d.is_dir(),'Project does not exist')
        if cmd=='init':
            need((d/'production.json').is_file(),'Prepare a Studio project before kernel enrollment')
            result=initialize(d,read(a.contract))
        elif cmd=='status':result=status(d)
        elif cmd=='verify-task':result=verify_task(d,a.task,a.generation)
        elif cmd=='block':result=block(d,a.task,a.generation,a.reason)
        elif cmd=='unblock':result=unblock(d,a.task,a.generation,a.reason)
        elif cmd=='amend':result=amend(d,read(a.contract),a.generation,a.reason)
        else:result=recover(d,a.generation,a.confirm_no_worker)
    print(json.dumps(result,indent=2,ensure_ascii=False));return 0
