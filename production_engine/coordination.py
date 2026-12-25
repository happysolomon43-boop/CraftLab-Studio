"""Isolated, resumable production orchestration; recipes contain data, never shell commands."""
from pathlib import Path
import copy, hashlib, json, os, shutil, subprocess, sys, tempfile, time
from reference_engine.common import ROOT, identifier, read, write, digest
from .workspace import create, reservation

SCHEMA='studio-production/v1'
SOLVERS={'liquid':'liquid','soft_body':'soft-body','convex':'convex-bodies','breakup':'break-block','impact':'impact-break','garment':'fit-garment-sequence','evaluated':None}
GOALS=('validate','preview','final','release')

def need(ok,msg):
    if not ok:raise ValueError(msg)

def fields(obj,required=(),optional=()):
    need(isinstance(obj,dict) and set(required)<=set(obj)<=set(required)|set(optional),'Invalid recipe fields: '+str(sorted(obj) if isinstance(obj,dict) else type(obj).__name__))
    return obj

def relfile(base,value, directory=False):
    need(isinstance(value,str) and value and not Path(value).is_absolute(),'Use a relative input path')
    p=Path(base)/value
    need('..' not in Path(value).parts and p.resolve().is_relative_to(Path(base).resolve()),'Input path escapes bundle')
    need(not p.is_symlink() and (p.is_dir() if directory else p.is_file()),'Missing input: '+value)
    return p.resolve()

def tree(root):
    """Hash names and bytes, including empty directories. Ignore Python interpreter caches only."""
    root=Path(root);need(root.is_dir() and not root.is_symlink(),'Missing or linked tree')
    h=hashlib.sha256()
    for folder,dirs,files in os.walk(root):
        dirs.sort();files.sort();p=Path(folder)
        for n in dirs+files:
            f=p/n;need(not f.is_symlink(),'Symlink in coordinated tree: '+str(f))
        dirs[:]=[n for n in dirs if n!='__pycache__']
        for n in dirs+files:
            f=p/n
            if n.endswith('.pyc'):continue
            need(f.is_dir() or f.is_file(),'Unsupported filesystem entry: '+str(f))
            h.update(json.dumps([f.relative_to(root).as_posix(),None if f.is_dir() else digest(f)],ensure_ascii=False).encode()+b'\n')
    return h.hexdigest()

def compile_recipe(doc,base):
    """Compile a typed production intent into a deterministic dependency graph."""
    fields(doc,('schema','project','mode','source','direction'),('reference','cuts','full_analysis','voice','worlds','characters','image_references','visual_assets','fabrications','simulations','motion','rigs','starter_rigs','starter_cast','routes','dialogue','cinematic','semantic','deliverable','jobs','quality','tool_selection','editorial_media','editorial_authorization'))
    need(doc['schema']==SCHEMA,'Unsupported production recipe');name=identifier(doc['project']);mode=doc['mode'];need(mode in ('script','reference','hybrid'),'Unknown mode')
    goal=doc.get('deliverable','release');need(goal in GOALS,'Unknown deliverable')
    quality=doc.get('quality')
    if quality is not None:
        fields(quality,(),('attempts','grade','camera','semantic','rerender','preflight'))
        need(type(quality.get('attempts',0)) is int and 0<=quality.get('attempts',0)<=3,'Quality attempts must be 0–3')
        need(all(type(quality.get(k,False)) is bool for k in ('grade','camera','semantic','rerender','preflight')),'Quality options must be boolean')
        need(not quality.get('grade') or mode=='reference','Reference grade optimization requires reference mode')
        need(not quality.get('semantic') or (mode=='reference' and 'semantic' in doc),'Semantic quality requires authorized reference semantic provider')
        need(goal!='validate','Rendered quality requires a rendered deliverable')
    selection=doc.get('tool_selection',{})
    fields(selection,(),('motion_frames','still_frames'))
    from .tool_selection import budget
    budget(selection.get('motion_frames',0))
    budget(selection.get('still_frames',0),12)
    need(goal!='validate' or not (selection.get('motion_frames',0) or selection.get('still_frames',0)),'Rendered preflight requires a rendered deliverable')
    need(type(doc.get('jobs',1)) is int and 1<=doc.get('jobs',1)<=8,'Jobs must be 1..8')
    need(type(doc.get('full_analysis',False)) is bool,'full_analysis must be boolean')
    for key in ('worlds','characters','image_references','visual_assets','fabrications','simulations','motion','rigs','starter_rigs','routes'):
        need(isinstance(doc.get(key,[]),list) and len(doc.get(key,[]))<=128,'Invalid or excessive '+key)
    need(('reference' in doc)==(mode=='hybrid'),'Hybrid needs its visual reference')
    need(mode!='script' or not ('cuts' in doc or doc.get('full_analysis') or 'semantic' in doc),'Script has no reference evidence')
    need(('voice' in doc)==(mode!='reference'),'Script/hybrid require narration; reference soundtrack is immutable')
    def f(v,directory=False):return relfile(base,v,directory)
    f(doc['source']);
    for k in ('reference','cuts','cinematic'):
        if k in doc:f(doc[k])
    tasks=[]
    def add(key,op,params=None,deps=()):
        need(key not in {t['id'] for t in tasks},'Duplicate task: '+key)
        tasks.append({'id':key,'operation':op,'params':params or {},'depends_on':list(dict.fromkeys(deps))});return key
    preflight=add('environment','environment');prep=add('prepare','prepare',deps=[preflight])
    ready=[prep]
    if mode!='script':
        ready.append(add('reference_brief','reference_brief',deps=[prep]))
        if 'semantic' in doc:
            s=fields(doc['semantic'],('endpoint','model','allow_external'),('key_env',));need(s['allow_external'] is True,'Semantic analysis requires explicit external authorization');ready.append(add('semantic','semantic',s,[ready[-1]]))
    world_ids=set()
    for i,w in enumerate(doc.get('worlds',[])):
        wid=identifier(read(f(w))['name']);need(wid not in world_ids,'Duplicate generated world');world_ids.add(wid);ready.append(add(f'world_{i}','world',{'recipe':w},[prep]))
    def rights(x):
        need(all(isinstance(x[k],str) and x[k].strip() for k in ('license','author','source')),'Asset rights metadata is required')
    assets=set()
    def asset(x):
        identifier(x['asset']);need(x['asset'] not in assets,'Duplicate generated asset');assets.add(x['asset']);rights(x)
    image_tasks={}
    for i,path in enumerate(doc.get('image_references',[])):
        recipe_path=f(path);recipe=read(recipe_path)
        for item in recipe['images']:relfile(recipe_path.parent,item['file'])
        name_ref=identifier(recipe['name']);need(name_ref not in image_tasks,'Duplicate image reference set')
        image_tasks[name_ref]=add(f'images_{i}','images',{'recipe':path},[prep]);ready.append(image_tasks[name_ref])
    # Resolve canonical identity dependencies even if an outfit was listed first.
    character_nodes={}
    for i,v in enumerate(doc.get('characters',[])):
        fields(v,('kind','recipe'));recipe=read(f(v['recipe']));kind=v['kind'];need(kind in ('managed','import','projected'),'Unknown character preparation')
        if kind=='projected':
            canonical=identifier(recipe['identity_asset']);aid=identifier(canonical+'_'+identifier(recipe['outfit_name']));parent=canonical;image=identifier(recipe['reference_set'])
        else:
            canonical=identifier(identifier(recipe['identity'])+'_v'+str(recipe.get('version',1)))
            outfit=kind=='managed' and recipe.get('kind')=='outfit';aid=identifier(canonical+'_'+identifier(recipe['outfit_name'])) if outfit else canonical;parent=canonical if outfit else None;image=None
        need(aid not in character_nodes,'Duplicate generated character '+aid);character_nodes[aid]=(i,{**v,'asset':aid},parent,image)
    character_tasks={}
    def character_task(aid,visiting=()):
        if aid in character_tasks:return character_tasks[aid]
        need(aid not in visiting,'Character dependency cycle');i,v,parent,image=character_nodes[aid];deps=[prep]
        if parent in character_nodes:deps.append(character_task(parent,(*visiting,aid)))
        if image in image_tasks:deps.append(image_tasks[image])
        key=add(f'character_{i}','character',v,deps);character_tasks[aid]=key;ready.append(key);return key
    for aid in character_nodes:character_task(aid)
    for i,v in enumerate(doc.get('visual_assets',[])):
        fields(v,('kind','recipe','asset','license','author','source'),('blend',));asset(v);f(v['recipe']);need(v['kind'] in ('hull','texture-atlas','sculpt','native-sculpt','sculpt-rig','sculpt-assembly'),'Unsupported visual asset preparation')
        need(('blend' in v)==(v['kind']=='native-sculpt'),'Native sculpt requires exactly one sealed Blend input')
        if 'blend' in v:f(v['blend'])
        ready.append(add(f'visual_{i}','visual',v,[prep]))
    # Ordered publications may consume earlier registered resources. The sealed
    # bundle contains actual revisions; direction receives the resulting inventory.
    photograph_ids=set()
    for i,v in enumerate(doc.get('fabrications',[])):
        fields(v,('kind','recipe'));path=f(v['recipe']);spec=read(path);kind=v['kind'];need(kind in ('photograph','prop','world'),'Unsupported fabrication task')
        if kind=='photograph':
            from fabrication_engine.photography import spec as photo_spec
            photo_spec(spec);aid=identifier(spec['asset']);need(aid not in photograph_ids,'Duplicate generated photograph');photograph_ids.add(aid)
        elif kind=='prop':
            from fabrication_engine.publication import _recipe
            _recipe(spec,True);asset(spec)
            for resource in spec['resources'].values():
                if 'path' in resource:relfile(path.parent,resource['path'])
        else:
            from world_engine.architecture import Compiler
            Compiler(spec);wid=identifier(spec['name']);need(wid not in world_ids,'Duplicate generated world');world_ids.add(wid)
        ready.append(add(f'fabrication_{i}','fabrication',v,ready))
    direction=fields(doc['direction'],('kind',),('cast','plan','endpoint','model','key_env','allow_external','images','score','brief','beat_groups'))
    kind=direction['kind'];need(kind in ('manual','local','model','automatic','creative'),'Unknown direction kind')
    if kind=='manual':fields(direction,('kind','plan'));f(direction['plan'])
    elif kind=='local':fields(direction,('kind','cast'));f(direction['cast']);need(mode!='reference','Reference direction needs manual or model direction')
    elif kind=='creative':
        if 'score' in direction:
            fields(direction,('kind','score'),('brief','beat_groups'));f(direction['score'])
        else:
            fields(direction,('kind','endpoint','model','allow_external'),('key_env','images','brief','beat_groups'));need(direction['allow_external'] is True and type(direction.get('images',False)) is bool,'Creative model requires explicit authorization');need(mode=='script' or direction.get('images') is True,'Creative reference/hybrid direction requires images')
        if 'beat_groups' in direction:need(mode!='reference' and isinstance(direction['beat_groups'],list) and 0<len(direction['beat_groups'])<=512 and all(type(x) is int and x>0 for x in direction['beat_groups']),'Invalid creative beat grouping')
        if 'brief' in direction:need(isinstance(direction['brief'],str) and len(direction['brief'])<=16000,'Invalid creative brief')
        need(not doc.get('starter_cast') and not doc.get('starter_rigs'),'Use ordinary managed Atelier cast identities in creative direction')
        need(not (quality and (quality.get('camera') or quality.get('grade'))),'Creative camera/grade revision must be explicitly directed; automatic replacement is incompatible')
    else:
        fields(direction,('kind','endpoint','model','allow_external'),('key_env','images'));need(direction['allow_external'] is True and type(direction.get('images',False)) is bool,'Model direction requires explicit external authorization');need(mode!='reference' or direction.get('images') is True,'Reference model direction requires images')
    if kind=='automatic':
        need(mode=='reference' and 'semantic' in doc,'Automatic direction requires reference mode and authorized semantic evidence')
    if 'editorial_authorization' in doc:
        need(kind=='creative' and mode=='reference' and isinstance(doc['editorial_authorization'],str) and doc['editorial_authorization'].strip(),'Reference visual recutting requires explicit creative authorization');ready.append(add('editorial_policy','editorial_policy',{'authorization':doc['editorial_authorization']},[prep]))
    need(isinstance(doc.get('editorial_media',[]),list) and len(doc.get('editorial_media',[]))<=64,'Invalid editorial media declarations')
    media_ids=set()
    for i,row in enumerate(doc.get('editorial_media',[])):
        fields(row,('id','file','kind','authorization'));aid=identifier(row['id']);need(kind=='creative' and aid not in media_ids and row['kind'] in ('video','audio') and (row['kind']!='audio' or mode!='reference') and isinstance(row['authorization'],str) and row['authorization'].strip(),'Invalid editorial media declaration');media_ids.add(aid);f(row['file']);ready.append(add(f'editorial_media_{i}','editorial_media',row,[prep]))
    direction_id=add('direction','direction',direction,ready) if kind!='creative' else add('direction','creative_prepare',{'beat_groups':direction['beat_groups']} if 'beat_groups' in direction else {},ready)
    chain=direction_id
    if 'cinematic' in doc:chain=add('cinematic','cinematic',{'file':doc['cinematic']},[chain])
    if mode!='reference':
        v=fields(doc['voice'],('kind',),('audio','timings','target','allow_external','alignment'))
        if v['kind']=='prepared':fields(v,('kind','audio','timings'));f(v['audio']);f(v['timings'])
        elif v['kind']=='aligned':fields(v,('kind','audio','alignment'));f(v['audio']);f(v['alignment'])
        elif v['kind']=='recording':fields(v,('kind','audio','target'));f(v['audio'])
        elif v['kind']=='synthesize':fields(v,('kind','target','allow_external'));need(v['allow_external'] is True,'Synthesis requires explicit provider authorization')
        else:raise ValueError('Unsupported voice input')
        if 'target' in v:need(type(v['target']) in (int,float) and 0<v['target']<3600,'Invalid narration target')
        chain=add('voice','voice',v,[chain])
    clock=add('clock','clock',deps=[chain]);chain=clock
    if kind=='creative':chain=add('creative_direction','creative_direction',direction,[chain,clock])
    if kind=='automatic':
        chain=add('automatic_navigation','automatic_navigation',deps=[chain,clock]);chain=add('automatic_simulations','automatic_simulations',deps=[chain,clock])
    # Mutation order is deterministic. Each stage consumes the authoritative clock.
    claims=set()
    def claim(x):
        need(type(x['beat']) is int and x['beat']>=0,'Beat index must be nonnegative');identifier(x['actor']);k=(x['beat'],x['actor']);need(k not in claims,'Conflicting generated performance for actor/beat');claims.add(k)
    for i,m in enumerate(doc.get('motion',[])):
        fields(m,('kind','file','beat','actor'),('repair','auto_contact'));claim(m);f(m['file']);need(m['kind'] in ('landmarks','triangulate','monocular'),'Unknown motion source');need(all(type(m.get(k,False)) is bool for k in ('repair','auto_contact')),'Motion flags must be boolean');chain=add(f'motion_{i}','motion',m,[chain,clock])
    for i,r in enumerate(doc.get('rigs',[])):
        fields(r,('asset','collection','armature','license','author','source','placements'),('blend','build_recipe','infer_mesh','action','landmarks','rig','contacts','measure'));asset(r)
        need(sum(k in r for k in ('blend','build_recipe','infer_mesh'))==1,'Choose one rig geometry source')
        need(('action' in r)!=('landmarks' in r),'Choose a prepared action or world landmarks')
        need('contacts' not in r or 'landmarks' in r,'Contacts require world landmarks')
        need('landmarks' not in r or 'blend' not in r or 'rig' in r,'Retargeting an existing rig requires its mapping')
        need('rig' not in r or ('blend' in r and 'landmarks' in r),'Rig mapping belongs to an existing mapped blend')
        if 'blend' not in r:need(r['collection']=='Character' and r['armature']=='Armature','Generated rig uses Character/Armature names')
        for k in ('blend','build_recipe','infer_mesh','action','landmarks','rig','contacts'):
            if k in r:f(r[k])
        if 'measure' in r:
            m=fields(r['measure'],('head_bone',),('anchors',));need(isinstance(m['head_bone'],str) and m['head_bone'].strip() and isinstance(m.get('anchors',[]),list) and all(isinstance(a,str) for a in m.get('anchors',[])),'Invalid rig measurement')
        need(isinstance(r['placements'],list) and r['placements'],'Rig requires placements')
        for p in r['placements']:
            fields(p,('beat','actor'),('scale','bounds','ground_mesh','attachments'));claim(p)
            for k in ('bounds','attachments'):
                if k in p:f(p[k])
            need(type(p.get('ground_mesh',False)) is bool,'ground_mesh must be boolean')
            need(not ('measure' in r and 'bounds' in p),'Choose generated or supplied bounds, not both')
            need(not (p.get('ground_mesh') or 'attachments' in p) or 'bounds' in p or 'measure' in r,'Grounding and attachments require rig measurements')
        chain=add(f'rig_{i}','rig',r,[chain,clock])
    for i,r in enumerate(doc.get('routes',[])):
        fields(r,('world','beat','actor','goal'),('gait','clearance','step','max_rise'));claim(r);f(r['world']);need(r.get('gait','walk') in ('walk','run'),'Invalid gait');chain=add(f'route_{i}','route',r,[chain,clock])
    # Starter uses the native motion/route result; it can coexist with those tracks, but not another visible rig.
    rig_claims={(p['beat'],p['actor']) for r in doc.get('rigs',[]) for p in r['placements']}
    if 'starter_cast' in doc:
        from rigging_engine.starter_profile import get as get_starter
        cast=doc['starter_cast'];need(isinstance(cast,dict) and 0<len(cast)<=64,'Invalid starter cast')
        blocked_roles={p['actor'] for r in doc.get('rigs',[]) for p in r['placements']}|{r['actor'] for r in doc.get('starter_rigs',[])}
        need(not set(cast)&blocked_roles,'Conflicting starter cast and per-beat rig placement')
        for actor,rig in cast.items():identifier(actor);get_starter(rig)
        chain=add('starter_cast','starter_cast',cast,[chain,clock])
    for i,r in enumerate(doc.get('starter_rigs',[])):
        fields(r,('beat','actor','starter'),('scale','controls','face_keys'))
        need(type(r['beat']) is int and r['beat']>=0,'Invalid starter beat');identifier(r['actor']);key=(r['beat'],r['actor'])
        need(key not in rig_claims,'Conflicting visible rig for actor/beat');rig_claims.add(key)
        from rigging_engine.starter_profile import placement
        # Validate library and tracks now; the worker repeats validation on the exact authoritative beat duration.
        placement({k:v for k,v in r.items() if k not in ('beat','actor')},3600.)
        chain=add(f'starter_{i}','starter',r,[chain,clock])
    for i,s in enumerate(doc.get('simulations',[])):
        fields(s,('kind','recipe','asset','license','author','source','placements'));asset(s);need(s['kind'] in SOLVERS,'Unknown simulation kind');f(s['recipe'],s['kind']=='evaluated');need(isinstance(s['placements'],list) and s['placements'],'Simulation needs placements')
        seen=set()
        for p in s['placements']:
            fields(p,('beat','name'),('pos','start_frame','color','roughness','transmission','ior','smooth'));need(type(p['beat']) is int and p['beat']>=0,'Invalid simulation beat');identifier(p['name']);k=(p['beat'],p['name']);need(k not in seen,'Duplicate simulation placement');seen.add(k)
            if 'start_frame' in p:need(type(p['start_frame']) is int and p['start_frame']>=0,'Invalid source frame')
        chain=add(f'simulation_{i}','simulation',s,[chain,clock])
    if 'dialogue' in doc:
        v=fields(doc['dialogue'],('recipe',));f(v['recipe']);chain=add('dialogue','dialogue',v,[chain,clock])
    if kind=='automatic' or (quality is not None and mode=='reference'):chain=add('staging_quality','staging_quality',{'repair':kind=='automatic' or quality.get('camera',False)},[chain])
    chain=add('continuity','continuity',deps=[chain])
    chain=add('tool_selection','tool_selection',{'motion_frames':selection.get('motion_frames',0),'still_frames':selection.get('still_frames',0)},[chain])
    chain=add('direction_review','direction_review',deps=[chain])
    if goal!='validate':
        if quality is not None and quality.get('preflight'):chain=add('preflight_stills','preflight_stills',deps=[chain])
        chain=add('preview','preview',deps=[chain])
        if quality is not None:chain=add('preview_quality','preview_quality',quality,[chain])
        if goal in ('final','release'):
            if 'tool_selection' in doc:
                chain=add('preview_selection','preview_selection',{'motion_frames':0},[chain])
            chain=add('preview_review','preview_review',deps=[chain]);chain=add('final','final',deps=[chain])
            if quality is not None:chain=add('final_quality','final_quality',quality,[chain])
        if goal=='release':chain=add('final_review','final_review',deps=[chain])
    return {'project':name,'mode':mode,'deliverable':goal,'tasks':tasks}

GATES={'direction_review','preview_review','final_review'}

def paths(job):
    j=Path(job).resolve();return j,j/'runtime',j/'inputs',j/'state.json',j/'rollback'

def state(job):return read(paths(job)[3])

def assert_current(job,s):
    j,r,i,_,_=paths(job)
    need(digest(j/'recipe.json')==s['recipe_sha256'] and digest(j/'graph.json')==s['graph_sha256'],'Recipe or dependency graph changed')
    need(tree(i)==s['inputs_sha256'],'Input bundle changed')
    need(tree(r)==s['runtime_sha256'],'Runtime changed outside the coordinator; restore the checkpoint or start a new job')
    for event in s['history']:
        if 'review_sha256' in event:need(digest(j/event['review'])==event['review_sha256'],'Committed review changed')

def start(*args, **kwargs):
    raise ValueError('Prepare and initialize a production design with production_studio.py; recipe execution is not a production entry point')

def status(job):
    j,r,i,_,_=paths(job);s=state(j);g=read(j/'graph.json');done=s['completed'];pending=[t for t in g['tasks'] if t['id'] not in done]
    integrity='not_checked_while_running'
    if s['status']!='running':
        try:assert_current(j,s);integrity='verified'
        except (ValueError,OSError,KeyError) as exc:integrity='invalid: '+str(exc)
    return {'integrity':integrity,'job':str(j),'project':g['project'],'mode':g['mode'],'status':s['status'],'completed':done,'total':len(g['tasks']),'next':pending[0] if pending else None,'active':s['active'],'review':str(j/'review_request.json') if s['status']=='review_required' else None,'history':s['history'],'runtime':str(r)}

def restore(job,s):
    j,r,i,sp,b=paths(job);bad=j/'discarded_runtime'
    # Recovery itself may be interrupted between the two same-filesystem renames.
    try: intact=r.is_dir() and tree(r)==s['runtime_sha256']
    except (ValueError,OSError):intact=False
    if intact:
        if b.exists():shutil.rmtree(b)
        if bad.exists():shutil.rmtree(bad)
        return
    need(b.is_dir() and tree(b)==s['runtime_sha256'],'Rollback snapshot missing or invalid')
    if r.exists():
        need(not bad.exists(),'Unexpected discarded runtime; inspect manually');r.rename(bad)
    b.rename(r);need(tree(r)==s['runtime_sha256'],'Restored runtime differs')
    if bad.exists():shutil.rmtree(bad)

def transact(job,s,task,review=None,auxiliary=False):
    j,r,i,sp,b=paths(job);assert_current(j,s)
    need(not b.exists(),'Unexpected rollback snapshot; recover before running')
    shutil.copytree(r,b,ignore=shutil.ignore_patterns('__pycache__','*.pyc'));need(tree(b)==s['runtime_sha256']==tree(r),'Runtime changed while checkpointing')
    s=copy.deepcopy(s);s.update(status='running',active=task['id']);write(sp,s)
    logs=j/'logs';logs.mkdir(exist_ok=True);log=logs/f"{len(s['history']):04d}_{task['id']}.log";started=time.monotonic()
    cmd=[sys.executable,'-m','production_engine.coordination_worker',str(j/'recipe.json'),str(i),str(j/'graph.json'),task['id']]
    review_hash=digest(review) if review is not None else None
    if review is not None:cmd.append(str(review))
    try:
        with log.open('wb') as out:
            result=subprocess.run(cmd,cwd=r,stdout=out,stderr=subprocess.STDOUT,env={**os.environ,'PYTHONDONTWRITEBYTECODE':'1'})
        need(result.returncode==0,'Subsystem failed; see '+str(log))
        need(tree(i)==s['inputs_sha256'],'Input bundle changed during execution')
        need(digest(j/'recipe.json')==s['recipe_sha256'] and digest(j/'graph.json')==s['graph_sha256'],'Recipe or dependency graph changed during execution')
        if review is not None:need(digest(review)==review_hash,'Review changed during execution')
        new_hash=tree(r)
        committed=copy.deepcopy(s);
        if not auxiliary:committed['completed'].append(task['id'])
        committed['history'].append({'task':task['id'],'result':'passed','seconds':round(time.monotonic()-started,3),'log':str(log.relative_to(j)),'runtime_sha256':new_hash,**({'review_sha256':review_hash,'review':str(review.relative_to(j))} if review is not None else {})});committed.update(runtime_sha256=new_hash,status='ready',active=None);write(sp,committed)
    except Exception as exc:
        # Only restore after the synchronous child has returned. A killed coordinator leaves a recoverable snapshot.
        restore(j,s);s['history'].append({'task':task['id'],'result':'failed','seconds':round(time.monotonic()-started,3),'log':str(log.relative_to(j))});s.update(status='failed',active=None);write(sp,s);raise ValueError(str(exc)) from exc
    shutil.rmtree(b);return committed

def next_task(job,s):
    from .kernel_graph import ready_tasks
    graph=read(Path(job)/'graph.json');done=set(s['completed']);tasks={t['id']:t for t in graph['tasks']}
    need(len(tasks)==len(graph['tasks']),'Duplicate task IDs')
    ready=ready_tasks({k:t['depends_on'] for k,t in tasks.items()},done)
    if not ready:return None
    return tasks[ready[0]]

def execute(job,limit=None):
    j,r,i,sp,b=paths(job);need('deliverable' not in read(j/'graph.json'),'Production advancement requires the production controller')
    need(limit is None or type(limit) is int and limit>=1,'Invalid step limit')
    with reservation(j/'.coordinator_lock'):
        s=state(j);need(s['status']!='running' and not b.exists(),'Interrupted transaction; recover first');assert_current(j,s);count=0
        while (t:=next_task(j,s)) is not None:
            if limit is not None and count>=limit:return status(j)
            s=transact(j,s,t);count+=1
        s.update(status='completed',active=None);write(sp,s);return status(j)

def make_request(*args, **kwargs):
    raise ValueError('Production reviews are generated by production_studio.py template')

def submit(*args, **kwargs):
    raise ValueError('Register reviews through the production controller')

def amend(*args, **kwargs):
    raise ValueError('Revise the production design through production_studio.py revise')


def recover(job,confirmed=False):
    j,r,i,sp,b=paths(job);need(confirmed,'Confirm no coordinator or child process is active before recovery')
    # A crashed coordinator may leave the reservation. Explicit confirmation is required.
    lock=j/'.coordinator_lock'
    if lock.exists():shutil.rmtree(lock)
    with reservation(lock):
        s=state(j)
        if s['status']=='running':restore(j,s);s['history'].append({'task':s['active'],'result':'interrupted_rolled_back'});s.update(status='ready',active=None);write(sp,s)
        elif b.exists():
            assert_current(j,s);shutil.rmtree(b)
        else:raise ValueError('No interrupted transaction')
    return status(j)

def ingest(*args, **kwargs):
    raise ValueError('Use production_studio.py prepare and initialize a production design')

def main(argv=None):
    raise ValueError('Use production_studio.py for production execution')
